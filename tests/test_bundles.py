# SMCstylus CRD Bridge – tests for bundles.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import copy
import hashlib
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from crd_bridge.bundles import CHUNK_SIZE, MAX_ENTRIES, MAX_TOTAL_SIZE, ReceiveBundle, _open_file, build_manifest, source_chunk, wire_manifest


class BundleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.source = self.directory / "sources"
        self.source.mkdir()
        self.downloads = self.directory / "downloads"

    def make_file(self, name="payload.bin", data=b"payload") -> tuple[Path, dict]:
        path = self.source / name
        path.write_bytes(data)
        return path, build_manifest(path)

    def deliver(self, source, manifest, receiver) -> None:
        offsets = receiver.offsets()
        for index, entry in enumerate(manifest["entries"]):
            if entry["kind"] != "file":
                continue
            offset = offsets[str(index)]
            while offset < entry["size"]:
                chunk = source_chunk(source, manifest, index, offset)
                offset = receiver.write(index, offset, chunk, hashlib.sha256(chunk).hexdigest())

    def test_nested_unicode_empty_files_and_folders_roundtrip(self) -> None:
        source = self.source / "Proiect ședință"
        (source / "empty" / "nested").mkdir(parents=True)
        (source / "photos").mkdir()
        data = b"abcdef" * (CHUNK_SIZE // 2)
        (source / "photos" / "été.bin").write_bytes(data)
        (source / "empty.txt").write_bytes(b"")
        manifest = build_manifest(source)
        public = wire_manifest(manifest)
        self.assertNotIn("_source", public)
        self.assertNotIn(str(self.source), json.dumps(public))
        self.assertEqual(public["total_size"], len(data))
        receiver = ReceiveBundle(self.downloads, "sender", "directory", public)
        self.deliver(source, manifest, receiver)
        result = receiver.finish()
        self.assertEqual(result, self.downloads / source.name)
        self.assertEqual((result / "photos" / "été.bin").read_bytes(), data)
        self.assertTrue((result / "empty" / "nested").is_dir())
        self.assertEqual((result / "empty.txt").read_bytes(), b"")
        self.assertEqual(receiver.finish(), result)
        self.assertFalse(receiver.staging.exists())

    def test_file_collision_never_overwrites_existing_user_file(self) -> None:
        source, manifest = self.make_file(data=b"replacement")
        self.downloads.mkdir()
        old = self.downloads / source.name
        old.write_bytes(b"keep me")
        receiver = ReceiveBundle(self.downloads, "sender", "file", manifest)
        self.deliver(source, manifest, receiver)
        output = receiver.finish()
        self.assertEqual(output.name, "payload (1).bin")
        self.assertEqual(output.read_bytes(), b"replacement")
        self.assertEqual(old.read_bytes(), b"keep me")

    def test_empty_directory_collision_preserves_existing_folder(self) -> None:
        source = self.source / "empty"
        source.mkdir()
        self.downloads.mkdir()
        (self.downloads / "empty").mkdir()
        (self.downloads / "empty" / "user.txt").write_text("retain")
        receiver = ReceiveBundle(self.downloads, "sender", "empty-folder", build_manifest(source))
        result = receiver.finish()
        self.assertEqual(result.name, "empty (1)")
        self.assertEqual(list(result.iterdir()), [])
        self.assertEqual((self.downloads / "empty" / "user.txt").read_text(), "retain")

    def test_verified_resume_across_instances(self) -> None:
        data = b"a" * CHUNK_SIZE + b"b" * CHUNK_SIZE + b"last"
        source, manifest = self.make_file(data=data)
        first = ReceiveBundle(self.downloads, "sender", "resume", manifest)
        chunk = source_chunk(source, manifest, 0, 0)
        first.write(0, 0, chunk, hashlib.sha256(chunk).hexdigest())
        second = ReceiveBundle(self.downloads, "sender", "resume", wire_manifest(manifest))
        self.assertEqual(second.offsets(), {"0": CHUNK_SIZE})
        self.deliver(source, manifest, second)
        self.assertEqual(second.finish().read_bytes(), data)

    def test_corrupt_resume_truncates_to_last_verified_chunk(self) -> None:
        data = b"a" * CHUNK_SIZE + b"b" * CHUNK_SIZE + b"tail"
        source, manifest = self.make_file(data=data)
        receiver = ReceiveBundle(self.downloads, "sender", "corrupt", manifest)
        for offset in (0, CHUNK_SIZE):
            chunk = source_chunk(source, manifest, 0, offset)
            receiver.write(0, offset, chunk, hashlib.sha256(chunk).hexdigest())
        with (receiver.staging / "0.part").open("r+b") as stream:
            stream.seek(CHUNK_SIZE + 1)
            stream.write(b"X")
        resumed = ReceiveBundle(self.downloads, "sender", "corrupt", manifest)
        self.assertEqual(resumed.offsets(), {"0": CHUNK_SIZE})
        self.assertEqual((resumed.staging / "0.part").stat().st_size, CHUNK_SIZE)
        self.deliver(source, manifest, resumed)
        self.assertEqual(resumed.finish().read_bytes(), data)

    def test_unjournalled_suffix_is_not_trusted(self) -> None:
        source, manifest = self.make_file(data=b"a" * (CHUNK_SIZE + 4))
        receiver = ReceiveBundle(self.downloads, "sender", "crash", manifest)
        (receiver.staging / "0.part").write_bytes(b"a" * CHUNK_SIZE)
        resumed = ReceiveBundle(self.downloads, "sender", "crash", manifest)
        self.assertEqual(resumed.offsets(), {"0": 0})

    def test_resuming_same_identity_requires_identical_manifest(self) -> None:
        source, manifest = self.make_file()
        receiver = ReceiveBundle(self.downloads, "sender", "identity", manifest)
        different = wire_manifest(manifest)
        different["entries"][0]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            ReceiveBundle(self.downloads, "sender", "identity", different)
        self.assertTrue(receiver.staging.exists())
        other_sender = ReceiveBundle(self.downloads, "other-sender", "identity", manifest)
        self.assertNotEqual(receiver.staging, other_sender.staging)

    def test_rejects_chunk_corruption_wrong_offsets_and_oversized_chunks(self) -> None:
        source, manifest = self.make_file(data=b"a" * (CHUNK_SIZE + 1))
        receiver = ReceiveBundle(self.downloads, "sender", "invalid-chunks", manifest)
        chunk = source_chunk(source, manifest, 0, 0)
        digest = hashlib.sha256(chunk).hexdigest()
        cases = [(0, 1, chunk, digest), (0, 0, chunk, "0" * 64), (0, 0, chunk + b"b", digest),
                 (True, 0, chunk, digest), (0, True, chunk, digest), (99, 0, chunk, digest),
                 (0, 0, b"", hashlib.sha256(b"").hexdigest()), (0, 0, b"a", hashlib.sha256(b"a").hexdigest())]
        for args in cases:
            with self.subTest(args=args[:2]), self.assertRaises(ValueError):
                receiver.write(*args)
            self.assertEqual(receiver.offsets(), {"0": 0})

    def test_finish_requires_complete_whole_file_checksum(self) -> None:
        source, manifest = self.make_file()
        public = wire_manifest(manifest)
        public["entries"][0]["sha256"] = "0" * 64
        receiver = ReceiveBundle(self.downloads, "sender", "whole-checksum", public)
        with self.assertRaises(ValueError):
            receiver.finish()
        self.deliver(source, manifest, receiver)
        with self.assertRaises(ValueError):
            receiver.finish()
        self.assertFalse((self.downloads / source.name).exists())

    def test_manifest_rejects_cross_platform_path_attacks(self) -> None:
        source, manifest = self.make_file()
        for name in ("../escape", "/absolute", "C:/drive", "back\\slash", "file:ads", "CON", "aux.txt",
                     "LPT1.log", "COM¹", "trailing.", "trailing ", "a//b", "./file", "a/../b", "bad\x00name", ".smcstylus-partials"):
            public = wire_manifest(manifest)
            public["name"] = public["entries"][0]["path"] = name
            with self.subTest(name=name), self.assertRaises(ValueError):
                ReceiveBundle(self.downloads, "sender", "attack", public)

    def test_manifest_rejects_counts_sizes_types_and_path_collisions(self) -> None:
        _, original = self.make_file()
        changes = [{"entries": []}, {"entries": [{}] * (MAX_ENTRIES + 1)}, {"total_size": True},
                   {"total_size": MAX_TOTAL_SIZE + 1}, {"total_size": -1}, {"total_size": 2},
                   {"kind": []}, {"name": None}, {"entries": [None]}]
        for changeset in changes:
            value = {**wire_manifest(original), **changeset}
            with self.subTest(changes=changeset.keys()), self.assertRaises(ValueError):
                wire_manifest(value)
        directory = {"name": "root", "kind": "directory", "total_size": 0,
                     "entries": [{"path": "root", "kind": "directory", "size": 0}]}
        for extra in ([{"path": "root/A", "kind": "directory", "size": 0}, {"path": "root/a", "kind": "directory", "size": 0}],
                      [{"path": "root/é", "kind": "directory", "size": 0}, {"path": "root/e\u0301", "kind": "directory", "size": 0}],
                      [{"path": "root/missing/child", "kind": "directory", "size": 0}],
                      [{"path": "root/file", "kind": "file", "size": 0, "sha256": hashlib.sha256(b"").hexdigest()},
                       {"path": "root/file/child", "kind": "directory", "size": 0}]):
            value = copy.deepcopy(directory)
            value["entries"].extend(extra)
            with self.assertRaises(ValueError):
                wire_manifest(value)

    def test_changed_source_is_rejected_even_when_size_matches(self) -> None:
        source, manifest = self.make_file(data=b"original")
        source.write_bytes(b"modified")
        with self.assertRaises(ValueError):
            source_chunk(source, manifest, 0, 0)
        with self.assertRaises(ValueError):
            source_chunk(source, wire_manifest(manifest), 0, 0)

    def test_opening_ignores_windows_ctime_metadata_change(self) -> None:
        source, _ = self.make_file(data=b"original")
        info = source.stat()
        opened = SimpleNamespace(
            st_dev=info.st_dev,
            st_ino=info.st_ino,
            st_mode=info.st_mode,
            st_size=info.st_size,
            st_mtime_ns=info.st_mtime_ns,
            st_ctime_ns=info.st_ctime_ns + 1,
            st_nlink=info.st_nlink,
        )
        with patch("crd_bridge.bundles.os.fstat", return_value=opened):
            with _open_file(source) as stream:
                self.assertEqual(stream.read(), b"original")

    def test_source_change_during_chunk_read_is_rejected(self) -> None:
        source, manifest = self.make_file(data=b"original")
        original_fstat = os.fstat
        calls = 0

        def change_during_read(descriptor):
            nonlocal calls
            calls += 1
            if calls == 3:
                source.write_bytes(b"modified")
            return original_fstat(descriptor)

        with patch("crd_bridge.bundles.os.fstat", side_effect=change_during_read):
            with self.assertRaises(ValueError):
                source_chunk(source, manifest, 0, 0)

    def test_collision_created_during_publication_is_preserved(self) -> None:
        source, manifest = self.make_file()
        receiver = ReceiveBundle(self.downloads, "sender", "race", manifest)
        self.deliver(source, manifest, receiver)
        original_link = os.link

        def concurrent_destination(source_path, destination, **kwargs):
            if destination.name == source.name:
                destination.write_bytes(b"concurrent user file")
            return original_link(source_path, destination, **kwargs)

        with patch("crd_bridge.bundles.os.link", side_effect=concurrent_destination):
            result = receiver.finish()
        self.assertEqual(result.name, "payload (1).bin")
        self.assertEqual((self.downloads / source.name).read_bytes(), b"concurrent user file")

    def test_cancel_rejects_replaced_partial_directory(self) -> None:
        _, manifest = self.make_file()
        receiver = ReceiveBundle(self.downloads, "sender", "replaced", manifest)
        receiver.staging.rename(receiver.staging.with_name("original-partial"))
        receiver.staging.mkdir(mode=0o700)
        marker = receiver.staging / "not-owned.txt"
        marker.write_text("retain")
        with self.assertRaises(ValueError):
            receiver.cancel()
        self.assertEqual(marker.read_text(), "retain")

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unavailable")
    def test_rejects_source_symlinks_partial_symlinks_and_download_symlinks(self) -> None:
        source, manifest = self.make_file()
        link = self.source / "link.bin"
        link.symlink_to(source)
        with self.assertRaises(ValueError):
            build_manifest(link)
        folder = self.source / "folder"
        folder.mkdir()
        (folder / "link").symlink_to(source)
        with self.assertRaises(ValueError):
            build_manifest(folder)
        receiver = ReceiveBundle(self.downloads, "sender", "link", manifest)
        (receiver.staging / "0.part").unlink()
        (receiver.staging / "0.part").symlink_to(source)
        with self.assertRaises(ValueError):
            receiver.offsets()
        receiver.cancel()
        self.assertEqual(source.read_bytes(), b"payload")
        download_link = self.directory / "download-link"
        download_link.symlink_to(self.downloads, target_is_directory=True)
        with self.assertRaises(ValueError):
            ReceiveBundle(download_link, "sender", "folder-link", manifest)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO unavailable")
    def test_rejects_special_source_without_opening_it(self) -> None:
        fifo = self.source / "pipe"
        os.mkfifo(fifo)
        with self.assertRaises(ValueError):
            build_manifest(fifo)

    def test_cancel_removes_only_its_own_partial_transfer(self) -> None:
        source, manifest = self.make_file()
        first = ReceiveBundle(self.downloads, "sender", "first", manifest)
        second = ReceiveBundle(self.downloads, "sender", "second", manifest)
        user_file = self.downloads / "user.txt"
        user_file.write_text("retain")
        first.cancel()
        first.cancel()
        self.assertFalse(first.staging.exists())
        self.assertTrue(second.staging.exists())
        self.assertEqual(user_file.read_text(), "retain")
        self.assertEqual(source.read_bytes(), b"payload")

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_partial_storage_permissions_and_hardlink_rejection(self) -> None:
        source, manifest = self.make_file()
        receiver = ReceiveBundle(self.downloads, "sender", "permissions", manifest)
        self.assertEqual(stat.S_IMODE(receiver.staging.stat().st_mode), 0o700)
        for item in receiver.staging.iterdir():
            self.assertEqual(stat.S_IMODE(item.stat().st_mode), 0o600)
        (receiver.staging / "0.part").unlink()
        os.link(source, receiver.staging / "0.part")
        with self.assertRaises(ValueError):
            receiver.offsets()
        self.assertEqual(source.read_bytes(), b"payload")

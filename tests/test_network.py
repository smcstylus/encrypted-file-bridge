# SMCstylus CRD Bridge – tests for network.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import asyncio
import json
import os
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from crd_bridge.bundles import CHUNK_SIZE, ReceiveBundle, build_manifest, source_chunk, wire_manifest
from crd_bridge.network import MAX_MANIFEST, Node, Relay, _json, _object, _safe_url
from cryptography.exceptions import InvalidTag


async def eventually(predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("Timed out waiting for network state")
        await asyncio.sleep(0.02)


class NetworkTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.relay = Relay("test", "relay-secret")
        await self.relay.start("127.0.0.1", 0)
        self.url = f"ws://127.0.0.1:{self.relay.port}"
        self.nodes, self.events = [], {}
        self.a, self.b, self.c = [self.node(name) for name in ("a", "b", "c")]
        await asyncio.gather(*(node.connect(self.url, "test", "relay-secret") for node in self.nodes))
        await eventually(lambda: all(len(node.peers) == 2 for node in self.nodes))

    def node(self, name, data_dir=None):
        events = []
        node = Node(data_dir or self.root / f"state-{name}", self.root / f"received-{name}", name, "Linux", events.append)
        self.nodes.append(node)
        self.events[node] = events
        return node

    async def asyncTearDown(self):
        await asyncio.gather(*(node.close() for node in self.nodes), return_exceptions=True)
        await self.relay.close()
        self.temp.cleanup()

    async def pair_nodes(self, source=None, target=None, accepted=True):
        source, target = source or self.a, target or self.b
        request = await source.pair(target.create_invite())
        await eventually(lambda: any(event.get("request_id") == request for event in self.events[target]))
        await target.approve_pair(request, accepted)
        if accepted:
            await eventually(lambda: target.device_id in source.trusted and source.device_id in target.trusted)
        else:
            await eventually(lambda: not source._pair_outgoing)
        return request

    def source(self, name="payload.bin", size=CHUNK_SIZE * 3 + 71):
        path = self.root / name
        path.write_bytes(os.urandom(size))
        return path

    async def completed(self, node, transfer_id):
        await eventually(lambda: node.transfers[transfer_id].state in {"Completed", "Failed", "Cancelled"})
        self.assertEqual(node.transfers[transfer_id].state, "Completed", node.transfers[transfer_id].error)

    async def test_real_binary_file_to_two_paired_peers_and_private_relay_frames(self):
        await self.pair_nodes()
        await self.pair_nodes(self.a, self.c)
        source = self.source("private-filename.bin")
        frames = []
        forward = self.relay._forward

        async def capture(peer_id, message):
            if isinstance(message, bytes):
                frames.append(message)
            await forward(peer_id, message)

        with patch.object(self.relay, "_forward", side_effect=capture):
            ids = self.a.send([str(source)], [self.b.device_id, self.c.device_id])
            await asyncio.gather(*(self.completed(self.a, transfer_id) for transfer_id in ids))
        for node in (self.b, self.c):
            self.assertEqual((node.download_dir / source.name).read_bytes(), source.read_bytes())
        self.assertTrue(frames)
        self.assertFalse(any(source.name.encode() in frame or source.read_bytes()[:64] in frame for frame in frames))
        self.assertTrue(any(CHUNK_SIZE < len(frame) < CHUNK_SIZE + 2048 for frame in frames), "Binary chunks must not be base64-expanded")

    async def test_directory_and_empty_entries_are_published(self):
        await self.pair_nodes()
        source = self.root / "folder"
        (source / "nested" / "empty-dir").mkdir(parents=True)
        (source / "nested" / "zero.bin").write_bytes(b"")
        (source / "nested" / "data.bin").write_bytes(os.urandom(CHUNK_SIZE + 7))
        transfer_id = self.a.send([str(source)], [self.b.device_id])[0]
        await self.completed(self.a, transfer_id)
        destination = self.b.download_dir / "folder"
        self.assertTrue((destination / "nested" / "empty-dir").is_dir())
        self.assertEqual((destination / "nested" / "zero.bin").read_bytes(), b"")
        self.assertEqual((destination / "nested" / "data.bin").read_bytes(), (source / "nested" / "data.bin").read_bytes())

    async def test_pair_rejection_single_use_and_expiration(self):
        code = self.b.create_invite()
        request = await self.a.pair(code)
        await eventually(lambda: request in self.b._pair_incoming)
        await self.b.approve_pair(request, False)
        await eventually(lambda: not self.a._pair_outgoing)
        self.assertNotIn(self.a.device_id, self.b.trusted)
        replay_request = await self.a.pair(code)
        await asyncio.sleep(0.1)
        self.assertNotIn(replay_request, self.b._pair_incoming)
        expired = self.b.create_invite()
        self.b._invites[expired.split(":")[2]]["expires"] = time.monotonic() - 1
        request = await self.c.pair(expired)
        await asyncio.sleep(0.1)
        self.assertNotIn(request, self.b._pair_incoming)

    async def test_drive_access_can_be_preapproved_for_a_seen_device_and_is_removed_with_unpair(self):
        self.assertFalse(next(peer for peer in self.a.peers if peer["id"] == self.b.device_id)["drive_access"])
        await self.a.set_drive_access(self.b.device_id, True)
        self.assertTrue(next(peer for peer in self.a.peers if peer["id"] == self.b.device_id)["drive_access"])
        restored = Node(self.a.data_dir, self.root / "restored", "restored", "Linux", lambda _event: None)
        self.assertTrue(next(peer for peer in restored.peers if peer["id"] == self.b.device_id)["drive_access"])
        await self.pair_nodes()
        self.assertTrue(next(peer for peer in self.a.peers if peer["id"] == self.b.device_id)["drive_access"])
        await self.a.unpair(self.b.device_id)
        self.assertNotIn(self.b.device_id, self.a.trusted)
        self.assertFalse(next(peer for peer in self.a.peers if peer["id"] == self.b.device_id)["drive_access"])

    async def test_repairing_a_trusted_id_with_a_new_key_revokes_drive_access(self):
        # b asks a for pairing and a approves: the case of another device announcing b's ID to a.
        await self.pair_nodes(self.b, self.a)
        await self.a.set_drive_access(self.b.device_id, True)
        old_key = self.a._state["peers"][self.b.device_id]["key"]
        await self.pair_nodes(self.b, self.a)
        self.assertNotEqual(self.a._state["peers"][self.b.device_id]["key"], old_key)
        self.assertFalse(next(peer for peer in self.a.peers if peer["id"] == self.b.device_id)["drive_access"])
        self.assertFalse(self.a._state["devices"][self.b.device_id]["drive_access"])

    async def test_blocked_device_policy_is_durable_and_relay_rejects_the_id(self):
        await self.a.set_blocked(self.b.device_id, True)
        self.assertTrue(next(peer for peer in self.a.peers if peer["id"] == self.b.device_id)["blocked"])
        restored = Node(self.a.data_dir, self.root / "restored", "restored", "Linux", lambda _event: None)
        self.assertTrue(restored.is_blocked(self.b.device_id))
        relay = Relay("guarded", "guarded-key", lambda peer_id: peer_id == self.b.device_id)
        await relay.start("127.0.0.1", 0)
        guarded = Node(self.root / "guarded", self.root / "guarded-downloads", "blocked", "Linux", lambda _event: None)
        guarded.device_id = self.b.device_id
        try:
            with self.assertRaises(ConnectionError):
                await guarded.connect(f"ws://127.0.0.1:{relay.port}", "guarded", "guarded-key")
        finally:
            await guarded.close()
            await relay.close()

    async def test_drive_requests_are_encrypted_and_server_permission_is_enforced(self):
        await self.pair_nodes()

        async def handler(peer_id, operation, arguments):
            if not self.a._state["peers"][peer_id]["drive_access"]:
                raise ValueError("This device is not allowed to use Google Drive")
            self.assertEqual((operation, arguments), ("search", {"query": "project"}))
            return {"items": [{"id": "item", "name": "Project", "folder": True, "size": 0, "owner": peer_id}]}

        self.a._drive_handler = handler
        with self.assertRaises(ValueError):
            await self.b.request_drive(self.a.device_id, "search", query="project")
        await self.a.set_drive_access(self.b.device_id, True)
        result = await self.b.request_drive(self.a.device_id, "search", query="project")
        self.assertEqual(result["items"][0]["owner"], self.b.device_id)

        class RefreshError(Exception):
            pass

        async def failing(peer_id, operation, arguments):
            raise RefreshError("token expired at /private/path")

        self.a._drive_handler = failing
        with self.assertRaisesRegex(ValueError, r"^Google Drive request failed \(RefreshError\)$"):
            await self.b.request_drive(self.a.device_id, "search", query="project")
        await self.b.send_chat(self.a.device_id, "still connected")
        await eventually(lambda: any(event.get("text") == "still connected" for event in self.events[self.a]))

    async def test_unpaired_sender_and_unsafe_manifest_are_rejected(self):
        with self.assertRaises(ValueError):
            self.a.send([str(self.source())], [self.b.device_id])
        await self.a._ws.send(bytes.fromhex(self.b.device_id) + b"D" + b"\x01" * 80)
        await eventually(lambda: any(event["kind"] == "log" for event in self.events[self.b]))
        self.assertEqual(self.b.transfers, {})
        await self.pair_nodes()
        bad = {"name": "escape", "kind": "file", "total_size": 1,
               "entries": [{"path": "../escape", "kind": "file", "size": 1, "sha256": "0" * 64}]}
        with self.assertRaises(ValueError):
            await self.a._request(self.b.device_id, {"type": "offer", "id": uuid.uuid4().hex, "manifest": bad})
        self.assertFalse((self.root / "escape").exists())

    async def test_chat_requires_a_paired_peer_and_hides_text_from_the_relay(self):
        with self.assertRaises(ValueError):
            await self.a.send_chat(self.b.device_id, "private hello")
        await self.pair_nodes()
        frames = []
        forward = self.relay._forward

        async def capture(peer_id, message):
            if isinstance(message, bytes):
                frames.append(message)
            await forward(peer_id, message)

        with patch.object(self.relay, "_forward", side_effect=capture):
            await self.a.send_chat(self.b.device_id, "private hello")
            await eventually(lambda: any(event.get("kind") == "chat" for event in self.events[self.b]))
        received = next(event for event in self.events[self.b] if event.get("kind") == "chat")
        self.assertEqual((received["name"], received["text"], received["outgoing"]), ("a", "private hello", False))
        self.assertTrue(frames)
        self.assertFalse(any(b"private hello" in frame for frame in frames))
        with self.assertRaises(ValueError):
            await self.a.send_chat(self.b.device_id, "x" * 4097)

    async def test_wrong_key_and_duplicate_device_cannot_take_over_online_id(self):
        bad = self.node("bad")
        with self.assertRaises(ConnectionError):
            await bad.connect(self.url, "test", "wrong-key")
        clone = self.node("clone", self.a.data_dir)
        self.assertEqual(clone.device_id, self.a.device_id)
        with self.assertRaises(ConnectionError):
            await clone.connect(self.url, "test", "relay-secret")
        self.assertTrue(self.a.connected)
        self.assertEqual(len(self.relay._clients), 3)

    async def test_pause_resume_and_cancel_are_real_and_do_not_block_pairing(self):
        await self.pair_nodes()
        source = self.source(size=CHUNK_SIZE * 40)

        def slow_chunk(*args):
            time.sleep(0.01)
            return source_chunk(*args)

        with patch("crd_bridge.network.source_chunk", side_effect=slow_chunk):
            transfer_id = self.a.send([str(source)], [self.b.device_id])[0]
            await eventually(lambda: self.a.transfers[transfer_id].done > 0)
            await self.a.transfer_action(transfer_id, "pause")
            await eventually(lambda: self.b.transfers[transfer_id].remote_paused)
            paused = self.b.transfers[transfer_id].done
            await asyncio.sleep(0.15)
            self.assertEqual(self.b.transfers[transfer_id].done, paused)
            self.assertEqual(self.a.transfers[transfer_id].state, "Paused")
            await self.pair_nodes(self.c, self.b)
            await self.a.transfer_action(transfer_id, "resume")
            await eventually(lambda: self.b.transfers[transfer_id].done > paused)
            staging = self.b.transfers[transfer_id].receiver.staging
            await self.a.transfer_action(transfer_id, "cancel")
            await eventually(lambda: self.b.transfers[transfer_id].state == "Cancelled" and not staging.exists())
            self.assertFalse((self.b.download_dir / source.name).exists())
            self.assertFalse(staging.exists())

    async def test_delete_paused_transfer_removes_staging_and_history(self):
        await self.pair_nodes()
        source = self.source(size=CHUNK_SIZE * 24)

        def slow_chunk(*args):
            time.sleep(0.01)
            return source_chunk(*args)

        with patch("crd_bridge.network.source_chunk", side_effect=slow_chunk):
            transfer_id = self.a.send([str(source)], [self.b.device_id])[0]
            await eventually(lambda: transfer_id in self.b.transfers and self.b.transfers[transfer_id].done > 0)
            staging = self.b.transfers[transfer_id].receiver.staging
            await self.b.transfer_action(transfer_id, "pause")
            await self.b.delete_transfer(transfer_id)
            await eventually(lambda: self.a.transfers[transfer_id].state == "Cancelled")
        self.assertNotIn(transfer_id, self.b.transfers)
        self.assertFalse(staging.exists())
        self.assertEqual(self.b._state["terminal"][transfer_id]["state"], "Cancelled")
        self.assertNotIn(transfer_id, self.b._state["incoming"])
        self.assertFalse((self.b.download_dir / source.name).exists())
        self.assertIn({"kind": "transfer_deleted", "id": transfer_id, "name": source.name}, self.events[self.b])

    async def test_delete_completed_transfer_keeps_published_file(self):
        await self.pair_nodes()
        source = self.source(size=91)
        transfer_id = self.a.send([str(source)], [self.b.device_id])[0]
        await self.completed(self.a, transfer_id)
        published = self.b.download_dir / source.name
        self.assertTrue(published.exists())
        await self.b.delete_transfer(transfer_id)
        self.assertNotIn(transfer_id, self.b.transfers)
        self.assertEqual(published.read_bytes(), source.read_bytes())
        self.assertEqual(self.b._state["terminal"][transfer_id]["state"], "Completed")

    async def test_terminal_transfer_history_survives_restart_and_deleted_row_stays_hidden(self):
        await self.pair_nodes()
        source = self.source(size=91)
        transfer_id = self.a.send([str(source)], [self.b.device_id])[0]
        await self.completed(self.a, transfer_id)
        await self.a.close()
        sender = self.node("a", self.a.data_dir)
        restored = sender.transfers[transfer_id]
        self.assertEqual((restored.name, restored.state, restored.done), (source.name, "Completed", source.stat().st_size))
        self.assertTrue(restored.history_outgoing)
        sender.emit_transfers()
        event = next(event for event in self.events[sender] if event["kind"] == "transfer" and event["id"] == transfer_id)
        self.assertEqual(event["source_id"], sender.device_id)
        await sender.delete_transfer(transfer_id)
        self.assertTrue(source.exists())
        restarted = self.node("a", self.a.data_dir)
        self.assertNotIn(transfer_id, restarted.transfers)
        self.assertTrue(restarted._state["terminal"][transfer_id]["hidden"])

    async def test_disconnect_reconnect_resumes_and_queue_survives_node_restart(self):
        await self.pair_nodes()
        source = self.source(size=CHUNK_SIZE * 32)

        def slow_chunk(*args):
            time.sleep(0.01)
            return source_chunk(*args)

        with patch("crd_bridge.network.source_chunk", side_effect=slow_chunk):
            transfer_id = self.a.send([str(source)], [self.b.device_id])[0]
            await eventually(lambda: self.a.transfers[transfer_id].done > 0)
            await self.a.transfer_action(transfer_id, "pause")
            await self.a.close()
            old_id = self.a.device_id
            replacement = self.node("a", self.a.data_dir)
            self.assertEqual(replacement.device_id, old_id)
            self.assertIn(self.b.device_id, replacement.trusted)
            self.assertTrue(replacement.transfers[transfer_id].manual_paused)
            await replacement.connect(self.url, "test", "relay-secret")
            await eventually(lambda: self.b.device_id in replacement._peers)
            await asyncio.sleep(0.1)
            self.assertEqual(replacement.transfers[transfer_id].state, "Paused")
            await replacement.transfer_action(transfer_id, "resume")
            await self.completed(replacement, transfer_id)
        self.assertEqual((self.b.download_dir / source.name).read_bytes(), source.read_bytes())

    async def test_completed_offer_cannot_publish_twice_even_after_receiver_restart(self):
        await self.pair_nodes()
        source = self.source(size=91)
        transfer_id = self.a.send([str(source)], [self.b.device_id])[0]
        await self.completed(self.a, transfer_id)
        await self.b.close()
        replacement = self.node("b", self.b.data_dir)
        await replacement.connect(self.url, "test", "relay-secret")
        await eventually(lambda: replacement.device_id in self.a._peers)
        response = await self.a._request(replacement.device_id, {"type": "offer", "id": transfer_id,
                                         "manifest": wire_manifest(build_manifest(source))})
        self.assertTrue(response["complete"])
        self.assertEqual([p.name for p in replacement.download_dir.iterdir() if p.is_file()], [source.name])

    async def test_unpair_removes_persistent_trust(self):
        await self.pair_nodes()
        await self.a.unpair(self.b.device_id)
        self.assertNotIn(self.b.device_id, self.a.trusted)
        state = json.loads((self.a.data_dir / "network.json").read_text())
        self.assertNotIn(self.b.device_id, state["peers"])
        with self.assertRaises(ValueError):
            self.a.send([str(self.source())], [self.b.device_id])

    async def test_offline_trust_remains_visible_and_can_be_revoked(self):
        await self.pair_nodes()
        await self.b.disconnect()
        await eventually(lambda: self.b.device_id not in self.a._peers)
        peer = next(peer for peer in self.a.peers if peer["id"] == self.b.device_id)
        self.assertEqual(peer, {"id": self.b.device_id, "name": "b", "platform": "Linux", "paired": True,
                                "online": False, "drive_access": False, "blocked": False})
        await self.a.disconnect()
        event = [event for event in self.events[self.a] if event["kind"] == "peers"][-1]
        self.assertIn(peer, event["peers"])
        await self.a.unpair(self.b.device_id)
        self.assertNotIn(self.b.device_id, {item["id"] for item in self.a.peers})

    async def test_ciphertext_replay_fails_in_session_and_after_reconnect(self):
        await self.pair_nodes()
        frames = []
        route = self.a._route

        async def capture(peer_id, payload):
            frames.append(bytes.fromhex(self.a.device_id) + payload)
            await route(peer_id, payload)

        with patch.object(self.a, "_route", side_effect=capture):
            await self.a._send_encrypted(self.b.device_id, {"type": "control", "id": uuid.uuid4().hex, "action": "pause"})
        await eventually(lambda: bool(self.b._received_sequences))
        with self.assertRaisesRegex(ValueError, "Replayed"):
            await self.b._receive(frames[-1])
        await self.b.disconnect()
        await self.b.connect(self.url, "test", "relay-secret")
        with self.assertRaises(InvalidTag):
            await self.b._receive(frames[-1])

    async def test_relay_restart_automatically_reconnects_and_resumes(self):
        await self.pair_nodes()
        source = self.source(size=CHUNK_SIZE * 24)

        def slow_chunk(*args):
            time.sleep(0.01)
            return source_chunk(*args)

        with patch("crd_bridge.network.source_chunk", side_effect=slow_chunk):
            transfer_id = self.a.send([str(source)], [self.b.device_id])[0]
            await eventually(lambda: self.a.transfers[transfer_id].done > 0)
            port = self.relay.port
            await self.relay.close()
            await eventually(lambda: not self.a.connected and not self.b.connected)
            await self.relay.start("127.0.0.1", port)
            await self.completed(self.a, transfer_id)
        self.assertEqual((self.b.download_dir / source.name).read_bytes(), source.read_bytes())

    async def test_receiver_global_pause_does_not_block_requests_or_transfer_resume(self):
        await self.pair_nodes()
        await self.b.set_paused(True)
        source = self.source(size=CHUNK_SIZE + 3)
        transfer_id = self.a.send([str(source)], [self.b.device_id])[0]
        await eventually(lambda: self.a.transfers[transfer_id].remote_paused)
        self.assertFalse((self.b.download_dir / source.name).exists())
        await self.pair_nodes(self.c, self.b)
        await self.b.set_paused(False)
        await self.completed(self.a, transfer_id)
        self.assertEqual((self.b.download_dir / source.name).read_bytes(), source.read_bytes())

    async def test_late_finish_ack_cannot_turn_cancelled_transfer_into_completed(self):
        await self.pair_nodes()
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed_attempt(transfer):
            entered.set()
            await release.wait()

        with patch.object(self.a, "_send_attempt", side_effect=delayed_attempt):
            transfer_id = self.a.send([str(self.source(size=17))], [self.b.device_id])[0]
            await asyncio.wait_for(entered.wait(), 3)
            await self.a.transfer_action(transfer_id, "cancel")
            release.set()
            await self.a.transfers[transfer_id].task
        self.assertEqual(self.a.transfers[transfer_id].state, "Cancelled")
        self.assertEqual(self.a._state["terminal"][transfer_id]["state"], "Cancelled")

    async def test_disconnect_waits_for_publication_and_completion_record(self):
        await self.pair_nodes()
        source = self.source(size=17)
        entered, release = threading.Event(), threading.Event()
        finish = ReceiveBundle.finish

        def delayed_finish(receiver):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Test did not release publication")
            return finish(receiver)

        with patch.object(ReceiveBundle, "finish", delayed_finish):
            transfer_id = self.a.send([str(source)], [self.b.device_id])[0]
            await eventually(entered.is_set)
            stopping = asyncio.create_task(self.b.disconnect())
            try:
                await asyncio.sleep(0.1)
                self.assertFalse(stopping.done(), "Stop must wait for in-flight final publication")
            finally:
                release.set()
            await stopping
        self.assertEqual(self.b._state["terminal"][transfer_id]["state"], "Completed")
        state = json.loads((self.b.data_dir / "network.json").read_text())
        self.assertEqual(state["terminal"][transfer_id]["state"], "Completed")
        self.assertEqual((self.b.download_dir / source.name).read_bytes(), source.read_bytes())
        await self.b.connect(self.url, "test", "relay-secret")
        await self.completed(self.a, transfer_id)

    async def test_receiver_manual_pause_survives_restart_until_explicit_resume(self):
        await self.pair_nodes()
        source = self.source(size=CHUNK_SIZE * 24)

        def slow_chunk(*args):
            time.sleep(0.01)
            return source_chunk(*args)

        with patch("crd_bridge.network.source_chunk", side_effect=slow_chunk):
            transfer_id = self.a.send([str(source)], [self.b.device_id])[0]
            await eventually(lambda: transfer_id in self.b.transfers and self.b.transfers[transfer_id].done > 0)
            await self.b.transfer_action(transfer_id, "pause")
            await self.b.close()
            replacement = self.node("b", self.b.data_dir)
            self.assertEqual(replacement._state["paused_incoming"][transfer_id], self.a.device_id)
            await replacement.connect(self.url, "test", "relay-secret")
            await eventually(lambda: transfer_id in replacement.transfers)
            self.assertTrue(replacement.transfers[transfer_id].manual_paused)
            self.assertEqual(replacement.transfers[transfer_id].state, "Paused")
            await asyncio.sleep(0.1)
            self.assertFalse((replacement.download_dir / source.name).exists())
            await replacement.transfer_action(transfer_id, "resume")
            await self.completed(self.a, transfer_id)
        self.assertNotIn(transfer_id, replacement._state["paused_incoming"])
        self.assertEqual((replacement.download_dir / source.name).read_bytes(), source.read_bytes())

    async def test_large_folder_metadata_fails_with_explicit_transport_limit(self):
        await self.pair_nodes()
        source = self.root / "many-files"
        source.mkdir()
        manifest = wire_manifest({"name": source.name, "kind": "directory", "total_size": 0,
                                  "entries": [{"path": source.name, "kind": "directory", "size": 0}] +
                                  [{"path": f"{source.name}/subfolder-{index:05d}-{'x' * 100}", "kind": "directory", "size": 0}
                                   for index in range(4000)]})
        self.assertGreater(len(_json(manifest)), MAX_MANIFEST)
        with patch("crd_bridge.network.build_manifest", return_value=manifest):
            transfer_id = self.a.send([str(source)], [self.b.device_id])[0]
            await eventually(lambda: self.a.transfers[transfer_id].state == "Failed")
        self.assertIn("508 KiB", self.a.transfers[transfer_id].error)
        self.assertNotIn(transfer_id, self.b.transfers)

    async def test_terminal_history_drops_heavy_manifest_and_receiver_data(self):
        await self.pair_nodes()
        transfer_id = self.a.send([str(self.source(size=17))], [self.b.device_id])[0]
        await self.completed(self.a, transfer_id)
        for node in (self.a, self.b):
            transfer = node.transfers[transfer_id]
            self.assertIsNone(transfer.manifest)
            self.assertIsNone(transfer.expected)
            self.assertIsNone(transfer.receiver)
            self.assertNotIn(transfer_id, node._state["incoming"])

    async def test_start_on_failed_incoming_transfer_restarts_sender_job(self):
        await self.pair_nodes()
        source = self.source(size=17)
        with patch.object(ReceiveBundle, "write", side_effect=OSError("Temporary write failure")):
            transfer_id = self.a.send([str(source)], [self.b.device_id])[0]
            await eventually(lambda: self.a.transfers[transfer_id].state == "Failed")
        self.assertEqual(self.b.transfers[transfer_id].state, "Failed")
        await self.b.transfer_action(transfer_id, "start")
        await eventually(lambda: self.a.transfers[transfer_id].state != "Failed")
        await self.completed(self.a, transfer_id)
        self.assertEqual((self.b.download_dir / source.name).read_bytes(), source.read_bytes())

    async def test_incoming_pending_limit_survives_receiver_restart(self):
        await self.pair_nodes()
        manifest = wire_manifest(build_manifest(self.source(size=17)))
        ids = [uuid.uuid4().hex for _ in range(3)]
        with patch("crd_bridge.network.MAX_INCOMING", 2):
            for transfer_id in ids[:2]:
                await self.a._request(self.b.device_id, {"type": "offer", "id": transfer_id, "manifest": manifest})
            await self.b.close()
            replacement = self.node("b", self.b.data_dir)
            await replacement.connect(self.url, "test", "relay-secret")
            await eventually(lambda: replacement.device_id in self.a._peers)
            with self.assertRaisesRegex(ValueError, "queue is full"):
                await self.a._request(replacement.device_id, {"type": "offer", "id": ids[2], "manifest": manifest})
            await self.a._request(replacement.device_id, {"type": "offer", "id": ids[0], "manifest": manifest})
            await replacement.transfer_action(ids[0], "cancel")
            await self.a._request(replacement.device_id, {"type": "offer", "id": ids[2], "manifest": manifest})

    async def test_ten_concurrent_transfers_backpressure_without_disconnect(self):
        await self.pair_nodes()
        self.a._semaphore = asyncio.Semaphore(10)
        sources = [self.source(f"concurrent-{index}.bin", CHUNK_SIZE * 8 + 1) for index in range(10)]
        ids = self.a.send([str(path) for path in sources], [self.b.device_id])
        await asyncio.gather(*(self.completed(self.a, transfer_id) for transfer_id in ids))
        for source in sources:
            self.assertEqual((self.b.download_dir / source.name).read_bytes(), source.read_bytes())
        self.assertFalse(any(event.get("kind") == "status" and event.get("connected") is False
                             for node in (self.a, self.b) for event in self.events[node]))

    async def test_queue_accepts_far_more_files_than_the_old_limit_of_32(self):
        await self.pair_nodes()
        sources = [self.source(f"bulk-{index}.bin", 64) for index in range(80)]
        ids = self.a.send([str(path) for path in sources], [self.b.device_id])
        self.assertEqual(len(ids), 80)
        await asyncio.gather(*(self.completed(self.a, transfer_id) for transfer_id in ids))
        self.assertEqual(sum((self.b.download_dir / source.name).exists() for source in sources), 80)
        # Finished transfers no longer count, so the queue can be filled again immediately.
        self.assertEqual(len(self.a.send([str(path) for path in sources], [self.b.device_id])), 80)

    async def test_queue_ceiling_counts_only_unfinished_transfers_and_explains_itself(self):
        await self.pair_nodes()
        source = self.source(size=17)
        with patch("crd_bridge.network.MAX_QUEUE", 2):
            first = self.a.send([str(source)], [self.b.device_id])[0]
            await self.completed(self.a, first)
            ids = self.a.send([str(source), str(source)], [self.b.device_id])
            with self.assertRaisesRegex(ValueError, "delete finished or failed"):
                self.a.send([str(source)], [self.b.device_id])
            for transfer_id in ids:
                await self.a.transfer_action(transfer_id, "cancel")
            self.a.send([str(source)], [self.b.device_id])

    async def test_delete_transfers_removes_many_rows_with_one_event(self):
        await self.pair_nodes()
        sources = [self.source(f"gone-{index}.bin", 32) for index in range(5)]
        ids = self.a.send([str(path) for path in sources], [self.b.device_id])
        await asyncio.gather(*(self.completed(self.a, transfer_id) for transfer_id in ids))
        before = len([e for e in self.events[self.a] if e.get("kind") == "transfers_deleted"])
        await self.a.delete_transfers(ids[:4] + ["f" * 32])
        events = [e for e in self.events[self.a] if e.get("kind") == "transfers_deleted"]
        self.assertEqual(len(events), before + 1)
        self.assertEqual(events[-1]["ids"], ids[:4])
        self.assertEqual(set(self.a.transfers), {ids[4]})

    async def test_offline_unpair_after_restart_frees_durable_incoming_slots(self):
        await self.pair_nodes()
        manifest = wire_manifest(build_manifest(self.source(size=17)))
        transfer_id = uuid.uuid4().hex
        with patch("crd_bridge.network.MAX_INCOMING", 1):
            await self.a._request(self.b.device_id, {"type": "offer", "id": transfer_id, "manifest": manifest})
            staging = self.b.transfers[transfer_id].receiver.staging
            await self.b.close()
            replacement = self.node("b", self.b.data_dir)
            await replacement.unpair(self.a.device_id)
            self.assertNotIn(self.a.device_id, replacement.trusted)
            self.assertEqual(replacement._state["incoming"], {})
            self.assertEqual(replacement._state["terminal"][transfer_id]["state"], "Cancelled")
            self.assertTrue(staging.exists(), "Offline partials are retained for explicit manual cleanup")
            await replacement.connect(self.url, "test", "relay-secret")
            await self.pair_nodes(self.c, replacement)
            await self.c._request(replacement.device_id, {"type": "offer", "id": uuid.uuid4().hex, "manifest": manifest})


class NetworkStateTest(unittest.TestCase):
    def test_deep_untrusted_json_is_a_protocol_error_not_a_crashed_reader(self):
        payload = b'{"extra":' + b"[" * 50000 + b"0" + b"]" * 50000 + b"}"
        with self.assertRaisesRegex(ValueError, "nesting"):
            _object(payload)

    def test_identity_permissions_and_corruption_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            node = Node(path, path / "received", "name", "Linux", lambda event: None)
            state_path = path / "network.json"
            if os.name == "posix":
                self.assertEqual(state_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(Node(path, path / "received", "name", "Linux", lambda event: None).device_id, node.device_id)
            state_path.write_text("{broken")
            with self.assertRaises(ValueError):
                Node(path, path / "received", "name", "Linux", lambda event: None)
            self.assertEqual(state_path.read_text(), "{broken")

    def test_legacy_completed_receipts_recover_exact_download_folder_history(self):
        with tempfile.TemporaryDirectory() as directory:
            path, download = Path(directory), Path(directory) / "received"
            original = Node(path, download, "name", "Linux", lambda event: None)
            peer, first, second = "b" * 32, "c" * 32, "d" * 32
            state = original._state
            state["peers"] = {peer: {"key": "00" * 32, "name": "Sender", "platform": "Windows"}}
            state["terminal"] = {first: {"peer_id": peer, "state": "Completed"}, second: {"peer_id": peer, "state": "Completed"}}
            original._atomic_save(state)
            download.mkdir()
            older, newer = download / "older.txt", download / "newer-folder"
            older.write_bytes(b"old")
            newer.mkdir()
            (newer / "new.txt").write_bytes(b"newer")
            os.utime(older, (1, 1))
            os.utime(newer, (2, 2))
            restored = Node(path, download, "name", "Linux", lambda event: None)
            self.assertEqual(restored.transfers[first].name, "older.txt")
            self.assertEqual(restored.transfers[second].name, "newer-folder")
            self.assertFalse(restored.transfers[first].history_outgoing)
            self.assertEqual(restored.transfers[second].kind, "directory")
            self.assertEqual(restored._state["terminal"][second]["history"]["total"], 5)

    def test_existing_history_without_a_kind_recovers_a_folder_icon_type(self):
        with tempfile.TemporaryDirectory() as directory:
            path, download = Path(directory), Path(directory) / "received"
            original = Node(path, download, "name", "Linux", lambda event: None)
            peer, transfer_id = "b" * 32, "c" * 32
            state = original._state
            state["terminal"] = {transfer_id: {"peer_id": peer, "state": "Completed", "history": {"name": "wordpress", "peer_name": "Sender", "outgoing": False, "total": 87, "done": 87}}}
            original._atomic_save(state)
            (download / "wordpress").mkdir(parents=True)
            restored = Node(path, download, "name", "Linux", lambda event: None)
            self.assertEqual(restored.transfers[transfer_id].kind, "directory")
            self.assertEqual(restored._state["terminal"][transfer_id]["history"]["kind"], "directory")

    def test_public_unencrypted_relay_is_rejected(self):
        for url in ("ws://8.8.8.8:8765", "ws://example.com", "https://example.com", "wss://user:secret@example.com"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                _safe_url(url)
        for url in ("ws://127.0.0.1:8765", "ws://192.168.1.20:8765", "wss://example.com"):
            _safe_url(url)

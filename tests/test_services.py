# SMCstylus CRD Bridge – tests for services.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import asyncio
import hashlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from crd_bridge import services


class Download(io.BytesIO):
    def geturl(self):
        return "https://release-assets.githubusercontent.com/verified-release"


class StartupEntryTest(unittest.TestCase):
    def test_linux_start_at_login_entry_is_owned_and_removable(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(services.sys, "platform", "linux"), patch.object(services.Path, "home", return_value=Path(directory)):
            services.set_start_at_login(True, ["/path with spaces/python", "-m", "crd_bridge"])
            entry = Path(directory) / ".config" / "autostart" / "smcstylus-crd-bridge.desktop"
            self.assertIn("Type=Application", entry.read_text(encoding="utf-8"))
            self.assertIn("'/path with spaces/python' -m crd_bridge", entry.read_text(encoding="utf-8"))
            services.set_start_at_login(False, ["/path with spaces/python", "-m", "crd_bridge"])
            self.assertFalse(entry.exists())


class FakeProcess:
    """Cloudflared writes only its own --logfile; the console is not piped."""

    def __init__(self, log_path, output=b""):
        self.log_path = log_path
        self.output = output
        self.pid = 4242
        self.returncode = None
        self.done = asyncio.Event()
        self.terminated = 0
        self.killed = 0

    def spawn(self, *_args, **_kwargs):
        self.write(self.output)
        return self

    def write(self, data):
        with self.log_path.open("ab") as stream:
            stream.write(data)

    def finish(self, code=0):
        self.returncode = code
        self.done.set()

    def terminate(self):
        self.terminated += 1
        self.finish()

    def kill(self):
        self.killed += 1
        self.finish(-9)

    async def wait(self):
        await self.done.wait()
        return self.returncode


class CloudflaredTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.events = []
        self.service = services.Cloudflared(Path(self.directory.name) / "data with spaces", self.events.append)
        self.service.path.parent.mkdir(parents=True)
        self.service.path.write_bytes(b"old owned binary")
        self.service.path.chmod(0o700)

    async def asyncTearDown(self):
        await self.service.stop()

    def process(self, output=b""):
        return FakeProcess(self.service._log_path, output)

    def spawn(self, process):
        return patch("crd_bridge.services.asyncio.create_subprocess_exec", new_callable=AsyncMock, side_effect=process.spawn)

    async def test_install_verifies_pinned_https_download_and_atomically_replaces(self):
        payload = b"synthetic verified executable"
        digest = hashlib.sha256(payload).hexdigest()
        with patch.object(services, "_cloudflared_asset", return_value=("cloudflared-linux-amd64", digest)), patch(
            "crd_bridge.services.urllib.request.urlopen", return_value=Download(payload),
        ) as download:
            self.assertEqual(await self.service.install(), self.service.path)
        self.assertEqual(self.service.path.read_bytes(), payload)
        self.assertTrue(self.service.available)
        request = download.call_args.args[0]
        self.assertEqual(request.full_url, f"https://github.com/cloudflare/cloudflared/releases/download/{services.CLOUDFLARED_VERSION}/cloudflared-linux-amd64")
        self.assertEqual(download.call_args.kwargs["timeout"], 30)
        self.assertIn("SHA-256 verified", self.events[-1]["message"])
        self.assertEqual(list(self.service.path.parent.iterdir()), [self.service.path])

    async def test_corrupt_or_oversized_download_keeps_previous_installation(self):
        original = self.service.path.read_bytes()
        with patch.object(services, "_cloudflared_asset", return_value=("cloudflared-linux-amd64", "0" * 64)):
            with patch("crd_bridge.services.urllib.request.urlopen", return_value=Download(b"corrupt")):
                with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                    await self.service.install()
            with patch("crd_bridge.services.urllib.request.urlopen", return_value=Download(b"too large")), patch.object(services, "_MAX_DOWNLOAD_BYTES", 3):
                with self.assertRaisesRegex(RuntimeError, "size limit"):
                    await self.service.install()
        self.assertEqual(self.service.path.read_bytes(), original)
        self.assertEqual(list(self.service.path.parent.iterdir()), [self.service.path])

    async def test_only_published_architectures_are_accepted(self):
        for system, architecture, expected in (("linux", "x86_64", "cloudflared-linux-amd64"), ("linux", "aarch64", "cloudflared-linux-arm64"), ("win32", "AMD64", "cloudflared-windows-amd64.exe")):
            with self.subTest(system=system, architecture=architecture), patch.object(services.sys, "platform", system), patch.object(services.platform, "machine", return_value=architecture):
                self.assertEqual(services._cloudflared_asset()[0], expected)
        with patch.object(services.sys, "platform", "win32"), patch.object(services.platform, "machine", return_value="ARM64"), patch("crd_bridge.services.urllib.request.urlopen") as download:
            with self.assertRaisesRegex(RuntimeError, "No verified"):
                await self.service.install()
            download.assert_not_called()

    async def test_download_error_never_exposes_proxy_credentials_and_keeps_old_binary(self):
        with patch("crd_bridge.services.urllib.request.urlopen", side_effect=OSError("https://user:synthetic-secret@proxy.invalid")):
            with self.assertRaises(RuntimeError) as error:
                await self.service.install()
        self.assertNotIn("synthetic-secret", str(error.exception))
        self.assertEqual(self.service.path.read_bytes(), b"old owned binary")
        self.assertEqual(list(self.service.path.parent.iterdir()), [self.service.path])

    async def test_start_waits_for_url_and_registration_then_reuses_owned_process(self):
        process = self.process()
        with self.spawn(process) as spawn:
            task = asyncio.create_task(self.service.start("http://127.0.0.1:8765"))
            await asyncio.sleep(0)
            process.write(b'{"level":"info","message":"https://test-relay.trycloudflare.com"}\n')
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            process.write(b'{"level":"info","token":"synthetic-secret","message":"Registered tunnel connection"}\n')
            self.assertEqual(await asyncio.wait_for(task, 1), "wss://test-relay.trycloudflare.com")
            self.assertEqual(await self.service.start("http://127.0.0.1:8765"), "wss://test-relay.trycloudflare.com")
            spawn.assert_awaited_once()
            self.assertEqual(spawn.call_args.args[:5], (str(self.service.path), "tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:8765"))
            self.assertEqual(spawn.call_args.args[spawn.call_args.args.index("--output") + 1], "json")
            self.assertEqual(spawn.call_args.args[spawn.call_args.args.index("--logfile") + 1], str(self.service._log_path))
            self.assertNotIn("--logformat", spawn.call_args.args)
            self.assertNotIn("shell", spawn.call_args.kwargs)
            self.assertTrue(spawn.call_args.kwargs["start_new_session"])
            # A pipe to this app would kill a retained tunnel with SIGPIPE once the app exits.
            self.assertEqual(spawn.call_args.kwargs["stdout"], subprocess.DEVNULL)
            self.assertEqual(spawn.call_args.kwargs["stderr"], subprocess.DEVNULL)
            with self.assertRaisesRegex(RuntimeError, "changing its origin"):
                await self.service.start("http://127.0.0.1:9000")
        self.assertNotIn("synthetic-secret", repr(self.events))

    async def test_start_ignores_prior_log_records_and_waits_for_its_own_tunnel(self):
        self.service._log_path.write_text(
            '{"level":"error","message":"old failure"}\nhttps://old-relay.trycloudflare.com\nRegistered tunnel connection\n',
            encoding="utf-8",
        )
        process = self.process()
        with self.spawn(process):
            task = asyncio.create_task(self.service.start("http://127.0.0.1:8765"))
            await asyncio.sleep(.05)
            self.assertFalse(task.done())
            self.assertNotIn("Cloudflared reported an error; check the relay and network connection.", repr(self.events))
            process.write(b'https://new-relay.trycloudflare.com\nRegistered tunnel connection\n')
            self.assertEqual(await asyncio.wait_for(task, 1), "wss://new-relay.trycloudflare.com")

    async def test_public_check_retries_while_a_new_quick_tunnel_propagates(self):
        self.service._url = "wss://test-relay.trycloudflare.com"
        with patch.object(self.service, "_public_relay_challenge", new=AsyncMock(side_effect=(False, True))) as probe, patch(
            "crd_bridge.services.asyncio.sleep", new_callable=AsyncMock
        ) as sleep:
            self.assertTrue(await self.service.ensure_public_endpoint())
        self.assertEqual(probe.await_count, 2)
        sleep.assert_awaited_once_with(1)
        self.assertIn("Waiting for the public Quick Tunnel DNS to become reachable (up to 90 seconds).", [event.get("message") for event in self.events])

    async def test_stop_does_not_report_its_own_connection_termination_as_an_error(self):
        process = self.process(b'https://test-relay.trycloudflare.com\nRegistered tunnel connection\n')
        with self.spawn(process):
            await self.service.start("http://127.0.0.1:8765")
        self.service._stopping = True
        process.write(b'Retrying connection in up to 2s\n{"level":"error","message":"Connection terminated"}\n')
        process.finish()
        await self.service._reader
        messages = [event.get("message") for event in self.events]
        self.assertNotIn("Tunnel connection interrupted; Cloudflared is reconnecting.", messages)
        self.assertNotIn("Cloudflared reported an error; check the relay and network connection.", messages)

    async def test_stop_allows_exited_output_reader_to_finish(self):
        process = self.process(b'https://test-relay.trycloudflare.com\nRegistered tunnel connection\n')
        with self.spawn(process):
            await self.service.start("http://127.0.0.1:8765")
        reader = self.service._reader
        await self.service.stop()
        self.assertTrue(reader.done())
        self.assertFalse(reader.cancelled())

    async def test_tunnel_can_be_retained_and_recovered_after_restart(self):
        process = self.process()
        with self.spawn(process):
            task = asyncio.create_task(self.service.start("http://127.0.0.1:8765"))
            await asyncio.sleep(0)
            process.write(b'https://saved-relay.trycloudflare.com\nRegistered tunnel connection\n')
            self.assertEqual(await asyncio.wait_for(task, 1), "wss://saved-relay.trycloudflare.com")
        await self.service.detach()
        self.assertEqual(json.loads(self.service._state_path.read_text())["pid"], process.pid)
        self.assertEqual(process.terminated, 0)
        with patch.object(services.Cloudflared, "_owned_process", return_value=True):
            restored = services.Cloudflared(self.service.data_dir, self.events.append)
        self.assertEqual(restored.url, "wss://saved-relay.trycloudflare.com")
        with patch.object(restored, "_owned_process", return_value=True), patch("crd_bridge.services.os.kill") as kill:
            await restored.stop()
        kill.assert_called_once_with(process.pid, services.signal.SIGTERM)
        self.assertFalse(restored._state_path.exists())

    async def test_ready_tunnel_is_recorded_so_a_crashed_app_can_recover_it(self):
        process = self.process(b'https://crash-relay.trycloudflare.com\nRegistered tunnel connection\n')
        with self.spawn(process):
            await self.service.start("http://127.0.0.1:8765")
        saved = json.loads(self.service._state_path.read_text())
        self.assertEqual((saved["pid"], saved["url"]), (process.pid, "wss://crash-relay.trycloudflare.com"))
        with patch.object(services.Cloudflared, "_owned_process", return_value=True):
            restored = services.Cloudflared(self.service.data_dir, self.events.append)
        self.assertEqual(restored.url, "wss://crash-relay.trycloudflare.com")
        restored._external_pid = 0

    async def test_restored_tunnel_uses_latest_url_from_owned_cloudflared_log(self):
        process = self.process()
        with self.spawn(process):
            task = asyncio.create_task(self.service.start("http://127.0.0.1:8765"))
            await asyncio.sleep(0)
            process.write(b'https://old-relay.trycloudflare.com\nRegistered tunnel connection\n')
            await asyncio.wait_for(task, 1)
        await self.service.detach()
        self.service._log_path.write_text(
            "https://old-relay.trycloudflare.com\nhttps://current-relay.trycloudflare.com\n",
            encoding="utf-8",
        )
        with patch.object(services.Cloudflared, "_owned_process", return_value=True):
            restored = services.Cloudflared(self.service.data_dir, self.events.append)
        self.assertEqual(restored.url, "wss://current-relay.trycloudflare.com")
        self.assertEqual(json.loads(restored._state_path.read_text())["url"], restored.url)

    async def test_unhealthy_retained_tunnel_is_discarded_and_build_can_resume(self):
        self.service._external_pid = 4242
        self.service._url = "wss://stale-relay.trycloudflare.com"
        self.service._origin = "http://127.0.0.1:8765"
        self.service._save_tunnel(4242)
        with patch.object(self.service, "_owned_process", return_value=True), patch.object(
            self.service, "_public_relay_challenge", new=AsyncMock(return_value=False)
        ) as probe, patch("crd_bridge.services.asyncio.sleep", new_callable=AsyncMock) as sleep:
            self.assertFalse(await self.service.ensure_public_endpoint())
        self.assertEqual(probe.await_count, services.TUNNEL_PUBLIC_CHECK_ATTEMPTS)
        self.assertEqual(sleep.await_count, services.TUNNEL_PUBLIC_CHECK_ATTEMPTS - 1)
        self.assertFalse(self.service.url)
        self.assertFalse(self.service._state_path.exists())
        self.assertEqual(self.events[-1]["message"], "Public tunnel check failed; Build relay / tunnel is available.")

    async def test_start_arguments_are_accepted_by_installed_pinned_binary(self):
        installed = services.Cloudflared(Path.home() / ".config" / "smcstylus-crd-bridge", lambda event: None)
        if not installed.available:
            self.skipTest("Pinned Cloudflared is not installed; no download or public tunnel is attempted.")
        process = self.process(b'https://cli-check.trycloudflare.com\nRegistered tunnel connection\n')
        with self.spawn(process) as spawn:
            await self.service.start("http://127.0.0.1:8765")
        result = await asyncio.to_thread(
            subprocess.run, [str(installed.path), *spawn.call_args.args[1:], "--help"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=spawn.call_args.kwargs["env"], timeout=10, text=True,
        )
        self.assertEqual(result.returncode, 0)
        # This CLI can report invalid options while still returning exit code zero.
        self.assertNotIn("Incorrect Usage", result.stdout)
        self.assertIn("--output", result.stdout)

    async def test_windows_process_arguments_are_separate_and_console_is_hidden(self):
        process = self.process(b'https://windows-demo.trycloudflare.com\nRegistered tunnel connection\n')
        with patch.object(services.sys, "platform", "win32"), self.spawn(process) as spawn:
            await self.service.start("http://localhost:8765")
            self.assertEqual(spawn.call_args.kwargs["creationflags"], 0x08000000)
            self.assertNotIn("start_new_session", spawn.call_args.kwargs)
            self.assertEqual(spawn.call_args.args[0], str(self.service.path))

    async def test_owned_tunnel_does_not_inherit_other_tunnel_configuration(self):
        process = self.process(b'https://isolated-relay.trycloudflare.com\nRegistered tunnel connection\n')
        with patch.dict(os.environ, {"TUNNEL_TOKEN": "synthetic-secret", "TUNNEL_NAME": "unrelated-tunnel", "PATH": "preserved"}), self.spawn(process) as spawn:
            await self.service.start("http://127.0.0.1:8765")
        arguments = spawn.call_args.args
        self.assertEqual(arguments[arguments.index("--config") + 1], "")
        self.assertEqual(arguments[arguments.index("--metrics") + 1], "127.0.0.1:0")
        self.assertIn("--management-diagnostics=false", arguments)
        self.assertNotIn("TUNNEL_TOKEN", spawn.call_args.kwargs["env"])
        self.assertNotIn("TUNNEL_NAME", spawn.call_args.kwargs["env"])
        self.assertEqual(spawn.call_args.kwargs["env"]["PATH"], "preserved")

    async def test_early_exit_and_cancelled_start_leave_no_owned_process(self):
        process = self.process()
        process.finish(1)
        with self.spawn(process):
            with self.assertRaisesRegex(RuntimeError, r"exited before.*exit code 1"):
                await self.service.start("http://127.0.0.1:8765")
        self.assertIsNone(self.service._process)
        process = self.process()
        with self.spawn(process):
            task = asyncio.create_task(self.service.start("http://127.0.0.1:8765"))
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertIsNone(self.service._process)
        self.assertEqual(process.terminated, 1)

    async def test_timeout_stops_only_owned_process_and_stop_is_idempotent(self):
        process = self.process()
        unrelated = self.process()
        with self.spawn(process), patch.object(services, "TUNNEL_START_TIMEOUT", 0.01), patch("crd_bridge.services.os.kill") as kill:
            with self.assertRaisesRegex(RuntimeError, "within 60 seconds"):
                await self.service.start("http://127.0.0.1:8765")
            await self.service.stop()
            kill.assert_not_called()
        self.assertEqual(process.terminated, 1)
        self.assertEqual(unrelated.terminated, 0)
        self.assertIsNone(self.service._process)

    async def test_unexpected_exit_clears_public_url_and_logs_never_include_raw_details(self):
        process = self.process(b'https://test-relay.trycloudflare.com\nRegistered tunnel connection\n')
        with self.spawn(process):
            await self.service.start("http://127.0.0.1:8765")
        for _ in range(150):
            process.write(b'{"level":"error","message":"password=secret"}\nRetrying connection token=secret\n')
        process.finish(1)
        await self.service._reader
        self.assertEqual(self.events[-2], {"kind": "tunnel", "url": ""})
        self.assertNotIn("secret", repr(self.events))
        self.assertLessEqual(len([event for event in self.events if event["kind"] == "log"]), 101)

    async def test_rejects_nonlocal_or_credentialed_origins_before_spawning(self):
        with patch("crd_bridge.services.asyncio.create_subprocess_exec", new_callable=AsyncMock) as spawn:
            for origin in ("http://example.com:8765", "http://127.0.0.1", "http://user:secret@localhost:8765", "http://localhost:8765/path", "http://localhost:8765?token=secret", "http://localhost:99999"):
                with self.subTest(origin=origin), self.assertRaises(ValueError):
                    await self.service.start(origin)
            spawn.assert_not_awaited()


class FakeRegistry:
    HKEY_CURRENT_USER = "HKCU"
    REG_SZ = 1

    def __init__(self):
        self.keys = {}

    class Key:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    def OpenKey(self, hive, path):
        assert hive == self.HKEY_CURRENT_USER
        if path not in self.keys:
            raise FileNotFoundError
        return self.Key(path)

    def QueryValueEx(self, key, name):
        if name not in self.keys[key.path]:
            raise FileNotFoundError
        return self.keys[key.path][name], self.REG_SZ

    def CreateKey(self, hive, path):
        assert hive == self.HKEY_CURRENT_USER
        self.keys.setdefault(path, {})
        return self.Key(path)

    def SetValueEx(self, key, name, reserved, kind, value):
        self.keys[key.path][name] = value

    def DeleteKey(self, hive, path):
        assert hive == self.HKEY_CURRENT_USER
        if path not in self.keys:
            raise FileNotFoundError
        if any(candidate.startswith(path + "\\") for candidate in self.keys):
            raise OSError("Key has other children")
        del self.keys[path]


class ContextMenuTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.data = Path(self.directory.name)
        environment = patch.dict(os.environ, {"XDG_DATA_HOME": str(self.data)})
        environment.start()
        self.addCleanup(environment.stop)
        self.command = [sys.executable, "-m", "crd_bridge"]

    def test_linux_registers_files_folders_and_removes_only_owned_actions(self):
        with patch.object(services.sys, "platform", "linux"), patch.object(services.shutil, "which", side_effect=lambda name: "/usr/bin/" + name):
            self.assertEqual(services.set_context_menu(True, self.command), ("Dolphin", "Nautilus", "PCManFM-Qt"))
            dolphin = self.data / "kio/servicemenus/smcstylus-crd-bridge-v2.desktop"
            self.assertIn("MimeType=all/allfiles;inode/directory;", dolphin.read_text())
            self.assertIn(" %F\n", dolphin.read_text())
            custom = dolphin.with_name("custom-action.desktop")
            custom.write_text("Unrelated custom action")
            self.assertEqual(services.set_context_menu(False, self.command), ("Dolphin", "Nautilus", "PCManFM-Qt"))
            self.assertEqual(custom.read_text(), "Unrelated custom action")
            self.assertEqual(services.set_context_menu(False, self.command), ())

    def test_legacy_linux_actions_are_removed_without_touching_other_actions(self):
        old_dolphin = self.data / "kio/servicemenus/smcstylus-crd-bridge.desktop"
        old_dolphin.parent.mkdir(parents=True)
        old_dolphin.write_text("Actions=sendToSMCstylus\n")
        old_nautilus = self.data / "nautilus/scripts/Send to SMCstylus CRD Bridge"
        old_nautilus.parent.mkdir(parents=True)
        old_nautilus.write_text("python -m crdbridge.queue\n")
        custom = self.data / "file-manager/actions/custom.desktop"
        custom.parent.mkdir(parents=True)
        custom.write_text("User action")
        with patch.object(services.sys, "platform", "linux"):
            self.assertEqual(services.remove_legacy_context_menu(), ("Dolphin", "Nautilus"))
        self.assertFalse(old_dolphin.exists())
        self.assertFalse(old_nautilus.exists())
        self.assertEqual(custom.read_text(), "User action")

    def test_nautilus_script_preserves_spaces_and_shell_metacharacters_as_arguments(self):
        report = self.data / "arguments.json"
        code = "import json,sys;open(sys.argv[1],'w').write(json.dumps(sys.argv[2:]))"
        command = [sys.executable, "-c", code, str(report)]
        filenames = ["/tmp/a file.txt", "/tmp/$(touch SHOULD_NOT_EXIST)", "/tmp/quote'and\";echo nope", "/tmp/line\nbreak"]
        with patch.object(services.sys, "platform", "linux"), patch.object(services.shutil, "which", side_effect=lambda name: "/usr/bin/nautilus" if name == "nautilus" else None):
            services.set_context_menu(True, command)
        script = self.data / "nautilus/scripts/Send with SMCstylus CRD Bridge"
        subprocess.run(["/bin/sh", str(script), *filenames], check=True, cwd=self.data)
        self.assertEqual(json.loads(report.read_text()), ["--upload", *filenames])
        self.assertFalse((self.data / "SHOULD_NOT_EXIST").exists())

    def test_desktop_command_uses_spec_escaping_not_shell_interpolation(self):
        argument = '/tmp/app path/quote"$`\\%F;name'
        encoded = services._desktop_argument(argument)
        self.assertTrue(encoded.startswith('"') and encoded.endswith('"'))
        self.assertIn("%%F", encoded)
        general_decoded = encoded.replace("\\\\", "\\")
        # shlex handles the command-line quoting layer; field expansion turns %% back into %.
        self.assertEqual(shlex.split(general_decoded)[0].replace("%%", "%").replace("\\$", "$").replace("\\`", "`"), argument)

    def test_custom_actions_and_symlinks_are_never_overwritten_or_removed(self):
        dolphin = self.data / "kio/servicemenus/smcstylus-crd-bridge-v2.desktop"
        dolphin.parent.mkdir(parents=True)
        dolphin.write_text("User custom action")
        with patch.object(services.sys, "platform", "linux"), patch.object(services.shutil, "which", return_value="/usr/bin/dolphin"):
            with self.assertRaises(FileExistsError):
                services.set_context_menu(True, self.command)
            services.set_context_menu(False, self.command)
            self.assertEqual(dolphin.read_text(), "User custom action")
            dolphin.unlink()
            target = self.data / "unrelated.txt"
            target.write_text(services._MARKER + "Not owned at this path")
            dolphin.symlink_to(target)
            with self.assertRaises(FileExistsError):
                services.set_context_menu(True, self.command)
            services.set_context_menu(False, self.command)
            self.assertTrue(dolphin.is_symlink())
            self.assertTrue(target.exists())

    def test_unsupported_manager_is_reported_without_claiming_success(self):
        with patch.object(services.sys, "platform", "linux"), patch.object(services.shutil, "which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "Dolphin, Nautilus and PCManFM-Qt"):
                services.set_context_menu(True, self.command)

    def test_pcmanfm_uses_plural_local_file_action_without_touching_other_actions(self):
        pcmanfm = self.data / "file-manager/actions/smcstylus-crd-bridge-v2.desktop"
        with patch.object(services.sys, "platform", "linux"), patch.object(services.shutil, "which", side_effect=lambda name: "/usr/bin/pcmanfm-qt" if name == "pcmanfm-qt" else None):
            self.assertEqual(services.set_context_menu(True, self.command), ("PCManFM-Qt",))
            content = pcmanfm.read_text()
            for required in ("Type=Action\n", "Profiles=send;\n", "[X-Action-Profile send]\n", "MimeTypes=all/all;\n", "Schemes=file;\n", "SelectionCount=>0\n", " %F\n"):
                self.assertIn(required, content)
            custom = pcmanfm.with_name("user-custom.desktop")
            custom.write_text("User custom action")
            self.assertEqual(services.set_context_menu(False, self.command), ("PCManFM-Qt",))
            self.assertEqual(custom.read_text(), "User custom action")
            pcmanfm.write_text("Unrelated action at the same filename")
            with self.assertRaises(FileExistsError):
                services.set_context_menu(True, self.command)
            self.assertEqual(services.set_context_menu(False, self.command), ())
            self.assertEqual(pcmanfm.read_text(), "Unrelated action at the same filename")

    def test_explorer_uses_hkcu_for_files_and_directories_with_quoted_paths(self):
        registry = FakeRegistry()
        command = [r"C:\Program Files\SMCstylus\bridge.exe", "--name", "safe & not a shell"]
        with patch.dict(sys.modules, {"winreg": registry}), patch.object(services.sys, "platform", "win32"):
            self.assertEqual(services.set_context_menu(True, command), ("Explorer",))
            roots = [rf"Software\Classes\{kind}\shell\SMCstylusCRDBridge2" for kind in ("*", "Directory")]
            for root in roots:
                self.assertEqual(registry.keys[root]["SMCstylusOwner"], services._OWNER)
                self.assertEqual(registry.keys[root + r"\command"][""], subprocess.list2cmdline(command + ["--upload"]) + ' "%1"')
            registry.keys[r"Software\Classes\*\shell\Unrelated"] = {"": "Custom"}
            services.set_context_menu(False, command)
            self.assertEqual(registry.keys, {r"Software\Classes\*\shell\Unrelated": {"": "Custom"}})

    def test_legacy_explorer_action_is_removed_only_when_it_is_the_old_bridge(self):
        registry = FakeRegistry()
        root = r"Software\Classes\*\shell\SendToSMCstylusCRDBridge"
        registry.keys[root] = {"": "Send to SMCstylus CRD Bridge"}
        registry.keys[root + r"\command"] = {"": r"powershell.exe Copy-Item C:\Users\me\AppData\Local\CRDBridge\outgoing"}
        with patch.dict(sys.modules, {"winreg": registry}), patch.object(services.sys, "platform", "win32"):
            self.assertEqual(services.remove_legacy_context_menu(), ("Explorer",))
        self.assertEqual(registry.keys, {})

    def test_explorer_preserves_foreign_keys_and_rejects_placeholder_injection(self):
        registry = FakeRegistry()
        foreign = r"Software\Classes\*\shell\SMCstylusCRDBridge2"
        registry.keys[foreign] = {"": "Unrelated"}
        with patch.dict(sys.modules, {"winreg": registry}), patch.object(services.sys, "platform", "win32"):
            with self.assertRaises(FileExistsError):
                services.set_context_menu(True, self.command)
            services.set_context_menu(False, self.command)
            self.assertEqual(registry.keys, {foreign: {"": "Unrelated"}})
            with self.assertRaises(ValueError):
                services.set_context_menu(True, [r"C:\bad%1\bridge.exe"])

    def test_context_command_rejects_line_and_null_injection(self):
        for command in ([], [""], ["python", "bad\nExec=other"], ["python\x00"]):
            with self.subTest(command=command), self.assertRaises(ValueError):
                services.set_context_menu(True, command)

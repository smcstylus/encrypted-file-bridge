# SMCstylus CRD Bridge – tests for runtime.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import asyncio
import errno
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PySide6.QtWidgets import QApplication

from crd_bridge.configuration import BridgeSettings
from crd_bridge.runtime import Runtime


class FakeNode:
    def __init__(self, *args, **kwargs):
        self.device_id = "a" * 32
        self.peers = []
        self.close_calls = 0
        self.fail_close = False
        self.fail_connect = False
        self.connections = []
        self.chats = []
        self.drive_permissions = []
        self.blocks = []

    async def connect(self, *args):
        if self.fail_connect:
            raise OSError()
        self.connections.append(args)

    async def disconnect(self):
        pass

    def emit_transfers(self):
        pass

    async def set_paused(self, value):
        self.paused = value

    async def send_chat(self, *args):
        self.chats.append(args)

    async def set_drive_access(self, *args):
        self.drive_permissions.append(args)

    def is_blocked(self, _peer_id):
        return False

    async def set_blocked(self, *args):
        self.blocks.append(args)

    async def announce_drive_access(self):
        pass

    async def request_drive(self, _peer_id, _operation, **_arguments):
        return {"items": []}

    async def close(self):
        self.close_calls += 1
        if self.fail_close:
            self.fail_close = False
            raise OSError("Could not save queue")


class FakeRelay:
    instances = []

    def __init__(self, *args):
        self.port = 8765
        self.closed = 0
        self.instances.append(self)

    async def start(self, *args):
        await asyncio.sleep(.03)

    async def close(self):
        self.closed += 1

    async def disconnect(self, peer_id):
        self.disconnected = getattr(self, "disconnected", []) + [peer_id]


class FakeTunnel:
    def __init__(self, *args):
        self.on_event = args[-1]
        self.available = True
        self.url = ""
        self.healthy = True
        self.health_checks = 0
        self.stopped = 0
        self.detached = 0
        self.starts = []

    async def start(self, origin):
        self.starts.append(origin)
        await asyncio.sleep(.01)
        self.url = "wss://test.trycloudflare.com"
        return self.url

    async def ensure_public_endpoint(self):
        self.health_checks += 1
        if self.healthy:
            return True
        self.url = ""
        self.stopped += 1
        self.on_event({"kind": "tunnel", "url": ""})
        self.on_event({"kind": "log", "message": "Public tunnel check failed; Build relay / tunnel is available."})
        return False

    async def stop(self):
        self.stopped += 1

    async def detach(self):
        self.detached += 1


class FakeDrive:
    def __init__(self, *_args):
        self.configured = False
        self.connected = False

    def status(self):
        return {"configured": self.configured, "connected": self.connected}

    def configure(self, _path):
        self.configured = True

    def authorize(self):
        self.connected = True

    def disconnect(self):
        self.connected = False

    def create_folder(self, name, owner_id):
        return {"id": "folder", "name": name, "folder": True, "size": 0, "owner": owner_id}


class RuntimeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_lifecycle_is_serialized_and_shutdown_attempts_every_resource(self):
        FakeRelay.instances = []
        with tempfile.TemporaryDirectory() as directory, patch("crd_bridge.network.Node", FakeNode), patch("crd_bridge.network.Relay", FakeRelay), patch("crd_bridge.services.Cloudflared", FakeTunnel):
            runtime = Runtime(BridgeSettings(device_name="Test", pairing_key="k" * 32), Path(directory))
            try:
                runtime.command("initialize").result(3)
                first = runtime.command("start")
                second = runtime.command("build")
                self.assertTrue(first.result(3))
                self.assertTrue(second.result(3))
                self.assertEqual(len(FakeRelay.instances), 1)
                self.assertTrue(runtime.command("pause", True).result(3))
                self.assertTrue(runtime.paused)
                self.assertTrue(runtime.command("configure", runtime.settings).result(3))
                self.assertFalse(runtime.paused)
                self.assertTrue(runtime.command("start").result(3))
                node, relay, tunnel = runtime.node, runtime.relay, runtime.tunnel
                node.fail_close = True
                with self.assertRaises(RuntimeError):
                    runtime.shutdown()
                self.assertTrue(runtime.thread.is_alive())
                self.assertGreaterEqual(relay.closed, 1)
                self.assertGreaterEqual(tunnel.stopped, 1)
                runtime.shutdown()
                self.assertFalse(runtime.thread.is_alive())
            finally:
                if runtime.thread.is_alive():
                    runtime.shutdown()

    def test_chat_command_uses_the_paired_node_channel(self):
        with tempfile.TemporaryDirectory() as directory, patch("crd_bridge.network.Node", FakeNode), patch("crd_bridge.services.Cloudflared", FakeTunnel):
            runtime = Runtime(BridgeSettings(device_name="Test"), Path(directory))
            try:
                runtime.command("initialize").result(3)
                runtime.command("chat", "b" * 32, "hello").result(3)
                self.assertEqual(runtime.node.chats, [("b" * 32, "hello")])
            finally:
                runtime.shutdown()

    def test_only_server_can_change_drive_access(self):
        with tempfile.TemporaryDirectory() as directory, patch("crd_bridge.network.Node", FakeNode), patch("crd_bridge.services.Cloudflared", FakeTunnel):
            server = Runtime(BridgeSettings(device_name="Server"), Path(directory))
            client = Runtime(BridgeSettings(device_name="Client", is_server=False), Path(directory) / "client")
            try:
                server.command("drive_access", "b" * 32, True).result(3)
                self.assertEqual(server.node.drive_permissions, [("b" * 32, True)])
                self.assertFalse(client.command("drive_access", "b" * 32, True).result(3))
                self.assertEqual(client.node.drive_permissions, [])
            finally:
                server.shutdown()
                client.shutdown()

    def test_only_server_can_block_a_relay_device_and_disconnect_it(self):
        FakeRelay.instances = []
        with tempfile.TemporaryDirectory() as directory, patch("crd_bridge.network.Node", FakeNode), patch("crd_bridge.network.Relay", FakeRelay), patch("crd_bridge.services.Cloudflared", FakeTunnel):
            server = Runtime(BridgeSettings(device_name="Server", pairing_key="k" * 32), Path(directory))
            client = Runtime(BridgeSettings(device_name="Client", is_server=False), Path(directory) / "client")
            try:
                self.assertTrue(server.command("start").result(3))
                self.assertTrue(server.command("block", "b" * 32, True).result(3))
                self.assertEqual(server.node.blocks, [("b" * 32, True)])
                self.assertEqual(server.relay.disconnected, ["b" * 32])
                self.assertFalse(client.command("block", "b" * 32, True).result(3))
                self.assertEqual(client.node.blocks, [])
            finally:
                server.shutdown()
                client.shutdown()

    def test_server_connects_only_its_local_drive_profile(self):
        with tempfile.TemporaryDirectory() as directory, patch("crd_bridge.network.Node", FakeNode), patch("crd_bridge.services.Cloudflared", FakeTunnel), patch("crd_bridge.drive.DriveGateway", FakeDrive):
            runtime = Runtime(BridgeSettings(device_name="Server"), Path(directory))
            try:
                self.assertTrue(runtime.command("drive_connect", "oauth.json").result(3))
                self.assertTrue(runtime.drive.connected)
                self.assertTrue(runtime.command("drive_disconnect").result(3))
                self.assertFalse(runtime.drive.connected)
            finally:
                runtime.shutdown()

    def test_client_drive_search_is_routed_to_the_server(self):
        with tempfile.TemporaryDirectory() as directory, patch("crd_bridge.network.Node", FakeNode), patch("crd_bridge.services.Cloudflared", FakeTunnel), patch("crd_bridge.drive.DriveGateway", FakeDrive):
            runtime = Runtime(BridgeSettings(device_name="Client", is_server=False), Path(directory))
            events = []
            runtime.event.connect(events.append)
            try:
                self.assertTrue(runtime.command("drive_search", "a" * 32, "project").result(3))
                self.app.processEvents()
                self.assertIn({"kind": "drive_results", "items": [], "server_id": "a" * 32}, events)
            finally:
                runtime.shutdown()

    def test_only_server_can_create_a_google_drive_folder(self):
        with tempfile.TemporaryDirectory() as directory, patch("crd_bridge.network.Node", FakeNode), patch("crd_bridge.services.Cloudflared", FakeTunnel), patch("crd_bridge.drive.DriveGateway", FakeDrive):
            server = Runtime(BridgeSettings(device_name="Server"), Path(directory))
            client = Runtime(BridgeSettings(device_name="Client", is_server=False), Path(directory) / "client")
            events = []
            server.event.connect(events.append)
            try:
                self.assertTrue(server.command("drive_create_folder", "Archive").result(3))
                self.app.processEvents()
                self.assertIn({"kind": "drive_uploaded", "item": {"id": "folder", "name": "Archive", "folder": True, "size": 0, "owner": "a" * 32}}, events)
                self.assertFalse(client.command("drive_create_folder", "Archive").result(3))
            finally:
                server.shutdown()
                client.shutdown()

    def test_shutdown_retains_tunnel_by_default_and_can_disable_retention(self):
        for keep_tunnel, expected in ((True, "detached"), (False, "stopped")):
            with self.subTest(keep_tunnel=keep_tunnel), tempfile.TemporaryDirectory() as directory, patch(
                "crd_bridge.network.Node", FakeNode
            ), patch("crd_bridge.network.Relay", FakeRelay), patch("crd_bridge.services.Cloudflared", FakeTunnel):
                runtime = Runtime(BridgeSettings(device_name="Test", keep_tunnel=keep_tunnel), Path(directory))
                try:
                    self.assertTrue(runtime.command("build").result(3))
                    tunnel = runtime.tunnel
                    runtime.shutdown()
                    self.assertEqual(getattr(tunnel, expected), 1)
                finally:
                    if runtime.thread.is_alive():
                        runtime.shutdown()

    def test_corrupt_identity_does_not_prevent_closing_the_window(self):
        with tempfile.TemporaryDirectory() as directory, patch("crd_bridge.network.Node", side_effect=ValueError("Invalid identity")):
            runtime = Runtime(BridgeSettings(device_name="Test"), Path(directory))
            self.assertFalse(runtime.command("initialize").result(3))
            runtime.shutdown()
            self.assertFalse(runtime.thread.is_alive())

    def test_busy_relay_port_reports_cause_without_starting_tunnel_and_can_retry(self):
        with tempfile.TemporaryDirectory() as directory, socket.socket() as occupied, patch("crd_bridge.network.Node", FakeNode), patch("crd_bridge.services.Cloudflared", FakeTunnel):
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            port = occupied.getsockname()[1]
            runtime = Runtime(BridgeSettings(device_name="Test", relay_port=port, pairing_key="private-relay-key"), Path(directory))
            events = []
            runtime.event.connect(events.append)
            try:
                self.assertFalse(runtime.command("build").result(3))
                self.app.processEvents()
                message = next(event["message"] for event in events if event.get("kind") == "error" and event["operation"] == "build")
                self.assertIn(f"127.0.0.1:{port}", message)
                self.assertIn("already in use", message)
                self.assertIn("Connection settings", message)
                self.assertNotIn("private-relay-key", message)
                self.assertIsNone(runtime.relay)
                self.assertEqual(runtime.tunnel.starts, [])
                occupied.close()
                self.assertTrue(runtime.command("build").result(3))
                self.assertEqual(len(runtime.tunnel.starts), 1)
            finally:
                runtime.shutdown()

    def test_bind_error_is_actionable_and_does_not_echo_exception_details(self):
        for number, expected in ((errno.EADDRNOTAVAIL, "not available"), (errno.EACCES, "Permission denied")):
            with self.subTest(number=number), tempfile.TemporaryDirectory() as directory, patch("crd_bridge.network.Node", FakeNode), patch("crd_bridge.network.Relay.start", new=AsyncMock(side_effect=OSError(number, "sensitive raw details"))), patch("crd_bridge.services.Cloudflared", FakeTunnel):
                runtime = Runtime(BridgeSettings(device_name="Test", pairing_key="k" * 32), Path(directory))
                events = []
                runtime.event.connect(events.append)
                try:
                    self.assertFalse(runtime.command("start").result(3))
                    self.app.processEvents()
                    message = next(event["message"] for event in events if event.get("kind") == "error")
                    self.assertIn(expected, message)
                    self.assertIn("127.0.0.1:8765", message)
                    self.assertNotIn("sensitive raw details", message)
                finally:
                    runtime.shutdown()

    def test_other_os_errors_retain_safe_error_code_not_raw_secrets(self):
        with tempfile.TemporaryDirectory() as directory, patch("crd_bridge.network.Node", FakeNode), patch("crd_bridge.network.Relay", FakeRelay), patch("crd_bridge.services.Cloudflared", FakeTunnel), patch.object(FakeTunnel, "start", new=AsyncMock(side_effect=OSError(errno.ENOEXEC, "sensitive raw details"))):
            runtime = Runtime(BridgeSettings(device_name="Test", pairing_key="k" * 32), Path(directory))
            events = []
            runtime.event.connect(events.append)
            try:
                self.assertFalse(runtime.command("build").result(3))
                self.app.processEvents()
                message = next(event["message"] for event in events if event.get("kind") == "error")
                self.assertIn("ENOEXEC", message)
                self.assertNotIn("sensitive raw details", message)
            finally:
                runtime.shutdown()

    def test_start_reports_an_actionable_message_for_an_os_error_without_a_code(self):
        with tempfile.TemporaryDirectory() as directory, patch("crd_bridge.network.Node", FakeNode), patch("crd_bridge.network.Relay", FakeRelay), patch("crd_bridge.services.Cloudflared", FakeTunnel):
            runtime = Runtime(BridgeSettings(device_name="Test", pairing_key="k" * 32), Path(directory))
            events = []
            runtime.event.connect(events.append)
            try:
                runtime.command("initialize").result(3)
                runtime.node.fail_connect = True
                self.assertFalse(runtime.command("start").result(3))
                self.app.processEvents()
                message = next(event["message"] for event in events if event.get("kind") == "error" and event["operation"] == "start")
                self.assertIn("Could not reach the local relay", message)
                self.assertNotIn("None", message)
            finally:
                runtime.shutdown()

    def test_start_discards_an_unhealthy_retained_tunnel_and_keeps_local_bridge_running(self):
        with tempfile.TemporaryDirectory() as directory, patch("crd_bridge.network.Node", FakeNode), patch("crd_bridge.network.Relay", FakeRelay), patch("crd_bridge.services.Cloudflared", FakeTunnel):
            runtime = Runtime(BridgeSettings(device_name="Test", pairing_key="k" * 32), Path(directory))
            events = []
            runtime.event.connect(events.append)
            try:
                runtime.command("initialize").result(3)
                runtime.tunnel.url = "wss://stale.trycloudflare.com"
                runtime.tunnel.healthy = False
                self.assertTrue(runtime.command("start").result(3))
                self.app.processEvents()
                self.assertEqual(runtime.tunnel.health_checks, 1)
                self.assertEqual(runtime.tunnel.stopped, 1)
                self.assertEqual(runtime.tunnel.url, "")
                self.assertIn({"kind": "tunnel", "url": ""}, events)
                self.assertTrue(runtime.node.connections)
            finally:
                runtime.shutdown()

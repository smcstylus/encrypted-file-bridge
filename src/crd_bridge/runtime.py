# SMCstylus CRD Bridge – background runtime that drives the network engine for the UI.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

import asyncio
import errno
import inspect
import platform
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .configuration import BridgeSettings


class Runtime(QObject):
    """Keep disk, hashing, sockets and subprocesses off the Qt event loop."""

    event = Signal(dict)

    def __init__(self, settings: BridgeSettings, data_dir: Path) -> None:
        super().__init__()
        self.settings = settings
        self.data_dir = Path(data_dir)
        self.node = None
        self.paused = False
        self.relay = None
        self.tunnel = None
        self.drive = None
        self.loop = asyncio.new_event_loop()
        self.lifecycle = asyncio.Lock()
        self.lifecycle_operation = ""
        self.thread = threading.Thread(target=self._run, name="bridge-network", daemon=True)
        self.thread.start()
        self.command("initialize")

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()
        self.loop.run_until_complete(self.loop.shutdown_asyncgens())
        self.loop.run_until_complete(self.loop.shutdown_default_executor())
        self.loop.close()

    def command(self, name: str, *args):
        return asyncio.run_coroutine_threadsafe(self._command(name, *args), self.loop)

    async def _initialize(self) -> None:
        from .drive import DriveGateway
        from .network import Node
        from .services import Cloudflared

        if self.node is None:
            self.node = Node(
                self.data_dir, Path(self.settings.download_folder), self.settings.device_name,
                platform.system(), self.event.emit, concurrency=self.settings.simultaneous_transfers,
            )
            self.paused = False
        self.node._drive_handler = self._drive_request if self.settings.is_server else None
        if self.tunnel is None:
            self.tunnel = Cloudflared(self.data_dir, self.event.emit)
        if self.drive is None:
            self.drive = DriveGateway(self.data_dir)
        self.event.emit({"kind": "identity", "id": self.node.device_id})
        self.event.emit({"kind": "peers", "peers": self.node.peers})
        self.node.emit_transfers()
        self.event.emit({"kind": "paused", "paused": self.paused})
        self.event.emit({"kind": "installed", "available": self.tunnel.available})
        self.event.emit({"kind": "relay", "running": bool(self.relay is not None and getattr(self.relay, "running", True))})
        if getattr(self.tunnel, "url", ""):
            self.event.emit({"kind": "tunnel", "url": self.tunnel.url})
        self.event.emit({"kind": "drive", **self.drive.status()})

    async def _ensure_relay(self) -> None:
        from .network import Relay

        if not self.settings.is_server:
            raise ValueError("Only the server can host a relay or tunnel.")
        if self.relay is None or not getattr(self.relay, "running", True):
            if self.relay is not None:
                await self.relay.close()
            relay = Relay(self.settings.session, self.settings.pairing_key, self.node.is_blocked)
            try:
                await relay.start(self.settings.listen_ip, self.settings.relay_port)
            except OSError as error:
                address = f"{self.settings.listen_ip}:{self.settings.relay_port}"
                code = errno.errorcode.get(error.errno, "OS_ERROR")
                if error.errno == errno.EADDRINUSE:
                    reason = "Port is already in use. Stop the other relay or choose another Relay port in Connection settings."
                elif error.errno == errno.EADDRNOTAVAIL:
                    reason = "Listen IP is not available on this computer. Check Relay listen IP in Connection settings."
                elif error.errno in {errno.EACCES, errno.EPERM}:
                    reason = "Permission denied. Check the listen address and choose an allowed Relay port in Connection settings."
                else:
                    reason = "Check the listen address and Relay port in Connection settings."
                raise RuntimeError(f"Cannot start relay at {address} ({code}, {error.errno}). {reason}") from error
            self.relay = relay
        self.event.emit({"kind": "relay", "running": bool(getattr(self.relay, "running", True))})

    def _local_url(self, scheme: str = "ws") -> str:
        host = self.settings.listen_ip
        if host in {"0.0.0.0", "::"}:
            host = "127.0.0.1" if host == "0.0.0.0" else "::1"
        if ":" in host:
            host = f"[{host}]"
        return f"{scheme}://{host}:{self.relay.port}"

    async def _command(self, name: str, *args):
        if name in {"initialize", "start", "stop", "configure", "join", "close", "build", "destroy", "install", "drive_access", "block", "drive_connect", "drive_disconnect"}:
            async with self.lifecycle:
                self.lifecycle_operation = name
                try:
                    return await self._execute(name, *args)
                finally:
                    self.lifecycle_operation = ""
        if self.lifecycle.locked() and not (name in {"pause", "action"} and self.lifecycle_operation in {"build", "install"} and self.node is not None):
            self.event.emit({"kind": "error", "operation": name, "message": "Wait for the current connection operation to finish."})
            self.event.emit({"kind": "operation_done", "operation": name})
            return False
        return await self._execute(name, *args)

    async def _execute(self, name: str, *args):
        try:
            if name not in {"configure", "join", "close"}:
                await self._initialize()
            if name == "initialize":
                return
            if name == "start":
                if self.settings.is_server:
                    await self._ensure_relay()
                    if self.tunnel.url:
                        await self.tunnel.ensure_public_endpoint()
                url = self._local_url() if self.settings.is_server else self.settings.relay_url
                if not url:
                    raise ValueError("Enter the relay URL in Connection settings first.")
                try:
                    await self.node.connect(url, self.settings.session, self.settings.pairing_key)
                    if self.settings.is_server:
                        await self.node.announce_drive_access()
                except OSError:
                    raise RuntimeError(f"Could not reach the {'local ' if self.settings.is_server else ''}relay. Check its address, port and firewall, then retry.") from None
            elif name == "stop":
                await self.node.disconnect()
            elif name == "send":
                result = self.node.send(*args)
                if inspect.isawaitable(result):
                    await result
                self.event.emit({"kind": "queued", "paths": args[0]})
            elif name == "chat":
                await self.node.send_chat(*args)
            elif name == "pause":
                await self.node.set_paused(*args)
                self.paused = bool(args[0])
                self.event.emit({"kind": "paused", "paused": self.paused})
            elif name == "action":
                await self.node.transfer_action(*args)
            elif name == "delete":
                await self.node.delete_transfer(*args)
            elif name == "delete_many":
                await self.node.delete_transfers(*args)
            elif name == "invite":
                self.event.emit({"kind": "invite", "code": self.node.create_invite()})
            elif name == "pair":
                await self.node.pair(*args)
            elif name == "approve":
                await self.node.approve_pair(*args)
            elif name == "unpair":
                await self.node.unpair(*args)
            elif name == "drive_access":
                if not self.settings.is_server:
                    raise ValueError("Only the server can grant Google Drive access.")
                await self.node.set_drive_access(*args)
            elif name == "block":
                if not self.settings.is_server:
                    raise ValueError("Only the server can block a relay device.")
                await self.node.set_blocked(*args)
                if args[1] and self.relay is not None:
                    await self.relay.disconnect(args[0])
            elif name == "drive_connect":
                if not self.settings.is_server:
                    raise ValueError("Only the server can connect Google Drive.")
                self.drive.configure(args[0])
                await asyncio.to_thread(self.drive.authorize)
                self.event.emit({"kind": "drive", **self.drive.status()})
            elif name == "drive_disconnect":
                if not self.settings.is_server:
                    raise ValueError("Only the server can disconnect Google Drive.")
                self.drive.disconnect()
                self.event.emit({"kind": "drive", **self.drive.status()})
            elif name == "drive_search":
                peer_id, query = args
                if self.settings.is_server and not peer_id:
                    items = await asyncio.to_thread(self.drive.search, query)
                else:
                    items = (await self.node.request_drive(peer_id, "search", query=query))["items"]
                self.event.emit({"kind": "drive_results", "items": items, "server_id": peer_id or self.node.device_id})
            elif name == "drive_delete":
                peer_id, file_id = args
                if self.settings.is_server and not peer_id:
                    await asyncio.to_thread(self.drive.delete, file_id, self.node.device_id, server=True)
                else:
                    await self.node.request_drive(peer_id, "delete", file_id=file_id)
                self.event.emit({"kind": "drive_deleted", "id": file_id})
            elif name == "drive_upload":
                if not self.settings.is_server:
                    raise ValueError("Send the item to the server before uploading it to that server's Google Drive.")
                item = await asyncio.to_thread(self.drive.upload, args[0], self.node.device_id)
                self.event.emit({"kind": "drive_uploaded", "item": item})
            elif name == "drive_create_folder":
                if not self.settings.is_server:
                    raise ValueError("Only the server can create folders in its Google Drive.")
                item = await asyncio.to_thread(self.drive.create_folder, args[0], self.node.device_id)
                self.event.emit({"kind": "drive_uploaded", "item": item})
            elif name == "install":
                await self.tunnel.install()
                self.event.emit({"kind": "installed", "available": self.tunnel.available})
            elif name == "build":
                await self._ensure_relay()
                url = await self.tunnel.start(self._local_url("http"))
                if not await self.tunnel.ensure_public_endpoint():
                    raise RuntimeError("Public tunnel check failed. Build relay / tunnel is available to retry.")
                self.event.emit({"kind": "tunnel", "url": url})
            elif name == "destroy":
                await self.tunnel.stop()
                await self.node.disconnect()
                if self.relay is not None:
                    await self.relay.close()
                    self.relay = None
                self.event.emit({"kind": "relay", "running": False})
                self.event.emit({"kind": "tunnel", "url": ""})
            elif name == "configure":
                await self._stop_all()
                self.settings = args[0]
                await self._initialize()
            elif name == "join":
                await self._stop_all()
                self.settings = args[0]
                await self._initialize()
                await self.node.connect(self.settings.relay_url, self.settings.session, self.settings.pairing_key)
                await self.node.pair(args[1])
            elif name == "close":
                await self._stop_all(preserve_tunnel=self.settings.keep_tunnel)
            else:
                raise ValueError("Unknown bridge command.")
        except Exception as error:
            # Never echo URLs, invitation tokens or exception reprs into the UI log.
            if isinstance(error, OSError):
                code = error.errno if isinstance(error.errno, int) else getattr(error, "winerror", None)
                message = f"Operating-system error: {errno.errorcode.get(code, 'OS_ERROR')} ({code})." if isinstance(code, int) else "Operating-system error. Check the relay address, port and local firewall."
            else:
                message = str(error) if isinstance(error, (ValueError, RuntimeError)) else type(error).__name__
            if any(secret and secret in message for secret in (self.settings.pairing_key, self.settings.relay_url)):
                message = type(error).__name__
            self.event.emit({"kind": "error", "operation": name, "message": message[:300]})
            return False
        finally:
            self.event.emit({"kind": "operation_done", "operation": name})
        return True

    async def _drive_request(self, peer_id: str, operation: str, arguments: dict) -> dict:
        if peer_id not in self.node.trusted or not self.node._state["peers"].get(peer_id, {}).get("drive_access", False):
            raise ValueError("This device is not allowed to use Google Drive")
        if operation == "search":
            query = arguments.get("query", "")
            return {"items": await asyncio.to_thread(self.drive.search, query)}
        if operation == "delete":
            file_id = arguments.get("file_id")
            await asyncio.to_thread(self.drive.delete, file_id, peer_id)
            return {}
        raise ValueError("Unsupported Drive operation")

    async def _stop_all(self, preserve_tunnel: bool = False) -> None:
        errors = []
        resources = ((self.node, "close"), (self.tunnel, "detach" if preserve_tunnel else "stop"), (self.relay, "close"))
        for resource, method in resources:
            if resource is not None:
                try:
                    await getattr(resource, method)()
                except Exception as error:
                    errors.append(error)
        if errors:
            raise RuntimeError("Service shutdown failed; check the log and retry closing.") from errors[0]
        self.node = self.relay = None
        self.event.emit({"kind": "relay", "running": False})
        self.event.emit({"kind": "tunnel", "url": ""})

    def shutdown(self) -> None:
        if not self.thread.is_alive():
            return
        future = self.command("close")
        if future.result(timeout=15) is False:
            raise RuntimeError("Could not safely stop all bridge services.")
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=3)

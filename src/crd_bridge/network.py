# SMCstylus CRD Bridge – authenticated relay, pairing and AES-GCM encrypted transfers.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from websockets.asyncio.client import connect as websocket_connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from .bundles import CHUNK_SIZE, ReceiveBundle, build_manifest, source_chunk, wire_manifest


MAX_FRAME = 512 * 1024
# shortcut: one bounded offer carries 508 KiB metadata; add segmented offers for larger folders.
MAX_MANIFEST = MAX_FRAME - 4096
MAX_PEERS = 128
MAX_DEVICES = 512
MAX_INCOMING = 256
# Sanity ceiling for the saved queue file, not a throughput limit: any number of files is sent N at a time.
MAX_QUEUE = 10_000
CHUNK_WINDOW = 8
REQUEST_TIMEOUT = 15
INVITE_LIFETIME = 300
MAX_CHAT_CHARS = 4096
_ID = re.compile(r"[0-9a-f]{32}\Z")


def _identifier(value) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Invalid identifier")
    return value


def _label(value) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 128 or any(ord(c) < 32 for c in value):
        raise ValueError("Invalid device label")
    return value


def _chat_text(value) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_CHAT_CHARS:
        raise ValueError("Chat messages must contain 1–4096 characters")
    if any(ord(character) < 32 and character not in "\n\t" for character in value):
        raise ValueError("Chat message contains unsupported control characters")
    return value


def _json(value) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode()


def _object(value: bytes | str) -> dict:
    try:
        result = json.loads(value)
    except RecursionError as exc:
        raise ValueError("JSON nesting is too deep") from exc
    if not isinstance(result, dict):
        raise ValueError("Expected an object")
    return result


def _pack(message: dict) -> bytes:
    header = _json({key: value for key, value in message.items() if key != "data"})
    return len(header).to_bytes(4, "big") + header + message.get("data", b"")


def _unpack(payload: bytes) -> dict:
    length = int.from_bytes(payload[:4], "big")
    if not 1 <= length <= len(payload) - 4:
        raise ValueError("Invalid encrypted header")
    message = _object(payload[4:4 + length])
    tail = payload[4 + length:]
    if message.get("type") == "chunk":
        message["data"] = tail
    elif tail:
        raise ValueError("Unexpected message bytes")
    return message


def _auth(key: str, challenge: str, hello: dict) -> str:
    return hmac.new(key.encode(), challenge.encode() + _json(hello), hashlib.sha256).hexdigest()


def _credentials(session: str, key: str) -> None:
    _label(session)
    if not isinstance(key, str) or not key or len(key) > 1024:
        raise ValueError("A relay access key is required")


def _safe_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"ws", "wss"} or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("Use a ws:// LAN address or wss:// public relay address")
    if parsed.scheme == "ws" and parsed.hostname != "localhost":
        try:
            address = ipaddress.ip_address(parsed.hostname)
        except ValueError as exc:
            raise ValueError("Plain ws:// requires a private IP or localhost; use wss:// for hostnames") from exc
        if not (address.is_private or address.is_loopback or address.is_link_local):
            raise ValueError("Public relays require wss://")


class Relay:
    """Authenticated routing only: file metadata and bytes remain end-to-end encrypted."""

    def __init__(self, session: str, key: str, is_blocked=None) -> None:
        _credentials(session, key)
        self.session, self.key = session, key
        self.is_blocked = is_blocked or (lambda _peer_id: False)
        self.port = 0
        self._server = None
        self._clients: dict[str, tuple] = {}

    async def start(self, host: str, port: int) -> None:
        if self._server is not None:
            raise RuntimeError("Relay is already running")
        self._server = await serve(self._handle, host, port, origins=[None], compression=None,
                                   max_size=MAX_FRAME, max_queue=8, write_limit=65536, close_timeout=2)
        self.port = self._server.sockets[0].getsockname()[1]

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def disconnect(self, peer_id: str) -> None:
        client = self._clients.get(_identifier(peer_id))
        if client is not None:
            await client[0].close(code=1008, reason="Blocked by relay owner")

    @property
    def running(self) -> bool:
        return self._server is not None and self._server.is_serving()

    def _enqueue(self, peer_id: str, message: bytes | str) -> None:
        client = self._clients.get(peer_id)
        if client is None:
            return
        socket, _hello, queue = client
        try:
            queue.put_nowait(message)
        except asyncio.QueueFull:
            asyncio.create_task(socket.close(code=1008, reason="Recipient queue limit"))

    def _broadcast(self) -> None:
        message = _json({"type": "peers", "peers": [hello for _socket, hello, _queue in self._clients.values()]}).decode()
        for peer_id in tuple(self._clients):
            self._enqueue(peer_id, message)

    async def _forward(self, peer_id: str, message: bytes) -> None:
        client = self._clients.get(peer_id)
        if client is not None:
            try:
                await asyncio.wait_for(client[2].put(message), REQUEST_TIMEOUT)
            except asyncio.TimeoutError:
                await client[0].close(code=1008, reason="Recipient stopped consuming transfers")

    async def _writer(self, socket, queue: asyncio.Queue) -> None:
        while True:
            await socket.send(await queue.get())

    async def _handle(self, socket) -> None:
        peer_id, writer = None, None
        try:
            challenge = secrets.token_hex(32)
            await socket.send(_json({"type": "challenge", "nonce": challenge}).decode())
            raw = await asyncio.wait_for(socket.recv(), 5)
            if not isinstance(raw, str) or len(raw) > 4096:
                raise ValueError("Invalid authentication")
            auth = _object(raw)
            proof = auth.pop("proof", None)
            if set(auth) != {"id", "name", "platform", "session", "nonce"}:
                raise ValueError("Invalid authentication")
            _identifier(auth["id"])
            _identifier(auth["nonce"])
            _label(auth["name"])
            _label(auth["platform"])
            if auth["session"] != self.session or not isinstance(proof, str) or not hmac.compare_digest(proof, _auth(self.key, challenge, auth)):
                raise ValueError("Relay authentication failed")
            if self.is_blocked(auth["id"]):
                raise ValueError("Device is blocked")
            if auth["id"] in self._clients or len(self._clients) >= MAX_PEERS:
                raise ValueError("Device ID is already connected or relay is full")
            peer_id = auth["id"]
            hello = {k: auth[k] for k in ("id", "name", "platform", "nonce")}
            queue = asyncio.Queue(maxsize=16)
            self._clients[peer_id] = (socket, hello, queue)
            await socket.send('{"type":"ready"}')
            writer = asyncio.create_task(self._writer(socket, queue))
            self._broadcast()
            async for frame in socket:
                if not isinstance(frame, bytes) or not 46 <= len(frame) <= MAX_FRAME:
                    raise ValueError("Invalid routed frame")
                target = frame[:16].hex()
                if target == peer_id:
                    raise ValueError("Cannot route to self")
                await self._forward(target, bytes.fromhex(peer_id) + frame[16:])
        except (ValueError, TypeError, KeyError, json.JSONDecodeError, asyncio.TimeoutError):
            await socket.close(code=1008, reason="Authentication or protocol rejected")
        except ConnectionClosed:
            pass
        finally:
            if peer_id is not None and self._clients.get(peer_id, (None,))[0] is socket:
                del self._clients[peer_id]
                self._broadcast()
            if writer is not None:
                writer.cancel()
                await asyncio.gather(writer, return_exceptions=True)


@dataclass
class _Transfer:
    id: str
    peer_id: str
    name: str
    path: Path | None = None
    manifest: dict | None = None
    expected: dict | None = None
    total: int = 0
    done: int = 0
    state: str = "Queued"
    error: str = ""
    manual_paused: bool = False
    remote_paused: bool = False
    cancelled: bool = False
    receiver: ReceiveBundle | None = None
    task: asyncio.Task | None = None
    io_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_event: float = 0
    started: float = field(default_factory=time.monotonic)
    started_done: int = 0
    peer_name: str = ""
    history_outgoing: bool = False
    kind: str = "file"


class _Retry(Exception):
    pass


class Node:
    """One event-loop-owned client; no Qt objects or plaintext relay payloads."""

    def __init__(self, data_dir: Path, download_dir: Path, name: str, platform: str, on_event, concurrency: int = 3) -> None:
        self.name, self.platform = _label(name), _label(platform)
        if not isinstance(concurrency, int) or not 1 <= concurrency <= 10:
            raise ValueError("Concurrency must be between 1 and 10")
        self.data_dir, self.download_dir = Path(data_dir), Path(download_dir)
        self.on_event = on_event
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._state_path = self.data_dir / "network.json"
        self._state = self._load_state()
        self.device_id = self._state["id"]
        self._peers: dict[str, dict] = {}
        self._ws = None
        self._supervisor: asyncio.Task | None = None
        self._desired = False
        self._first = None
        self._connection_nonce = ""
        self._sequence = 0
        self._received_sequences = {}
        self._send_lock = asyncio.Lock()
        self._connected = asyncio.Event()
        self._changed = asyncio.Event()
        self._semaphore = asyncio.Semaphore(concurrency)
        self._paused = False
        self._requests: dict[str, tuple[str, asyncio.Future]] = {}
        self._drive_handler = None
        self._invites, self._pair_outgoing, self._pair_incoming = {}, {}, {}
        self.transfers: dict[str, _Transfer] = {}
        for record in self._state["outgoing"]:
            transfer = _Transfer(record["id"], record["peer_id"], record["name"], Path(record["path"]),
                                 expected=record.get("manifest"), total=record.get("total", 0),
                                 manual_paused=record["paused"], state="Paused" if record["paused"] else record.get("state", "Queued"),
                                 error=record.get("error", ""), kind=record.get("kind", "file"))
            self.transfers[transfer.id] = transfer
        self._migrate_legacy_download_history()
        history = [(transfer_id, terminal) for transfer_id, terminal in self._state["terminal"].items()
                   if terminal.get("history") and not terminal.get("hidden")]
        if len(self.transfers) < 256:
            for transfer_id, terminal in history[-(256 - len(self.transfers)):]:
                saved = terminal["history"]
                self.transfers[transfer_id] = _Transfer(
                    transfer_id, terminal["peer_id"], saved["name"], total=saved["total"], done=saved["done"],
                    state=terminal["state"], peer_name=saved["peer_name"], history_outgoing=saved["outgoing"], kind=saved.get("kind", "file"),
                )

    def _migrate_legacy_download_history(self) -> None:
        legacy = [(transfer_id, terminal) for transfer_id, terminal in self._state["terminal"].items()
                  if terminal["state"] == "Completed" and not terminal.get("history") and not terminal.get("hidden")]
        missing_kind = [terminal["history"] for terminal in self._state["terminal"].values()
                        if terminal.get("history") and "kind" not in terminal["history"] and not terminal.get("hidden")]
        if not self.download_dir.is_dir():
            return
        repaired = False
        for history in missing_kind:
            item = self.download_dir / history["name"]
            if item.parent == self.download_dir and not item.is_symlink() and (item.is_file() or item.is_dir()):
                history["kind"] = "directory" if item.is_dir() else "file"
                repaired = True
        if repaired:
            self._atomic_save(self._state)
        if not legacy:
            return
        items = [item for item in self.download_dir.iterdir() if item.name != ".smcstylus-partials"]
        if len(items) != len(legacy):
            return
        try:
            saved = []
            for item in sorted(items, key=lambda candidate: candidate.stat().st_mtime):
                if item.is_symlink() or not (item.is_file() or item.is_dir()):
                    return
                children = [] if item.is_file() else list(item.rglob("*"))
                if any(child.is_symlink() for child in children):
                    return
                files = [item] if item.is_file() else [child for child in children if child.is_file()]
                saved.append((item.name, sum(child.stat().st_size for child in files), "directory" if item.is_dir() else "file"))
        except OSError:
            return
        # shortcut: old receipts lack filenames; infer only when the folder has an exact matching published-item count.
        for (transfer_id, terminal), (name, total, kind) in zip(legacy, saved):
            peer_name = self._state["peers"].get(terminal["peer_id"], {}).get("name", terminal["peer_id"])
            terminal["history"] = {"name": name, "peer_name": peer_name, "outgoing": False, "total": total, "done": total, "kind": kind}
        self._atomic_save(self._state)

    def _load_state(self) -> dict:
        if not self._state_path.exists():
            state = {"version": 1, "id": uuid.uuid4().hex, "peers": {}, "devices": {}, "terminal": {}, "outgoing": [], "paused_incoming": {}, "incoming": {}}
            self._atomic_save(state)
            return state
        try:
            if self._state_path.stat().st_size > 24 * 1024 * 1024:
                raise ValueError("State is too large")
            state = _object(self._state_path.read_bytes())
            _identifier(state["id"])
            if state["version"] != 1 or not isinstance(state["peers"], dict) or len(state["peers"]) > MAX_PEERS:
                raise ValueError("Invalid trust store")
            for peer_id, peer in state["peers"].items():
                _identifier(peer_id)
                if len(bytes.fromhex(peer["key"])) != 32:
                    raise ValueError("Invalid peer key")
                _label(peer["name"])
                if "drive_access" in peer and type(peer["drive_access"]) is not bool:
                    raise ValueError("Invalid Drive access permission")
            devices = state.setdefault("devices", {})
            if not isinstance(devices, dict) or len(devices) > MAX_DEVICES:
                raise ValueError("Invalid relay device list")
            for peer_id, device in devices.items():
                _identifier(peer_id)
                if not isinstance(device, dict):
                    raise ValueError("Invalid relay device")
                _label(device["name"])
                _label(device["platform"])
                if type(device.get("drive_access", False)) is not bool or type(device.get("blocked", False)) is not bool:
                    raise ValueError("Invalid relay device permission")
            if not isinstance(state["terminal"], dict) or len(state["terminal"]) > 10000:
                raise ValueError("Invalid transfer history")
            for key, terminal in state["terminal"].items():
                _identifier(key)
                _identifier(terminal["peer_id"])
                if terminal["state"] not in {"Completed", "Cancelled", "Finishing"}:
                    raise ValueError("Invalid terminal state")
                if "hidden" in terminal and type(terminal["hidden"]) is not bool:
                    raise ValueError("Invalid hidden transfer history")
                history = terminal.get("history")
                if history is not None:
                    if not isinstance(history, dict) or not isinstance(history.get("name"), str) or not 1 <= len(history["name"]) <= 255:
                        raise ValueError("Invalid transfer history name")
                    if not isinstance(history.get("peer_name"), str) or not 1 <= len(history["peer_name"]) <= 128:
                        raise ValueError("Invalid transfer history peer")
                    if type(history.get("outgoing")) is not bool or type(history.get("total")) is not int or type(history.get("done")) is not int:
                        raise ValueError("Invalid transfer history progress")
                    if not 0 <= history["done"] <= history["total"]:
                        raise ValueError("Invalid transfer history progress")
                    if "kind" in history and history["kind"] not in {"file", "directory"}:
                        raise ValueError("Invalid transfer history type")
            paused = state.setdefault("paused_incoming", {})
            if not isinstance(paused, dict) or len(paused) > MAX_INCOMING:
                raise ValueError("Invalid paused incoming queue")
            for transfer_id, peer_id in paused.items():
                _identifier(transfer_id)
                _identifier(peer_id)
            incoming = state.setdefault("incoming", dict(paused))
            if not isinstance(incoming, dict) or len(incoming) > MAX_INCOMING:
                raise ValueError("Invalid incoming transfer registry")
            for transfer_id, peer_id in incoming.items():
                _identifier(transfer_id)
                _identifier(peer_id)
            if not isinstance(state["outgoing"], list) or len(state["outgoing"]) > MAX_QUEUE:
                raise ValueError("Invalid transfer queue")
            for item in state["outgoing"]:
                _identifier(item["id"])
                _identifier(item["peer_id"])
                if not isinstance(item["path"], str) or not Path(item["path"]).is_absolute() or not isinstance(item["paused"], bool):
                    raise ValueError("Invalid queued source")
                if not isinstance(item["name"], str) or not 1 <= len(item["name"]) <= 255 or item.get("state", "Queued") not in {"Queued", "Failed", "Paused"}:
                    raise ValueError("Invalid queued transfer")
                if item.get("kind", "file") not in {"file", "directory"}:
                    raise ValueError("Invalid queued transfer type")
                if type(item.get("total", 0)) is not int or item.get("total", 0) < 0 or not isinstance(item.get("error", ""), str):
                    raise ValueError("Invalid queued progress")
                if item.get("manifest") is not None:
                    wire_manifest(item["manifest"])
            return state
        except (ValueError, TypeError, KeyError, OSError) as exc:
            raise ValueError("Network identity/trust/queue file is invalid; restore it from backup, do not reset it silently") from exc

    def _atomic_save(self, state: dict) -> None:
        fd, temporary = tempfile.mkstemp(prefix=".network-", dir=self.data_dir)
        try:
            with os.fdopen(fd, "wb") as stream:
                if os.name == "posix":
                    os.fchmod(stream.fileno(), 0o600)
                stream.write(_json(state))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._state_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _save(self) -> None:
        for transfer_id in tuple(self._state["incoming"]):
            if self._state["terminal"].get(transfer_id, {}).get("state") in {"Completed", "Cancelled"}:
                self._state["incoming"].pop(transfer_id)
                self._state["paused_incoming"].pop(transfer_id, None)
        for item in self.transfers.values():
            if item.path is None:
                if item.manual_paused and item.id not in self._state["terminal"]:
                    self._state["paused_incoming"][item.id] = item.peer_id
                else:
                    self._state["paused_incoming"].pop(item.id, None)
        self._state["outgoing"] = [
            {"id": item.id, "peer_id": item.peer_id, "name": item.name, "path": str(item.path),
             "manifest": item.expected, "total": item.total, "paused": item.manual_paused, "kind": item.kind,
             "state": "Failed" if item.state == "Failed" else "Queued", "error": item.error}
            for item in self.transfers.values()
            if item.path is not None and item.state not in {"Completed", "Cancelled"}
        ]
        self._atomic_save(self._state)

    @property
    def trusted(self) -> set[str]:
        return set(self._state["peers"])

    @property
    def peers(self) -> list[dict]:
        devices = self._state["devices"]
        online = [{"id": peer_id, "name": peer["name"], "platform": peer["platform"],
                   "paired": peer_id in self.trusted, "online": True,
                   "drive_access": devices.get(peer_id, {}).get("drive_access", self._state["peers"].get(peer_id, {}).get("drive_access", False)),
                   "blocked": devices.get(peer_id, {}).get("blocked", False)}
                  for peer_id, peer in self._peers.items()]
        offline = [{"id": peer_id, "name": devices.get(peer_id, peer).get("name", peer_id),
                    "platform": devices.get(peer_id, {}).get("platform", "Unknown"), "paired": peer_id in self.trusted,
                    "online": False, "drive_access": devices.get(peer_id, peer).get("drive_access", False),
                    "blocked": devices.get(peer_id, {}).get("blocked", False)}
                   for peer_id, peer in {**self._state["peers"], **devices}.items() if peer_id not in self._peers]
        return online + offline

    def _device_policy(self, peer_id: str) -> dict:
        peer_id = _identifier(peer_id)
        device = self._state["devices"].get(peer_id)
        if device is not None:
            return device
        peer = self._peers.get(peer_id) or self._state["peers"].get(peer_id)
        if peer is None or len(self._state["devices"]) >= MAX_DEVICES:
            raise ValueError("Select a device visible through this relay")
        device = {"name": peer["name"], "platform": peer.get("platform", "Unknown"), "drive_access": False, "blocked": False}
        self._state["devices"][peer_id] = device
        return device

    def is_blocked(self, peer_id: str) -> bool:
        return bool(self._state["devices"].get(peer_id, {}).get("blocked", False))

    def _remember_devices(self) -> None:
        changed = False
        for peer_id, peer in self._peers.items():
            device = self._state["devices"].get(peer_id)
            if device is None:
                if len(self._state["devices"]) >= MAX_DEVICES:
                    continue
                self._state["devices"][peer_id] = {"name": peer["name"], "platform": peer["platform"], "drive_access": False, "blocked": False}
                changed = True
            elif (device["name"], device["platform"]) != (peer["name"], peer["platform"]):
                device["name"], device["platform"] = peer["name"], peer["platform"]
                changed = True
        if changed:
            self._save()

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    def _emit(self, kind: str, **values) -> None:
        self.on_event({"kind": kind, **values})

    def _emit_transfer(self, transfer: _Transfer, force: bool = True, **extra) -> None:
        now = time.monotonic()
        if not force and now - transfer.last_event < 0.1:
            return
        transfer.last_event = now
        if transfer.state in {"Completed", "Cancelled"}:
            transfer.manifest = transfer.expected = transfer.receiver = None
        peer_name = self._peers.get(transfer.peer_id, {}).get("name", transfer.peer_name or transfer.peer_id)
        outgoing = transfer.path is not None or transfer.history_outgoing
        self._emit("transfer", id=transfer.id, name=transfer.name,
                   source_id=self.device_id if outgoing else transfer.peer_id,
                   source_name=self.name if outgoing else peer_name,
                   target_id=transfer.peer_id if outgoing else self.device_id,
                   target_name=peer_name if outgoing else self.name, state=transfer.state,
                   total=transfer.total, done=transfer.done, item_kind=transfer.kind,
                   speed=max(0, transfer.done - transfer.started_done) / max(0.1, now - transfer.started) if transfer.state == "Transferring" else 0,
                   error=transfer.error, **extra)
        if len(self.transfers) > 256:
            for old_id, old in tuple(self.transfers.items()):
                if len(self.transfers) <= 256:
                    break
                if old_id != transfer.id and old.state in {"Completed", "Cancelled"}:
                    del self.transfers[old_id]

    def emit_transfers(self) -> None:
        for transfer in tuple(self.transfers.values()):
            self._emit_transfer(transfer)

    async def connect(self, url: str, session: str, key: str) -> None:
        _safe_url(url)
        _credentials(session, key)
        if self._supervisor is not None:
            await self.disconnect()
        self._desired = True
        self._first = asyncio.get_running_loop().create_future()
        self._supervisor = asyncio.create_task(self._run_connections(url, session, key))
        try:
            await asyncio.wait_for(asyncio.shield(self._first), 15)
        except BaseException:
            await self.disconnect()
            raise
        self._ensure_jobs()

    async def disconnect(self) -> None:
        self._desired = False
        if self._ws is not None:
            await self._ws.close()
        if self._supervisor is not None:
            self._supervisor.cancel()
            await asyncio.gather(self._supervisor, return_exceptions=True)
            self._supervisor = None
        self._connection_lost()
        self._save()

    async def close(self) -> None:
        await self.disconnect()
        tasks = [t.task for t in self.transfers.values() if t.task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._save()

    def _connection_lost(self) -> None:
        was_connected = self.connected
        self._ws = None
        self._connected.clear()
        self._peers = {}
        for _peer, future in self._requests.values():
            if not future.done():
                future.set_exception(ConnectionError("Relay disconnected"))
        self._changed.set()
        if was_connected:
            self._emit("status", connected=False)
            self._emit("peers", peers=self.peers)

    async def _run_connections(self, url: str, session: str, key: str) -> None:
        delay = 0.5
        while self._desired:
            try:
                async with websocket_connect(url, compression=None, max_size=MAX_FRAME, max_queue=8,
                                             write_limit=65536, open_timeout=8, close_timeout=2, proxy=None) as socket:
                    challenge = _object(await asyncio.wait_for(socket.recv(), 5))
                    if challenge.get("type") != "challenge" or not isinstance(challenge.get("nonce"), str) or len(challenge["nonce"]) != 64:
                        raise ValueError("Invalid relay challenge")
                    nonce = secrets.token_hex(16)
                    hello = {"id": self.device_id, "name": self.name, "platform": self.platform, "session": session, "nonce": nonce}
                    await socket.send(_json({**hello, "proof": _auth(key, challenge["nonce"], hello)}).decode())
                    if _object(await asyncio.wait_for(socket.recv(), 5)).get("type") != "ready":
                        raise ValueError("Relay authentication failed")
                    self._ws = socket
                    self._connection_nonce, self._sequence, self._received_sequences = nonce, 0, {}
                    self._connected.set()
                    self._changed.set()
                    self._emit("status", connected=True)
                    delay = 0.5
                    async for frame in socket:
                        try:
                            await self._receive(frame)
                        except (ValueError, KeyError, TypeError, InvalidTag, OSError) as exc:
                            self._emit("log", message=f"Rejected peer message: {type(exc).__name__}")
                        except ConnectionClosed:
                            raise
                        except Exception as exc:
                            # One bad frame must never end the connection supervisor.
                            self._emit("log", message=f"Peer message failed: {type(exc).__name__}")
            except asyncio.CancelledError:
                raise
            except (OSError, ConnectionClosed, ValueError, asyncio.TimeoutError) as exc:
                if not self._first.done():
                    self._first.set_exception(ConnectionError("Could not authenticate/connect to the relay"))
                    return
                self._emit("log", message=f"Relay connection lost ({type(exc).__name__}); retrying")
            finally:
                self._connection_lost()
            if self._desired:
                await asyncio.sleep(delay)
                delay = min(delay * 2, 10)

    async def _route(self, peer_id: str, payload: bytes) -> None:
        if self._ws is None or peer_id not in self._peers:
            raise ConnectionError("Recipient is offline")
        frame = bytes.fromhex(peer_id) + payload
        if len(frame) > MAX_FRAME:
            raise ValueError("Message exceeds the frame limit")
        await self._ws.send(frame)

    async def _send_encrypted(self, peer_id: str, message: dict) -> None:
        async with self._send_lock:
            peer = self._peers.get(peer_id)
            key = self._state["peers"].get(peer_id)
            if peer is None or key is None:
                raise ConnectionError("Recipient is offline or unpaired")
            self._sequence += 1
            sequence = self._sequence.to_bytes(8, "big")
            nonce = secrets.token_bytes(12)
            aad = b"SMCB1D" + bytes.fromhex(self.device_id + peer_id + self._connection_nonce + peer["nonce"]) + sequence
            ciphertext = AESGCM(bytes.fromhex(key["key"])).encrypt(nonce, _pack(message), aad)
            await self._route(peer_id, b"D" + sequence + nonce + ciphertext)

    async def send_chat(self, peer_id: str, text: str) -> None:
        peer_id, text = _identifier(peer_id), _chat_text(text)
        if peer_id not in self.trusted:
            raise ValueError("Chat is available only for paired devices")
        await self._send_encrypted(peer_id, {"type": "chat", "text": text})
        self._emit("chat", peer_id=peer_id, name=self._peers.get(peer_id, {}).get("name", peer_id), text=text, outgoing=True)

    async def announce_drive_access(self) -> None:
        for peer_id, peer in self._state["peers"].items():
            if peer_id in self._peers:
                await self._send_encrypted(peer_id, {"type": "drive_access", "allowed": peer.get("drive_access", False)})

    async def request_drive(self, peer_id: str, operation: str, **arguments) -> dict:
        peer_id = _identifier(peer_id)
        if not isinstance(operation, str) or operation not in {"search", "delete"}:
            raise ValueError("Invalid Drive operation")
        return await self._request(peer_id, {"type": "drive", "operation": operation, "arguments": arguments})

    async def _receive(self, frame: bytes | str) -> None:
        if isinstance(frame, str):
            message = _object(frame)
            if message.get("type") != "peers" or not isinstance(message.get("peers"), list) or len(message["peers"]) > MAX_PEERS:
                raise ValueError("Invalid peer list")
            peers = {}
            for peer in message["peers"]:
                peer_id = _identifier(peer["id"])
                _identifier(peer["nonce"])
                _label(peer["name"])
                _label(peer["platform"])
                if peer_id != self.device_id:
                    peers[peer_id] = peer
            for transfer in self.transfers.values():
                if transfer.peer_id in peers and peers[transfer.peer_id]["nonce"] != self._peers.get(transfer.peer_id, {}).get("nonce"):
                    transfer.remote_paused = False
            for peer_id, future in self._requests.values():
                if not future.done() and peers.get(peer_id, {}).get("nonce") != self._peers.get(peer_id, {}).get("nonce"):
                    future.set_exception(ConnectionError("Recipient disconnected or reconnected"))
            self._peers = peers
            self._remember_devices()
            self._changed.set()
            self._emit("peers", peers=self.peers)
            if self._first is not None and not self._first.done():
                self._first.set_result(None)
            return
        if len(frame) < 46:
            raise ValueError("Short encrypted frame")
        peer_id, payload = frame[:16].hex(), frame[16:]
        if peer_id not in self._peers:
            raise ValueError("Unknown sender")
        if payload[:1] == b"P":
            await self._receive_pair(peer_id, payload)
            return
        if payload[:1] != b"D" or peer_id not in self.trusted or len(payload) < 37:
            raise ValueError("Unpaired sender")
        sequence = int.from_bytes(payload[1:9], "big")
        remote_nonce = self._peers[peer_id]["nonce"]
        replay_key = (peer_id, remote_nonce)
        if sequence <= self._received_sequences.get(replay_key, 0):
            raise ValueError("Replayed message")
        if replay_key not in self._received_sequences and len(self._received_sequences) >= 1024:
            raise ValueError("Session replay cache limit; reconnect required")
        aad = b"SMCB1D" + bytes.fromhex(peer_id + self.device_id + remote_nonce + self._connection_nonce) + payload[1:9]
        message = _unpack(AESGCM(bytes.fromhex(self._state["peers"][peer_id]["key"])).decrypt(payload[9:21], payload[21:], aad))
        self._received_sequences[replay_key] = sequence
        await self._receive_transfer(peer_id, message)

    def _expire_invites(self) -> None:
        now = time.monotonic()
        for collection in (self._invites, self._pair_outgoing, self._pair_incoming):
            for identifier in tuple(collection):
                if collection[identifier]["expires"] < now:
                    del collection[identifier]

    def create_invite(self) -> str:
        self._expire_invites()
        if len(self._invites) >= 8:
            raise ValueError("Too many pending invitations")
        invite_id, secret = uuid.uuid4().hex, secrets.token_bytes(32)
        self._invites[invite_id] = {"secret": secret, "expires": time.monotonic() + INVITE_LIFETIME}
        return f"smcb1:{self.device_id}:{invite_id}:{base64.urlsafe_b64encode(secret).decode().rstrip('=')}"

    async def _send_pair(self, peer_id: str, invite_id: str, secret: bytes, message: dict) -> None:
        nonce = secrets.token_bytes(12)
        aad = b"SMCB1P" + bytes.fromhex(self.device_id + peer_id + invite_id)
        payload = b"P" + bytes.fromhex(invite_id) + nonce + AESGCM(secret).encrypt(nonce, _json(message), aad)
        async with self._send_lock:
            await self._route(peer_id, payload)

    async def pair(self, code: str) -> str:
        self._expire_invites()
        if not isinstance(code, str) or len(code) > 200:
            raise ValueError("Invalid pairing invitation")
        try:
            version, peer_id, invite_id, encoded = code.strip().split(":")
            _identifier(peer_id)
            _identifier(invite_id)
            secret = base64.b64decode(encoded + "=", altchars=b"-_", validate=True)
            if version != "smcb1" or len(secret) != 32 or peer_id == self.device_id:
                raise ValueError("Invalid invitation")
        except (ValueError, TypeError) as exc:
            raise ValueError("Invalid pairing invitation") from exc
        if len(self._pair_outgoing) >= 16 or invite_id in self._pair_outgoing:
            raise ValueError("Pair request already pending or queue is full")
        request_id, key = uuid.uuid4().hex, secrets.token_bytes(32)
        self._pair_outgoing[invite_id] = {"secret": secret, "key": key, "peer_id": peer_id,
                                         "request": request_id, "expires": time.monotonic() + INVITE_LIFETIME}
        try:
            await self._send_pair(peer_id, invite_id, secret, {"type": "pair_request", "request": request_id,
                                  "from": self.device_id, "to": peer_id, "name": self.name, "key": key.hex()})
        except BaseException:
            self._pair_outgoing.pop(invite_id, None)
            raise
        return request_id

    async def _receive_pair(self, peer_id: str, payload: bytes) -> None:
        self._expire_invites()
        if len(payload) < 45:
            raise ValueError("Short pairing frame")
        invite_id = payload[1:17].hex()
        pending = self._invites.get(invite_id) or self._pair_outgoing.get(invite_id)
        if pending is None:
            raise ValueError("Invitation expired or already used")
        aad = b"SMCB1P" + bytes.fromhex(peer_id + self.device_id + invite_id)
        message = _object(AESGCM(pending["secret"]).decrypt(payload[17:29], payload[29:], aad))
        if message.get("from") != peer_id or message.get("to") != self.device_id:
            raise ValueError("Wrong pairing participants")
        request_id = _identifier(message.get("request"))
        if message.get("type") == "pair_request" and invite_id in self._invites:
            if len(self._pair_incoming) >= 16:
                raise ValueError("Pair approval queue is full")
            key = bytes.fromhex(message["key"])
            if len(key) != 32:
                raise ValueError("Invalid pairing key")
            name = _label(message["name"])
            del self._invites[invite_id]
            self._pair_incoming[request_id] = {**pending, "peer_id": peer_id, "invite_id": invite_id, "key": key, "name": name}
            self._emit("pair_request", request_id=request_id, peer_id=peer_id, name=name)
        elif message.get("type") == "pair_response" and invite_id in self._pair_outgoing:
            if pending["peer_id"] != peer_id or pending["request"] != request_id or not isinstance(message.get("accepted"), bool):
                raise ValueError("Unrelated pairing response")
            del self._pair_outgoing[invite_id]
            if message["accepted"]:
                self._trust(peer_id, pending["key"], self._peers[peer_id]["name"])
            else:
                self._emit("log", message=f"Pairing rejected by {self._peers[peer_id]['name']}")
        else:
            raise ValueError("Invalid pairing message")

    def _trust(self, peer_id: str, key: bytes, name: str) -> None:
        if peer_id not in self._state["peers"] and len(self.trusted) >= MAX_PEERS:
            raise ValueError("Trusted device limit reached")
        previous = self._state["peers"].get(peer_id)
        policy = self._device_policy(peer_id)
        granted = policy.get("drive_access", False)
        # Device IDs are self-declared: a new key under a trusted ID is a different device until the owner says otherwise.
        if previous is not None and previous["key"] != key.hex():
            policy["drive_access"] = False
        self._state["peers"][peer_id] = {"key": key.hex(), "name": name, "drive_access": policy.get("drive_access", False)}
        try:
            self._save()
        except BaseException:
            policy["drive_access"] = granted
            if previous is None:
                del self._state["peers"][peer_id]
            else:
                self._state["peers"][peer_id] = previous
            raise
        self._emit("paired", peer_id=peer_id, name=name)
        self._emit("peers", peers=self.peers)
        self._changed.set()

    async def approve_pair(self, request_id: str, accepted: bool) -> None:
        self._expire_invites()
        if not isinstance(accepted, bool) or request_id not in self._pair_incoming:
            raise ValueError("Pair request expired or missing")
        pending = self._pair_incoming.pop(request_id)
        if accepted:
            self._trust(pending["peer_id"], pending["key"], pending["name"])
        await self._send_pair(pending["peer_id"], pending["invite_id"], pending["secret"],
                              {"type": "pair_response", "request": request_id, "from": self.device_id,
                               "to": pending["peer_id"], "accepted": accepted})

    async def unpair(self, peer_id: str) -> None:
        _identifier(peer_id)
        for transfer in tuple(self.transfers.values()):
            if transfer.peer_id == peer_id and transfer.state not in {"Completed", "Cancelled"}:
                await self.transfer_action(transfer.id, "cancel")
        abandoned = [transfer_id for transfer_id, sender in self._state["incoming"].items() if sender == peer_id]
        for transfer_id in abandoned:
            self._record_terminal(_Transfer(transfer_id, peer_id, "Interrupted transfer"), "Cancelled", history=False)
        self._state["peers"].pop(peer_id, None)
        policy = self._state["devices"].get(peer_id)
        if policy is not None:
            policy["drive_access"] = False
            if not policy.get("blocked"):
                self._state["devices"].pop(peer_id, None)
        self._save()
        if abandoned:
            self._emit("log", message="Offline pending transfers cancelled; their recoverable partial files were retained for manual cleanup")
        self._emit("revoked", peer_id=peer_id)
        self._emit("peers", peers=self.peers)

    async def set_drive_access(self, peer_id: str, allowed: bool) -> None:
        peer_id = _identifier(peer_id)
        if type(allowed) is not bool:
            raise ValueError("Select a valid Drive permission")
        policy = self._device_policy(peer_id)
        previous = policy.get("drive_access", False)
        policy["drive_access"] = allowed
        if peer_id in self._state["peers"]:
            self._state["peers"][peer_id]["drive_access"] = allowed
        try:
            self._save()
        except BaseException:
            policy["drive_access"] = previous
            if peer_id in self._state["peers"]:
                self._state["peers"][peer_id]["drive_access"] = previous
            raise
        self._emit("drive_access", peer_id=peer_id, allowed=allowed)
        self._emit("peers", peers=self.peers)
        if peer_id in self._peers and peer_id in self.trusted:
            await self._send_encrypted(peer_id, {"type": "drive_access", "allowed": allowed})

    async def set_blocked(self, peer_id: str, blocked: bool) -> None:
        if type(blocked) is not bool:
            raise ValueError("Select a valid block setting")
        policy = self._device_policy(peer_id)
        policy["blocked"] = blocked
        if blocked:
            for transfer in tuple(self.transfers.values()):
                if transfer.peer_id == peer_id and transfer.state not in {"Completed", "Cancelled"}:
                    await self.transfer_action(transfer.id, "cancel")
        self._save()
        self._emit("peers", peers=self.peers)

    def send(self, paths: list[str], recipient_ids: list[str]) -> list[str]:
        recipients = list(dict.fromkeys(recipient_ids))
        if not paths or not recipients or any(peer not in self.trusted for peer in recipients):
            raise ValueError("Select files and paired recipients")
        pending = sum(t.path is not None and t.state not in {"Completed", "Cancelled"} for t in self.transfers.values())
        if pending + len(paths) * len(recipients) > MAX_QUEUE:
            raise ValueError(f"The queue can hold {MAX_QUEUE} unfinished transfers; delete finished or failed ones first")
        sources = [Path(path).absolute() for path in paths]
        for source in sources:
            if not source.name or not source.exists():
                raise ValueError("A selected source no longer exists")
        added = []
        for source in sources:
            for peer_id in recipients:
                transfer = _Transfer(uuid.uuid4().hex, peer_id, source.name, source, state="Preparing", kind="directory" if source.is_dir() else "file")
                self.transfers[transfer.id] = transfer
                added.append(transfer)
        try:
            self._save()
        except BaseException:
            for transfer in added:
                self.transfers.pop(transfer.id, None)
            raise
        for transfer in added:
            self._emit_transfer(transfer)
        self._ensure_jobs()
        return [transfer.id for transfer in added]

    def _ensure_jobs(self) -> None:
        for transfer in tuple(self.transfers.values()):
            if transfer.path is not None and transfer.state not in {"Completed", "Cancelled", "Failed"} and (transfer.task is None or transfer.task.done()):
                self._emit_transfer(transfer)
                transfer.task = asyncio.create_task(self._send_job(transfer))

    async def _wait_ready(self, transfer: _Transfer) -> None:
        while not transfer.cancelled:
            paused = self._paused or transfer.manual_paused or transfer.remote_paused
            ready = self.connected and transfer.peer_id in self._peers and transfer.peer_id in self.trusted
            if not paused and ready:
                return
            state = "Paused" if paused else "Queued"
            if transfer.state != state:
                transfer.state = state
                self._emit_transfer(transfer)
            self._changed.clear()
            try:
                await asyncio.wait_for(self._changed.wait(), 1)
            except asyncio.TimeoutError:
                pass
        raise asyncio.CancelledError

    async def _request(self, peer_id: str, message: dict) -> dict:
        if len(self._requests) >= 128:
            raise _Retry("Request queue full")
        request_id = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self._requests[request_id] = (peer_id, future)
        try:
            await self._send_encrypted(peer_id, {**message, "request": request_id})
            response = await asyncio.wait_for(future, REQUEST_TIMEOUT)
            if response.get("retry"):
                raise _Retry("Transfer suspended")
            if response.get("paused"):
                transfer = self.transfers.get(message.get("id"))
                if transfer is not None:
                    transfer.remote_paused = True
                raise _Retry("Peer paused")
            if not response.get("ok"):
                raise ValueError(str(response.get("error", "Transfer rejected"))[:256])
            return response
        finally:
            self._requests.pop(request_id, None)
            if not future.done():
                future.cancel()
            elif not future.cancelled():
                future.exception()

    async def _reply(self, peer_id: str, request_id: str, **values) -> None:
        await self._send_encrypted(peer_id, {"type": "reply", "request": request_id, **values})

    async def _send_job(self, transfer: _Transfer) -> None:
        try:
            if transfer.cancelled:
                return
            await self._wait_ready(transfer)
            if transfer.manifest is None:
                transfer.state = "Preparing"
                self._emit_transfer(transfer)
                async with self._semaphore:
                    manifest = await asyncio.to_thread(build_manifest, transfer.path)
                if transfer.cancelled:
                    return
                expected = wire_manifest(manifest)
                if len(_json(expected)) > MAX_MANIFEST:
                    raise ValueError("Folder metadata exceeds the 508 KiB network limit; send smaller subfolders separately")
                if transfer.expected is not None and expected != transfer.expected:
                    raise ValueError("Source changed since this transfer was queued; send it as a new transfer")
                transfer.manifest, transfer.expected = manifest, expected
                transfer.total = expected["total_size"]
                transfer.kind = expected["kind"]
                self._save()
            while not transfer.cancelled:
                await self._wait_ready(transfer)
                try:
                    async with self._semaphore:
                        if self._paused or transfer.manual_paused or transfer.remote_paused:
                            continue
                        await self._send_attempt(transfer)
                    if transfer.cancelled:
                        return
                    transfer.state = "Completed"
                    transfer.done = transfer.total
                    self._record_terminal(transfer, "Completed")
                    self._emit_transfer(transfer)
                    return
                except (_Retry, ConnectionError, ConnectionClosed, asyncio.TimeoutError):
                    if not transfer.cancelled:
                        await asyncio.sleep(0.25)
        except asyncio.CancelledError:
            return
        except (ValueError, OSError, KeyError, TypeError) as exc:
            if not transfer.cancelled:
                transfer.state, transfer.error = "Failed", str(exc)[:256]
                self._save()
                self._emit_transfer(transfer)

    def _check_sendable(self, transfer: _Transfer) -> None:
        if transfer.cancelled:
            raise asyncio.CancelledError
        if self._paused or transfer.manual_paused or transfer.remote_paused or not self.connected or transfer.peer_id not in self._peers:
            raise _Retry("Transfer suspended")

    async def _send_attempt(self, transfer: _Transfer) -> None:
        self._check_sendable(transfer)
        response = await self._request(transfer.peer_id, {"type": "offer", "id": transfer.id, "manifest": transfer.expected})
        if response.get("complete"):
            return
        offsets = response.get("offsets")
        if not isinstance(offsets, dict):
            raise ValueError("Invalid resume offsets")
        transfer.done = 0
        entries = transfer.manifest["entries"]
        for index, entry in enumerate(entries):
            if entry["kind"] != "file":
                continue
            offset = offsets.get(str(index))
            if type(offset) is not int or not 0 <= offset <= entry["size"] or (offset != entry["size"] and offset % CHUNK_SIZE):
                raise ValueError("Invalid resume offset")
            transfer.done += offset
        transfer.state, transfer.error = "Transferring", ""
        transfer.started, transfer.started_done = time.monotonic(), transfer.done
        self._emit_transfer(transfer)
        for index, entry in enumerate(entries):
            if entry["kind"] != "file":
                continue
            offset = offsets[str(index)]
            while offset < entry["size"]:
                batch = []
                try:
                    for _ in range(CHUNK_WINDOW):
                        self._check_sendable(transfer)
                        if offset >= entry["size"]:
                            break
                        data = await asyncio.to_thread(source_chunk, transfer.path, transfer.manifest, index, offset)
                        self._check_sendable(transfer)
                        task = asyncio.create_task(self._request(transfer.peer_id, {"type": "chunk", "id": transfer.id, "index": index,
                                                   "offset": offset, "data": data, "sha256": hashlib.sha256(data).hexdigest()}))
                        offset += len(data)
                        batch.append((task, offset, len(data)))
                    responses = await asyncio.gather(*(task for task, _offset, _size in batch))
                    for response, (_task, expected_offset, size) in zip(responses, batch):
                        if response.get("offset") != expected_offset:
                            raise ValueError("Invalid chunk acknowledgment")
                        transfer.done += size
                    self._emit_transfer(transfer, force=False)
                finally:
                    for task, _offset, _size in batch:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*(task for task, _offset, _size in batch), return_exceptions=True)
        self._check_sendable(transfer)
        response = await self._request(transfer.peer_id, {"type": "finish", "id": transfer.id})
        if not response.get("complete"):
            raise ValueError("Missing complete acknowledgment")

    async def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        for transfer in tuple(self.transfers.values()):
            if transfer.state not in {"Completed", "Cancelled", "Failed"}:
                transfer.state = "Paused" if self._paused or transfer.manual_paused or transfer.remote_paused else "Queued"
                self._emit_transfer(transfer)
                await self._control(transfer, "pause" if self._paused or transfer.manual_paused else "resume")
        self._changed.set()

    async def _control(self, transfer: _Transfer, action: str) -> None:
        try:
            await self._send_encrypted(transfer.peer_id, {"type": "control", "id": transfer.id, "action": action})
        except (ConnectionError, ConnectionClosed):
            pass

    async def transfer_action(self, transfer_id: str, action: str) -> None:
        transfer = self.transfers.get(transfer_id)
        if transfer is None or action not in {"pause", "resume", "cancel", "start"}:
            raise ValueError("Unknown transfer or action")
        async with transfer.io_lock:
            if transfer.state in {"Completed", "Cancelled"}:
                return
            if action == "cancel":
                transfer.cancelled, transfer.state = True, "Cancelled"
                self._record_terminal(transfer, "Cancelled")
                if transfer.path is None:
                    if transfer.receiver is not None:
                        await asyncio.to_thread(transfer.receiver.cancel)
                self._save()
            else:
                transfer.manual_paused = action == "pause"
                transfer.error = ""
                transfer.state = "Paused" if transfer.manual_paused or self._paused or transfer.remote_paused else "Queued"
                self._save()
            self._emit_transfer(transfer)
        await self._control(transfer, "cancel" if action == "cancel" else "pause" if transfer.manual_paused or self._paused else "resume")
        self._changed.set()
        if action in {"resume", "start"}:
            self._ensure_jobs()

    async def delete_transfer(self, transfer_id: str) -> None:
        transfer = self.transfers.get(transfer_id)
        if transfer is None:
            raise ValueError("Unknown transfer")
        if transfer.state not in {"Completed", "Cancelled"}:
            await self.transfer_action(transfer_id, "cancel")
        terminal = self._state["terminal"].get(transfer_id)
        if terminal is not None:
            terminal["hidden"] = True
        self.transfers.pop(transfer_id, None)
        self._save()
        self._emit("transfer_deleted", id=transfer_id, name=transfer.name)

    async def delete_transfers(self, transfer_ids: list[str]) -> None:
        """Delete many history rows with one save and one event."""
        deleted = []
        for transfer_id in dict.fromkeys(transfer_ids):
            transfer = self.transfers.get(transfer_id)
            if transfer is None:
                continue
            if transfer.state not in {"Completed", "Cancelled"}:
                await self.transfer_action(transfer_id, "cancel")
            terminal = self._state["terminal"].get(transfer_id)
            if terminal is not None:
                terminal["hidden"] = True
            self.transfers.pop(transfer_id, None)
            deleted.append(transfer_id)
        if deleted:
            self._save()
            self._emit("transfers_deleted", ids=deleted)

    def _record_terminal(self, transfer: _Transfer, state: str, history: bool = True) -> None:
        if transfer.id not in self._state["terminal"] and len(self._state["terminal"]) >= 10000:
            raise ValueError("Transfer replay history is full; archive state before accepting new transfers")
        record = {"peer_id": transfer.peer_id, "state": state}
        if history and state in {"Completed", "Cancelled"}:
            peer_name = self._peers.get(transfer.peer_id, {}).get(
                "name", self._state["peers"].get(transfer.peer_id, {}).get("name", transfer.peer_name or transfer.peer_id)
            )
            record["history"] = {
                "name": transfer.name, "peer_name": peer_name, "outgoing": transfer.path is not None,
                "total": transfer.total, "done": transfer.total if state == "Completed" else transfer.done, "kind": transfer.kind,
            }
        self._state["terminal"][transfer.id] = record
        self._save()

    async def _receive_transfer(self, peer_id: str, message: dict) -> None:
        kind = message.get("type")
        if kind == "chat":
            self._emit("chat", peer_id=peer_id, name=self._peers.get(peer_id, {}).get("name", peer_id),
                       text=_chat_text(message.get("text")), outgoing=False)
            return
        if kind == "drive_access":
            if type(message.get("allowed")) is not bool:
                raise ValueError("Invalid Drive permission")
            self._emit("drive_access", peer_id=peer_id, allowed=message["allowed"])
            return
        if kind == "drive":
            request_id = _identifier(message.get("request"))
            operation, arguments = message.get("operation"), message.get("arguments")
            if not isinstance(operation, str) or operation not in {"search", "delete"} or not isinstance(arguments, dict):
                raise ValueError("Invalid Drive request")
            if self._drive_handler is None:
                await self._reply(peer_id, request_id, ok=False, error="Google Drive is unavailable on this server")
                return
            try:
                response = await self._drive_handler(peer_id, operation, arguments)
                await self._reply(peer_id, request_id, ok=True, **response)
            except (ValueError, RuntimeError) as error:
                await self._reply(peer_id, request_id, ok=False, error=str(error)[:256])
            except Exception as error:
                # Google client/auth errors outside DriveError: answer without their details.
                await self._reply(peer_id, request_id, ok=False, error=f"Google Drive request failed ({type(error).__name__})")
            return
        if kind == "reply":
            request_id = _identifier(message.get("request"))
            waiting = self._requests.get(request_id)
            if waiting is not None and waiting[0] == peer_id and not waiting[1].done():
                waiting[1].set_result(message)
            return
        transfer_id = _identifier(message.get("id"))
        transfer = self.transfers.get(transfer_id)
        if transfer is not None and transfer.peer_id != peer_id:
            raise ValueError("Transfer belongs to another peer")
        if kind == "control":
            if transfer is None or transfer.state in {"Completed", "Cancelled"}:
                return
            action = message.get("action")
            if action == "cancel":
                async with transfer.io_lock:
                    transfer.cancelled, transfer.state = True, "Cancelled"
                    self._record_terminal(transfer, "Cancelled")
                    if transfer.path is None:
                        await asyncio.to_thread(transfer.receiver.cancel)
                    self._save()
            elif action in {"pause", "resume"}:
                transfer.remote_paused = action == "pause"
                transfer.state = "Paused" if transfer.remote_paused or transfer.manual_paused or self._paused else "Queued"
            else:
                raise ValueError("Invalid transfer control")
            self._emit_transfer(transfer)
            self._changed.set()
            if action == "resume":
                self._ensure_jobs()
            return
        request_id = _identifier(message.get("request"))
        try:
            terminal = self._state["terminal"].get(transfer_id)
            if terminal is not None:
                if terminal["peer_id"] != peer_id:
                    raise ValueError("Transfer ID belongs to another sender")
                if terminal["state"] == "Completed":
                    await self._reply(peer_id, request_id, ok=True, complete=True)
                    return
                raise ValueError("Transfer was cancelled" if terminal["state"] == "Cancelled" else "Interrupted final publication requires manual recovery; it will not be published twice")
            if kind == "offer":
                if transfer is None:
                    pending_ids = {t.id for t in self.transfers.values() if t.path is None and t.state not in {"Completed", "Cancelled"}}
                    pending_ids.update(self._state["incoming"])
                    if transfer_id not in pending_ids and len(pending_ids) >= MAX_INCOMING:
                        raise ValueError("Incoming transfer queue is full; delete failed transfers on the receiving device")
                    paused_peer = self._state["paused_incoming"].get(transfer_id)
                    previous_peer = self._state["incoming"].get(transfer_id)
                    if previous_peer is not None and previous_peer != peer_id:
                        raise ValueError("Pending transfer belongs to another sender")
                    manifest = wire_manifest(message["manifest"])
                    if len(_json(manifest)) > MAX_MANIFEST:
                        raise ValueError("Folder metadata exceeds the 508 KiB network limit")
                    self._state["incoming"][transfer_id] = peer_id
                    self._save()
                    try:
                        receiver = await asyncio.to_thread(ReceiveBundle, self.download_dir, peer_id, transfer_id, manifest)
                    except (ValueError, OSError, KeyError, TypeError):
                        if previous_peer is None:
                            self._state["incoming"].pop(transfer_id)
                            self._save()
                        raise
                    transfer = _Transfer(transfer_id, peer_id, message["manifest"]["name"], expected=message["manifest"],
                                         total=message["manifest"]["total_size"], receiver=receiver, peer_name=self._peers[peer_id]["name"],
                                         manual_paused=paused_peer is not None, kind=message["manifest"]["kind"])
                    self.transfers[transfer_id] = transfer
                elif transfer.path is not None or transfer.expected != message["manifest"]:
                    raise ValueError("Transfer manifest changed")
                if self._paused or transfer.manual_paused:
                    transfer.state = "Paused"
                    self._emit_transfer(transfer)
                    await self._reply(peer_id, request_id, ok=False, paused=True)
                    return
                offsets = await asyncio.to_thread(transfer.receiver.offsets)
                transfer.done, transfer.state = sum(offsets.values()), "Transferring"
                transfer.started, transfer.started_done = time.monotonic(), transfer.done
                self._emit_transfer(transfer)
                await self._reply(peer_id, request_id, ok=True, offsets=offsets)
                return
            if transfer is None or transfer.path is not None or transfer.receiver is None:
                raise ValueError("No accepted incoming transfer")
            async with transfer.io_lock:
                if transfer.remote_paused:
                    await self._reply(peer_id, request_id, ok=False, retry=True)
                    return
                if self._paused or transfer.manual_paused:
                    await self._reply(peer_id, request_id, ok=False, paused=True)
                    return
                if kind == "chunk":
                    data = message["data"]
                    if not isinstance(data, bytes) or not 0 < len(data) <= CHUNK_SIZE:
                        raise ValueError("Invalid chunk size")
                    offset = await asyncio.to_thread(transfer.receiver.write, message["index"], message["offset"], data, message["sha256"])
                    transfer.done += offset - message["offset"]
                    transfer.state = "Transferring"
                    self._emit_transfer(transfer, force=False)
                    await self._reply(peer_id, request_id, ok=True, offset=offset)
                elif kind == "finish":
                    self._record_terminal(transfer, "Finishing")
                    publication = asyncio.create_task(self._publish(transfer))
                    try:
                        await asyncio.shield(publication)
                    except asyncio.CancelledError:
                        # Normal Stop must finish publication AND its durable completion record.
                        await publication
                        raise
                    await self._reply(peer_id, request_id, ok=True, complete=True)
                else:
                    raise ValueError("Unknown transfer message")
        except (ValueError, OSError, KeyError, TypeError) as exc:
            if transfer is not None and transfer.state not in {"Completed", "Cancelled"}:
                transfer.state, transfer.error = "Failed", str(exc)[:256]
                self._emit_transfer(transfer)
            await self._reply(peer_id, request_id, ok=False, error=str(exc)[:256])

    async def _publish(self, transfer: _Transfer) -> None:
        path = await asyncio.to_thread(transfer.receiver.finish)
        self._record_terminal(transfer, "Completed")
        transfer.done, transfer.state = transfer.total, "Completed"
        self._emit_transfer(transfer, path=str(path))

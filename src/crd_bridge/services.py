# SMCstylus CRD Bridge – Cloudflared installer and tunnel, sign-in and file-manager integration.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import urllib.request
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit


CLOUDFLARED_VERSION = "2026.10.2"
# Published checksums: https://github.com/cloudflare/cloudflared/releases/tag/2026.10.2
CLOUDFLARED_ASSETS = {
    ("linux", "amd64"): ("cloudflared-linux-amd64", "35fbdd2beb378436c7da377d7358cea8e33f9c94a6705d1d8036bf9b0d6d8005"),
    ("linux", "arm64"): ("cloudflared-linux-arm64", "b7e55b4d9702c2ab5f8348f780bb1db044527fc555367714c78e0595750a4665"),
    ("windows", "amd64"): ("cloudflared-windows-amd64.exe", "12c7c887f8aaab779aef1dfa9b60673530a5adb88ecc55dd6df8f56e0b70f199"),
}
TUNNEL_START_TIMEOUT = 60
TUNNEL_PUBLIC_CHECK_ATTEMPTS = 90
_MAX_DOWNLOAD_BYTES = 128 * 1024 * 1024
_TUNNEL_URL = re.compile(r"https://([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.trycloudflare\.com)(?=[/\s|]|$)")
_OWNER = "smcstylus-crd-bridge/v2"
_MARKER = f"# Managed by {_OWNER}\n"
_STARTUP_NAME = "smcstylus-crd-bridge.desktop"
_STARTUP_REGISTRY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _cloudflared_asset() -> tuple[str, str]:
    system = "linux" if sys.platform.startswith("linux") else "windows" if sys.platform == "win32" else sys.platform
    machine = platform.machine().lower()
    architecture = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
    try:
        return CLOUDFLARED_ASSETS[system, architecture]
    except KeyError:
        raise RuntimeError(f"No verified Cloudflared {CLOUDFLARED_VERSION} asset for {system}/{machine}.") from None


def set_start_at_login(enabled: bool, executable: list[str]) -> None:
    """Install only this user's optional launch entry; no administrator access."""
    if type(enabled) is not bool or not executable or not all(isinstance(part, str) and part for part in executable):
        raise ValueError("Invalid startup command.")
    if sys.platform == "win32":
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _STARTUP_REGISTRY) as key:
            if enabled:
                winreg.SetValueEx(key, "SMCstylus CRD Bridge", 0, winreg.REG_SZ, subprocess.list2cmdline(executable))
            else:
                try:
                    winreg.DeleteValue(key, "SMCstylus CRD Bridge")
                except FileNotFoundError:
                    pass
        return
    path = Path.home() / ".config" / "autostart" / _STARTUP_NAME
    if not enabled:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    command = shlex.join(executable)
    payload = (
        "[Desktop Entry]\nType=Application\nName=SMCstylus CRD Bridge\n"
        f"Exec={command}\nX-GNOME-Autostart-enabled=true\n"
    )
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{_STARTUP_NAME}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            if os.name == "posix":
                os.fchmod(stream.fileno(), 0o600)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _validate_origin(local_url: str) -> None:
    try:
        url = urlsplit(local_url)
        loopback = url.hostname == "localhost" or ipaddress.ip_address(url.hostname or "").is_loopback
        valid = (
            loopback and url.scheme in {"http", "https"} and url.port is not None and 1 <= url.port <= 65535
            and url.username is None and url.password is None and url.path in {"", "/"}
            and not url.query and not url.fragment and not any(character.isspace() for character in local_url)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Tunnel origin must be an http(s) loopback URL with an explicit port.")


def _latest_tunnel_url(log_path: Path) -> str:
    """Return Cloudflared's latest quick-tunnel URL without trusting unbounded logs."""
    try:
        log = log_path.read_bytes()[-1024 * 1024:].decode("utf-8", errors="replace")
    except OSError:
        return ""
    matches = _TUNNEL_URL.findall(log)
    return "wss://" + matches[-1] if matches else ""


class Cloudflared:
    def __init__(self, data_dir: Path, on_event: Callable[[dict], None]) -> None:
        suffix = ".exe" if sys.platform == "win32" else ""
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "bin" / f"cloudflared-{CLOUDFLARED_VERSION}{suffix}"
        self._log_path = self.data_dir / "cloudflared-tunnel.log"
        self._state_path = self.data_dir / "tunnel.json"
        self.on_event = on_event
        self._process = None
        self._reader: asyncio.Task | None = None
        self._ready: asyncio.Future | None = None
        self._origin = ""
        self._url = ""
        self._external_pid = 0
        self._stopping = False
        self._lock = asyncio.Lock()
        self._restore()

    @property
    def available(self) -> bool:
        return self.path.is_file() and (sys.platform == "win32" or os.access(self.path, os.X_OK))

    @property
    def url(self) -> str:
        return self._url

    async def ensure_public_endpoint(self) -> bool:
        """Keep a retained URL only when it reaches this relay's challenge."""
        if not self._url:
            return False
        for attempt in range(TUNNEL_PUBLIC_CHECK_ATTEMPTS):
            if await self._public_relay_challenge():
                return True
            if attempt + 1 < TUNNEL_PUBLIC_CHECK_ATTEMPTS:
                if attempt == 0:
                    self.on_event({"kind": "log", "message": "Waiting for the public Quick Tunnel DNS to become reachable (up to 90 seconds)."})
                await asyncio.sleep(1)
        await self.stop()
        self.on_event({"kind": "log", "message": "Public tunnel check failed; Build relay / tunnel is available."})
        return False

    async def _public_relay_challenge(self) -> bool:
        try:
            from websockets.asyncio.client import connect

            async with connect(self._url, compression=None, max_size=2048, max_queue=1,
                               open_timeout=5, close_timeout=2, proxy=None) as socket:
                challenge = json.loads(await asyncio.wait_for(socket.recv(), 5))
            healthy = (
                isinstance(challenge, dict) and challenge.get("type") == "challenge"
                and isinstance(challenge.get("nonce"), str) and len(challenge["nonce"]) == 64
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            return False
        return healthy

    def _restore(self) -> None:
        try:
            saved = json.loads(self._state_path.read_text(encoding="utf-8"))
            pid, url, origin = saved["pid"], saved["url"], saved["origin"]
            if type(pid) is not int or not isinstance(url, str) or not _TUNNEL_URL.fullmatch(url.replace("wss://", "https://", 1)):
                raise ValueError
            _validate_origin(origin)
            if not self._owned_process(pid):
                raise ValueError
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            self._forget_saved_tunnel()
            return
        # Quick Tunnel URLs change on a new Cloudflared process; its own log is
        # the authoritative record for the still-owned retained process.
        current_url = _latest_tunnel_url(self._log_path)
        if current_url:
            url = current_url
        self._external_pid, self._url, self._origin = pid, url, origin
        if url != saved["url"]:
            self._save_tunnel(pid)

    def _owned_process(self, pid: int) -> bool:
        if pid <= 0:
            return False
        try:
            if sys.platform.startswith("linux"):
                command = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", errors="ignore")
            elif sys.platform == "win32":
                result = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", f"(Get-CimInstance Win32_Process -Filter 'ProcessId = {pid}').CommandLine"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, text=True,
                )
                command = result.stdout if result.returncode == 0 else ""
            else:
                result = subprocess.run(["ps", "-p", str(pid), "-o", "command="], stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, text=True)
                command = result.stdout if result.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            return False
        return str(self.path) in command and str(self._log_path) in command

    def _save_tunnel(self, pid: int) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor, temporary_name = tempfile.mkstemp(prefix=".tunnel-", suffix=".tmp", dir=self.data_dir)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                if os.name == "posix":
                    os.fchmod(stream.fileno(), 0o600)
                json.dump({"pid": pid, "url": self._url, "origin": self._origin}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._state_path)
        finally:
            temporary.unlink(missing_ok=True)

    def _forget_saved_tunnel(self) -> None:
        try:
            self._state_path.unlink(missing_ok=True)
        except OSError:
            pass

    async def install(self) -> Path:
        async with self._lock:
            if self._process and self._process.returncode is None or self._external_pid:
                raise RuntimeError("Stop the owned tunnel before installing Cloudflared.")
            asset, digest = _cloudflared_asset()
            await asyncio.to_thread(self._download, asset, digest)
        self.on_event({"kind": "log", "message": f"Cloudflared {CLOUDFLARED_VERSION} installed and SHA-256 verified."})
        return self.path

    def _download(self, asset: str, expected_digest: str) -> None:
        url = f"https://github.com/cloudflare/cloudflared/releases/download/{CLOUDFLARED_VERSION}/{asset}"
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor, name = tempfile.mkstemp(prefix=".cloudflared-", dir=self.path.parent)
        temporary = Path(name)
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "SMCstylus-CRD-Bridge"})
            with os.fdopen(descriptor, "wb") as stream, urllib.request.urlopen(request, timeout=30) as response:
                if urlsplit(response.geturl()).scheme != "https":
                    raise RuntimeError("Cloudflared download did not use HTTPS.")
                digest = hashlib.sha256()
                size = 0
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    if size > _MAX_DOWNLOAD_BYTES:
                        raise RuntimeError("Cloudflared download exceeded its size limit.")
                    stream.write(chunk)
                    digest.update(chunk)
                if size == 0 or digest.hexdigest() != expected_digest:
                    raise RuntimeError("Cloudflared SHA-256 verification failed; existing installation was kept.")
                stream.flush()
                os.fsync(stream.fileno())
            temporary.chmod(0o700)
            os.replace(temporary, self.path)
        except OSError:
            raise RuntimeError("Could not download or install Cloudflared; check network access and local permissions.") from None
        finally:
            temporary.unlink(missing_ok=True)

    async def start(self, local_url: str) -> str:
        _validate_origin(local_url)
        async with self._lock:
            if not self.available:
                raise RuntimeError("Install Cloudflared before building a tunnel.")
            if self._external_pid:
                if self._origin != local_url:
                    raise RuntimeError("Stop the existing tunnel before changing its origin.")
                return self._url
            if self._process and self._process.returncode is None:
                if self._origin != local_url:
                    raise RuntimeError("Stop the existing tunnel before changing its origin.")
                ready = self._ready
            else:
                # Own only this process; disabling updates avoids unverified replacement binaries.
                options = {"creationflags": 0x08000000} if sys.platform == "win32" else {"start_new_session": True}
                environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("TUNNEL_")}
                try:
                    log_position = self._log_path.stat().st_size
                except OSError:
                    log_position = 0
                # No console pipe: Cloudflared dies with SIGPIPE on its next log line
                # once a pipe reader exits, which would kill a retained tunnel.
                process = await asyncio.create_subprocess_exec(
                    str(self.path), "tunnel", "--no-autoupdate", "--url", local_url,
                    "--config", "", "--loglevel", "info", "--output", "json",
                    "--logfile", str(self._log_path),
                    "--metrics", "127.0.0.1:0", "--management-diagnostics=false",
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL, env=environment, **options,
                )
                self._process, self._origin, self._url = process, local_url, ""
                self._stopping = False
                ready = self._ready = asyncio.get_running_loop().create_future()
                self._reader = asyncio.create_task(self._read_output(process, ready, log_position))
        try:
            return await asyncio.wait_for(asyncio.shield(ready), TUNNEL_START_TIMEOUT)
        except TimeoutError:
            await self.stop()
            raise RuntimeError("Cloudflared did not establish a tunnel within 60 seconds.") from None
        except asyncio.CancelledError:
            await self.stop()
            raise
        except Exception:
            await self.stop()
            raise

    def _log_chunk(self, position: int) -> tuple[bytes, int]:
        try:
            with self._log_path.open("rb") as stream:
                if stream.seek(0, os.SEEK_END) < position:
                    position = 0
                stream.seek(position)
                data = stream.read(1024 * 1024)
        except OSError:
            return b"", position
        return data, position + len(data)

    async def _read_output(self, process, ready: asyncio.Future, position: int) -> None:
        """Follow this process's records in Cloudflared's own log file until it exits."""
        pending = b""
        public_url = ""
        registered = False
        last_message = ""
        messages = 0
        exited = asyncio.ensure_future(process.wait())
        try:
            while True:
                await asyncio.wait((exited,), timeout=.1)
                chunk, position = await asyncio.to_thread(self._log_chunk, position)
                pending += chunk
                lines = pending.split(b"\n")
                pending = lines.pop()[-8192:]
                for raw in lines:
                    line = raw[:8192].decode("utf-8", errors="replace")
                    error_level = " ERR " in line
                    try:
                        entry = json.loads(line)
                        if isinstance(entry, dict):
                            error_level = entry.get("level") == "error"
                            line = str(entry.get("message", ""))
                    except ValueError:
                        pass
                    match = _TUNNEL_URL.search(line)
                    if match:
                        public_url = "wss://" + match.group(1)
                    message = ""
                    if "Registered tunnel connection" in line:
                        registered = True
                        message = "Tunnel connected to Cloudflare."
                    elif "Retrying connection" in line or "failed to accept QUIC stream" in line:
                        message = "Tunnel connection interrupted; Cloudflared is reconnecting."
                    elif "Unable to reach the origin service" in line:
                        message = "Tunnel cannot reach the local relay."
                    elif error_level:
                        message = "Cloudflared reported an error; check the relay and network connection."
                    if message and not self._stopping and message != last_message and messages < 100:
                        self.on_event({"kind": "log", "message": message})
                        last_message, messages = message, messages + 1
                    if public_url and registered and not ready.done():
                        self._url = public_url
                        # Record it now, not only on Exit, so a crashed app finds it again.
                        self._save_tunnel(process.pid)
                        ready.set_result(public_url)
                        self.on_event({"kind": "tunnel", "url": public_url})
                if exited.done():
                    break
            if not ready.done():
                ready.set_exception(RuntimeError(f"Cloudflared exited before the tunnel became ready (exit code {exited.result()})."))
        except asyncio.CancelledError:
            raise
        except Exception:
            if not ready.done():
                ready.set_exception(RuntimeError("Could not read Cloudflared tunnel status."))
        finally:
            exited.cancel()
            if self._process is process:
                was_ready = bool(self._url)
                self._url = ""
                self._forget_saved_tunnel()
                self.on_event({"kind": "tunnel", "url": ""})
                self.on_event({"kind": "log", "message": (
                    "Cloudflared stopped; its previous public URL is no longer available." if was_ready
                    else "Cloudflared stopped before a public tunnel became ready."
                )})

    async def detach(self) -> None:
        async with self._lock:
            process, reader = self._process, self._reader
            if process is None or process.returncode is not None or not self._url or not getattr(process, "pid", None):
                return
            self._save_tunnel(process.pid)
            self._external_pid = process.pid
            self._process = self._reader = self._ready = None
        if reader:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        self.on_event({"kind": "log", "message": "Tunnel kept running after exit; use Destroy relay / tunnel to stop it."})

    async def stop(self) -> None:
        async with self._lock:
            process, reader, ready, external_pid = self._process, self._reader, self._ready, self._external_pid
            if process is None:
                self._external_pid = 0
                self._origin = self._url = ""
                self._forget_saved_tunnel()
                if external_pid and self._owned_process(external_pid):
                    try:
                        os.kill(external_pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                if external_pid:
                    self.on_event({"kind": "tunnel", "url": ""})
                return
            self._process = self._reader = self._ready = None
            self._external_pid = 0
            self._origin = self._url = ""
            self._stopping = True
            self._forget_saved_tunnel()
            if ready and not ready.done():
                ready.cancel()
            try:
                if process.returncode is None:
                    try:
                        process.terminate()
                    except ProcessLookupError:
                        pass
                    try:
                        await asyncio.wait_for(process.wait(), 5)
                    except TimeoutError:
                        try:
                            process.kill()
                        except ProcessLookupError:
                            pass
                        await asyncio.wait_for(process.wait(), 5)
            finally:
                if reader:
                    try:
                        await asyncio.wait_for(asyncio.shield(reader), 1)
                    except TimeoutError:
                        reader.cancel()
                    await asyncio.gather(reader, return_exceptions=True)
                self.on_event({"kind": "tunnel", "url": ""})


def _desktop_argument(value: str) -> str:
    quoted = "".join("\\" + character if character in '\\"$`' else character for character in value)
    return '"' + quoted.replace("\\", "\\\\").replace("%", "%%") + '"'


def _owned_file(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with path.open(encoding="utf-8") as stream:
            return _MARKER in stream.read(512)
    except (OSError, UnicodeError):
        return False


def _write_action(path: Path, content: str) -> None:
    if (path.exists() or path.is_symlink()) and not _owned_file(path):
        raise FileExistsError("An unrelated action already uses the integration path.")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=".smcstylus-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(content)
        temporary.chmod(0o700)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def set_context_menu(enabled: bool, executable: list[str]) -> tuple[str, ...]:
    """Register local-file/folder actions; PCManFM-Qt needs a manual restart."""
    if not executable or any(not isinstance(argument, str) or not argument or any(character in argument for character in "\x00\r\n") for argument in executable):
        raise ValueError("Context-menu command must contain nonempty arguments without control characters.")
    if sys.platform == "win32":
        return _windows_context_menu(enabled, executable)
    if not sys.platform.startswith("linux"):
        raise RuntimeError("Context-menu integration supports Windows Explorer, Dolphin, Nautilus and PCManFM-Qt.")
    xdg = Path(os.environ.get("XDG_DATA_HOME", ""))
    data = xdg if xdg.is_absolute() else Path.home() / ".local" / "share"
    dolphin = data / "kio" / "servicemenus" / "smcstylus-crd-bridge-v2.desktop"
    nautilus = data / "nautilus" / "scripts" / "Send with SMCstylus CRD Bridge"
    pcmanfm = data / "file-manager" / "actions" / "smcstylus-crd-bridge-v2.desktop"
    if not enabled:
        removed = []
        for name, path in (("Dolphin", dolphin), ("Nautilus", nautilus), ("PCManFM-Qt", pcmanfm)):
            if _owned_file(path):
                path.unlink()
                removed.append(name)
        return tuple(removed)
    command = executable + ["--upload"]
    actions = []
    if shutil.which("dolphin"):
        actions.append(("Dolphin", dolphin, _MARKER + "[Desktop Entry]\nType=Service\nMimeType=all/allfiles;inode/directory;\nActions=send;\nX-KDE-Protocols=file\n\n[Desktop Action send]\nName=Send to SMCstylus CRD Bridge\nIcon=folder-send\nExec=" + " ".join(map(_desktop_argument, command)) + " %F\n"))
    if shutil.which("nautilus"):
        actions.append(("Nautilus", nautilus, "#!/bin/sh\n" + _MARKER + "exec " + shlex.join(command) + ' "$@"\n'))
    if shutil.which("pcmanfm-qt"):
        actions.append(("PCManFM-Qt", pcmanfm, _MARKER + "[Desktop Entry]\nType=Action\nName=Send to SMCstylus CRD Bridge\nIcon=folder-send\nProfiles=send;\n\n[X-Action-Profile send]\nName=Send files and folders\nMimeTypes=all/all;\nSchemes=file;\nSelectionCount=>0\nExec=" + " ".join(map(_desktop_argument, command)) + " %F\n"))
    if not actions:
        raise RuntimeError("No supported file manager found. Linux context menus support Dolphin, Nautilus and PCManFM-Qt.")
    for _, path, _ in actions:
        if (path.exists() or path.is_symlink()) and not _owned_file(path):
            raise FileExistsError("An unrelated action already uses the integration path.")
    for _, path, content in actions:
        _write_action(path, content)
    return tuple(name for name, _, _ in actions)


def remove_legacy_context_menu() -> tuple[str, ...]:
    """Remove only the known v1 CRD Bridge actions, leaving user actions intact."""
    if sys.platform == "win32":
        return _remove_legacy_windows_context_menu()
    if not sys.platform.startswith("linux"):
        raise RuntimeError("Context-menu integration supports Windows Explorer, Dolphin, Nautilus and PCManFM-Qt.")
    xdg = Path(os.environ.get("XDG_DATA_HOME", ""))
    data = xdg if xdg.is_absolute() else Path.home() / ".local" / "share"
    legacy = (
        ("Dolphin", data / "kio" / "servicemenus" / "smcstylus-crd-bridge.desktop"),
        ("Dolphin", data / "kservices5" / "ServiceMenus" / "smcstylus-crd-bridge.desktop"),
        ("Nautilus", data / "nautilus" / "scripts" / "Send to SMCstylus CRD Bridge"),
        ("PCManFM-Qt", data / "file-manager" / "actions" / "smcstylus-crd-bridge.desktop"),
    )
    removed = []
    for manager, path in legacy:
        try:
            content = path.resolve().read_text(encoding="utf-8", errors="ignore") if path.is_symlink() else path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        content = content.lower()
        if "crdbridge" not in content and "sendtosmcstylus" not in content:
            continue
        path.unlink()
        if manager not in removed:
            removed.append(manager)
    return tuple(removed)


def _remove_legacy_windows_context_menu() -> tuple[str, ...]:
    import winreg

    root = r"Software\Classes\*\shell\SendToSMCstylusCRDBridge"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, root + r"\command") as key:
            command = winreg.QueryValueEx(key, "")[0]
    except FileNotFoundError:
        return ()
    if not isinstance(command, str) or "crdbridge" not in command.lower():
        return ()
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, root + r"\command")
    except FileNotFoundError:
        pass
    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, root)
    return ("Explorer",)


def _windows_context_menu(enabled: bool, executable: list[str]) -> tuple[str, ...]:
    import winreg

    if any("%" in argument for argument in executable):
        raise ValueError("Explorer executable arguments cannot contain percent placeholders.")
    roots = [rf"Software\Classes\{kind}\shell\SMCstylusCRDBridge2" for kind in ("*", "Directory")]
    owned = []
    for root in roots:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, root) as key:
                try:
                    marker = winreg.QueryValueEx(key, "SMCstylusOwner")[0]
                except FileNotFoundError:
                    marker = None
                if marker != _OWNER:
                    if enabled:
                        raise FileExistsError("An unrelated Explorer action already uses the integration key.")
                    continue
                owned.append(root)
        except FileNotFoundError:
            pass
    if not enabled:
        for root in owned:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, root + r"\command")
            except FileNotFoundError:
                pass
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, root)
        return ("Explorer",) if owned else ()
    command = subprocess.list2cmdline(executable + ["--upload"]) + ' "%1"'
    for root in roots:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, root) as key:
            winreg.SetValueEx(key, "SMCstylusOwner", 0, winreg.REG_SZ, _OWNER)
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "Send to SMCstylus CRD Bridge")
            winreg.SetValueEx(key, "MultiSelectModel", 0, winreg.REG_SZ, "Document")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, root + r"\command") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)
    return ("Explorer",)

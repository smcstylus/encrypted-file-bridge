# SMCstylus CRD Bridge – connection settings: validation and atomic, owner-only saving.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

import ipaddress
import json
import os
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from urllib.parse import urlsplit


THEME_IDS = ("dark_matte", "dark", "blue", "blue_light")


@dataclass
class BridgeSettings:
    device_name: str
    is_server: bool = True
    relay_url: str = ""
    listen_ip: str = "127.0.0.1"
    relay_port: int = 8765
    session: str = "ubuntu-home"
    pairing_key: str = field(default="", repr=False)
    download_folder: str = field(default_factory=lambda: str(Path.home() / "Downloads" / "SMCstylus CRD Bridge"))
    simultaneous_transfers: int = 3
    context_menu: bool = False
    keep_tunnel: bool = True
    start_at_login: bool = False
    theme: str = "blue"

    def validate(self) -> None:
        if not isinstance(self.theme, str) or self.theme not in THEME_IDS:
            raise ValueError("Theme must be dark_matte, dark, blue or blue_light.")
        for name, label in (
            ("device_name", "Device name"),
            ("session", "Session"),
            ("download_folder", "Download folder"),
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{label} cannot be empty.")
        for name in ("relay_url", "listen_ip", "pairing_key"):
            if not isinstance(getattr(self, name), str):
                raise ValueError(f"{name.replace('_', ' ').capitalize()} must be text.")
        for name in ("device_name", "session"):
            value = getattr(self, name)
            if len(value) > 128 or any(ord(character) < 32 for character in value):
                raise ValueError(f"{name.replace('_', ' ').capitalize()} must fit 128 characters without control characters.")
        if len(self.pairing_key) > 1024:
            raise ValueError("Relay access key must fit 1024 characters.")
        if any(type(getattr(self, name)) is not bool for name in ("is_server", "context_menu", "keep_tunnel", "start_at_login")):
            raise ValueError("Server, context-menu, tunnel and startup preferences must be true or false.")
        if type(self.relay_port) is not int or not 1 <= self.relay_port <= 65535:
            raise ValueError("Relay port must be between 1 and 65535.")
        if type(self.simultaneous_transfers) is not int or not 1 <= self.simultaneous_transfers <= 10:
            raise ValueError("Simultaneous transfers must be between 1 and 10.")
        try:
            ipaddress.ip_address(self.listen_ip)
        except ValueError:
            raise ValueError("Relay listen IP must be a numeric IPv4 or IPv6 address.") from None
        if self.relay_url:
            try:
                url = urlsplit(self.relay_url)
                port = url.port
                valid = (
                    url.scheme in {"ws", "wss"}
                    and bool(url.hostname)
                    and url.username is None
                    and url.password is None
                    and not url.fragment
                    and not any(character.isspace() for character in self.relay_url)
                    and (port is None or 1 <= port <= 65535)
                )
            except ValueError:
                valid = False
            if not valid:
                raise ValueError("Public relay URL must be a ws:// or wss:// address without embedded credentials.")


def load_settings(path: Path, default_device_name: str) -> BridgeSettings:
    defaults = BridgeSettings(device_name=default_device_name)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return defaults
        values = {item.name: data[item.name] for item in fields(BridgeSettings) if item.name in data}
        values.setdefault("device_name", default_device_name)
        if values.get("theme") not in THEME_IDS:
            values["theme"] = defaults.theme
        settings = BridgeSettings(**values)
        settings.validate()
        return settings
    except (OSError, UnicodeError, ValueError, TypeError):
        return defaults


def save_settings(path: Path, settings: BridgeSettings) -> None:
    settings.validate()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            if os.name == "posix":
                os.fchmod(stream.fileno(), 0o600)
            json.dump(asdict(settings), stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
    finally:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass

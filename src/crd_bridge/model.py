# SMCstylus CRD Bridge – devices, transfers and the demo sample data.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterable
from uuid import uuid4


@dataclass(frozen=True)
class Device:
    name: str
    platform: str
    online: bool = True
    device_id: str = ""
    paired: bool = True
    drive_access: bool = False
    blocked: bool = False


@dataclass(frozen=True)
class Transfer:
    file_name: str
    source: str
    recipients: tuple[str, ...]
    state: str = "Queued"
    progress: int = 0
    size: str = "—"
    speed: str = "—"
    eta: str = "—"
    transfer_id: str = field(default_factory=lambda: uuid4().hex)
    receiving: bool | None = None
    kind: str = "file"

    @property
    def destination_label(self) -> str:
        return ", ".join(self.recipients)


@dataclass
class BridgeState:
    device_name: str = "This device"
    is_server: bool = True
    paused: bool = False
    devices: list[Device] = field(default_factory=lambda: [
        Device("Design Laptop", "Windows 11"),
        Device("Office PC", "Windows 10"),
        Device("Ubuntu Studio", "Ubuntu 24.04"),
        Device("Workstation Ana", "Windows 11"),
        Device("Render Node 01", "Ubuntu 24.04"),
        Device("Mac Studio", "macOS 15"),
        Device("Edit Suite A", "Windows 11"),
        Device("Edit Suite B", "Windows 11"),
        Device("Render Node 02", "Ubuntu 24.04"),
        Device("Render Node 03", "Ubuntu 24.04", online=False),
        Device("Android Tablet", "Android 15", online=False),
        Device("Office Mini", "Windows 10"),
        Device("Raspberry Pi", "Raspberry Pi OS"),
        Device("QA Station", "Windows 11"),
        Device("Color Grading", "Windows 11"),
        Device("Sound Studio", "Ubuntu 24.04"),
        Device("Client Review", "Windows 11"),
        Device("Archive Node", "Ubuntu 22.04"),
        Device("Mobile Rig", "Windows 11", online=False),
        Device("Meeting Room", "Windows 10"),
    ])
    transfers: list[Transfer] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.transfers:
            return
        self.transfers = [
            Transfer("Project_Footage.zip", self.device_name, ("Design Laptop", "Office PC"), "Transferring", 68, "892 MB", "112 MB/s", "00:01:08"),
            Transfer("References.pdf", self.device_name, ("Ubuntu Studio",), "Transferring", 34, "358 MB", "89 MB/s", "00:02:16"),
            Transfer("Scene_VFX_v12.mov", "Ubuntu Studio", (self.device_name,), "Completed", 100, "4.12 GB", "96 MB/s", "Complete"),
            Transfer("Brand_Assets.zip", self.device_name, ("Workstation Ana",), "Queued", 0, "1.3 GB"),
            Transfer("Raw_Interview_04.mov", "Edit Suite A", (self.device_name,), "Transferring", 52, "6.8 GB", "124 MB/s", "00:03:41"),
            Transfer("Client_Preview_v8.mp4", self.device_name, ("Client Review",), "Completed", 100, "740 MB", "81 MB/s", "Complete"),
            Transfer("Audio_Stems.wav", self.device_name, ("Sound Studio",), "Queued", 0, "2.1 GB"),
            Transfer("Product_Photos.tif", "Workstation Ana", (self.device_name,), "Transferring", 81, "3.4 GB", "105 MB/s", "00:00:37"),
            Transfer("Broll_City.mov", "Mobile Rig", (self.device_name,), "Completed", 100, "8.2 GB", "74 MB/s", "Complete"),
            Transfer("Project_Fonts.zip", self.device_name, ("Edit Suite A", "Edit Suite B"), "Queued", 0, "84 MB"),
            Transfer("Campaign_Master.psd", self.device_name, ("Color Grading",), "Transferring", 43, "1.9 GB", "67 MB/s", "00:02:44"),
            Transfer("Storyboard_Final.pdf", "Office PC", (self.device_name,), "Completed", 100, "126 MB", "58 MB/s", "Complete"),
            Transfer("Music_Licenses.pdf", self.device_name, ("Office Mini",), "Queued", 0, "18 MB"),
            Transfer("Export_4K_ProRes.mov", "Render Node 01", (self.device_name,), "Transferring", 22, "18.7 GB", "132 MB/s", "00:09:12"),
            Transfer("Logos_Final.zip", self.device_name, ("Design Laptop",), "Completed", 100, "242 MB", "91 MB/s", "Complete"),
            Transfer("Captions_RO.srt", self.device_name, ("Client Review",), "Queued", 0, "2 MB"),
            Transfer("Color_LUTs.zip", "Color Grading", (self.device_name,), "Transferring", 76, "512 MB", "77 MB/s", "00:00:19"),
            Transfer("Delivery_Checksum.txt", self.device_name, ("Archive Node",), "Completed", 100, "4 KB", "—", "Complete"),
            Transfer("Contracts_2026.pdf", self.device_name, ("QA Station",), "Queued", 0, "48 MB"),
            Transfer("Thumbnails_Web.zip", self.device_name, ("Meeting Room",), "Queued", 0, "316 MB"),
        ]

    def recipients(self, selected_names: Iterable[str]) -> tuple[Device, ...]:
        selected = set(selected_names)
        return tuple(device for device in self.devices if device.name in selected and device.online)

    def queue_files(self, paths: Iterable[str], selected_names: Iterable[str]) -> list[Transfer]:
        recipients = tuple(device.name for device in self.recipients(selected_names))
        if not recipients:
            raise ValueError("Select at least one online device.")
        queued = [
            Transfer(Path(path).name, self.device_name, recipients)
            for path in paths
        ]
        self.transfers.extend(queued)
        return queued

    def visible_transfers(self, filter_name: str) -> list[Transfer]:
        if filter_name == "All transfers":
            return self.transfers
        return [transfer for transfer in self.transfers if self.effective_state(transfer) == filter_name]

    def effective_state(self, transfer: Transfer) -> str:
        return "Paused" if self.paused and transfer.state == "Transferring" else transfer.state

    def transition_transfer(self, transfer_id: str, action: str) -> Transfer:
        transitions = {
            "start": ({"Queued"}, "Transferring"),
            "pause": ({"Transferring"}, "Paused"),
            "resume": ({"Paused"}, "Transferring"),
            "cancel": ({"Queued", "Transferring", "Paused"}, "Cancelled"),
        }
        if action not in transitions:
            raise ValueError(f"Unknown transfer action: {action}.")
        if self.paused and action in {"start", "resume"}:
            raise ValueError("Resume all transfers before starting or resuming this transfer.")
        allowed_states, next_state = transitions[action]
        for index, transfer in enumerate(self.transfers):
            if transfer.transfer_id != transfer_id:
                continue
            if transfer.state not in allowed_states:
                raise ValueError(f"Cannot {action} a {transfer.state.lower()} transfer.")
            updated = replace(transfer, state=next_state, speed="—", eta="—")
            self.transfers[index] = updated
            return updated
        raise ValueError("Transfer no longer exists.")

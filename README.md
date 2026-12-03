<div align="center">

<img src="assets/icons/smcstylus-crd-bridge.png" alt="SMCstylus CRD Bridge" width="96">

# SMCstylus CRD Bridge

**A desktop app for Linux and Windows that sends files and folders between paired devices through your own relay, end-to-end encrypted.**

[![Ubuntu](https://img.shields.io/badge/Ubuntu-24.04_x86__64-e95420?logo=ubuntu&logoColor=white)](#requirements)
[![Windows](https://img.shields.io/badge/Windows-x64_portable-0078d4)](#windows-portable-exe)
[![Python](https://img.shields.io/badge/Python-3.10%2B_(built_with_3.12)-3776ab?logo=python&logoColor=white)](#requirements)
[![Qt](https://img.shields.io/badge/PySide6-6.7%2B-41cd52?logo=qt&logoColor=white)](#requirements)
[![License: GPL v3 or later](https://img.shields.io/badge/License-GPLv3%20or%20later-2ea44f)](LICENSE)

[What it does](#what-it-does) · [Requirements](#requirements) · [Install](#install) · [Features](#features) · [Security](#security)

</div>

---

<a href="media/readme/main.png"><img src="media/readme/main.png" alt="Main window with recipients, files ready to send and the transfer list" width="900"></a>

<sub>The main window in demo mode: pick paired recipients, drop files or folders, and follow every transfer; the sidebar runs the bridge, the relay and the tunnel.</sub>

## What it does

| | |
| --- | --- |
| 🔗 **Your own relay**<br>One device runs Server + Client; the others connect over the LAN or through an optional Cloudflare quick tunnel. | 🤝 **Explicit pairing**<br>One-use invitations valid for five minutes, approved on the inviting device. Trust stays until **Forget device**. |
| 🔒 **End-to-end encrypted**<br>File names, folder manifests, contents and chat are encrypted with AES-GCM between paired devices. | 📦 **Files and whole folders**<br>256 KiB chunks, SHA-256 per chunk and per file, resume after a reconnect or restart, no overwrites. |
| ⏯ **Full control**<br>Persistent queue, pause per transfer or for all, retry, cancel, delete, live speed and ETA. | 💬 **Chat and Drive**<br>Encrypted session chat between paired devices; optional Google Drive folder on the server, granted per device. |

## Requirements

- **Ubuntu 24.04 LTS, x86_64**, desktop session (X11 or Wayland). The `.deb` pulls in the few system libraries it needs (`libgl1`, `libegl1`, `libxcb1`, `libwayland-*`, `zlib1g`); Python and Qt are inside the binary.
- **Windows 10 or 11, 64-bit** for the portable `.exe` (no installer, no Python). Used daily on Windows 11 as a client.
- **To build from source:** Python 3.10 or newer (the release binaries use 3.12) and [uv](https://docs.astral.sh/uv/); uv installs PySide6 (Qt 6, 6.7 or newer), `cryptography`, `websockets` and the Google API client from `uv.lock`.
- **For Internet use (optional):** Cloudflared, which the app downloads on request and checks against a pinned SHA-256 checksum.

## Install

### Prerequisites

On a fresh Ubuntu 24.04 desktop nothing else is needed for the ready-made packages. To build from source:

```bash
sudo apt install git curl libxcb-cursor0
curl -LsSf https://astral.sh/uv/install.sh | sh     # installs uv into ~/.local/bin
```

### Install in one command

Get the files of the current version from the [Releases page](https://github.com/smcstylus/encrypted-file-bridge/releases) (`<v>` is the version, e.g. `0.1.14`), then:

```bash
sudo apt install ./smcstylus-crd-bridge_<v>_amd64.deb
```

It installs `/usr/bin/smcstylus-crd-bridge`, the menu entry, the icon and a man page (`man smcstylus-crd-bridge`). Check the downloads with `sha256sum -c SHA256SUMS --ignore-missing`.

<details>
<summary>Other ways: the <code>.tar.gz</code> archive (no root) or a source checkout</summary>

**`.tar.gz` archive**, for your user only:

```bash
tar xzf smcstylus-crd-bridge-<v>-linux-x86_64.tar.gz
cd smcstylus-crd-bridge-<v>-linux-x86_64
./install.sh                        # ./install.sh --uninstall to remove
```

It puts the binary in `~/.local/bin` and the menu entry and icons in `~/.local/share`.

**From source** (builds the one-file binary with PyInstaller, then installs it like the archive):

```bash
git clone https://github.com/smcstylus/encrypted-file-bridge.git
cd encrypted-file-bridge
./scripts/install.sh                # ./scripts/install.sh --uninstall to remove
```

To run it straight from the checkout without installing: `uv sync && uv run python -m crd_bridge`.

</details>

### First run

1. Start **SMCstylus CRD Bridge** from the applications menu (or `smcstylus-crd-bridge`). Your profile is created in `~/.config/smcstylus-crd-bridge`.
2. In **Connection settings**, set a clear **Device name** and the **Receiving folder** (default `~/Downloads/SMCstylus CRD Bridge`).
3. **On the server**, keep **Server + Client** on and press **Start bridge**. The first start creates a random relay access key. The relay listens only on `127.0.0.1:8765` until you change it.
4. **Same network:** set **Relay listen IP** to `0.0.0.0` on the server, allow the port in its firewall (the app never changes the firewall), then **Pair devices → Copy LAN access key**. On the other device turn **Server + Client** off, set the relay URL to `ws://SERVER_LAN_IP:8765`, the same session and the key, and start the bridge.
   **Different networks:** keep the loopback address, **Install Cloudflared**, then **Build relay / tunnel**.
5. **Pair devices → Generate invitation** on the server, paste the invitation on the other device (**Connect and pair**) and approve the request on the server.
6. Select online recipients, drop files or folders (or use the chooser) and press **Send**.

The **Help** button in the app has the complete guide, including the Google Drive setup.

### Update

Install the new `.deb` the same way (`sudo apt install ./smcstylus-crd-bridge_<new>_amd64.deb`), or run `./install.sh` from the new archive, or `git pull && ./scripts/install.sh` in a checkout. The profile, pairings and unfinished transfers are kept.

### Windows portable exe

Download `smcstylus-crd-bridge-<v>-windows-x64.exe` from the [Releases page](https://github.com/smcstylus/encrypted-file-bridge/releases), copy it anywhere and run it: there is nothing to install and nothing else to copy. Windows SmartScreen may warn because the file is not code-signed; check it against `SHA256SUMS` first. The profile lives in `%USERPROFILE%\.config\smcstylus-crd-bridge`. To build it yourself on Windows with 64-bit Python 3.12: `packaging\windows\build-client.cmd` (optional Start-menu shortcut: `packaging\windows\install-client.cmd`).

### Build the packages

```bash
packaging/linux/build-client.sh     # one-file binary: dist/smcstylus-crd-bridge-<v>-linux-x86_64
packaging/linux/build.sh            # .deb, .tar.gz and SHA256SUMS in dist/ (runs lintian when installed)
```

Run the tests with `uv sync && PYTHONPATH=src QT_QPA_PLATFORM=offscreen uv run python -m unittest discover -s tests`.

## Features

**Recipients and topology.** The top of the window shows this device, the relay and every paired device with its platform, online state and a checkbox. Only online, paired devices can be selected; the server can also ban a device ID.

**Sending.** Drop files and folders on the drop zone or use **click to browse** / **Choose folder…**. Items wait in **Files ready**, all ticked at first. Untick what you do not want and press **Send**: only the ticked files are sent, and they leave the list when the queue has stored them. The trash button removes the ticked files from the list. Sources are never deleted. Queue as many files as you like: they go out as many at a time as **Simultaneous transfers** allows, until all are done.

**Transfers.** Each row shows direction, name, peers, progress, speed, ETA and status, with Start/Pause, Cancel and Delete. Tick rows (or **Select all**, which follows the current filter) and use **Delete selected**; **Delete completed** clears everything already delivered. **Pause transfers** in the sidebar pauses everything without losing the per-row pauses. **Completed** means the receiver verified the data and published it, never overwriting an existing name (a suffix is added instead).

**Relay and tunnel.** **Start bridge** / **Stop bridge** connect this device; **Build relay / tunnel** and **Destroy relay / tunnel** control the relay and the optional Cloudflare quick tunnel. A quick tunnel can stay up after **Exit** (setting **Keep public tunnel running after Exit**, on by default) and is checked again at the next start.

**Chat.** **Open chat** talks to any paired online device over the same encrypted channel; messages live only in the current session and can be saved as UTF-8 text.

**Google Drive (optional, server only).** Bring your own Google OAuth "Desktop app" client with the `drive.file` scope; the server owner grants Drive access per device in **Pair devices**. The token stays in the server's profile.

**Desktop integration.** Four themes (Dark mate, Dark, Blue, Blue light — transparent where the compositor allows it), frameless resizable windows, a system tray icon (close and minimize hide to the tray; **Exit** quits), optional start at sign-in and an optional **Send to SMCstylus CRD Bridge** action in Dolphin, Nautilus, PCManFM-Qt and Windows Explorer. Only one window runs per profile; `smcstylus-crd-bridge --upload <paths>` hands files to it.

<a href="media/readme/dark-matte.png"><img src="media/readme/dark-matte.png" alt="The same window in the Dark mate theme" width="900"></a>

<sub>The Dark mate theme, chosen from the header; the choice is saved in the profile.</sub>

## Configuration

Everything is set in the app (**Connection settings**) and saved in the profile folder, `~/.config/smcstylus-crd-bridge` (`--profile <dir>` uses another one):

| File | Holds |
| --- | --- |
| `settings.json` | device name, server/client mode, relay URL, listen IP and port (default `127.0.0.1:8765`), session, **relay access key**, receiving folder, simultaneous transfers (1–10, default 3), tunnel, sign-in and file-manager options, theme |
| `network.json` | device identity, **trusted pair keys**, pending outgoing work and receipts |
| `crash.log` | a Python traceback if the app ever crashes; include it when reporting a problem |

The two JSON files are private (owner-only on Linux): back them up securely, never share a profile between two live devices and never commit it. Unfinished incoming data is kept in `.smcstylus-partials` inside the receiving folder.

Command line: `smcstylus-crd-bridge [--demo] [--profile DIR] [--upload PATH ...]`. `--demo` shows sample devices and transfers and starts no network service.

## Security

The protocol is new and tested, but it has **not had an independent security audit**. Keep the relay private until you have reviewed its deployment, and try recovery with non-critical files first.

- **Relay access:** a session plus an HMAC-SHA-256 challenge on a shared access key; the server generates a high-entropy key when none is set. Do not replace it with a guessable password. Authentication is not proof of who the user is.
- **Pairing:** a random one-use secret, valid five minutes, bound to both device IDs and approved on the inviting device. Check the name and ID through a channel you trust. An invitation with connection details also contains the relay access key: share it privately. Forgetting a device does not rotate the relay key; change it on the remaining devices if relay access must be revoked too.
- **Encryption:** AES-GCM from the `cryptography` library, with peers, connection nonces and sequence numbers in the associated data; replayed or out-of-order frames are rejected. The relay still sees device IDs, names, platforms, timing and sizes. Pair keys are stored in the profile, not forward-secret and not hardware-protected; a compromised endpoint defeats the encryption.
- **Transport:** public relay URLs must use `wss://`; plain `ws://` is accepted only for loopback, private or link-local addresses. There is no NAT traversal, discovery service or swarm.
- **Files:** paths, reserved Windows names, case collisions, sizes, offsets and hashes are validated; links, junctions and special files are refused. Received files are never executed. Limits bound messages, devices and queues, but they are not a disk quota: watch the free space of the receiving folder.
- **Cloudflared:** the optional installer downloads the pinned official release over HTTPS and checks its SHA-256 before use; no root needed, no auto-update. Quick tunnels are temporary, development-oriented endpoints.
- **Integrations** are opt-in and per user; file names are passed as arguments, never through a shell.

### Known limitations

- Windows 11 is used daily as a client of an Ubuntu 24.04 server through a Cloudflare quick tunnel, including large files and whole folders. Running the relay (**Server + Client**) on Windows and Windows 10 are not verified yet; the automated tests run on Linux.
- Up to 128 devices per relay, a send queue of up to 10,000 unfinished transfers (finished ones do not count) and 256 incoming jobs per device, folder manifests up to 508 KiB of metadata (at most 10,000 entries and 1 TiB).
- Publication needs hard-link support on the receiving filesystem; FAT/exFAT and network filesystems are not verified.

## Uninstall

```bash
sudo apt remove smcstylus-crd-bridge            # .deb
./install.sh --uninstall                        # .tar.gz or ./scripts/install.sh --uninstall
```

Turn off **Start at sign-in** and the file-manager action in **Connection settings** first, and **Destroy relay / tunnel** if a tunnel is kept running. Uninstalling never removes the profile (`~/.config/smcstylus-crd-bridge`), received files or a downloaded Cloudflared (inside the profile); delete them by hand if you no longer need them.

## Links

- Repository: <https://github.com/smcstylus/encrypted-file-bridge>
- Changelog: [CHANGELOG.md](CHANGELOG.md)
- Issues: <https://github.com/smcstylus/encrypted-file-bridge/issues>

## License

GPL-3.0-or-later. See [LICENSE](LICENSE), and [NOTICE](NOTICE) for the parts that come from others.

© Mihai Calin Simion · [simion.mihai.calin@gmail.com](mailto:simion.mihai.calin@gmail.com) · [smcstylus.com](https://smcstylus.com) · [github.com/smcstylus](https://github.com/smcstylus)

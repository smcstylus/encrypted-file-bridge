# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.1.18] - 2026-12-09

### Changed

- Author identity and contact details (name Mihai-Călin SIMION, smcstylus@gmail.com, www.smcstylus.com); single author.

## [0.1.17] - 2026-11-25

### Fixed
- Windows: starting the app while another instance is running (for example one
  hidden in the tray, or autostarted) no longer crashes with `SystemError` from
  `os.kill`. The liveness check used `os.kill(pid, 0)`, which on Windows does
  not probe: it terminates the running instance and raises. It now uses
  `OpenProcess` / `GetExitCodeProcess`, so the second launch hands over to the
  running instance as intended, and a stale `application.lock` left by a crash
  is recognised as dead.

## [0.1.16] - 2026-11-24

### Fixed
- The tray icon no longer disappears for good on Linux when the panel restarts
  (or starts after the app at sign-in): the app registers its icon again
  whenever the panel's StatusNotifier watcher reappears. It also hides to the
  tray only while an icon is really shown; with no icon, closing the window
  quits the app instead of leaving an invisible process.

## [0.1.15] - 2026-11-23

### Fixed
- "At most 32 pending outgoing transfers are allowed" no longer stops a large
  send. Any number of files can be queued and they go out as many at a time as
  **Simultaneous transfers** allows, until all are done. Only unfinished
  transfers count (against a 10,000 ceiling that protects the saved queue);
  failed and paused transfers no longer use up slots. A device now accepts up
  to 256 incoming transfers at once.
- The Transfers list no longer freezes the window with hundreds of rows: only
  changed rows are redrawn and new rows are built in small batches.

### Added
- **Files ready**: a check box per file (all ticked at first), **Select all**
  and a trash button that removes the ticked files from the list. **Send**
  sends only the ticked files.
- **Transfers**: a check box per row, **Select all** (follows the current
  filter), **Delete selected** and **Delete completed**.

## [0.1.14] - 2026-10-27

### Fixed
- Random crashes, often while a confirmation or the Connection settings
  dialog was open: closed dialogs are now deleted right away instead of
  later, at an unpredictable moment.
- A public tunnel kept after **Exit** stayed up only until Cloudflared wrote
  its next log line; it now keeps running until **Destroy relay / tunnel**.
- After a crash, the app now finds its running tunnel again and keeps the
  same public address, instead of building a new one.
- On a server, **Connection settings** show the address of the tunnel just
  built and clear it on **Destroy relay / tunnel**.

### Added
- If the app ever crashes, a Python traceback is written to `crash.log` in
  the profile folder; include it when reporting the problem.

## [0.1.13] - 2026-10-23

First public release, under the GPL-3.0-or-later licence. Runs on Ubuntu 24.04 (x86_64) and
64-bit Windows; building from source needs Python 3.12 and uv.

### Added
- Multi-device relay with stable device IDs: one device runs Server + Client,
  the others connect as clients over the local network (`ws://`) or through an
  optional Cloudflare quick tunnel (`wss://`).
- Pairing with one-use invitations that expire after five minutes and must be
  approved on the inviting device; paired devices stay trusted until
  **Forget device**. A server can ban a device ID.
- End-to-end AES-GCM encryption of file names, folder manifests, file contents
  and chat messages between paired devices.
- File and recursive folder transfers (including empty folders) in 256 KiB
  chunks, SHA-256 checks per chunk and per file, a persistent queue, resume
  after a reconnect or restart, pause (per transfer and global), retry, cancel
  and delete, with no overwrite of existing files at the destination.
- Session-only text chat between paired online devices, with unread counters
  and export to a text file.
- Optional Google Drive access on the server (bring your own OAuth client,
  `drive.file` scope), granted per device by the server owner and revoked
  when a known device ID pairs again with a new key.
- Text coming from other devices (chat, device names, file names) is always
  shown as plain text, never interpreted as markup.
- Optional, checksum-verified Cloudflared installer and tunnel controls; a
  quick tunnel can be kept running after the app exits.
- Current-user integrations: start at sign-in and a "Send to SMCstylus CRD
  Bridge" action in Dolphin, Nautilus, PCManFM-Qt and Windows Explorer.
- Four themes (Dark mate, Dark, Blue, Blue light), frameless windows, system
  tray, in-app Help and a `--demo` mode with sample data.
- Ubuntu packages (`.deb` and `.tar.gz` with `install.sh`) and a portable
  Windows `.exe`.

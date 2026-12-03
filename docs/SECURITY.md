# Security and transfer model

This is a new, tested implementation, not a security-audited production protocol.
Keep the relay private until its deployment, access controls and updates have
been reviewed. Test recovery with noncritical files first.

## Trust boundaries

The relay requires a session and HMAC-SHA-256 challenge response using a shared
access key. The application generates a high-entropy key when the server starts
with an empty one; do not replace it with a guessable password. Duplicate live
device IDs are refused. Authentication is not proof of user identity.

File access requires separate device pairing. A random one-use invitation
secret protects a pairing exchange; the inviter explicitly approves the
request. The invite expires after five minutes and binds both device IDs and
the request. The resulting pair key is persisted locally. Verify the displayed
name and ID through a channel you trust; device names alone can be duplicated.
An invitation containing connection details also reveals the relay access key.
Revoking a device pair does not rotate that shared relay key; rotate it in all
remaining clients if access to the relay itself must also be removed.

Transfers use the installed cryptography library's
[AES-GCM primitive](https://cryptography.io/en/stable/hazmat/primitives/aead/).
Associated data binds peers, fresh connection nonces and message sequence.
Replay checks reject repeated or out-of-order frames. File names, manifests,
bytes and transfer commands are encrypted. The relay still sees device IDs,
names, platforms, routing, connection timing and traffic sizes. Persistent pair
keys are not forward-secret or hardware protected. Endpoint compromise defeats
transport encryption; received files may themselves be malicious and are never
automatically executed by the bridge.

Public relay URLs require WSS. Plain WS is limited to numeric private/loopback/
link-local addresses or localhost, with file payloads still end-to-end encrypted.
There is no automatic NAT traversal, global directory, discovery service or
swarm. Do not expose an unauthenticated reverse-proxy diagnostics endpoint.

## Filesystem and recovery

The sender builds a manifest and checks source identity/size/timestamps around
chunk reads. Files must stay unchanged during transfer. The receiver validates
relative paths, reserved Windows names, normalized case collisions, sizes,
offsets and hashes. Links/reparse points and special files are not accepted.

Chunks are binary, at most 256 KiB, with a window of eight acknowledgements.
Each partial has a journal of verified chunk hashes. Resume rechecks existing
data; unjournaled or corrupt tails are truncated. SHA-256 is checked for the
complete file before publication. An existing final file is not replaced.

The receiver persists a Finishing receipt before final publication and a
Completed receipt afterward. This prevents an ambiguous retry from creating a
second output. Normal Stop/Close waits for publication to finish. A crash or
power loss in between those records is deliberately not guessed successful:
inspect the destination and partial data before recovery. Directories are
reserved exclusively, then verified files are published without overwrites;
the entire directory is not one atomic filesystem transaction.

Cancel removes only the transfer's owned partial data. A final file already
published cannot be recalled. Pauses are cooperative: buffered chunks already
in flight can finish before the pause takes effect. Limits bound messages,
metadata, devices and queues; they are not a disk quota or enterprise abuse
protection. A trusted peer can send large valid data, up to the documented cap;
monitor available receiving space.

The profile and receiving directory must be controlled by the logged-in user.
POSIX permission checks and Windows path validation do not defend against an
attacker who already controls that account. Copy profile backups privately,
not into a shared repository. Windows ACL and filesystem behavior still need
native validation.

## Cloudflared and integration

The optional installer downloads version 2026.10.2 over HTTPS from the
[official release](https://github.com/cloudflare/cloudflared/releases/tag/2026.10.2)
and verifies its pinned SHA-256 before replacing the user-local binary. It
requires no sudo. Only that binary/process is launched or stopped, with
automatic updates disabled. Review release pins regularly; no updater exists.

[Cloudflare Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)
are temporary, development-oriented endpoints. Use a managed WSS deployment
for stable service. Installation and lifecycle are covered by controlled tests;
a Windows 11 client and an Ubuntu server use a real quick tunnel daily, but it
has not been load-tested.

File-manager integration is opt-in and current-user-only. Filenames are passed
as arguments, never interpolated into executable shell code. A second process
forwards them to a user-restricted local IPC endpoint. The receiving window
stages paths and still requires recipient selection and Send.

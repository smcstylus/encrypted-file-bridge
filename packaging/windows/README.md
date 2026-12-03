# Windows client build

On 64-bit Windows, open Command Prompt in the project root and run:

```bat
packaging\windows\build-client.cmd
```

It uses the installed 64-bit Python 3.12 launcher (`py -3.12`) to create an
isolated build environment with the tested Qt 6.8.3 runtime and produces one
portable executable:

```text
dist\smcstylus-crd-bridge-<version>-windows-x64.exe
```

Copy only that `.exe` to the Windows client and run it. It needs no installer,
Python or separate DLL folder: Windows starts it like the old client, while the
packaged Qt and crypto files are unpacked to a temporary location automatically.
The client starts in client mode after accepting a server invitation. Once
approved, pairing remains saved until **Forget device**.

Build on Windows, not Linux: PyInstaller packages each platform natively.

## Optional per-user installation

The portable executable is sufficient. To copy the matching version from
`dist\` into the current user's local application folder and create a Start menu
shortcut, run:

```bat
packaging\windows\install-client.cmd
```

It does not require administrator rights and does not create a system-wide
installer.

# Lutris development containers

Open this repository in VS Code with the Dev Containers extension, or create a
GitHub Codespace. Both configurations use the same Ubuntu image and install the
project and its dev dependency group directly from `pyproject.toml`. The virtual
environment is on the remote PATH, including VS Code's Git subprocesses, and
the repository's pre-commit hook is installed during setup.

- **Lutris** (default): Codespaces and headless development. A private virtual X
  display inside the container allows GTK tests to run without a host desktop.
- **Lutris (Linux GUI)**: choose this configuration when opening/rebuilding the
  container from a local Linux desktop with VS Code Dev Containers and a local
  Docker engine. The extension forwards the host's Wayland socket when available
  (keep the Dev Containers: Mount Wayland Socket setting enabled) and forwards
  X11 when the host has DISPLAY set. The GUI profile deliberately does not
  override either display variable with a virtual display.

In a new terminal, without activating a venv:

```sh
make check
make style
make test
```

For the Linux GUI profile, launch `./bin/lutris` from the terminal.
If troubleshooting X11 on a desktop with XWayland, try
`GDK_BACKEND=x11 ./bin/lutris` using the extension's authenticated display
forwarding. A host display and working authentication are required; do not
disable X server access control. Rebuild the container after switching desktop
sessions if the forwarded socket changed. This profile is for trusted local
development; display access is not intended for untrusted code.

To verify the hook, stage a deliberately badly formatted Python file in a
disposable checkout and attempt a commit from the terminal and VS Code Source
Control. Both should reject it. Unstage/remove the temporary file afterward.

The GUI configuration does not promise host GPU acceleration, game launching or
access to host game libraries. Those are outside the scope of this development
environment.

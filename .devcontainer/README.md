# Lutris development containers

Open this repository in VS Code with the Dev Containers extension, or create a
GitHub Codespace. All configurations use the same Ubuntu image and install the
project and its dev dependency group directly from `pyproject.toml`. The virtual
environment is on the remote PATH, including VS Code's Git subprocesses, and
the repository's pre-commit hook is installed during setup.

- **Lutris** (default): Codespaces and headless development. A private virtual X
  display inside the container allows GTK tests to run without a host desktop.
- **Lutris (Linux GUI)**: choose this configuration when opening/rebuilding the
  container from a local Linux desktop with VS Code Dev Containers and a local
  Docker engine. The extension forwards the host's Wayland socket when available
  (keep the Dev Containers: Mount Wayland Socket setting enabled). This profile
  deliberately does not override the display with a virtual X server.
- **Lutris (Linux X11)**: explicit fallback for a local X11 or XWayland session.
  Before launching VS Code on the host, ensure `DISPLAY` and `XAUTHORITY` are
  exported and the Xauthority file exists and is readable by your user. For
  example, in a terminal in your desktop session:

  ```sh
  export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"
  test -n "$DISPLAY" && test -r "$XAUTHORITY" && code .
  ```

  Select the X11 container configuration. It binds the X11 socket directory
  and the authority file read-only, enables the X11 backend and retains X
  server authentication. On Wayland, use the session's actual XWayland
  `XAUTHORITY` (which may be outside your home directory).

In a new terminal, without activating a venv:

```sh
make check
make style
make test
```

For either Linux GUI profile, launch `./bin/lutris` from the terminal.
If the tests need a session bus, use `dbus-run-session -- make test`.
A host display and working authentication are required; do not disable X
server access control. Rebuild the container after switching desktop
sessions if the forwarded socket changed. This profile is for trusted local
development; display access is not intended for untrusted code.

To verify the hook, stage a deliberately badly formatted Python file in a
disposable checkout and attempt a commit from the terminal and VS Code Source
Control. Both should reject it. Unstage/remove the temporary file afterward.

The GUI configuration does not promise host GPU acceleration, game launching or
access to host game libraries. Those are outside the scope of this development
environment.

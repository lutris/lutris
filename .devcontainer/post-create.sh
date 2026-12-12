#!/usr/bin/env bash
set -euo pipefail

# Use distro Python for the GTK, Cairo and D-Bus bindings installed by apt.
cd "$(dirname "$0")/.."
/usr/bin/python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install PyYAML lxml requests Pillow setproctitle python-magic distro evdev pypresence protobuf moddb
.venv/bin/python -m pip install 'pygobject-stubs>=2.18.0' --config-settings=config=Gtk3,Gdk3,Soup2
.venv/bin/python -m pip install --group dev
.venv/bin/python -c 'import gi, cairo, dbus; gi.require_version("Gtk", "3.0"); gi.require_version("WebKit2", "4.1")'
echo "Lutris devcontainer ready. Use .venv/bin/python"

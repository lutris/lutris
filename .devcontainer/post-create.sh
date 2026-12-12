#!/usr/bin/env bash
set -euo pipefail

# Use distro Python for the GTK, Cairo and D-Bus bindings installed by apt.
cd "$(dirname "$0")/.."
/usr/bin/python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install --upgrade pip
# Both application and developer dependencies come from pyproject.toml.
PYGOBJECT_STUB_CONFIG=Gtk3,Gdk3,Soup2 .venv/bin/python -m pip install --no-cache-dir --editable . --group dev
export PATH="$PWD/.venv/bin:$PATH"
make install-hooks
python -c 'import gi, cairo, dbus; gi.require_version("Gtk", "3.0"); gi.require_version("WebKit2", "4.1"); from gi.repository import Gtk, WebKit2'
echo "Lutris devcontainer ready. Run make check and make test."

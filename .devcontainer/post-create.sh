#!/usr/bin/env bash
set -euo pipefail

# Use distro Python for the GTK, Cairo and D-Bus bindings installed by apt.
cd "$(dirname "$0")/.."
/usr/bin/python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install --upgrade pip
# Both application and developer dependencies come from pyproject.toml.
# Enable the optional Ubisoft decoder as well, as the normal developer setup does.
.venv/bin/python -m pip install --no-cache-dir --editable '.[ubisoft]' --group dev
# The dependency group declares the stubs' version; configure their GTK 4
# namespaces explicitly, just as `make dev` does. pip's config settings on
# the project itself would not be passed down to its dependencies.
stub_requirement=$(.venv/bin/python -c 'import tomllib; print(next(dep for dep in tomllib.load(open("pyproject.toml", "rb"))["dependency-groups"]["dev"] if dep.startswith("pygobject-stubs")))')
.venv/bin/python -m pip install --force-reinstall --no-deps --no-cache-dir \
    --config-settings=config=Gtk4,Gdk4,Soup2 "$stub_requirement"
export PATH="$PWD/.venv/bin:$PATH"
make install-hooks
python -c 'import gi, cairo, dbus; gi.require_version("Gtk", "4.0"); gi.require_version("Gdk", "4.0"); gi.require_version("WebKit", "6.0"); from gi.repository import Gtk, Gdk, WebKit'
echo "Lutris devcontainer ready. Run make check and make test."

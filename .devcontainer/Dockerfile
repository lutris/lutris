FROM mcr.microsoft.com/devcontainers/base:ubuntu-24.04

# Lutris needs the GObject introspection (GI) bindings and the GTK/WebKit
# typelibs to import the `gi` module and build the C extension dependencies
# (PyGObject, pycairo, dbus-python). Install everything here so the image
# works out of the box and tests/builds run without extra setup.
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        python3-dev \
        python3-pip \
        libmagic1t64 \
        python3-gi \
        python3-dbus \
        python3-gi-cairo \
        python3-venv \
        libgirepository-2.0-dev \
        gir1.2-gtk-4.0 \
        gir1.2-webkit-6.0 \
        glib-networking \
        adwaita-icon-theme \
        librsvg2-common \
        libcairo2-dev \
        libgtk-4-dev \
        libwebkitgtk-6.0-dev \
        libgdk-pixbuf-2.0-dev \
        libdbus-1-dev \
        libdbus-glib-1-dev \
        pkg-config \
        gettext \
        dbus-x11 \
        xvfb \
        xauth \
        p7zip-full \
        cabextract \
        unzip \
        curl \
        x11-utils \
        x11-xserver-utils \
        libgl1-mesa-dri \
        mesa-utils \
        pciutils \
        xdg-utils \
        shared-mime-info \
        fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

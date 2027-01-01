import os

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")

from lutris import settings
from lutris.database import schema
from lutris.startup import init_lutris


def setup_test_environment():
    """Sets up a system to be able to run tests"""
    os.environ["LUTRIS_SKIP_INIT"] = "1"
    # The test runners get this when lutris.settings is imported, but a script that calls
    # this without one would otherwise write to the user's real database.
    settings.use_temporary_database()
    schema.syncdb()
    init_lutris()

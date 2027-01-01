"""Window used for game installers"""

# pylint: disable=too-many-lines
import os
import threading
import traceback
from gettext import gettext as _

from gi.repository import Gio, GLib, GObject, Gtk, Pango

from lutris import settings
from lutris.config import LutrisConfig
from lutris.game import Game
from lutris.gui.dialogs import (
    DirectoryDialog,
    InstallerSourceDialog,
    ModelessDialog,
    QuestionDialog,
    display_error,
)
from lutris.gui.dialogs.cache import CacheConfigurationDialog
from lutris.gui.dialogs.delegates import DialogInstallUIDelegate
from lutris.gui.download_queue import DOWNLOAD_QUEUE_COMPLETED
from lutris.gui.installer.files_box import InstallerFilesBox
from lutris.gui.installer.script_picker import InstallerPicker
from lutris.gui.widgets import NotificationSource
from lutris.gui.widgets.common import FileChooserEntry, KeyValueDropDown
from lutris.gui.widgets.log_text_view import LogTextView
from lutris.gui.widgets.navigation_stack import NavigationStack
from lutris.gui.widgets.utils import get_main_window, get_widget_children
from lutris.installer import InstallationKind, interpreter
from lutris.installer.errors import MissingGameDependencyError, ScriptingError
from lutris.installer.interpreter import ScriptInterpreter
from lutris.util import xdgshortcuts
from lutris.util.files import get_display_path
from lutris.util.jobs import AsyncCall, schedule_repeating_at_idle
from lutris.util.linux import LINUX_SYSTEM
from lutris.util.log import get_log_contents, logger
from lutris.util.steam import shortcut as steam_shortcut
from lutris.util.strings import gtk_safe, human_size
from lutris.util.system import is_removeable

INSTALLATION_FAILED = NotificationSource()
INSTALLATION_COMPLETED = NotificationSource()


class MarkupLabel(Gtk.Label):
    """Label for installer window"""

    def __init__(self, markup=None, **kwargs):
        super().__init__(label=markup, use_markup=True, wrap=True, justify=Gtk.Justification.CENTER, **kwargs)
        self.set_xalign(0.5)


def _iter_list_store(store):
    """Iterate items of a Gio.ListStore — Python-for-loop convenience, since
    the GTK 4 list-model API is index-based."""
    for i in range(store.get_n_items()):
        yield store.get_item(i)


class ExtraNode(GObject.Object):
    """One node in the extras tree — either a source (with ``children``) or a
    leaf extra (``children is None``).

    The extras UI is a two-level ``Gtk.TreeListModel``: the root holds one
    ``ExtraNode`` per source, and each source's ``children`` Gio.ListStore holds
    leaf nodes for its individual extras. The source's ``active`` mirrors
    "all children checked" and ``inconsistent`` mirrors "some but not all".
    """

    label = GObject.Property(type=str, default="")
    extra = GObject.Property(type=object)
    children = GObject.Property(type=object)
    active = GObject.Property(type=bool, default=False)
    inconsistent = GObject.Property(type=bool, default=False)


class InstallerWindow(ModelessDialog, DialogInstallUIDelegate, ScriptInterpreter.InterpreterUIDelegate):  # type:ignore[misc]
    """GUI for the install process.

    This window is divided into pages; as you go through the install each page
    is created and displayed to you. You can also go back and visit previous pages
    again. Going *forward* triggers installation work- it does not all way until the
    very end.

    Most pages are defined by a load_X_page() function that initializes the page
    when arriving at it, and which presents it. But this uses a present_X_page() page
    that shows the page (and is used alone for the 'Back' button), and this in turn
    uses a create_X_page() function to create the page the first time it is visited.
    """

    def __init__(self, installers, service=None, appid=None, installation_kind=InstallationKind.INSTALL, **kwargs):
        ModelessDialog.__init__(self, use_header_bar=True, **kwargs)
        ScriptInterpreter.InterpreterUIDelegate.__init__(self, service, appid)
        self.set_default_size(740, 460)
        self.installers = installers
        self.config = {}
        self.selected_extras = []
        self.install_in_progress = False
        self.install_complete = False
        self.interpreter = None
        self.installation_kind = installation_kind
        self.continue_handler = None
        self._progress_pulse_task = None

        shortcut_controller = Gtk.ShortcutController()
        shortcut_controller.set_scope(Gtk.ShortcutScope.LOCAL)
        shortcut_controller.add_shortcut(
            Gtk.Shortcut(
                trigger=Gtk.ShortcutTrigger.parse_string("<Alt>Left"),
                action=Gtk.CallbackAction.new(lambda w, _: self.on_back_clicked(None)),
            )
        )
        shortcut_controller.add_shortcut(
            Gtk.Shortcut(
                trigger=Gtk.ShortcutTrigger.parse_string("<Alt>Home"),
                action=Gtk.CallbackAction.new(lambda w, _: self.on_navigate_home()),
            )
        )
        self.add_controller(shortcut_controller)

        content_area = self.get_content_area()

        content_area.set_margin_top(18)
        content_area.set_margin_bottom(18)
        content_area.set_margin_end(18)
        content_area.set_margin_start(18)
        content_area.set_spacing(12)

        # Header labels
        self.status_label = MarkupLabel(visible=False)
        content_area.append(self.status_label)

        # Header bar buttons
        self.back_button = self.add_start_button(_("Back"), self.on_back_clicked)
        self.back_button.set_visible(False)

        self.cancel_button = self.add_start_button(_("Cancel"), self.on_cancel_clicked)
        self.get_header_bar().set_show_title_buttons(False)

        self.continue_button = self.add_end_button(_("_Continue"))

        # Navigation stack
        self.stack = NavigationStack(self.back_button, cancel_button=self.cancel_button)
        self.register_page_creators()
        self.stack.set_vexpand(True)
        content_area.append(self.stack)

        # Menu buttons
        menu_icon = Gtk.Image.new_from_icon_name("open-menu-symbolic")
        self.menu_button = Gtk.MenuButton(child=menu_icon)
        self.menu_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.menu_button.set_popover(Gtk.Popover(child=self.menu_box))
        self.get_header_bar().pack_end(self.menu_button)

        self.cache_button = self.add_menu_button(
            _("Configure download cache"),
            self.on_cache_clicked,
            tooltip=_("Change where Lutris downloads game installer files."),
        )
        self.cache_button.is_available = lambda: not self.interpreter or bool(self.interpreter.installer.script_files)

        self.source_button = self.add_menu_button(_("View installer source"), self.on_source_clicked)

        # Pre-create some UI bits we need to refer to in several places.
        # (We lazy allocate more of it, but these are a pain.)

        self.extras_root = Gio.ListStore.new(ExtraNode)
        # Set True while we propagate a click across sibling rows so the
        # cascading `toggled` signals don't re-enter the click handler.
        self._extras_updating = False

        self.location_entry = FileChooserEntry(
            "Select folder",
            Gtk.FileChooserAction.SELECT_FOLDER,
            warn_if_non_empty=True,
            warn_if_non_writable_parent=True,
            warn_if_ntfs=True,
        )
        self.location_entry.connect("changed", self.on_location_entry_changed)

        self.installer_files_box = InstallerFilesBox()
        self.installer_files_box.connect("files-available", self.on_files_available)
        self.installer_files_box.connect("files-ready", self.on_files_ready)

        self.log_buffer = Gtk.TextBuffer()
        self.error_details_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.error_details_buffer = Gtk.TextBuffer()
        self.error_reporter = self.load_error_page

        # And... go!
        self.load_first_page()
        self.present()

    def add_start_button(self, label, handler=None, tooltip=None, sensitive=True):
        button = Gtk.Button.new_with_mnemonic(label)
        button.set_sensitive(sensitive)
        button.set_visible(False)
        if tooltip:
            button.set_tooltip_text(tooltip)
        if handler:
            button.connect("clicked", handler)

        header_bar = self.get_header_bar()
        header_bar.pack_start(button)
        return button

    def add_end_button(self, label, handler=None, tooltip=None, sensitive=True):
        """Add a button to the action buttons box"""
        button = Gtk.Button.new_with_mnemonic(label)
        button.set_sensitive(sensitive)
        button.set_visible(False)
        if tooltip:
            button.set_tooltip_text(tooltip)
        if handler:
            button.connect("clicked", handler)

        header_bar = self.get_header_bar()
        header_bar.pack_end(button)
        return button

    def add_menu_button(self, label, handler=None, tooltip=None, sensitive=True):
        """Add a button to the menu in the header bar"""
        button = Gtk.Button(label=label)
        # `flat` is GTK's built-in equivalent of set_has_frame(False); using
        # the class instead lets popover-menu-button compose with it via CSS.
        # halign defaults to FILL on Gtk.Button, so no explicit call needed.
        button.add_css_class("popover-menu-button")
        button.add_css_class("flat")
        child = button.get_child()
        if child and isinstance(child, Gtk.Label):
            child.set_halign(Gtk.Align.START)
        button.set_sensitive(sensitive)
        if tooltip:
            button.set_tooltip_text(tooltip)
        if handler:
            button.connect("clicked", handler)

        self.menu_box.append(button)
        return button

    def on_cache_clicked(self, _button):
        """Open the cache configuration dialog"""
        popover = self.menu_button.get_popover()
        if popover:
            popover.popdown()
        CacheConfigurationDialog(parent=self)

    def on_response(self, dialog, response: Gtk.ResponseType) -> None:
        if response in (Gtk.ResponseType.CLOSE, Gtk.ResponseType.CANCEL, Gtk.ResponseType.DELETE_EVENT):
            self.on_cancel_clicked()
        else:
            super().on_response(dialog, response)

    def on_back_clicked(self, _button):
        self.stack.navigate_back()

    def on_navigate_home(self):
        self.stack.navigate_home()

    def on_cancel_clicked(self, _button=None):
        """Ask a confirmation before cancelling the installation, if it has started."""

        def on_cancelled():
            if self.interpreter:
                self.interpreter.cleanup()  # still remove temporary downloads in any case

            if self.interpreter and not self.install_in_progress:
                INSTALLATION_COMPLETED.fire()
            else:
                INSTALLATION_FAILED.fire()

            self.destroy()

        if self.install_in_progress:
            widgets = []

            remove_checkbox = Gtk.CheckButton.new_with_label(_("Remove game files"))
            if (
                self.interpreter
                and self.interpreter.target_path
                and self.interpreter.game_dir_created
                and self.installation_kind == InstallationKind.INSTALL
                and is_removeable(self.interpreter.target_path, LutrisConfig().system_config)
            ):
                remove_checkbox.set_active(self.interpreter.game_dir_created)
                widgets.append(remove_checkbox)

            confirm_cancel_dialog = QuestionDialog(
                {
                    "parent": self,
                    "question": _("Are you sure you want to cancel the installation?"),
                    "title": _("Cancel installation?"),
                    "widgets": widgets,
                }
            )
            if confirm_cancel_dialog.result != Gtk.ResponseType.YES:
                logger.debug("User aborted installation cancellation")
                return

            self.installer_files_box.stop_all()
            if self.interpreter:
                self.load_spinner_page(_("Cancelling installation…"), cancellable=False)
                self.interpreter.revert(
                    remove_game_dir=remove_checkbox.get_active(),
                    completion_function=on_cancelled,
                    error_function=self.on_signal_error,
                )
            else:
                on_cancelled()
        else:
            self.installer_files_box.stop_all()
            on_cancelled()

    def on_source_clicked(self, _button):
        popover = self.menu_button.get_popover()
        if popover:
            popover.popdown()
        dialog = InstallerSourceDialog(
            self.interpreter.installer.script_pretty, self.interpreter.installer.game_name, self
        )
        dialog.present()

    def on_signal_error(self, error):
        self._handle_callback_error(error)

    def on_idle_error(self, error):
        self._handle_callback_error(error)

    def _handle_callback_error(self, error):
        if self.install_in_progress:
            self.load_error_page(error)
        else:
            display_error(error, parent=self)
            self.stack.navigation_reset()

    def set_status(self, markup, selectable=False):
        """Display a short status text. Errors and warnings should be selectable, so
        they can be copied; but a selectable label takes the focus of a page that has
        nothing else to focus, and then appears selected."""
        self.status_label.set_selectable(selectable)
        self.status_label.set_markup(markup)
        self.status_label.set_visible(bool(markup))

    def get_status(self):
        return self.status_label.get_text() if self.status_label.get_visible() else ""

    def register_page_creators(self):
        self.stack.add_named_factory("choose_installer", self.create_choose_installer_page)
        self.stack.add_named_factory("destination", self.create_destination_page)
        self.stack.add_named_factory("installer_files", self.create_installer_files_page)
        self.stack.add_named_factory("extras", self.create_extras_page)
        self.stack.add_named_factory("spinner", self.create_spinner_page)
        self.stack.add_named_factory("log", self.create_log_page)
        self.stack.add_named_factory("error", self.create_error_page)
        self.stack.add_named_factory("nothing", lambda *x: Gtk.Box())

    def load_first_page(self) -> None:
        # If we're downloading updates in the background, we'll
        # put up a spinner page to wait until that's done. Installations can
        # fail if Lutris components are missing, and users sometimes try to install
        # a game just after their first Lutris startup. This should help.
        window = get_main_window()
        if window and not window.is_download_queue_empty:

            def on_start_installation(*args):
                self.load_choose_installer_page()
                registration.unregister()

            def on_download_complete(*args):
                if window.is_download_queue_empty:
                    on_start_installation()

            registration = DOWNLOAD_QUEUE_COMPLETED.register(on_download_complete)
            self.load_spinner_page(
                _(
                    "Waiting for Lutris component installation\n"
                    "<small>Installations can fail if Lutris components are not installed first.</small>"
                )
            )
            self.display_continue_button(on_start_installation)
        else:
            self.load_choose_installer_page()

    # Interpreter UI Delegate
    #
    # These methods are called from the ScriptInterpreter, and defer work until idle time
    # so the installation itself is not interrupted or paused for UI updates.

    def report_error(self, error):
        GLib.idle_add(self.error_reporter, error)

    def report_status(self, status):
        GLib.idle_add(self.set_status, gtk_safe(status))

    def report_progress(self, fraction, text=""):
        GLib.idle_add(self._set_progress, fraction, text)

    def _set_progress(self, fraction, text):
        if not hasattr(self, "install_progress_bar"):
            return
        if self._progress_pulse_task:
            self._progress_pulse_task.unschedule()
            self._progress_pulse_task = None
        if fraction is None:
            self.install_progress_bar.set_visible(False)
            return
        if fraction < 0:
            self._progress_pulse_task = schedule_repeating_at_idle(self._pulse_progress, interval_seconds=0.1)
        else:
            self.install_progress_bar.set_fraction(fraction)
        if text:
            self.install_progress_bar.set_text(text)
            self.install_progress_bar.set_show_text(True)
        self.install_progress_bar.set_visible(True)

    def _pulse_progress(self):
        self.install_progress_bar.pulse()
        # Stop once the bar is off screen, e.g. if the install failed
        return self.install_progress_bar.get_mapped()

    def attach_log(self, command):
        # Hook the log buffer right now, lest we miss updates.
        command.set_log_buffer(self.log_buffer)
        GLib.idle_add(self.load_log_page)

    def begin_disc_prompt(self, message_markup, requires, installer, callback):
        GLib.idle_add(
            self.load_ask_for_disc_page,
            message_markup,
            requires,
            installer,
            callback,
        )

    def begin_dir_prompt(self, alias, message, requires, callback):
        GLib.idle_add(self.load_ask_for_dir_page, alias, message, requires, callback)

    def begin_text_prompt(self, alias, message, placeholder, callback):
        GLib.idle_add(self.load_ask_for_text_page, alias, message, placeholder, callback)

    def begin_input_menu(self, alias, options, preselect, callback):
        GLib.idle_add(self.load_input_menu_page, alias, options, preselect, callback)

    def prompt_for_external_path(self, command_name, path, target_path):
        """Show a dialog asking the user to allow writing outside the game directory.
        Called from a background thread; blocks until the user responds."""
        event = threading.Event()
        result = [False]

        def _show_dialog():
            dialog = QuestionDialog(
                {
                    "title": _("Write outside game directory"),
                    "question": _(
                        "The installer command <b>{command}</b> wants to write to:\n"
                        "<b>{path}</b>\n\n"
                        "This is outside the game directory:\n"
                        "<b>{gamedir}</b>\n\n"
                        "Do you want to allow this?"
                    ).format(
                        command=gtk_safe(command_name),
                        path=gtk_safe(get_display_path(path)),
                        gamedir=gtk_safe(get_display_path(target_path)),
                    ),
                    "parent": self,
                }
            )
            result[0] = dialog.result == QuestionDialog.YES
            event.set()

        GLib.idle_add(_show_dialog)
        event.wait()
        return result[0]

    def report_finished(self, game_id, status):
        GLib.idle_add(self.load_finish_install_page, game_id, gtk_safe(status))

    # Choose Installer Page
    #
    # This page offers a choice of installer scripts to run.

    def load_choose_installer_page(self):
        self.validate_scripts(self.installers)
        self.stack.navigate_to_page(self.present_choose_installer_page)

    def create_choose_installer_page(self):
        installer_picker = InstallerPicker(self.installers)
        installer_picker.connect("installer-selected", self.on_installer_selected)
        scrolled = Gtk.ScrolledWindow(hexpand=True, vexpand=True, child=installer_picker)
        frame = Gtk.Frame(child=scrolled)
        return frame

    def present_choose_installer_page(self):
        """Stage where we choose an install script."""
        self.interpreter = None
        self.set_status("")
        self.set_title(_("Install %s") % self.installers[0]["name"])
        self.stack.present_page("choose_installer")
        self.display_cancel_button(extra_buttons=[self.cache_button])

    def on_installer_selected(self, _widget, installer_version):
        """Sets the script interpreter to the correct script then proceed to
        install folder selection.

        If the installed game depends on another one and it's not installed,
        prompt the user to install it and quit this installer.
        """
        try:
            script = None
            for _script in self.installers:
                if _script["version"] == installer_version:
                    script = _script
            self.interpreter = interpreter.ScriptInterpreter(script, self)
            self.interpreter.connect("runners-installed", self.on_runners_ready)
        except MissingGameDependencyError as ex:
            dlg = QuestionDialog(
                {
                    "parent": self,
                    "question": _("This game requires %s. Do you want to install it?") % ex.slug,
                    "title": _("Missing dependency"),
                }
            )
            if dlg.result == Gtk.ResponseType.YES:
                application = Gio.Application.get_default()
                application.show_lutris_installer_window(game_slug=ex.slug)
            return

        self.set_title(_("Installing {}").format(self.interpreter.installer.game_name))
        self.load_destination_page()

    def validate_scripts(self, installers):
        """Auto-fixes some script aspects and checks for mandatory fields"""
        if not installers:
            raise ScriptingError(_("No installer available"))
        for script in installers:
            for item in ["description", "notes"]:
                script[item] = script.get(item) or ""
            for item in ["name", "runner", "version", "script"]:
                if item not in script:
                    raise ScriptingError(_('Missing field "%s" in install script') % item)
            for file_desc in script["script"].get("files", {}):
                if len(file_desc) > 1:
                    raise ScriptingError(_('Improperly formatted file "%s"') % file_desc)

    # Destination Page
    #
    # This page selects the directory where the game will be installed,
    # as well as few other minor options.

    def load_destination_page(self):
        """Stage where we select the install directory."""
        if not self.interpreter.installer.creates_game_folder:
            self.on_destination_confirmed()
            return

        default_path = self.interpreter.get_default_target()
        self.location_entry.set_text(default_path)

        self.stack.navigate_to_page(self.present_destination_page)
        self.continue_button.grab_focus()

    def create_destination_page(self):
        installer_create_desktop_shortcut = settings.read_bool_setting("installer_create_desktop_shortcut", False)
        installer_create_menu_shortcut = settings.read_bool_setting("installer_create_menu_shortcut", False)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        vbox.append(self.location_entry)

        desktop_shortcut_button = Gtk.CheckButton(label=_("Create desktop shortcut"))
        desktop_shortcut_button.set_active(installer_create_desktop_shortcut)
        desktop_shortcut_button.connect("toggled", self.on_create_desktop_shortcut_clicked)
        self.config["create_desktop_shortcut"] = installer_create_desktop_shortcut

        vbox.append(desktop_shortcut_button)

        menu_shortcut_button = Gtk.CheckButton(label=_("Create application menu shortcut"))
        menu_shortcut_button.set_active(installer_create_menu_shortcut)
        menu_shortcut_button.connect("toggled", self.on_create_menu_shortcut_clicked)
        self.config["create_menu_shortcut"] = installer_create_menu_shortcut

        vbox.append(menu_shortcut_button)

        if steam_shortcut.vdf_file_exists():
            installer_create_steam_shortcut = settings.read_bool_setting("installer_create_steam_shortcut", False)
            steam_shortcut_button = Gtk.CheckButton(label=_("Create Steam shortcut"))
            steam_shortcut_button.set_active(installer_create_steam_shortcut)
            steam_shortcut_button.connect("toggled", self.on_create_steam_shortcut_clicked)
            self.config["create_steam_shortcut"] = installer_create_steam_shortcut
            vbox.append(steam_shortcut_button)
        return vbox

    def present_destination_page(self):
        """Display the destination chooser."""

        self.set_status(_("Select installation directory"))
        self.stack.present_page("destination")
        self.display_continue_button(
            self.on_destination_confirmed, extra_buttons=[self.cache_button, self.source_button]
        )

    def on_destination_confirmed(self, _button=None):
        """Let the interpreter take charge of the next stages."""

        self.load_spinner_page(
            _("Preparing Lutris for installation"),
            cancellable=False,
            extra_buttons=[self.cache_button, self.source_button],
        )
        GLib.idle_add(self.launch_install)

    def launch_install(self):
        if not self.interpreter.launch_install(self):
            self.stack.navigation_reset()

    def on_location_entry_changed(self, entry, _data=None):
        """Set the installation target for the game."""
        self.interpreter.target_path = os.path.expanduser(entry.get_text())

    def on_create_desktop_shortcut_clicked(self, checkbutton):
        settings.write_setting("installer_create_desktop_shortcut", checkbutton.get_active())
        self.config["create_desktop_shortcut"] = checkbutton.get_active()

    def on_create_menu_shortcut_clicked(self, checkbutton):
        settings.write_setting("installer_create_menu_shortcut", checkbutton.get_active())
        self.config["create_menu_shortcut"] = checkbutton.get_active()

    def on_create_steam_shortcut_clicked(self, checkbutton):
        settings.write_setting("installer_create_steam_shortcut", checkbutton.get_active())
        self.config["create_steam_shortcut"] = checkbutton.get_active()

    def on_runners_ready(self, _widget=None):
        AsyncCall(self.interpreter.get_extras, self.on_extras_loaded)

    # Extras Page
    #
    # This pages offers to download the extras that come with the game; the
    # user specifies the specific extras desired.
    #
    # If there are no extras, the page triggers as if the user had clicked 'Continue',
    # moving on to pre-installation, then the installer files page.

    def get_extra_label(self, extra):
        """Return a label for the extras picker"""
        label = extra["name"]
        _infos = []
        if extra.get("total_size"):
            _infos.append(human_size(extra["total_size"]))
        if extra.get("type"):
            _infos.append(extra["type"])
        if _infos:
            label += " (%s)" % ", ".join(_infos)
        return label

    def on_extras_loaded(self, all_extras, error):
        if error:
            self._handle_callback_error(error)
            return

        if all_extras:
            self.extras_root.remove_all()
            for source_name, extras in all_extras.items():
                children = Gio.ListStore.new(ExtraNode)
                for extra in extras:
                    children.append(ExtraNode(label=self.get_extra_label(extra), extra=extra))
                self.extras_root.append(ExtraNode(label=source_name, children=children))

            self.stack.navigate_to_page(self.present_extras_page)
        else:
            self.on_extras_ready()

    def create_extras_page(self):
        tree_model = Gtk.TreeListModel.new(
            self.extras_root,
            False,  # passthrough: keep Gtk.TreeListRow wrappers visible to the factory
            True,  # autoexpand: open every source node on creation
            self._make_extras_child_model,
        )
        selection = Gtk.NoSelection.new(tree_model)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._on_extra_row_setup)
        factory.connect("bind", self._on_extra_row_bind)
        factory.connect("unbind", self._on_extra_row_unbind)

        list_view = Gtk.ListView.new(selection, factory)

        scrolled = Gtk.ScrolledWindow(hexpand=True, vexpand=True, child=list_view)
        frame = Gtk.Frame(child=scrolled)
        return frame

    @staticmethod
    def _make_extras_child_model(item, _user_data=None):
        """Called by Gtk.TreeListModel to materialise a node's children."""
        return item.children

    def _on_extra_row_setup(self, _factory, list_item):
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        check = Gtk.CheckButton()
        expander = Gtk.TreeExpander()
        label = Gtk.Label(xalign=0, use_markup=True, ellipsize=Pango.EllipsizeMode.END, hexpand=True)
        expander.set_child(label)
        box.append(check)
        box.append(expander)
        list_item.set_child(box)

    def _on_extra_row_bind(self, _factory, list_item):
        box = list_item.get_child()
        check = box.get_first_child()
        expander = check.get_next_sibling()
        label = expander.get_child()

        tree_row = list_item.get_item()
        expander.set_list_row(tree_row)
        node = tree_row.get_item()

        escaped = GLib.markup_escape_text(node.label)
        is_source = node.children is not None
        label.set_markup(f"<b>{escaped}</b>" if is_source else escaped)

        active_binding = node.bind_property("active", check, "active", GObject.BindingFlags.SYNC_CREATE)
        inconsistent_binding = node.bind_property(
            "inconsistent", check, "inconsistent", GObject.BindingFlags.SYNC_CREATE
        )
        toggled_handler = check.connect("toggled", self._on_extra_check_toggled, node)
        list_item._bindings = (active_binding, inconsistent_binding, toggled_handler)  # type: ignore[attr-defined]

    def _on_extra_row_unbind(self, _factory, list_item):
        box = list_item.get_child()
        check = box.get_first_child()
        bindings = getattr(list_item, "_bindings", None)
        if bindings is not None:
            active_binding, inconsistent_binding, toggled_handler = bindings
            active_binding.unbind()
            inconsistent_binding.unbind()
            check.disconnect(toggled_handler)
            list_item._bindings = None  # type: ignore[attr-defined]

    def _on_extra_check_toggled(self, check, node):
        """Propagate a click to the rest of the section.

        Fires both from user clicks and from our own programmatic updates to
        sibling nodes (the node→check binding re-emits ``toggled`` when we sync
        the view). ``_extras_updating`` suppresses the re-entry."""
        if self._extras_updating:
            return

        self._extras_updating = True
        try:
            node.active = check.get_active()
            node.inconsistent = False
            if node.children is not None:
                for child in _iter_list_store(node.children):
                    child.active = node.active
                    child.inconsistent = False
            else:
                parent = self._find_parent_extras_node(node)
                if parent is not None:
                    self._refresh_parent_extras_node(parent)
        finally:
            self._extras_updating = False

    def _find_parent_extras_node(self, leaf):
        for source in _iter_list_store(self.extras_root):
            if source.children is None:
                continue
            for child in _iter_list_store(source.children):
                if child is leaf:
                    return source
        return None

    @staticmethod
    def _refresh_parent_extras_node(parent):
        all_active = True
        any_active = False
        for child in _iter_list_store(parent.children):
            if child.active:
                any_active = True
            else:
                all_active = False
        parent.active = all_active
        parent.inconsistent = any_active and not all_active

    def present_extras_page(self):
        """Show installer screen with the extras picker"""
        logger.debug("Showing extras page")

        self.set_status(
            _(
                "This game has extra content\n"
                "<small>Select which one you want and "
                "they will be available in the 'extras' folder where the game is installed.</small>"
            )
        )
        self.stack.present_page("extras")
        self.display_continue_button(
            lambda _b: self.on_extras_confirmed(), extra_buttons=[self.cache_button, self.source_button]
        )

    def on_extras_confirmed(self):
        """Resume install with the user's extras selection."""
        selected_extras = []
        for source in _iter_list_store(self.extras_root):
            if source.children is None:
                continue
            for child in _iter_list_store(source.children):
                if child.active and child.extra is not None:
                    selected_extras.append(child.extra)

        self.selected_extras = selected_extras
        GLib.idle_add(self.on_extras_ready)

    def on_extras_ready(self, *args):
        self.load_installer_files_page()

    # Installer Files & Downloading Page
    #
    # This page shows the files that are needed, and can download them. The user can
    # also select pre-existing files. The downloading page uses the same page widget,
    # but different buttons at the bottom.

    def load_installer_files_page(self):
        if self.installation_kind == InstallationKind.UPDATE:
            patch_version = self.interpreter.installer.version
        else:
            patch_version = None
        self.load_spinner_page(_("Preparing game files..."), cancellable=False)
        AsyncCall(
            self.interpreter.installer.prepare_game_files, self.on_files_prepared, self.selected_extras, patch_version
        )

    def on_files_prepared(self, _result, error):
        if error:
            self._handle_callback_error(error)
            return

        if not self.interpreter.installer.files:
            logger.debug("Installer doesn't require files")
            self.launch_installer_commands()
            return

        logger.debug("Game files prepared.")
        self.installer_files_box.load_installer(self.interpreter.installer)
        self.stack.navigate_to_page(self.present_installer_files_page)

    def create_installer_files_page(self):
        scrolled = Gtk.ScrolledWindow(hexpand=True, vexpand=True, child=self.installer_files_box)
        frame = Gtk.Frame(child=scrolled)
        return frame

    def present_installer_files_page(self):
        """Show installer screen with the file picker / downloader"""
        logger.debug("Presenting installer files page")
        self.set_status(_("Please review the files needed for the installation then click 'Install'"))
        self.stack.present_page("installer_files")
        self.display_install_button(self.on_files_confirmed, sensitive=self.installer_files_box.is_ready)

    def present_downloading_files_page(self):
        def on_exit_page():
            self.installer_files_box.stop_all()

        self.set_status(_("Downloading game data"))
        self.stack.present_page("installer_files")
        self.display_install_button(None, sensitive=False)
        return on_exit_page

    def on_files_ready(self, _widget, files_ready):
        """Toggle state of continue button based on ready state"""
        self.display_install_button(self.on_files_confirmed, sensitive=files_ready)

    def on_files_confirmed(self, _button):
        """Call this when the user confirms the install files
        This will start the downloads.
        """
        try:
            self.installer_files_box.start_all()
            self.stack.jump_to_page(self.present_downloading_files_page)
        except PermissionError as ex:
            raise ScriptingError(_("Unable to get files: %s") % ex) from ex

    def on_files_available(self, widget):
        """All files are available, continue the install"""
        logger.info("All files are available, continuing install")
        self.interpreter.game_files = widget.get_game_files()
        # Idle-add here to ensure that the launch occurs after
        # on_files_confirmed(), since they can race when no actual
        # download is required.
        GLib.idle_add(self.launch_installer_commands)

    def launch_installer_commands(self):
        logger.info("Launching installer commands")
        self.install_in_progress = True
        self.load_spinner_page(_("Installing game data"))
        self.stack.discard_navigation()  # once we really start installing, no going back!
        self.interpreter.installer.install_extras()
        self.interpreter.launch_installer_commands()

    # Spinner Page
    #
    # Provides a generic progress spinner and displays a status. The back button
    # is disabled for this page.

    def load_spinner_page(
        self, status: str, cancellable: bool = True, extra_buttons: list[Gtk.Button] | None = None
    ) -> None:
        def present_spinner_page():
            """Show a spinner in the middle of the view"""

            def on_exit_page():
                self.stack.set_back_allowed(True)

            self.set_status(status)
            self.stack.present_page("spinner")

            if cancellable:
                self.display_cancel_button(extra_buttons=extra_buttons)
            else:
                self.display_buttons(extra_buttons or [], False)

            self.stack.set_back_allowed(False)
            return on_exit_page

        self.stack.jump_to_page(present_spinner_page)

    def create_spinner_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        box.set_spacing(10)

        spinner = Gtk.Spinner(halign=Gtk.Align.CENTER)
        spinner.start()
        box.append(spinner)

        self.install_progress_bar = Gtk.ProgressBar()
        self.install_progress_bar.set_visible(False)
        self.install_progress_bar.set_size_request(400, -1)
        box.append(self.install_progress_bar)

        return box

    # Log Page
    #
    # This page shos a LogTextView where an installer command can display
    # output. This appears when summons by the installer script.

    def load_log_page(self):
        self.stack.jump_to_page(self.present_log_page)

    def create_log_page(self):
        log_textview = LogTextView(self.log_buffer)
        scrolled = Gtk.ScrolledWindow(hexpand=True, vexpand=True, child=log_textview)
        frame = Gtk.Frame(child=scrolled)
        return frame

    def present_log_page(self):
        """Creates a TextBuffer and attach it to a command"""

        def on_exit_page():
            self.error_reporter = saved_reporter

        def on_error(error):
            self.set_status(gtk_safe(error), selectable=True)

        saved_reporter = self.error_reporter
        self.error_reporter = on_error
        self.stack.present_page("log")
        self.display_cancel_button()
        return on_exit_page

    # Input Menu Page
    #
    # This page shows a list of choices to the user, and calls
    # back into a callback when the user makes a choice. This is summoned
    # by the installer script as well.

    def load_input_menu_page(self, alias, options, preselect, callback):
        def present_input_menu_page():
            """Display an input request as a dropdown menu with options."""

            def on_continue(_button):
                try:
                    callback(alias, combobox)
                    self.stack.restore_current_page(previous_page)
                except Exception as err:
                    # If the callback fails, the installation does not continue
                    # to run, so we'll go to error page.
                    self.load_error_page(err)

            combobox = KeyValueDropDown()
            for option in options:
                key, label = option.popitem()
                combobox.append(key, label)
            combobox.set_halign(Gtk.Align.CENTER)
            combobox.set_valign(Gtk.Align.START)
            combobox.set_active_id(preselect)
            combobox.connect("changed", self.on_input_menu_changed)

            self.stack.present_replacement_page("input_menu", combobox)
            self.display_continue_button(on_continue)
            self.continue_button.grab_focus()
            self.on_input_menu_changed(combobox)

        # we must use jump_to_page() here since it would be unsave to return
        # back to this page and re-execute the callback.
        previous_page = self.stack.save_current_page()
        self.stack.jump_to_page(present_input_menu_page)

    def on_input_menu_changed(self, combobox):
        """Enable continue button if a non-empty choice is selected"""
        self.continue_button.set_sensitive(bool(combobox.get_active_id()))

    # Ask for Text Page
    #
    # This page asks the user for a single line of text

    def load_ask_for_text_page(self, alias, label_text, placeholder, callback):
        def present_ask_for_text_page():
            def wrapped_callback(*a, **b):
                try:
                    callback(entry, alias)
                    self.stack.restore_current_page(previous_page)
                except Exception as err:
                    # If the callback fails, the installation does not continue
                    # to run, so we'll go to error page.
                    self.load_error_page(err)

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            vbox.set_valign(Gtk.Align.START)
            vbox.set_margin_top(20)
            vbox.set_margin_left(20)
            vbox.set_margin_right(20)

            label = Gtk.Label(wrap=True)
            label.set_text(label_text)
            label.set_halign(Gtk.Align.START)
            vbox.pack_start(label, False, False, 0)

            entry = Gtk.Entry()
            entry.set_placeholder_text(placeholder)
            entry.set_max_length(0)
            entry.connect("activate", wrapped_callback)
            vbox.pack_start(entry, False, False, 0)

            self.stack.present_replacement_page("ask_for_text", vbox)

            vbox.show_all()
            self.display_continue_button(wrapped_callback)

        previous_page = self.stack.save_current_page()
        self.stack.jump_to_page(present_ask_for_text_page)

    # Ask for Disc Page
    #
    # This page asks the user for a disc; it also has a callback used when
    # the user selects a disc. Again, this is summoned by the installer script.

    def load_ask_for_disc_page(self, message_markup, requires, installer, callback):
        def present_ask_for_disc_page():
            """Ask the user to do insert a CD-ROM."""

            def wrapped_callback(*args, **kwargs):
                try:
                    callback(*args, **kwargs)
                    self.stack.restore_current_page(previous_page)
                except Exception as err:
                    # If the callback fails, the installation does not continue
                    # to run, so we'll go to error page.
                    self.load_error_page(err)

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            label = MarkupLabel(message_markup)
            vbox.append(label)

            buttons_box = Gtk.Box()
            buttons_box.set_margin_top(40)
            buttons_box.set_margin_bottom(40)
            vbox.append(buttons_box)

            if not LINUX_SYSTEM.is_flatpak():
                # Lutris flatplak doesn't autodetect files on CD-ROM properly
                # and selecting this option doesn't let the user click "Back"
                # so the only option is to cancel the install.
                autodetect_button = Gtk.Button(label=_("Autodetect"))
                autodetect_button.set_hexpand(True)
                autodetect_button.set_margin_start(40)
                autodetect_button.set_margin_end(40)
                autodetect_button.connect("clicked", wrapped_callback, requires)
                autodetect_button.grab_focus()
                buttons_box.append(autodetect_button)

            browse_button = Gtk.Button(label=_("Browse…"))
            browse_button.set_hexpand(True)
            browse_button.set_margin_start(40)
            browse_button.set_margin_end(40)
            callback_data = {"callback": wrapped_callback, "requires": requires}
            browse_button.connect("clicked", self.on_browse_clicked, callback_data)
            buttons_box.append(browse_button)

            self.stack.present_replacement_page("ask_for_disc", vbox)
            if installer.runner == "wine":
                eject_button = Gtk.Button(label=_("Eject"), halign=Gtk.Align.END)
                eject_button.connect("clicked", self.on_eject_clicked)
                vbox.append(Gtk.Separator())
                vbox.append(eject_button)

            self.display_cancel_button()

        previous_page = self.stack.save_current_page()
        self.stack.jump_to_page(present_ask_for_disc_page)

    def on_browse_clicked(self, widget, callback_data):
        dialog = DirectoryDialog(_("Select the folder where the disc is mounted"), parent=self)
        folder = dialog.folder
        callback = callback_data["callback"]
        requires = callback_data["requires"]
        callback(widget, requires, folder)

    def on_eject_clicked(self, _widget, data=None):
        self.interpreter.eject_wine_disc()

    # Ask for Dir Page
    #
    # This page asks the user for a directory.

    def load_ask_for_dir_page(self, alias, message, requires, callback):
        def present_ask_for_dir_page():
            """Ask the user to do insert a CD-ROM."""

            def wrapped_callback(*args, **kwargs):
                try:
                    callback(*args, **kwargs)
                    self.stack.restore_current_page(previous_page)
                except Exception as err:
                    # If the callback fails, the installation does not continue
                    # to run, so we'll go to error page.
                    self.load_error_page(err)

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            label = MarkupLabel(message)
            vbox.pack_start(label, False, False, 0)

            browse_button = Gtk.Button(label=_("Browse…"))
            browse_button.set_size_request(200, 35)
            browse_button.set_halign(Gtk.Align.CENTER)
            browse_button.set_valign(Gtk.Align.START)
            callback_data = {"callback": wrapped_callback, "requires": requires, "alias": alias}
            browse_button.connect("clicked", self.on_browse_dir_clicked, callback_data)
            vbox.pack_start(browse_button, False, False, 40)

            self.stack.present_replacement_page("ask_for_dir", vbox)

            vbox.show_all()
            self.display_cancel_button()

        previous_page = self.stack.save_current_page()
        self.stack.jump_to_page(present_ask_for_dir_page)

    def on_browse_dir_clicked(self, btn, callback_data):
        dialog = DirectoryDialog(_("Select directory"), parent=self)
        folder = dialog.folder
        callback = callback_data["callback"]
        requires = callback_data["requires"]
        alias = callback_data["alias"]
        callback(btn, requires, folder, alias)

    # Error Message Page
    #
    # This is used to display an error; such an error halts the installation,
    # and isn't recoverable. Used by the installer script.

    def load_error_page(self, error: BaseException) -> None:
        self.stack.navigate_to_page(lambda *x: self.present_error_page(error))
        self.stack.set_back_allowed(False)
        self.cancel_button.grab_focus()

    def present_error_page(self, error: BaseException) -> None:
        self.set_status(gtk_safe(str(error)), selectable=True)

        is_expected = hasattr(error, "is_expected") and error.is_expected

        if not is_expected:
            formatted = traceback.format_exception(type(error), error, error.__traceback__)
            formatted = "\n".join(formatted).strip()

            log = get_log_contents()
            if log:
                formatted = f"{formatted}\n\nLutris log:\n{log}".strip()

            self.error_details_buffer.set_text(formatted)

        self.error_details_box.set_visible(not is_expected)

        self.stack.present_page("error")
        self.display_cancel_button()

    def create_error_page(self) -> Gtk.Widget:
        def on_copy_clicked(_button):
            status = self.get_status()
            details = self.error_details_buffer.get_text(
                self.error_details_buffer.get_start_iter(), self.error_details_buffer.get_end_iter(), True
            )
            text = f"{status}\n\n{details}"
            clipboard = self.get_clipboard()
            clipboard.set(text)

        error_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

        label = Gtk.Label(xalign=0.0, wrap=True)
        label.set_markup(
            _(
                "An unexpected error has occurred while installing this game. "
                "Please share the details below with the Lutris team on "
                "<a href='https://github.com/lutris/lutris'>GitHub</a> or "
                "<a href='https://discordapp.com/invite/Pnt5CuY'>Discord</a>."
            )
        )
        self.error_details_box.append(label)

        frame = Gtk.Frame()

        details_textview = Gtk.TextView(editable=False, buffer=self.error_details_buffer)

        scrolledwindow = Gtk.ScrolledWindow()
        scrolledwindow.set_child(details_textview)
        frame.set_child(scrolledwindow)
        frame.set_vexpand(True)
        self.error_details_box.append(frame)
        self.error_details_box.set_vexpand(True)
        error_box.append(self.error_details_box)

        copy_button = Gtk.Button(label=_("Copy Details to Clipboard"), halign=Gtk.Align.START)
        error_box.append(copy_button)
        copy_button.connect("clicked", on_copy_clicked)

        return error_box

    # Finished Page
    #
    # This is used to inidcate that the install is complete. The user
    # can launch the game a this point, or just close out of the window.
    #
    # Loading this page does some final installation steps before the UI updates.

    def load_finish_install_page(self, game_id, status):
        if self.config.get("create_desktop_shortcut"):
            AsyncCall(self.create_shortcut, None, True)
        if self.config.get("create_menu_shortcut"):
            AsyncCall(self.create_shortcut, None)

        # Save game to trigger a game-updated signal,
        # but take care not to create a blank game
        if game_id:
            game = Game(game_id)
            if self.config.get("create_steam_shortcut"):
                AsyncCall(steam_shortcut.create_shortcut, None, game)
            game.save()

        self.install_in_progress = False
        self.install_complete = True

        self.stack.jump_to_page(lambda *x: self.present_finished_page(game_id, status))
        self.stack.discard_navigation()
        self.cancel_button.grab_focus()

        # If Lutris is in the background, ask for attention. No window of ours has the focus
        # for the compositor to hand over, so it flags this one instead- flashing it in the
        # taskbar, or showing a notification. If Lutris is in use, we don't take the focus.
        application = self.get_application()
        if application and not any(w.is_active() for w in application.get_windows()):
            self.present()

    def present_finished_page(self, game_id, status):
        self.set_status(status, selectable=True)
        self.stack.present_page("nothing")
        self.display_continue_button(self.on_launch_clicked, continue_button_label=_("_Launch"), suggested_action=False)

    def on_launch_clicked(self, button):
        """Launch a game after it's been installed."""
        button.set_sensitive(False)
        game = Game(self.interpreter.installer.game_id)
        if game.is_db_stored:
            # Since we're closing this window, we can't use
            # it as the delegate.
            application = Gio.Application.get_default()
            game.launch(application.launch_ui_delegate)
        else:
            logger.error("Game has no ID, launch button should not be drawn")
        self.on_cancel_clicked(button)

    def create_shortcut(self, desktop=False):
        """Create desktop or global menu shortcuts."""
        game_slug = self.interpreter.installer.game_slug
        game_id = self.interpreter.installer.game_id
        game_name = self.interpreter.installer.game_name

        if desktop:
            xdgshortcuts.create_launcher(game_slug, game_id, game_name, desktop=True)
        else:
            xdgshortcuts.create_launcher(game_slug, game_id, game_name, menu=True)

    # Buttons
    def display_continue_button(
        self, handler, continue_button_label=_("_Continue"), sensitive=True, suggested_action=True, extra_buttons=None
    ):
        """This shows the continue button, the close button, and any extra buttons you
        indicate. This will also set the label and sensitivity of the continue button.

        Finally, you cna provide the clicked handler for the continue button,
        though that can be None to leave it disconnected.

        We call this repeatedly, as we arrive at each page. Each call disconnects
        the previous clicked handler and connects the new one.
        """
        self.continue_button.set_label(continue_button_label)
        self.continue_button.set_sensitive(sensitive)

        if suggested_action:
            self.continue_button.add_css_class("suggested-action")
        else:
            self.continue_button.remove_css_class("suggested-action")

        if self.continue_handler:
            self.continue_button.disconnect(self.continue_handler)

        if handler:
            self.continue_handler = self.continue_button.connect("clicked", handler)
        else:
            self.continue_handler = None

        buttons = [self.continue_button] + (extra_buttons or [])
        self.display_buttons(buttons)

    def display_install_button(self, handler, sensitive=True):
        """Displays the continue button, but labels it 'Install'."""
        self.display_continue_button(
            handler, continue_button_label=_("_Install"), sensitive=sensitive, extra_buttons=[self.source_button]
        )

    def display_cancel_button(self, extra_buttons=None):
        self.display_buttons(extra_buttons or [], True)

    def display_buttons(self, buttons, cancel_sensitive=True):
        """Shows exactly the buttons given, and hides the others. Updates the close button
        according to whether the install has started.

        Buttons may have an optional is_available() method; if present and it
        returns False, the button is hidden even if it is in the list."""

        if self.install_in_progress:
            self.cancel_button.set_label(_("_Abort"))
            self.cancel_button.set_tooltip_text(_("Abort and revert the installation"))
            self.cancel_button.add_css_class("destructive-action")
        else:
            self.cancel_button.set_label(_("_Close") if self.install_complete else _("Cancel"))
            self.cancel_button.set_tooltip_text("")
            self.cancel_button.remove_css_class("destructive-action")

        self.cancel_button.set_sensitive(cancel_sensitive)

        all_buttons = [self.cache_button, self.source_button, self.continue_button]

        for b in all_buttons:
            available = not hasattr(b, "is_available") or b.is_available()
            b.set_visible(b in buttons and available)

        any_visible = any(c.get_visible() for c in get_widget_children(self.menu_box))
        self.menu_button.set_visible(any_visible)

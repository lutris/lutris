from collections.abc import Iterable
from gettext import gettext as _

from gi.repository import Gtk

from lutris.gui.config.base_config_box import BaseConfigBox
from lutris.gui.widgets.log_text_view import LogTextView
from lutris.util import linux, system
from lutris.util.linux import gather_system_info_dict
from lutris.util.log import get_log_contents
from lutris.util.strings import gtk_safe
from lutris.util.wine.wine import is_esync_limit_set, is_fsync_supported, is_installed_systemwide


def N_(message: str) -> str:
    """Marks a string for translation without translating it; xgettext's glib
    preset picks these up, and the caller applies _() where it wants it."""
    return message


class SystemBox(BaseConfigBox):
    features_definitions = [
        {
            "name": N_("Vulkan support"),
            "callable": linux.LINUX_SYSTEM.is_vulkan_supported,
        },
        {
            "name": N_("Esync support"),
            "callable": is_esync_limit_set,
        },
        {
            "name": N_("Fsync support"),
            "callable": is_fsync_supported,
        },
        {
            "name": N_("Wine installed"),
            "callable": is_installed_systemwide,
        },
        {"name": N_("Gamescope"), "callable": system.can_find_executable, "args": ("gamescope",)},
        {"name": N_("Mangohud"), "callable": system.can_find_executable, "args": ("mangohud",)},
        {"name": N_("Gamemode"), "callable": linux.LINUX_SYSTEM.gamemode_available},
        {"name": N_("Steam"), "callable": linux.LINUX_SYSTEM.has_steam},
        {"name": N_("In Flatpak"), "callable": linux.LINUX_SYSTEM.is_flatpak},
    ]

    def __init__(self):
        super().__init__()
        self.append(self.get_section_label(_("System information")))

        self.scrolled_window = Gtk.ScrolledWindow()
        self.scrolled_window.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        sysinfo_frame = Gtk.Frame()
        sysinfo_frame.add_css_class("info-frame")
        sysinfo_frame.set_child(self.scrolled_window)
        sysinfo_frame.set_hexpand(True)
        sysinfo_frame.set_vexpand(True)
        self.append(sysinfo_frame)

        button_copy = Gtk.Button(label=_("Copy system info to Clipboard"), halign=Gtk.Align.START)
        button_copy.connect("clicked", self.on_copy_clicked)

        self.append(button_copy)

        self.append(self.get_section_label(_("Lutris logs")))

        self.log_scrolled_window = Gtk.ScrolledWindow()
        self.log_scrolled_window.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        log_frame = Gtk.Frame()
        log_frame.add_css_class("info-frame")
        log_frame.set_child(self.log_scrolled_window)
        log_frame.set_hexpand(True)
        log_frame.set_vexpand(True)
        self.append(log_frame)

        button_log_copy = Gtk.Button(label=_("Copy logs to Clipboard"), halign=Gtk.Align.START)
        button_log_copy.connect("clicked", self.on_copy_log_clicked)

        self.append(button_log_copy)

    def populate(self):
        items = self.get_items()
        self.scrolled_window.set_child(self.get_grid(items))
        self.log_scrolled_window.set_child(self.get_log_view())

    def get_log_view(self):
        log_buffer = Gtk.TextBuffer()
        log_buffer.set_text(get_log_contents())
        return LogTextView(log_buffer)

    def get_items(self, translated: bool = True) -> list:
        """Assembles a list of items to display; most items are name-value tuples
        giving various bits of information, section headers appear also, as plain strings.

        The copy for the clipboard is not translated, since it is pasted into bug reports."""
        features = self.get_features(translated)
        items: list[str | tuple[str, str]] = [(f["name"], f["available_text"]) for f in features]

        system_info_readable = gather_system_info_dict()
        for section, dictionary in system_info_readable.items():
            items.append(section)
            items.extend(dictionary.items())

        return items

    @staticmethod
    def get_grid(items: Iterable) -> Gtk.Grid:
        """Constructs a Gtk.Grid containing labels for each item given; each item
        may be a name-value tuple, producing two labels, or just a string, giving one
        that covers two columns; this later is used for section headers."""
        grid = Gtk.Grid(row_spacing=6, margin_top=16, margin_bottom=16, margin_start=16, margin_end=16)
        row = 0
        for item in items:
            if isinstance(item, str):
                header_label = Gtk.Label(xalign=0, yalign=0, margin_top=16)
                header_label.set_markup("<b>[%s]</b>" % gtk_safe(item))
                if row == 0:
                    grid.set_margin_top(0)
                grid.attach(header_label, 0, row, 2, 1)
            else:
                name, text = item
                name_label = Gtk.Label(label=name + ":", xalign=0, yalign=0, margin_end=30)
                grid.attach(name_label, 0, row, 1, 1)

                markup_label = Gtk.Label(xalign=0, selectable=True)
                markup_label.set_markup("<b>%s</b>" % gtk_safe(text))
                grid.attach(markup_label, 1, row, 1, 1)
            row += 1
        return grid

    @staticmethod
    def get_text(items: Iterable) -> str:
        """Constructs text for the clipboard, given the same items as get_grid() takess"""
        lines = []
        for item in items:
            if isinstance(item, str):
                lines.append(f"[{item}]")
            else:
                name, text = item
                lines.append(f"{name}: {text}")
        return "\n".join(lines)

    def get_features(self, translated: bool = True) -> list[dict[str, str]]:
        """Provides a list of features that may be present in your system; each
        is given as a dict, which has 'name' and 'available_text' keys. Unless
        translated is True, these are left in English."""
        yes = _("YES") if translated else "YES"
        no = _("NO") if translated else "NO"

        def eval_feature(feature):
            result = feature.copy()
            if translated:
                result["name"] = _(feature["name"])
            func = feature["callable"]
            args = feature.get("args", ())
            result["availability"] = bool(func(*args))
            result["available_text"] = yes if result["availability"] else no
            return result

        return [eval_feature(f) for f in self.features_definitions]

    def on_copy_clicked(self, _widget) -> None:
        items = self.get_items(translated=False)
        text = self.get_text(items)
        self.get_clipboard().set(text.strip())

    def on_copy_log_clicked(self, _widget) -> None:
        text = get_log_contents()
        self.get_clipboard().set(text.strip())

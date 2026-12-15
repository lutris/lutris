"""Add, remove and configure runners"""

from gettext import gettext as _

from gi.repository import Gtk

from lutris import runners, settings
from lutris.gui.config.add_runner_config_box import AddRunnerConfigBox
from lutris.gui.config.base_config_box import BaseConfigBox
from lutris.gui.config.runner_box import RunnerBox
from lutris.gui.widgets.utils import open_uri
from lutris.search import RunnerSearch


class RunnersBox(BaseConfigBox):
    """List of all available runners"""

    def __init__(self):
        super().__init__()
        self._runner_search = RunnerSearch("")
        self.search_entry_placeholder_text = ""

        self.append(self.get_section_label(_("Add, remove or configure runners")))
        self.append(
            self.get_description_label(
                _("Runners are programs such as emulators, engines or translation layers capable of running games.")
            )
        )
        self.search_failed_label = Gtk.Label(label=_("No runners matched the search"))
        self.append(self.search_failed_label)
        self.runner_list_frame = Gtk.Frame()
        self.runner_listbox = Gtk.ListBox()
        self.runner_list_frame.set_child(self.runner_listbox)
        self.append(self.runner_list_frame)
        self.add_runner_config_box = AddRunnerConfigBox(visible=True)

        # Trampoline from AddRunnerConfigBox "show-created" signal
        # to allow the RunnersBox widget to listen to CreateRunnerConfigDialog runner-saved signal
        def on_show_create_runner_dialog(widget, create_dialog_window):
            create_dialog_window.connect("runner-saved", self._on_runner_saved)

        self.add_runner_config_box.connect("show-created", on_show_create_runner_dialog)
        self.append(self.add_runner_config_box)

    def populate_runners(self):
        self.runner_count = 0
        self.append_runners(runners.__all__)

    def _on_runner_saved(self, _widget, runner_name):
        self.append_runners([runner_name])

    def append_runners(self, runners_list):
        for runner_name in sorted(runners_list):
            list_box_row = Gtk.ListBoxRow()
            list_box_row.set_selectable(False)
            list_box_row.set_activatable(False)
            runner_box = RunnerBox(runner_name)
            runner_box.connect("runner-deleted", self._on_runner_deleted)
            list_box_row.set_child(runner_box)
            self.runner_listbox.append(list_box_row)
            self.runner_count += 1

        self._update_row_visibility()
        # pretty sure there will always be many runners, so assume plural
        self.search_entry_placeholder_text = _("Search %s runners") % self.runner_count

    def _on_runner_deleted(self, runner_box: RunnerBox):
        row_idx = 0
        while (list_box_row := self.runner_listbox.get_row_at_index(row_idx)) is not None:
            if runner_box == list_box_row.get_child():
                self.runner_count -= 1
                self.runner_listbox.remove(list_box_row)
                break
            row_idx += 1

        # Refresh the search entries after removal
        self._update_row_visibility()
        self.search_entry_placeholder_text = _("Search %s runners") % self.runner_count

    @staticmethod
    def on_folder_clicked(_widget):
        open_uri("file://" + settings.RUNNER_DIR)

    @property
    def filter(self):
        return self._runner_search.text

    @filter.setter
    def filter(self, value):
        self._runner_search = RunnerSearch(value)
        self._update_row_visibility()

    def _update_row_visibility(self):
        search = self._runner_search

        any_matches = False
        index = 0
        while (row := self.runner_listbox.get_row_at_index(index)) is not None:
            runner_box = row.get_child()
            runner = runner_box.runner
            match = search.matches(runner)
            row.set_visible(match)
            if match:
                any_matches = True
            index += 1

        self.runner_list_frame.set_visible(any_matches)
        self.search_failed_label.set_visible(not any_matches)

from unittest import TestCase
from unittest.mock import patch

from gi.repository import Gtk

from lutris import runners
from lutris.gui.application import LutrisApplication
from lutris.gui.config.add_game_dialog import AddGameDialog
from lutris.gui.config.game_info_box import GameInfoBox
from lutris.gui.views.store import sort_func
from lutris.gui.widgets.window import BaseApplicationWindow
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestGameDialogCommon(TestCase):
    def test_get_runner_dropdown(self):
        from lutris.gui.widgets.common import KeyValueDropDown

        dropdown = KeyValueDropDown()
        dropdown.append("", "Select a runner from the list")
        for runner in runners.get_installed():
            dropdown.append(runner.name, "%s (%s)" % (runner.human_name, runner.description))
        installed = runners.get_installed()
        if installed:
            self.assertEqual(dropdown._ids[1], installed[0].name)
            self.assertIn(installed[0].human_name, dropdown._string_list.get_string(1))

    def test_selected_runner_is_listed_even_if_suppressed(self):
        """A game's own runner must be in the list, or the dialog shows a blank runner;
        other suppressed runners stay hidden."""
        with patch("lutris.gui.config.game_info_box.get_installed", return_value=[]):
            self.assertEqual([c[0] for c in GameInfoBox._get_runner_choices()], [""])
            self.assertEqual([c[0] for c in GameInfoBox._get_runner_choices("dolphin")], ["", "dolphin"])

    def test_unknown_selected_runner_is_left_out(self):
        with patch("lutris.gui.config.game_info_box.get_installed", return_value=[]):
            self.assertEqual([c[0] for c in GameInfoBox._get_runner_choices("no_such_runner")], [""])


class TestGameDialog(TestCase):
    def setUp(self):
        lutris_application = LutrisApplication()
        lutris_window = lutris_application.window
        self.dlg = AddGameDialog(lutris_window)
        self.addCleanup(self.dlg.destroy)

    def get_notebook(self):
        return self.dlg.vbox.get_children()[0]

    def get_viewport(self, index):
        children = self.get_notebook().get_children()
        try:
            scrolled_window = children[index]
        except IndexError:
            print("No viewport for index %s" % index)
            print(children)
            raise
        viewport = scrolled_window.get_children()[0]
        return viewport.get_children()[0]

    def get_game_box(self):
        return self.get_viewport(1)

    def test_dialog(self):
        self.assertEqual(self.dlg.notebook.get_current_page(), 0)

    def test_switching_back_to_no_runner_keeps_the_system_tab(self):
        dropdown = self.dlg.info_box.runner_dropdown
        dropdown.set_active_id("linux")
        page_count = self.dlg.notebook.get_n_pages()

        with patch("lutris.gui.config.game_common.QuestionDialog") as question_dialog:
            question_dialog.return_value.result = Gtk.ResponseType.YES
            dropdown.set_active_id("")

        self.assertIsNone(self.dlg.runner_name)
        self.assertEqual(self.dlg.notebook.get_n_pages(), page_count)


class TestBaseApplicationWindow(TestCase):
    # GTK 4 has no public get_current_grab(), but a modal window's grab applies
    # to its window group, so group membership decides what it locks out.
    def test_modal_dialog_elsewhere_does_not_grab_it(self):
        dialog = Gtk.Dialog(modal=True)
        dialog.present()
        window = BaseApplicationWindow(LutrisApplication())
        try:
            self.assertNotIn(dialog, window.get_group().list_windows())
        finally:
            window.destroy()
            dialog.destroy()

    def test_own_modal_dialog_grabs_it(self):
        window = BaseApplicationWindow(LutrisApplication())
        dialog = Gtk.Dialog(modal=True, transient_for=window)
        dialog.present()
        try:
            self.assertIn(dialog, window.get_group().list_windows())
        finally:
            dialog.destroy()
            window.destroy()


class TestSort(TestCase):
    class FakeModel(object):
        def __init__(self, rows):
            self.rows = rows

        def get_value(self, row_index, col_name):
            return self.rows[row_index].cols.get(col_name)

    class FakeRow(object):
        def __init__(self, coldict):
            self.cols = coldict

    def test_sort_strings_with_caps(self):
        row1 = self.FakeRow({"name": "Abc"})
        row2 = self.FakeRow({"name": "Def"})
        model = self.FakeModel([row1, row2])
        assert sort_func(model, 0, 1, "name") == -1

    def test_sort_strings_with_one_caps(self):
        row1 = self.FakeRow({"name": "abc"})
        row2 = self.FakeRow({"name": "Def"})
        model = self.FakeModel([row1, row2])
        assert sort_func(model, 0, 1, "name") == -1

    def test_sort_strings_with_no_caps(self):
        row1 = self.FakeRow({"name": "abc"})
        row2 = self.FakeRow({"name": "def"})
        model = self.FakeModel([row1, row2])
        assert sort_func(model, 0, 1, "name") == -1

    def test_sort_int(self):
        row1 = self.FakeRow({"name": 1})
        row2 = self.FakeRow({"name": 2})
        model = self.FakeModel([row1, row2])
        assert sort_func(model, 0, 1, "name") == -1

    def test_sort_mismatched_types(self):
        row1 = self.FakeRow({"name": "abc"})
        row2 = self.FakeRow({"name": 1})
        model = self.FakeModel([row1, row2])
        with self.assertRaises(TypeError):
            assert sort_func(model, 0, 1, "name") == -1

    def test_both_none(self):
        row1 = self.FakeRow({})
        row2 = self.FakeRow({})
        model = self.FakeModel([row1, row2])
        assert sort_func(model, 0, 1, "name") == 0

    def test_one_none(self):
        row1 = self.FakeRow({})
        row2 = self.FakeRow({"name": "abc"})
        model = self.FakeModel([row1, row2])
        assert sort_func(model, 0, 1, "name") == -1

import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

from lutris.config import LutrisConfig
from lutris.runners.runner import Runner
from lutris.runners.scummvm import scummvm
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestScummvm(TestCase):
    def test_custom_data_dir(self):
        scummvm_runner = scummvm()
        scummvm_runner.config = LutrisConfig()
        scummvm_runner.config.runner_config["datadir"] = "~/custom/scummvm"

        with patch.object(Runner, "get_command", return_value=["scummvm"]):
            self.assertEqual(scummvm_runner.get_scummvm_data_dir(), "~/custom/scummvm")
            self.assertEqual(scummvm_runner.get_command()[1], "--extrapath=~/custom/scummvm")

    def test_no_executable(self):
        with patch.object(Runner, "get_command", return_value=[]):
            self.assertEqual(scummvm().get_command(), [])


DETECT_OUTPUT = """GameID                         Description                                                Full Path
------------------------------ ---------------------------------------------------------- ----------
cryomni3d:versailles           Versailles 1685 (DOS/French)                               /games/x
scumm:atlantis                 Indiana Jones and the Fate of Atlantis (CD/DOS/English)    /games/x
"""


class TestScummvmGameId(TestCase):
    """A game ID that more than one engine has must be given with its engine."""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.temp_dir = temp_dir.name
        self.default_config = os.path.join(self.temp_dir, "scummvm.ini")
        for mock_patch in (
            patch("lutris.services.scummvm.SCUMMVM_CONFIG_FILE", self.default_config),
            patch.object(scummvm, "get_run_data", return_value={"command": ["scummvm"], "env": {}}),
        ):
            mock_patch.start()
            self.addCleanup(mock_patch.stop)
        execute_patch = patch("lutris.runners.scummvm.system.execute", return_value=DETECT_OUTPUT)
        self.execute = execute_patch.start()
        self.addCleanup(execute_patch.stop)

    def get_game_id(self, game_id, args=""):
        runner = scummvm()
        runner.config = LutrisConfig()
        runner.config.game_config.update({"game_id": game_id, "path": "/games/x", "args": args})
        return runner.get_game_id()

    def write_config(self, path, text):
        with open(path, "w", encoding="utf-8") as config_file:
            config_file.write(text)

    def test_engine_is_detected(self):
        self.assertEqual(self.get_game_id("atlantis"), "scumm:atlantis")
        self.assertIn("--path=/games/x", self.execute.call_args.args[0])

    def test_game_id_with_engine_is_left_alone(self):
        self.assertEqual(self.get_game_id("scumm:atlantis"), "scumm:atlantis")
        self.execute.assert_not_called()

    def test_configured_target_is_left_alone(self):
        self.write_config(self.default_config, "[atlantis]\nengineid=scumm\ngameid=atlantis\n")
        self.assertEqual(self.get_game_id("atlantis"), "atlantis")
        self.execute.assert_not_called()

    def test_target_without_engine_is_detected(self):
        gog_config = os.path.join(self.temp_dir, "gog atlantis.ini")
        self.write_config(gog_config, "[atlantis]\ngameid=atlantis\n")
        self.assertEqual(self.get_game_id("atlantis", '-c "%s"' % gog_config), "scumm:atlantis")

    def test_undetected_game_id_is_left_alone(self):
        with self.assertLogs("lutris.util.log", "WARNING"):
            self.assertEqual(self.get_game_id("sq5"), "sq5")

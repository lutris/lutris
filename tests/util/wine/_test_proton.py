import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lutris.util.wine import proton

LUTRIS_ENV = {"HOME": "/home/player", "XDG_DATA_HOME": "/home/player/.local/share"}


@patch.object(proton.LINUX_SYSTEM, "is_flatpak", return_value=False)
class TestUmuFoldersPath(unittest.TestCase):
    """Where Umu keeps its runtime when a game moves its own directories.

    Umu reads XDG_DATA_HOME (HOST_XDG_DATA_HOME under Flatpak) to decide where to
    download the runtime and Proton builds. A game that overrides it to keep its
    saves elsewhere dragged those downloads along with it.
    """

    def get_path(self, env, environ=None):
        with patch.dict(os.environ, LUTRIS_ENV if environ is None else environ, clear=True):
            return proton.get_umu_folders_path(env)

    def test_untouched_environment_is_left_to_umu(self, _is_flatpak):
        self.assertEqual(self.get_path({}), "")
        self.assertEqual(self.get_path(dict(LUTRIS_ENV)), "")

    def test_game_overriding_the_data_home_keeps_umu_in_place(self, _is_flatpak):
        env = dict(LUTRIS_ENV, XDG_DATA_HOME="/games/witcher/data")
        self.assertEqual(self.get_path(env), "/home/player/.local/share")

    def test_game_overriding_home_keeps_umu_in_place(self, _is_flatpak):
        """Umu falls back to Path.home(), so HOME moves the downloads too."""
        env = dict(LUTRIS_ENV, HOME="/games/witcher")
        self.assertEqual(self.get_path(env), "/home/player/.local/share")

    def test_falls_back_to_the_default_share_directory(self, _is_flatpak):
        environ = {"HOME": "/home/player"}
        env = {"XDG_DATA_HOME": "/games/witcher/data"}
        self.assertEqual(self.get_path(env, environ), "/home/player/.local/share")

    def test_nothing_to_point_at_means_nothing_is_set(self, _is_flatpak):
        self.assertEqual(self.get_path({"XDG_DATA_HOME": "/games/x"}, environ={}), "")

    def test_update_proton_env_sets_it_only_when_needed(self, _is_flatpak):
        with patch.dict(os.environ, LUTRIS_ENV, clear=True):
            plain = dict(LUTRIS_ENV)
            proton.update_proton_env("/wine", plain)
            self.assertNotIn("UMU_FOLDERS_PATH", plain)

            moved = dict(LUTRIS_ENV, XDG_DATA_HOME="/games/witcher/data")
            proton.update_proton_env("/wine", moved)
            self.assertEqual(moved["UMU_FOLDERS_PATH"], "/home/player/.local/share")
            # the game still sees the directories it asked for
            self.assertEqual(moved["XDG_DATA_HOME"], "/games/witcher/data")

    def test_an_explicit_setting_is_never_overwritten(self, _is_flatpak):
        with patch.dict(os.environ, LUTRIS_ENV, clear=True):
            env = dict(LUTRIS_ENV, XDG_DATA_HOME="/games/x", UMU_FOLDERS_PATH="/chosen")
            proton.update_proton_env("/wine", env)
            self.assertEqual(env["UMU_FOLDERS_PATH"], "/chosen")


class TestUmuFoldersPathInFlatpak(unittest.TestCase):
    @patch.object(proton.LINUX_SYSTEM, "is_flatpak", return_value=True)
    def test_flatpak_uses_the_host_data_home(self, _is_flatpak):
        environ = {"HOME": "/home/player", "HOST_XDG_DATA_HOME": "/home/player/.local/share"}
        with patch.dict(os.environ, environ, clear=True):
            # XDG_DATA_HOME inside the sandbox is not what Umu reads there
            self.assertEqual(proton.get_umu_folders_path({"XDG_DATA_HOME": "/games/x"}), "")
            moved = {"HOST_XDG_DATA_HOME": "/games/x"}
            self.assertEqual(proton.get_umu_folders_path(moved), "/home/player/.local/share")


INSTALLED_PROTONS = {
    "GE-Proton11-7-x86_64": "/compat/GE-Proton11-7-x86_64",
    "GE-Proton10-34": "/compat/GE-Proton10-34",
}


@patch.object(proton.LINUX_SYSTEM, "arch", "x86_64")
@patch.object(proton, "get_proton_versions", return_value=INSTALLED_PROTONS)
class TestFindProtonVersion(unittest.TestCase):
    """GE-Proton versions are normalized to the bare release tag, while GE-Proton 11
    and later install into '<tag>-<arch>' folders."""

    def test_bare_tag_matches_an_arch_suffixed_folder(self, _versions):
        self.assertEqual(proton.find_proton_version("GE-Proton11-7"), "GE-Proton11-7-x86_64")
        self.assertTrue(proton.is_proton_version("GE-Proton11-7"))

    def test_exact_folder_name_matches(self, _versions):
        self.assertEqual(proton.find_proton_version("GE-Proton10-34"), "GE-Proton10-34")
        self.assertEqual(proton.find_proton_version("GE-Proton11-7-x86_64"), "GE-Proton11-7-x86_64")

    def test_missing_versions_do_not_match(self, _versions):
        self.assertIsNone(proton.find_proton_version("GE-Proton11-8"))
        self.assertIsNone(proton.find_proton_version(""))
        self.assertIsNone(proton.find_proton_version(None))


class TestIsGeProtonRelease(unittest.TestCase):
    def test_release_tags(self):
        self.assertTrue(proton.is_ge_proton_release("GE-Proton11-7"))
        self.assertTrue(proton.is_ge_proton_release("GE-Proton9-26"))

    def test_sentinel_and_other_versions_are_not_releases(self):
        self.assertFalse(proton.is_ge_proton_release("ge-proton"))
        self.assertFalse(proton.is_ge_proton_release("wine-ge-8-26-x86_64"))
        self.assertFalse(proton.is_ge_proton_release("Proton 11.0"))
        self.assertFalse(proton.is_ge_proton_release(None))


class TestSteamCompatDir(unittest.TestCase):
    @patch.object(proton.LINUX_SYSTEM, "is_flatpak", return_value=False)
    def test_follows_xdg_data_home(self, _is_flatpak):
        with patch.dict(os.environ, {"HOME": "/home/player", "XDG_DATA_HOME": "/data"}, clear=True):
            self.assertEqual(proton.get_steam_compat_dir(), "/data/Steam/compatibilitytools.d")

    @patch.object(proton.LINUX_SYSTEM, "is_flatpak", return_value=True)
    def test_flatpak_uses_the_host_data_home(self, _is_flatpak):
        environ = {"HOME": "/home/player", "XDG_DATA_HOME": "/sandbox", "HOST_XDG_DATA_HOME": "/host"}
        with patch.dict(os.environ, environ, clear=True):
            self.assertEqual(proton.get_steam_compat_dir(), "/host/Steam/compatibilitytools.d")


def make_release(*names):
    return {"assets": [{"name": name, "browser_download_url": "https://dl/" + name} for name in names]}


@patch.object(proton.LINUX_SYSTEM, "arch", "x86_64")
class TestGeProtonReleaseUrls(unittest.TestCase):
    def get_urls(self, release):
        with patch.object(proton, "Request") as request:
            request.return_value.get.return_value.json = release
            return proton.get_ge_proton_release_urls("GE-Proton11-7")

    def test_picks_the_build_for_this_architecture(self):
        release = make_release(
            "GE-Proton11-7-aarch64.sha512sum",
            "GE-Proton11-7-aarch64.tar.gz",
            "GE-Proton11-7-x86_64.sha512sum",
            "GE-Proton11-7-x86_64.tar.gz",
        )
        self.assertEqual(
            self.get_urls(release),
            ("https://dl/GE-Proton11-7-x86_64.tar.gz", "https://dl/GE-Proton11-7-x86_64.sha512sum"),
        )

    def test_older_releases_have_no_arch_suffix(self):
        release = make_release("GE-Proton11-7.sha512sum", "GE-Proton11-7.tar.gz")
        self.assertEqual(
            self.get_urls(release), ("https://dl/GE-Proton11-7.tar.gz", "https://dl/GE-Proton11-7.sha512sum")
        )

    def test_no_build_without_a_checksum(self):
        self.assertIsNone(self.get_urls(make_release("GE-Proton11-7-x86_64.tar.gz")))
        self.assertIsNone(self.get_urls({}))


UMU_GAMES = [
    {"name": "Dragon Age: Inquisition", "store": "ea", "appid": "1000659", "umu_id": "umu-1222690"},
    {"name": "Some Humble Game", "store": "humble", "appid": "somegame", "umu_id": "umu-1"},
    {"name": "Some GOG Game", "store": "gog", "appid": "1207658924", "umu_id": "umu-2"},
]


class TestGetGameId(unittest.TestCase):
    """The GAMEID tells umu which game-specific fixes to apply."""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        os.makedirs(os.path.join(temp_dir.name, "umu-games"))
        with open(os.path.join(temp_dir.name, "umu-games/umu-games.json"), "w", encoding="utf-8") as games_file:
            json.dump(UMU_GAMES, games_file)
        runtime_patch = patch.object(proton.settings, "RUNTIME_DIR", temp_dir.name)
        runtime_patch.start()
        self.addCleanup(runtime_patch.stop)

    def get_game_id(self, service, appid):
        return proton.get_game_id(SimpleNamespace(service=service, appid=appid), {})

    def test_stores_named_differently_by_umu_are_matched(self):
        self.assertEqual(self.get_game_id("ea_app", "1000659"), "umu-1222690")
        self.assertEqual(self.get_game_id("humblebundle", "somegame"), "umu-1")

    def test_stores_named_the_same_are_matched(self):
        self.assertEqual(self.get_game_id("gog", "1207658924"), "umu-2")

    def test_unknown_game_gets_the_default(self):
        self.assertEqual(self.get_game_id("gog", "999"), proton.DEFAULT_GAMEID)


class TestBundledVkd3d(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.prefix = self.root / "prefix"
        self.windows = self.prefix / "drive_c" / "windows"
        self.system = self.windows / "system32"
        self.system.mkdir(parents=True)
        self.registry = self.prefix / "system.reg"
        self.registry.write_text("#arch=win64")
        self.wine = self.root / "files" / "bin" / "wine"
        self.wine.parent.mkdir(parents=True)
        self.wine.touch()
        self.dll = "libvkd3d-1.dll"
        for arch in ("x86_64", "i386"):
            folder = self.root / "files" / "lib" / "vkd3d" / (arch + "-windows")
            folder.mkdir(parents=True)
            (folder / self.dll).write_text(arch)
            (folder / "other.dll").touch()

    def install(self):
        proton.ensure_vkd3d_dlls(str(self.prefix), str(self.wine))

    def test_win64_maps_both_architectures(self):
        (self.windows / "syswow64").mkdir()
        self.install()
        self.install()
        self.assertEqual((self.system / self.dll).read_text(), "x86_64")
        self.assertEqual((self.windows / "syswow64" / self.dll).read_text(), "i386")
        self.assertFalse((self.system / "other.dll").exists())

    def test_win32_uses_only_i386(self):
        self.registry.write_text("#arch=win32")
        self.install()
        self.assertEqual((self.system / self.dll).read_text(), "i386")
        self.assertFalse((self.windows / "syswow64").exists())

    def test_existing_dll_is_preserved(self):
        (self.system / self.dll).write_text("custom")
        self.install()
        self.assertEqual((self.system / self.dll).read_text(), "custom")

    def test_dangling_link_is_not_followed(self):
        other = self.root / "unrelated"
        (self.system / self.dll).symlink_to(other)
        self.install()
        self.assertFalse(other.exists())
        self.assertEqual((self.system / self.dll).readlink(), other)

    def test_no_prefix_or_umu_launcher(self):
        proton.ensure_vkd3d_dlls(str(self.prefix), str(self.wine.with_name("umu-run")))
        self.assertFalse((self.system / self.dll).exists())
        self.registry.unlink()
        self.install()
        self.assertFalse((self.system / self.dll).exists())

    def test_compatdata_layout(self):
        inner = self.prefix / "pfx"
        inner.mkdir()
        self.registry.rename(inner / "system.reg")
        (self.prefix / "drive_c").rename(inner / "drive_c")
        self.install()
        self.assertEqual((inner / "drive_c" / "windows" / "system32" / self.dll).read_text(), "x86_64")

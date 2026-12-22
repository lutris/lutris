"""Tests for finding the icon of a platform. See https://github.com/lutris/lutris/issues/3522"""

import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

from lutris import settings
from lutris.gui.widgets import platform_icons
from lutris.gui.widgets.game_cover import GameCoverWidget
from lutris.gui.widgets.platform_icons import PLATFORMS_BY_ICON, get_platform_icon_candidates, split_platforms
from lutris.runners.libretro import RETROARCH_TO_LUTRIS_PLATFORM_MAP
from lutris.runners.openmsx import openmsx
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class PlatformIconsTestCase(TestCase):
    def setUp(self):
        # The names are translated only once, so forget those of other tests
        platform_icons._get_english_names.cache_clear()
        self.addCleanup(platform_icons._get_english_names.cache_clear)


class TestPlatformIconCandidates(PlatformIconsTestCase):
    def test_icon_is_named_after_the_platform_by_default(self):
        self.assertEqual(get_platform_icon_candidates("Sega Game Gear"), ["segagamegear-symbolic"])
        self.assertEqual(get_platform_icon_candidates("Sega Saturn"), ["segasaturn-symbolic"])

    def test_icon_with_a_different_name_comes_second(self):
        self.assertEqual(get_platform_icon_candidates("Nintendo 64"), ["nintendo64-symbolic", "nintendon64-symbolic"])

    def test_names_used_by_libretro_cores(self):
        for system, icon in (("DOS", "ms-dos"), ("PC-98", "necpc-98"), ("MSX", "msx_msx2_msx2+")):
            with self.subTest(system=system):
                platform = RETROARCH_TO_LUTRIS_PLATFORM_MAP.get(system) or system
                self.assertIn(icon + "-symbolic", get_platform_icon_candidates(platform))

    def test_translated_platform(self):
        translations = {"Nintendo 64": "任天堂 64", "Sega Saturn": "世嘉 Saturn"}
        with patch.object(platform_icons, "_", side_effect=lambda text: translations.get(text, text)):
            for english, translated in translations.items():
                with self.subTest(platform=english):
                    # Games added while Lutris was in English keep their English platform
                    self.assertEqual(get_platform_icon_candidates(translated), get_platform_icon_candidates(english))
                    self.assertTrue(get_platform_icon_candidates(translated)[0].isascii())

    def test_english_name_wins_over_a_translation(self):
        # The Greek translation really has this mistake
        with patch.object(platform_icons, "_", side_effect=lambda t: "Nintendo NES" if t == "Nintendo 3DS" else t):
            self.assertEqual(get_platform_icon_candidates("Nintendo NES"), ["nintendones-symbolic"])

    def test_split_platforms(self):
        self.assertEqual(split_platforms("Windows,Linux"), ["Windows", "Linux"])
        self.assertEqual(split_platforms("Windows, Linux"), ["Windows", "Linux"])

    def test_single_platform_with_commas_in_its_name_is_not_split(self):
        [platform] = openmsx.platform_dict
        self.assertEqual(split_platforms(platform), [platform])

    def test_no_platform_is_listed_twice(self):
        platforms = [platform for names in PLATFORMS_BY_ICON.values() for platform in names]
        self.assertEqual(len(platforms), len(set(platforms)))


class TestCoverBadges(PlatformIconsTestCase):
    """Tests which icon files a game cover picks from a runtime with the given icons."""

    def get_badges(self, platform: str, icons: list[str]) -> list[str]:
        with tempfile.TemporaryDirectory() as runtime_dir:
            icon_dir = os.path.join(runtime_dir, "icons/hicolor/symbolic/apps")
            os.makedirs(icon_dir)
            for icon in icons:
                with open(os.path.join(icon_dir, icon + "-symbolic.svg"), "w", encoding="utf-8"):
                    pass
            with (
                patch.object(settings, "RUNTIME_DIR", runtime_dir),
                patch.object(GameCoverWidget, "_platform_icon_paths", {}),
            ):
                paths = GameCoverWidget._get_platform_icon_paths(platform)
            return [os.path.basename(path).removesuffix("-symbolic.svg") for path in paths]

    def test_renamed_icon_is_still_found(self):
        self.assertEqual(self.get_badges("Nintendo 64", ["nintendon64"]), ["nintendon64"])
        self.assertEqual(self.get_badges("Nintendo 64", ["nintendo64"]), ["nintendo64"])

    def test_icon_named_after_the_platform_is_preferred(self):
        self.assertEqual(self.get_badges("Atari Lynx", ["atari800"]), ["atari800"])
        self.assertEqual(self.get_badges("Atari Lynx", ["atari800", "atarilynx"]), ["atarilynx"])

    def test_shared_icon_is_shown_once(self):
        self.assertEqual(
            self.get_badges("Commodore 64, Commodore 128, Windows", ["vice", "windows"]), ["vice", "windows"]
        )

    def test_missing_icon(self):
        self.assertEqual(self.get_badges("Xbox", ["windows"]), [])

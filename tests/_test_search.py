from unittest import TestCase

from lutris.search import GameSearch


class TestGameSearch(TestCase):
    def test_zero_playtime(self):
        game = {"playtime": 0.0}
        self.assertTrue(GameSearch("playtime:0").matches(game))
        self.assertTrue(GameSearch("playtime:<1h").matches(game))
        self.assertTrue(GameSearch("playtime:>=0").matches(game))
        self.assertFalse(GameSearch("playtime:>0").matches(game))

        self.assertFalse(GameSearch("playtime:0").matches({"playtime": None}))
        self.assertFalse(GameSearch("lastplayed:<1h").matches({"lastplayed": None}))

    def test_fractional_playtime(self):
        for text in ("playtime:1.5", "playtime:1.5h", "playtime:1h30m", "playtime:90m", "playtime:>=1.5h"):
            with self.subTest(text=text):
                self.assertTrue(GameSearch(text).matches({"playtime": 1.5}))
                self.assertFalse(GameSearch(text).matches({"playtime": 1.4}))
        self.assertTrue(GameSearch('playtime:"0.5 weeks"').matches({"playtime": 84.2}))
        self.assertFalse(GameSearch('playtime:"0.5 weeks"').matches({"playtime": 90}))

    def test_whole_playtime_is_rounded(self):
        self.assertTrue(GameSearch("playtime:2h").matches({"playtime": 1.6}))
        self.assertFalse(GameSearch("playtime:2h").matches({"playtime": 1.4}))
        self.assertTrue(GameSearch("playtime:2d").matches({"playtime": 40}))

    def test_runner_name_is_case_insensitive(self):
        game = {"runner": "zdoom"}
        for text in ("runner:zdoom", "runner:gzdoom", "runner:GZDoom", "runner:Doom"):
            with self.subTest(text=text):
                self.assertTrue(GameSearch(text).matches(game))
        self.assertTrue(GameSearch('runner:"FS-UAE"').matches({"runner": "fsuae"}))

        self.assertFalse(GameSearch("runner:GZDoom").matches({"runner": "wine"}))
        self.assertFalse(GameSearch("runner:GZDoom").matches({"runner": None}))

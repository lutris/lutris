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

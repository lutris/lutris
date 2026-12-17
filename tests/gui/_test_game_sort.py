from datetime import datetime
from unittest import TestCase

from lutris.gui.game_sort import (
    apply_view_sort,
    get_sort_sensitive_properties,
    normalize_view_sorting,
)


def game(name, installed=True, **fields):
    return {"name": name, "installed": installed, **fields}


class TestNormalizeViewSorting(TestCase):
    def test_defaults_to_name_when_missing(self):
        self.assertEqual(normalize_view_sorting(None), "name")
        self.assertEqual(normalize_view_sorting(""), "name")

    def test_strips_obsolete_text_suffix(self):
        self.assertEqual(normalize_view_sorting("name_text"), "name")
        self.assertEqual(normalize_view_sorting("lastplayed_text"), "lastplayed")

    def test_keeps_known_and_unknown_values(self):
        self.assertEqual(normalize_view_sorting("year"), "year")
        self.assertEqual(normalize_view_sorting("bogus"), "bogus")


class TestSortSensitiveProperties(TestCase):
    def test_properties_per_sort(self):
        cases = {
            "name": {"name", "sortname"},
            "year": {"year"},
            "lastplayed": {"lastplayed", "lastplayed_text"},
            "installed_at": {"installed_at", "installed_at_text"},
            "playtime": {"playtime", "playtime_text"},
        }
        for view_sorting, expected in cases.items():
            with self.subTest(view_sorting=view_sorting):
                self.assertEqual(get_sort_sensitive_properties(view_sorting), expected)

    def test_unknown_sort_has_no_sensitive_properties(self):
        self.assertEqual(get_sort_sensitive_properties("bogus"), set())

    def test_returned_set_is_not_shared(self):
        properties = get_sort_sensitive_properties("name")
        properties.add("extra")
        self.assertEqual(get_sort_sensitive_properties("name"), {"name", "sortname"})


class TestApplyViewSort(TestCase):
    def sort(self, games, view_sorting, reverse=False, installed_first=False, **kwargs):
        return apply_view_sort(games, view_sorting, reverse, installed_first, **kwargs)

    def names(self, games):
        return [g["name"] for g in games]

    def test_name_uses_natural_sort(self):
        games = [game("Mega slap battler 20"), game("Mega slap battler 3")]
        self.assertEqual(
            self.names(self.sort(games, "name")),
            ["Mega slap battler 3", "Mega slap battler 20"],
        )

    def test_name_prefers_sortname(self):
        games = [game("Zed", sortname="Alpha"), game("Beta")]
        self.assertEqual(self.names(self.sort(games, "name")), ["Zed", "Beta"])

    def test_name_falls_back_to_name_without_sortname(self):
        games = [game("Zulu"), game("Alpha", sortname="")]
        self.assertEqual(self.names(self.sort(games, "name")), ["Alpha", "Zulu"])

    def test_name_reverse_order(self):
        games = [game("Alpha"), game("Zeta")]
        self.assertEqual(self.names(self.sort(games, "name", reverse=True)), ["Zeta", "Alpha"])

    def test_name_reverse_order_is_natural_in_reverse(self):
        games = [game("Mega slap battler 3"), game("Mega slap battler 20")]
        self.assertEqual(
            self.names(self.sort(games, "name", reverse=True)),
            ["Mega slap battler 20", "Mega slap battler 3"],
        )

    def test_installed_games_sort_first_ascending(self):
        games = [game("Alpha", installed=False), game("Zeta", installed=True)]
        self.assertEqual(self.names(self.sort(games, "name", installed_first=True)), ["Zeta", "Alpha"])

    def test_installed_games_sort_first_descending(self):
        games = [game("Zeta", installed=False), game("Alpha", installed=True)]
        self.assertEqual(
            self.names(self.sort(games, "name", reverse=True, installed_first=True)),
            ["Alpha", "Zeta"],
        )

    def test_installed_first_can_be_disabled(self):
        games = [game("Alpha", installed=False), game("Zeta", installed=True)]
        self.assertEqual(self.names(self.sort(games, "name", installed_first=False)), ["Alpha", "Zeta"])

    def test_year_sorts_ascending_when_reverse_set(self):
        games = [game("A", year=2019), game("B", year=2020)]
        order = self.sort(games, "year", reverse=True)
        self.assertEqual([g["year"] for g in order], [2019, 2020])

    def test_year_sorts_descending_by_default(self):
        games = [game("A", year=2019), game("B", year=2020)]
        order = self.sort(games, "year")
        self.assertEqual([g["year"] for g in order], [2020, 2019])

    def test_year_accepts_many_formats(self):
        games = [
            game("Int", year=2020),
            game("Str", year="2019"),
            game("Date", year="2018-05-04"),
            game("Datetime", year=datetime(2017, 3, 2)),
            game("Garbage", year="garbage"),
            game("Missing", year=None),
        ]
        order = self.sort(games, "year", reverse=True)
        self.assertEqual(self.names(order)[:4], ["Datetime", "Date", "Str", "Int"])
        self.assertEqual(set(self.names(order)[4:]), {"Garbage", "Missing"})

    def test_year_falls_back_to_service_release_date(self):
        class FakeService:
            def get_game_release_date(self, item):
                return "2015-03-01" if item["name"] == "From service" else None

        games = [game("In database", year=2018), game("From service")]
        order = self.sort(games, "year", reverse=True, service=FakeService())
        self.assertEqual(self.names(order), ["From service", "In database"])

    def test_numeric_sorts(self):
        for field in ("lastplayed", "installed_at", "playtime"):
            with self.subTest(field=field):
                games = [game("High", **{field: 300.5}), game("Low", **{field: "10.25"})]
                order = self.sort(games, field, reverse=True)
                self.assertEqual(self.names(order), ["Low", "High"])

    def test_missing_values_use_defaults(self):
        games = [game("Present", playtime=10.0), game("Missing")]
        order = self.sort(games, "playtime", reverse=True)
        self.assertEqual(self.names(order), ["Missing", "Present"])

    def test_obsolete_sort_tolerated_as_blank(self):
        games = [game("Beta"), game("Alpha")]
        order = self.sort(games, "bogus")
        self.assertEqual(self.names(order), ["Beta", "Alpha"])

    def test_resolver_maps_service_games(self):
        games = {
            "a": game("Zeta"),
            "b": game("Alpha"),
        }
        order = apply_view_sort(["a", "b"], "name", False, False, resolver=games.get)
        self.assertEqual(order, ["b", "a"])

    def test_resolver_returning_none_is_treated_as_blank(self):
        games = {"a": game("Alpha")}
        order = apply_view_sort(["a", "unknown"], "name", False, False, resolver=games.get)
        self.assertEqual(order, ["unknown", "a"])

    def test_default_resolver_sorts_game_dicts(self):
        games = [game("Beta"), game("Alpha")]
        self.assertEqual(self.names(self.sort(games, "name")), ["Alpha", "Beta"])

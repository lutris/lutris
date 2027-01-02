import hashlib
import os
import tempfile
import zipfile
from collections import OrderedDict
from unittest import TestCase
from unittest.mock import patch

from lutris.util import fileio, strings, system
from lutris.util.steam import vdfutils
from lutris.util.wine import wine


class TestFileUtils(TestCase):
    def test_file_ids_are_correctly_transformed(self):
        file_id = "foo-bar"
        self.assertEqual(system.python_identifier(file_id), "foo-bar")

        file_id = "${foo-bar}"
        self.assertEqual(system.python_identifier(file_id), "${foo_bar}")

        file_id = "${foo-bar} ${a-b}"
        self.assertEqual(system.python_identifier(file_id), "${foo_bar} ${a_b}")

        file_id = "${foo-bar} a-b"
        self.assertEqual(system.python_identifier(file_id), "${foo_bar} a-b")

        file_id = "${foo-bar-bang}"
        self.assertEqual(system.python_identifier(file_id), "${foo_bar_bang}")

        file_id = "${foo-bar bang}"
        self.assertEqual(system.python_identifier(file_id), "${foo-bar bang}")

    def test_file_ids_are_substitued(self):
        fileid = "${foo-bar}"
        _files = {"foo-bar": "/foo/bar"}
        self.assertEqual(system.substitute(fileid, _files), "/foo/bar")

    def test_md5_of_a_file_in_a_zip(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            archive_path = os.path.join(temp_dir, "roms.zip")
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("game.rom", b"file content")

            self.assertEqual(system.get_md5_in_zip(archive_path), hashlib.md5(b"file content").hexdigest())

    def test_md5_of_a_zip_whose_first_entry_is_a_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            archive_path = os.path.join(temp_dir, "roms.zip")
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("roms/", b"")
                archive.writestr("roms/game.rom", b"file content")

            self.assertEqual(system.get_md5_in_zip(archive_path), hashlib.md5(b"file content").hexdigest())

    def test_md5_of_an_empty_zip_file_is_unknown(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            archive_path = os.path.join(temp_dir, "empty.zip")
            with zipfile.ZipFile(archive_path, "w"):
                pass

            self.assertIsNone(system.get_md5_in_zip(archive_path))

    def test_md5_of_a_zip_holding_only_directories_is_unknown(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            archive_path = os.path.join(temp_dir, "directories.zip")
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("roms/", b"")

            self.assertIsNone(system.get_md5_in_zip(archive_path))


class TestSteamUtils(TestCase):
    def test_dict_to_vdf(self):
        appstate = OrderedDict()
        userconfig = OrderedDict()
        userconfig["gameid"] = "13240"
        userconfig["name"] = "Unreal Tournament"
        appstate["UserConfig"] = userconfig
        appstate["StateFlags"] = "4"
        appstate["appID"] = "13240"
        dict_data = OrderedDict()
        dict_data["AppState"] = appstate

        expected_vdf = """"AppState"
{
\t"UserConfig"
\t{
\t\t"gameid"\t\t"13240"
\t\t"name"\t\t"Unreal Tournament"
\t}
\t"StateFlags"\t\t"4"
\t"appID"\t\t"13240"
}"""
        vdf_data = vdfutils.to_vdf(dict_data)
        self.assertEqual(vdf_data.strip(), expected_vdf.strip())


class TestStringUtils(TestCase):
    def test_slugify_with_nonwestern_name(self):
        name = "メイド☆ぱらだいす ～目指せ！メイドナンバーワン！～"
        slug = strings.slugify(name)
        self.assertTrue(len(slug) > 0)

    def test_slugify_tells_nonwestern_names_with_the_same_number_apart(self):
        names = ["Ведьмак 3", "Готика 3", "三国志14", "信长之野望14", "Метро - Исход", "Сталкер - Зов Припяти"]
        slugs = [strings.slugify(name) for name in names]
        self.assertEqual(len(set(slugs)), len(names), slugs)
        # The same name must always give the same slug, and a slug must stay as it is
        self.assertEqual([strings.slugify(name) for name in names], slugs)
        self.assertEqual([strings.slugify(slug) for slug in slugs], slugs)

    def test_slugify_keeps_numbers_and_latin_letters(self):
        for name, slug in (
            ("1942", "1942"),
            ("2048™", "2048"),
            ("720°", "720"),
            ("Quake™ 3", "quake-3"),
            ("Pokémon 3", "pokemon-3"),
            ("Half-Life 2: Эпизод 1", "half-life-2-1"),
        ):
            with self.subTest(name=name):
                self.assertEqual(strings.slugify(name), slug)

    def test_gtk_safe_urls(self):
        self.assertEqual(strings.gtk_safe_urls("foo bar"), "foo bar")
        self.assertEqual(
            strings.gtk_safe_urls("foo http://lutris.net bar"),
            'foo <a href="http://lutris.net">http://lutris.net</a> bar',
        )
        self.assertEqual(
            strings.gtk_safe_urls("http://lutris.net"), '<a href="http://lutris.net">http://lutris.net</a>'
        )
        text = "foo http://lutris.net bar http://strycore.com"
        expected = (
            'foo <a href="http://lutris.net">http://lutris.net</a> '
            'bar <a href="http://strycore.com">http://strycore.com</a>'
        )
        self.assertEqual(strings.gtk_safe_urls(text), expected)
        text = "foo https://mega.nz/file/abc#key~1 bar"
        expected = 'foo <a href="https://mega.nz/file/abc#key~1">https://mega.nz/file/abc#key~1</a> bar'
        self.assertEqual(strings.gtk_safe_urls(text), expected)

    @staticmethod
    def _link(url):
        escaped = strings.gtk_safe(url)
        return f'<a href="{escaped}">{escaped}</a>'

    def test_gtk_safe_urls_keeps_every_url_character(self):
        # RFC 3986 section 2: unreserved and reserved characters, plus "%" for percent-encoding
        for char in "ABCXYZabcxyz0189-._~:/?#[]@!$&'()*+,;=%":
            with self.subTest(char=char):
                url = f"http://a.com/x{char}y"
                self.assertEqual(strings.gtk_safe_urls(url), self._link(url))

    def test_gtk_safe_urls_ends_link_at_non_url_characters(self):
        # None of these may appear unencoded in a URL, so the link stops before them
        for char in ' \t\n<>"^\\`{|}é':
            with self.subTest(char=char):
                text = f"http://a.com/x{char}y"
                self.assertEqual(
                    strings.gtk_safe_urls(text), self._link("http://a.com/x") + strings.gtk_safe(f"{char}y")
                )

    def test_gtk_safe_urls_with_html_in_text(self):
        # Some installer descriptions contain HTML links; the tags must not end up in the URL
        url = "https://outstar.itch.io/lootkeeper"
        self.assertEqual(
            strings.gtk_safe_urls(f'<a href="{url}">{url}</a>'),
            f"&lt;a href=&quot;{self._link(url)}&quot;&gt;{self._link(url)}&lt;/a&gt;",
        )
        url = "http://www.fullyramblomatic.com/6days/"
        self.assertEqual(
            strings.gtk_safe_urls(f"<a href={url}>fullyramblomatic.com</a>"),
            f"&lt;a href={self._link(url)}&gt;fullyramblomatic.com&lt;/a&gt;",
        )
        self.assertEqual(strings.gtk_safe_urls("<http://lutris.net>"), f"&lt;{self._link('http://lutris.net')}&gt;")

    def test_gtk_safe_urls_escapes_markup(self):
        self.assertEqual(
            strings.gtk_safe_urls("<b>x</b> http://a.com/?a=1&b=2"),
            '&lt;b&gt;x&lt;/b&gt; <a href="http://a.com/?a=1&amp;b=2">http://a.com/?a=1&amp;b=2</a>',
        )

    def test_gtk_safe_urls_links_only_http_and_https(self):
        self.assertEqual(strings.gtk_safe_urls("https://a.com"), self._link("https://a.com"))
        for text in ("ftp://a.com", "www.a.com", "file:///home/a"):
            with self.subTest(text=text):
                self.assertEqual(strings.gtk_safe_urls(text), text)

    def test_is_valid_pango_markup(self):
        for text in (
            "",
            "foo bar",
            "<b>foo</b> &amp; <i>bar</i>",
            'foo <a href="https://lutris.net/?a=1&amp;b=2" title="Lutris">bar</a>',
            "【foo】 <b>bar</b>",
        ):
            with self.subTest(text=text):
                self.assertTrue(strings.is_valid_pango_markup(text))

        for text in (
            "foo & bar",
            "【foo】【bar】【baz】【qux】 foo & bar",  # many more bytes than characters
            "<b>foo",
            'foo <a href="https://lutris.net>bar</a>',
            '<a href="https://lutris.net/?a=1&b=2">foo</a>',
            '<a target="_blank" href="https://lutris.net">foo</a>',
            '<pref name="foo">bar</pref>',
        ):
            with self.subTest(text=text):
                self.assertFalse(strings.is_valid_pango_markup(text))

    def test_get_formatted_playtime(self):
        self.assertEqual(strings.get_formatted_playtime(None), strings.NO_PLAYTIME)
        self.assertEqual(strings.get_formatted_playtime(1.0), "1 hour")
        self.assertEqual(strings.get_formatted_playtime(2.0), "2 hours")
        self.assertEqual(strings.get_formatted_playtime("1.04"), "1 hour 2 minutes")
        self.assertEqual(strings.get_formatted_playtime("-"), strings.NO_PLAYTIME)
        self.assertEqual(strings.get_formatted_playtime(0.5), "30 minutes")
        self.assertEqual(strings.get_formatted_playtime(1.5), "1 hour 30 minutes")
        self.assertEqual(strings.get_formatted_playtime(45.90), "45 hours 54 minutes")

    def test_parse_playtime(self):
        self.assertEqual(strings.parse_playtime("0"), 0)
        self.assertEqual(strings.parse_playtime("2.5"), 2.5)
        self.assertEqual(strings.parse_playtime("30m"), 0.5)
        self.assertEqual(strings.parse_playtime("30 min"), 0.5)
        self.assertEqual(strings.parse_playtime("30 minutes"), 0.5)
        self.assertEqual(strings.parse_playtime("1 hour"), 1)
        self.assertEqual(strings.parse_playtime("1h"), 1)
        self.assertEqual(strings.parse_playtime("1 hour 30 minutes"), 1.5)
        self.assertEqual(strings.parse_playtime("1hour 30minutes"), 1.5)
        self.assertEqual(strings.parse_playtime("1hour30minutes"), 1.5)
        self.assertEqual(strings.parse_playtime("1hour30minute"), 1.5)
        self.assertEqual(strings.parse_playtime("1HoUr30MiNuTe"), 1.5)
        self.assertEqual(strings.parse_playtime("1h30min"), 1.5)
        self.assertEqual(strings.parse_playtime("1h30m"), 1.5)
        self.assertEqual(strings.parse_playtime("1H30M"), 1.5)
        self.assertEqual(strings.parse_playtime("1 h 30 m"), 1.5)
        self.assertEqual(strings.parse_playtime("2h45m"), 2.75)
        self.assertEqual(strings.parse_playtime("2h45"), 2.75)
        self.assertEqual(strings.parse_playtime("2:45"), 2.75)

    def test_parse_localized_playtime(self):
        # The final sigma in the Greek translation of "hours" changes under casefold().
        translations = {"hours": "ώρες", "minutes": "λεπτά"}
        with patch.object(strings, "_", lambda text: translations.get(text, text)):
            text = strings.get_formatted_playtime(2.5)
            self.assertEqual(text, "2 ώρες 30 λεπτά")
            self.assertEqual(strings.parse_playtime(text), 2.5)
            self.assertEqual(strings.parse_playtime(text.upper()), 2.5)

    def test_computer_size(self):
        self.assertEqual(strings.computer_size("512 bytes"), 512)
        self.assertEqual(strings.computer_size("1024"), 1024)
        self.assertEqual(strings.computer_size("1 kb"), 1024)
        self.assertEqual(strings.computer_size("1.5 kB"), 1536)
        self.assertEqual(strings.computer_size("2 MB"), 2 * 1024**2)
        self.assertEqual(strings.computer_size("1.14 GB"), int(1.14 * 1024**3))
        self.assertEqual(strings.computer_size("0"), 0)
        self.assertEqual(strings.computer_size("not a size"), 0)


class TestVersionSort(TestCase):
    def test_parse_version(self):
        self.assertEqual(wine.parse_wine_version("3.6-staging"), ([3, 6], "-staging", ""))

    def test_versions_are_correctly_sorted(self):
        versions = ["1.8", "1.7.4", "1.9.1", "1.9.10", "1.9.4"]
        versions = wine.version_sort(versions)
        self.assertEqual(versions[0], "1.7.4")
        self.assertEqual(versions[1], "1.8")
        self.assertEqual(versions[2], "1.9.1")
        self.assertEqual(versions[3], "1.9.4")
        self.assertEqual(versions[4], "1.9.10")

    def test_version_sorting_supports_extra_strings(self):
        versions = ["1.8", "1.8-staging", "1.7.4", "1.9.1", "1.9.10-staging", "1.9.10", "1.9.4", "staging-1.9.4"]
        versions = wine.version_sort(versions)
        self.assertEqual(versions[0], "1.7.4")
        self.assertEqual(versions[1], "1.8")
        self.assertEqual(versions[2], "1.8-staging")
        self.assertEqual(versions[3], "1.9.1")
        self.assertEqual(versions[4], "1.9.4")
        self.assertEqual(versions[5], "staging-1.9.4")
        self.assertEqual(versions[6], "1.9.10")
        self.assertEqual(versions[7], "1.9.10-staging")

    def test_versions_can_be_reversed(self):
        versions = ["1.9", "1.6", "1.7", "1.8"]
        versions = wine.version_sort(versions, reverse=True)
        self.assertEqual(versions[0], "1.9")
        self.assertEqual(versions[3], "1.6")


class TestEvilConfigParser(TestCase):
    def setUp(self):
        self.config_path = os.path.join(os.path.dirname(__file__), "test.ini")

    def tearDown(self):
        if os.path.exists(self.config_path):
            os.remove(self.config_path)

    def test_config_parse_can_write_to_disk(self):
        parser = fileio.EvilConfigParser(dict_type=fileio.MultiOrderedDict)
        parser.add_section("Test")
        parser.set("Test", "key", "value")
        with open(self.config_path, "wb") as config:
            parser.write(config)


class TestUnpackDependencies(TestCase):
    def test_single_dependency(self):
        string = "quake"
        dependencies = strings.unpack_dependencies(string)
        self.assertEqual(dependencies, ["quake"])

    def test_multiple_dependencies(self):
        string = "quake,  quake-1,quake-steam, quake-gog   "
        dependencies = strings.unpack_dependencies(string)
        self.assertEqual(dependencies, ["quake", "quake-1", "quake-steam", "quake-gog"])

    def test_dependency_options(self):
        string = "quake,  quake-1,quake-steam | quake-gog|quake-humble   "
        dependencies = strings.unpack_dependencies(string)
        self.assertEqual(dependencies, ["quake", "quake-1", ("quake-steam", "quake-gog", "quake-humble")])

    def test_strips_extra_commas(self):
        string = ", , , ,, ,,,,quake,  quake-1,quake-steam | quake-gog|quake-humble |||| , |, | ,|,| ,  "
        dependencies = strings.unpack_dependencies(string)
        self.assertEqual(dependencies, ["quake", "quake-1", ("quake-steam", "quake-gog", "quake-humble")])


class TestSubstitute(TestCase):
    def test_can_sub_game_files_with_dashes_in_key(self):
        replacements = {"steam-data": "/tmp"}
        self.assertEqual(system.substitute("--path=$steam-data", replacements), "--path=/tmp")

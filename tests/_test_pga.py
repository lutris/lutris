import os
import unittest
from sqlite3 import OperationalError

from lutris import settings
from lutris.database import games as games_db
from lutris.database import schema, sql
from lutris.game import Game
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class DatabaseTester(unittest.TestCase):
    def setUp(self):
        # The side files belong to the database: leaving a write-ahead log behind while the
        # database itself is removed would make the next test start from a stale log.
        for suffix in ("", "-wal", "-shm"):
            path = settings.DB_PATH + suffix
            if os.path.exists(path):
                os.remove(path)
        schema.syncdb()


class TestPersonnalGameArchive(DatabaseTester):
    def test_add_game(self):
        games_db.add_game(name="LutrisTest", runner="Linux")
        game_list = games_db.get_games()
        game_names = [item["name"] for item in game_list]
        self.assertTrue("LutrisTest" in game_names)

    def test_delete_game(self):
        game_id = games_db.add_game(name="LutrisTest", runner="Linux")
        games_db.delete_game(game_id)
        game_list = games_db.get_games()
        self.assertEqual(len(game_list), 0)

    def test_get_game_list(self):
        self.game_id = games_db.add_game(name="LutrisTest", runner="Linux")
        game_list = games_db.get_games()
        self.assertEqual(game_list[0]["id"], self.game_id)
        self.assertEqual(game_list[0]["slug"], "lutristest")
        self.assertEqual(game_list[0]["name"], "LutrisTest")
        self.assertEqual(game_list[0]["runner"], "Linux")

    def test_filter(self):
        games_db.add_game(name="foobar", runner="Linux")
        games_db.add_game(name="bang", runner="Linux")
        game_list = games_db.get_games(searches={"name": "bang"})
        self.assertEqual(len(game_list), 1)
        self.assertEqual(game_list[0]["name"], "bang")

    def test_can_filter_by_installed_games(self):
        games_db.add_game(name="installed_game", runner="Linux", installed=1)
        games_db.add_game(name="bang", runner="Linux", installed=0)
        game_list = games_db.get_games(filters={"installed": 1})
        self.assertEqual(len(game_list), 1)
        self.assertEqual(game_list[0]["name"], "installed_game")

    def test_exclude_service_includes_null_service_games(self):
        games_db.add_game(name="manual_game", runner="Linux")
        games_db.add_game(name="steam_game", runner="Linux", service="steam")
        games_db.add_game(name="gog_game", runner="Linux", service="gog")
        game_list = games_db.get_games(excludes={"service": {"steam"}})
        game_names = {g["name"] for g in game_list}
        self.assertIn("manual_game", game_names)
        self.assertIn("gog_game", game_names)
        self.assertNotIn("steam_game", game_names)

    def test_exclude_multiple_services_includes_null_service_games(self):
        games_db.add_game(name="manual_game", runner="Linux")
        games_db.add_game(name="steam_game", runner="Linux", service="steam")
        games_db.add_game(name="gog_game", runner="Linux", service="gog")
        game_list = games_db.get_games(excludes={"service": {"steam", "gog"}})
        game_names = {g["name"] for g in game_list}
        self.assertIn("manual_game", game_names)
        self.assertNotIn("steam_game", game_names)
        self.assertNotIn("gog_game", game_names)

    def test_game_with_same_slug_is_updated(self):
        games_db.add_game(name="some game", runner="linux")
        game = games_db.get_game_by_field("some-game", "slug")
        self.assertIsNotNone(game)
        self.assertFalse(game["directory"])
        games_db.add_or_update(name="some game", runner="linux", directory="/foo")
        game = games_db.get_game_by_field("some-game", "slug")
        self.assertIsNotNone(game)
        self.assertEqual(game["directory"], "/foo")


class TestGameNotes(DatabaseTester):
    def test_game_without_notes(self):
        game = Game(games_db.add_game(name="LutrisTest", runner="linux"))
        self.assertEqual(game.notes, "")
        self.assertEqual(game.notes_updated_at, 0)

    def test_notes_are_saved(self):
        game_id = games_db.add_game(name="LutrisTest", runner="linux")
        game = Game(game_id)
        game.notes = "Add /x64 to the arguments"
        game.save()
        saved_game = Game(game_id)
        self.assertEqual(saved_game.notes, "Add /x64 to the arguments")
        self.assertEqual(saved_game.notes_updated_at, game.notes_updated_at)

    def test_changing_notes_updates_timestamp(self):
        game = Game(games_db.add_game(name="LutrisTest", runner="linux"))
        game.notes = "First note"
        game.notes_updated_at = 1
        game.notes = "Second note"
        self.assertGreater(game.notes_updated_at, 1)

    def test_unchanged_notes_keep_timestamp(self):
        game = Game(games_db.add_game(name="LutrisTest", runner="linux"))
        game.notes = "Same note"
        game.notes_updated_at = 1
        game.notes = "Same note"
        self.assertEqual(game.notes_updated_at, 1)


class TestDbCreator(DatabaseTester):
    def test_can_generate_fields(self):
        text_field = schema.field_to_string("name", "TEXT")
        self.assertEqual(text_field, "name TEXT")

        id_field = schema.field_to_string("id", "INTEGER", indexed=True)
        self.assertEqual(id_field, "id INTEGER PRIMARY KEY")

    def test_can_create_table(self):
        fields = [{"name": "id", "type": "INTEGER", "indexed": True}, {"name": "name", "type": "TEXT"}]
        schema.create_table("testing", fields)
        sql.db_insert(settings.DB_PATH, "testing", {"name": "testok"})
        results = sql.db_select(settings.DB_PATH, "testing", fields=["id", "name"])
        self.assertEqual(results[0]["name"], "testok")


class TestMigration(DatabaseTester):
    def setUp(self):
        super().setUp()
        self.tablename = "basetable"
        self.schema = [
            {"name": "id", "type": "INTEGER", "indexed": True},
            {
                "name": "name",
                "type": "TEXT",
            },
        ]

    def create_table(self):
        schema.create_table(self.tablename, self.schema)

    def test_get_schema(self):
        self.create_table()
        _schema = schema.get_schema(self.tablename)
        self.assertEqual(_schema[0]["name"], "id")
        self.assertEqual(_schema[0]["type"], "INTEGER")
        self.assertEqual(_schema[1]["name"], "name")
        self.assertEqual(_schema[1]["type"], "TEXT")

    def test_add_field(self):
        self.create_table()
        field = {"name": "counter", "type": "INTEGER"}
        sql.add_field(settings.DB_PATH, self.tablename, field)
        _schema = schema.get_schema(self.tablename)
        self.assertEqual(_schema[2]["name"], "counter")
        self.assertEqual(_schema[2]["type"], "INTEGER")

    def test_cant_add_existing_field(self):
        self.create_table()
        field = {"name": "name", "type": "TEXT"}
        with self.assertRaises(OperationalError):
            sql.add_field(settings.DB_PATH, self.tablename, field)

    def test_cant_create_empty_table(self):
        with self.assertRaises(OperationalError):
            schema.create_table("emptytable", [])

    def test_can_know_if_table_exists(self):
        self.create_table()
        self.assertTrue(schema.get_schema(self.tablename))
        self.assertFalse(schema.get_schema("notatable"))

    def test_can_migrate(self):
        self.create_table()
        self.schema.append({"name": "new_field", "type": "TEXT"})
        migrated = schema.migrate(self.tablename, self.schema)
        _schema = schema.get_schema(self.tablename)
        self.assertEqual(_schema[2]["name"], "new_field")
        self.assertEqual(migrated, ["new_field"])

    def test_notes_are_added_to_existing_games(self):
        os.remove(settings.DB_PATH)
        old_schema = [f for f in schema.DATABASE["games"] if f["name"] not in ("notes", "notes_updated_at")]
        schema.create_table("games", old_schema)
        game_id = games_db.add_game(name="LutrisTest", runner="linux")
        schema.syncdb()
        game = games_db.get_game_by_field(game_id, "id")
        self.assertIsNone(game["notes"])
        self.assertIsNone(game["notes_updated_at"])

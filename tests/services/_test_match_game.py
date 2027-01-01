from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from lutris import settings
from lutris.database import schema, sql
from lutris.database.games import add_game, get_game_by_field
from lutris.database.services import ServiceGameCollection
from lutris.services.gog import GOGService

APPID = "1207658930"
SLUG = "test-game"


class TestMatchGame(TestCase):
    """match_game links Lutris games to a service's library by installer slug, but must
    not take over a game that another service already owns."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = patch.object(settings, "DB_PATH", str(Path(directory.name) / "pga.db"))
        patcher.start()
        self.addCleanup(patcher.stop)
        schema.syncdb()
        sql.db_insert(settings.DB_PATH, "service_games", {"service": "gog", "appid": APPID, "name": "Test Game"})
        self.service_game = ServiceGameCollection.get_game("gog", APPID)

    def match(self):
        GOGService().match_game(self.service_game, {"slug": SLUG})

    def test_game_with_no_service_is_claimed(self):
        game_id = add_game(name="Test Game", slug=SLUG, installer_slug="test-game-gog", runner="linux")

        self.match()

        game = get_game_by_field(game_id, "id")
        self.assertEqual(game["service"], "gog")
        self.assertEqual(game["service_id"], APPID)

    def test_game_with_empty_service_is_claimed(self):
        # Most games saved without a service store an empty string rather than NULL
        game_id = add_game(name="Test Game", slug=SLUG, installer_slug="test-game-gog", runner="linux", service="")

        self.match()

        game = get_game_by_field(game_id, "id")
        self.assertEqual(game["service"], "gog")
        self.assertEqual(game["service_id"], APPID)

    def test_game_owned_by_another_service_is_left_alone(self):
        # e.g. a Humble install of a game whose installer slug happens to contain "gog"
        game_id = add_game(
            name="Test Game",
            slug=SLUG,
            installer_slug="test-game-humble-gog-fix",
            runner="linux",
            service="humblebundle",
            service_id="test_game",
        )

        self.match()

        game = get_game_by_field(game_id, "id")
        self.assertEqual(game["service"], "humblebundle")
        self.assertEqual(game["service_id"], "test_game")

    def test_service_game_is_linked_to_lutris_slug(self):
        self.match()

        self.assertEqual(ServiceGameCollection.get_game("gog", APPID)["lutris_slug"], SLUG)

"""Merges library entries that stand for the same game"""

from lutris.database import categories as categories_db
from lutris.database.games import update_existing
from lutris.game import Game


def merge_library_data(source: Game, target: Game) -> None:
    """Copy what the user would miss from 'source', which is about to be removed, to 'target'.

    This is meant for worker threads, so it does not emit any signal."""
    # Both entries can include the same play sessions: Steam reports the total playtime for every
    # entry, and the Lutris.net library is shared between computers. Adding them up could count
    # sessions twice.
    target.playtime = max(source.playtime or 0, target.playtime or 0)
    target.lastplayed = max(source.lastplayed or 0, target.lastplayed or 0)
    # Keep both notes, unless one already contains the other
    if source.notes and source.notes not in target.notes:
        target.notes = "\n\n".join(notes for notes in (target.notes, source.notes) if notes)
    # Game.save() would emit a signal, so only write the changed fields
    update_existing(
        id=target.id,
        playtime=target.playtime,
        lastplayed=target.lastplayed,
        notes=target.notes,
        notes_updated_at=target.notes_updated_at,
    )

    # Lutris stores favorites and hidden games as categories, too
    category_ids = {category["name"]: int(category["id"]) for category in categories_db.get_categories()}
    source_categories = set(categories_db.get_categories_in_game(source.id))
    target_categories = set(categories_db.get_categories_in_game(target.id))
    for name in source_categories - target_categories - {".hidden"}:
        categories_db.add_game_to_category(target.id, category_ids[name], no_signal=True)
    if ".hidden" in target_categories - source_categories:
        # The user could see the game through the other entry, so it must stay visible
        categories_db.remove_category_from_game(target.id, category_ids[".hidden"], no_signal=True)

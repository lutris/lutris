"""Gtk.GridView based game grid."""

# pylint: disable=no-member
from gi.repository import Gtk, Pango

from lutris.gui.views.base import GameView
from lutris.gui.widgets.game_cover import GameCoverWidget
from lutris.util.log import logger


class GameGridView(Gtk.GridView, GameView):  # type:ignore[misc]
    """Main games grid as a Gtk.GridView."""

    __gsignals__ = GameView.__gsignals__

    # Floor for the per-cell width so labels don't collapse to the cover's
    # natural width at icon zoom levels (where covers can be as narrow as 32px).
    MIN_CELL_WIDTH = 70

    def __init__(self, store, hide_text: bool = False) -> None:
        Gtk.GridView.__init__(self)
        GameView.__init__(self)

        self.hide_text = hide_text
        self.add_css_class("lutris-game-grid")

        self._bound_covers: set[GameCoverWidget] = set()
        self._launching_game_ids: set[str] = set()
        self._show_badges = True
        self.sort_model: Gtk.SortListModel | None = None
        self.selection: Gtk.MultiSelection | None = None

        GameView.set_game_store(self, store)
        self.set_factory(self._make_factory())
        self._rebind_model(store)

        self.connect_signals()
        self.connect("activate", self._on_activate)

    def set_game_store(self, game_store):
        super().set_game_store(game_store)
        self._rebind_model(game_store)
        # Cell dimensions come from the current service_media, so every bound
        # cover widget needs to track it on zoom changes; the enclosing box
        # also gets its size pinned to a fixed (width, height) so GridView's
        # row measurement stays consistent regardless of which captions
        # happen to be sampled.
        size = game_store.service_media.size
        cell_width = self._cell_width(size[0])
        for cover in self._bound_covers:
            cover.set_expected_size(size[0], size[1])
            box = cover.get_parent()
            if box is None:
                continue
            label = cover.get_next_sibling()
            cell_height = size[1]
            if isinstance(label, Gtk.Label):
                two_line_height = self._label_two_line_height(label)
                label.set_size_request(-1, two_line_height)
                cell_height += box.get_spacing() + two_line_height
            box.set_size_request(cell_width, cell_height)

    def _cell_width(self, media_width: int) -> int:
        if self.hide_text:
            return media_width
        return max(media_width, self.MIN_CELL_WIDTH)

    @staticmethod
    def _label_two_line_height(label: Gtk.Label) -> int:
        """Pixel height for two lines of this label's font as the label
        itself would actually report it. We need this to match the
        label's own natural-height measurement *exactly* — any
        underestimate leaves a min/nat gap on the cell box, which kicks
        GridView into a high-frequency remeasure loop that manifests as
        flicker on scrollbar drag.

        Computing from Pango font metrics (ascent+descent or get_height)
        comes out a few pixels short of what Gtk.Label.measure()
        actually returns, presumably because the label/Pango layout
        adds line padding we don't account for. Easier to just give the
        label two lines of text, ask it for its natural vertical size,
        and use that."""
        saved = label.get_label()
        label.set_label("M\nM")
        _, natural, _, _ = label.measure(Gtk.Orientation.VERTICAL, -1)
        label.set_label(saved)
        return natural

    def _rebind_model(self, game_store) -> None:
        self.sort_model = Gtk.SortListModel.new(game_store.list_store, None)
        self.selection = Gtk.MultiSelection(model=self.sort_model)
        self.selection.connect("selection-changed", self._on_selection_changed)
        self.set_model(self.selection)

    def _make_factory(self) -> Gtk.SignalListItemFactory:
        factory = Gtk.SignalListItemFactory()

        def on_setup(_factory, list_item):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.set_halign(Gtk.Align.CENTER)
            box.set_valign(Gtk.Align.START)

            cover = GameCoverWidget()
            cover.set_halign(Gtk.Align.CENTER)
            size = self.game_store.service_media.size
            cover.set_expected_size(size[0], size[1])
            box.append(cover)

            cell_width = self._cell_width(size[0])
            cell_height = size[1]
            if not self.hide_text:
                label = Gtk.Label(xalign=0.5, yalign=0, use_markup=True)
                label.set_ellipsize(Pango.EllipsizeMode.END)
                label.set_wrap(True)
                label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                label.set_lines(2)
                label.set_justify(Gtk.Justification.CENTER)
                label.set_max_width_chars(1)
                label.set_hexpand(True)
                # Pin the label to a 2-line area: short titles render in
                # line 1 with line 2 left empty, long titles wrap. Pinning
                # to the label's own measured 2-line natural keeps min and
                # natural equal — see _label_two_line_height for why that
                # matters.
                two_line_height = self._label_two_line_height(label)
                label.set_size_request(-1, two_line_height)
                box.append(label)
                cell_height += box.get_spacing() + two_line_height
            box.set_size_request(cell_width, cell_height)

            list_item.set_child(box)

        def on_bind(_factory, list_item):
            box = list_item.get_child()
            cover = box.get_first_child()
            item = list_item.get_item()
            # Stash the bound item on box and cover so right-click can map
            # pick() to a row from any descendant of the cell.
            box._bound_item = item  # type: ignore[attr-defined]
            cover._bound_item = item  # type: ignore[attr-defined]
            self._bound_covers.add(cover)

            size = self.game_store.service_media.size
            cover.set_expected_size(size[0], size[1])

            def update_cover():
                cover.set_data(
                    game_id=item.id,
                    service=self.service,
                    media_paths=item.media_paths or [],
                    platform=item.platform,
                    is_installed=item.installed,
                    show_platform_badges=self._show_badges,
                    show_missing_badge=self._show_badges,
                )
                # Re-apply the launching CSS class if this game is mid-bounce and
                # scrolled back into view.
                self._apply_launching_to_cover(cover, self.is_launching(item.id))

                label = cover.get_next_sibling()
                if label is not None:
                    label.set_label(item.name)

            update_cover()
            self.follow_item(cover, item, update_cover)

        def on_unbind(_factory, list_item):
            box = list_item.get_child()
            cover = box.get_first_child()
            box._bound_item = None  # type: ignore[attr-defined]
            cover._bound_item = None  # type: ignore[attr-defined]
            self._bound_covers.discard(cover)
            self.unfollow_item(cover)
            self._apply_launching_to_cover(cover, False)

        factory.connect("setup", on_setup)
        factory.connect("bind", on_bind)
        factory.connect("unbind", on_unbind)
        return factory

    # ---- launch-bounce + badge state ---------------------------------
    #
    # GameView.on_game_start calls set_launching(id, True) when a game enters
    # STATE_LAUNCHING and set_launching(id, False) once it leaves. The
    # `.launching` CSS class drives the scale animation in CSS
    # (see `.lutris-game-grid .launching` keyframes).

    @property
    def show_badges(self) -> bool:
        return self._show_badges

    @show_badges.setter
    def show_badges(self, value: bool) -> None:
        self._show_badges = bool(value)
        for cover in self._bound_covers:
            item = getattr(cover, "_bound_item", None)
            if item is None:
                continue
            cover.set_data(
                game_id=item.id,
                service=self.service,
                media_paths=item.media_paths or [],
                platform=item.platform,
                is_installed=item.installed,
                show_platform_badges=self._show_badges,
                show_missing_badge=self._show_badges,
            )

    @staticmethod
    def _apply_launching_to_cover(cover, launching: bool) -> None:
        if launching:
            cover.add_css_class("launching")
        else:
            cover.remove_css_class("launching")

    def _apply_launching_for_game(self, game_id: str, launching: bool) -> None:
        for cover in self._bound_covers:
            if cover.game_id == game_id:
                self._apply_launching_to_cover(cover, launching)

    def is_launching(self, game_id: str) -> bool:
        return game_id in self._launching_game_ids

    def set_launching(self, game_id: str, launching: bool) -> None:
        if launching:
            if game_id not in self._launching_game_ids:
                self._launching_game_ids.add(game_id)
                self._apply_launching_for_game(game_id, True)
        elif game_id in self._launching_game_ids:
            self._launching_game_ids.discard(game_id)
            self._apply_launching_for_game(game_id, False)

    # ---- GameView API ------------------------------------------------

    def _on_activate(self, _grid_view, position) -> None:
        assert self.selection is not None
        item = self.selection.get_item(position)
        if item:
            logger.debug("Item activated: %s", item.id)
            self.emit("game-activated", item.id)

    def _on_selection_changed(self, _model, _position, _n_items) -> None:
        self.emit("game-selected", self.get_selected())

    def get_selected(self):
        if self.selection is None:
            return []
        bitset = self.selection.get_selection()
        return [bitset.get_nth(i) for i in range(bitset.get_size())]

    def set_selected(self, positions, scroll_into_view: bool = False) -> None:
        if self.selection is None:
            return
        positions = list(positions)
        self.selection.unselect_all()
        for pos in positions:
            self.selection.select_item(pos, False)
        if scroll_into_view and positions:
            self.scroll_to(positions[0], Gtk.ListScrollFlags.NONE, None)

    def get_game_id_for_path(self, path):
        if self.selection is None:
            return None
        item = self.selection.get_item(path)
        return item.id if item else None

    def get_path_for_game_id(self, game_id):
        if not game_id or not self.game_store:
            return None
        item = self.game_store._items_by_id.get(str(game_id))
        if item is None:
            return None
        found, pos = self.game_store.list_store.find(item)
        return pos if found else None

    def set_selected_game(self, game_id) -> None:
        pos = self.get_path_for_game_id(game_id)
        if pos is not None:
            self.set_selected([pos], scroll_into_view=True)

    def get_path_at(self, x, y):
        picked = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        widget = picked
        while widget is not None:
            item = getattr(widget, "_bound_item", None)
            if item is not None:
                found, pos = self.game_store.list_store.find(item)
                return pos if found else None
            widget = widget.get_parent()
        return None

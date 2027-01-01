from abc import abstractmethod
from gettext import gettext as _
from typing import Any

from gi.repository import GObject, Gtk


class BaseRunnerDefBox(Gtk.Box):
    __gsignals__ = {"changed": (GObject.SIGNAL_RUN_FIRST, None, ())}

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)

    @abstractmethod
    def to_dict(self, output_dict: dict[str, Any], skip_empty: bool = True) -> bool:
        """Serialize Box fields to dict for use with saving to a file"""
        raise NotImplementedError()

    @abstractmethod
    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        """Read Box fields from dict for use with loading config settings"""
        raise NotImplementedError()

    @classmethod
    def value_property(cls) -> str:
        """Returns the name of property for that widget
        that can be used to bind the UI value to another property"""
        raise NotImplementedError()


INACTIVE_ICON = "changes-prevent-symbolic"
ACTIVE_ICON = "changes-allow-symbolic"


class IconToggleButton(Gtk.Button):
    """
    Button that swaps between an active/inactive icons when clicked
    """

    active = GObject.Property(type=bool, default=False)

    def __init__(self, active=True, **kwargs):
        super().__init__(**kwargs)
        self.set_active(active)
        self.set_tooltip_text(_("If locked, this field will not be saved"))

        self.connect("clicked", lambda _button: self.set_active(not self.active))

    def set_active(self, active):
        self.active = active
        self.set_icon_name(ACTIVE_ICON if self.active else INACTIVE_ICON)

    def get_active(self) -> bool:
        return self.active


class BaseDefWithEnableButton(BaseRunnerDefBox):
    def __init__(
        self,
        *,
        dict_key: str,
        label: str,
        tooltip: str = "",
        enabled: bool = True,
        config_box_type: type[BaseRunnerDefBox],
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.dict_key = dict_key
        self.config_box = config_box_type(dict_key=dict_key, label=label, tooltip=tooltip)
        self.config_box.set_hexpand(True)
        self.enabled_button = IconToggleButton(enabled)
        self.enabled_button.bind_property("active", self.config_box, "sensitive")

        self.append(self.config_box)
        self.append(self.enabled_button)

    def to_dict(self, output_dict: dict[str, Any], skip_empty: bool = True) -> bool:
        """Delegate serialization to the wrapped config box"""

        # Skip serialization when the widget isn't enabled
        if not self.enabled_button.get_active():
            return True

        return self.config_box.to_dict(output_dict, skip_empty)

    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        """Delegates to the wrapped config box from_dict() method"""
        return self.config_box.from_dict(input_dict)

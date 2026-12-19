from abc import abstractmethod
from typing import Any

from gi.repository import GObject, Gtk


class BaseRunnerConfigBox(Gtk.Box):
    __gsignals__ = {"changed": (GObject.SIGNAL_RUN_FIRST, None, ())}

    def __init__(self, **kwargs) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, **kwargs)

    @abstractmethod
    def to_dict(self, output_dict: dict[str, Any], skip_empty: bool = True) -> bool:
        """Serialize Box fields to dict for use with saving to a file"""
        raise NotImplementedError()

    @abstractmethod
    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        """Read Box fields from dict for use with loading config settings"""
        raise NotImplementedError()

"""Tests for reading Windows icon files"""

import io
import os
import struct
import tempfile
from unittest import TestCase

from PIL import Image

from lutris.util.test_config import setup_test_environment

setup_test_environment()

from lutris.gui.widgets.utils import get_pixbuf_from_ico  # noqa: E402

COLORS = {48: (255, 0, 0, 255), 256: (0, 0, 255, 255)}


class TestIconFiles(TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.path = os.path.join(temp_dir.name, "icon.ico")

    def write_icon(self, *images):
        """Write an icon file with images of these sizes and formats, as "png" or "bmp" """
        entries, data = b"", b""
        for size, bitmap_format in images:
            buffer = io.BytesIO()
            Image.new("RGBA", (size, size), COLORS[size]).save(
                buffer, "ICO", sizes=[(size, size)], bitmap_format=bitmap_format
            )
            icon = buffer.getvalue()
            length, offset = struct.unpack("<II", icon[14:22])
            entries += icon[6:14] + struct.pack("<II", length, 6 + 16 * len(images) + len(data))
            data += icon[offset : offset + length]
        with open(self.path, "wb") as icon_file:
            icon_file.write(struct.pack("<HHH", 0, 1, len(images)) + entries + data)

    def assert_icon(self, color):
        pixbuf = get_pixbuf_from_ico(self.path, (128, 128))
        self.assertEqual((pixbuf.get_width(), pixbuf.get_height()), (128, 128))
        self.assertEqual(tuple(pixbuf.get_pixels()[:4]), color)

    def test_largest_image_is_used_if_it_is_a_png(self):
        self.write_icon((256, "png"), (48, "bmp"))
        self.assert_icon(COLORS[256])

    def test_icon_with_only_a_png(self):
        self.write_icon((256, "png"))
        self.assert_icon(COLORS[256])

    def test_icon_without_a_png(self):
        self.write_icon((48, "bmp"))
        self.assert_icon(COLORS[48])

    def test_aspect_ratio_is_kept(self):
        Image.new("RGBA", (64, 32), (1, 2, 3, 255)).save(self.path, "ICO", sizes=[(64, 32)])
        pixbuf = get_pixbuf_from_ico(self.path, (128, 128))
        self.assertEqual((pixbuf.get_width(), pixbuf.get_height()), (128, 64))

    def test_other_files_are_left_to_gdkpixbuf(self):
        Image.new("RGB", (8, 8)).save(self.path, "PNG")
        self.assertIsNone(get_pixbuf_from_ico(self.path, (128, 128)))
        with open(self.path, "wb") as icon_file:
            icon_file.write(b"not an image")
        self.assertIsNone(get_pixbuf_from_ico(self.path, (128, 128)))

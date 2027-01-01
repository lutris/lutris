import os
import tempfile
from unittest import TestCase, skipUnless
from unittest.mock import patch

from lutris.util.ubisoft.vdat import (
    VdatError,
    VdatUnavailableError,
    iter_protobuf_fields,
    read_vdat,
    unprotect_wine_data,
)

try:
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    HAS_CRYPTOGRAPHY = True
except ImportError:
    HAS_CRYPTOGRAPHY = False

AES_KEY = bytes(range(32))
KEY_ID = "0123456789abcdef0123456789abcdef"

# AES_KEY as sealed by CryptProtectData() of Wine itself for the user "steamuser",
# so the tests don't only check our code against a copy of the same logic
SEALED_BY_WINE = bytes.fromhex(
    "0100000057696e652043727970743332206f6b000100000057696e652043727970743332206f6b0000000000020000000000"
    "03660000a80000001000000057696e652043727970743332206f6b000000000004800000a000000010000000a2b28c538f7f"
    "38506065c646233b84e0280000008f7589d82b7588888009f4a2f4c35a4cc23f576bb9226c9c9ebbe60306a152dfebcddd6a"
    "24a1090314000000ae5bd8efea5322c4d9986d06680a781392f9a642"
)


def field(number, value):
    """Encode a protobuf field"""

    def varint(value):
        encoded = b""
        while value > 0x7F:
            encoded += bytes([value & 0x7F | 0x80])
            value >>= 7
        return encoded + bytes([value])

    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    return varint(number << 3 | 2) + varint(len(value)) + value


def make_vdat(content, key=AES_KEY, key_id=KEY_ID):
    nonce = bytes(12)
    sealed = AESGCM(key).encrypt(nonce, content, None)
    header = field(1, 1) + field(2, key_id.encode()) + field(3, nonce) + field(4, sealed[-16:])
    return field(1, field(1, field(1, 1) + field(2, header)) + field(2, sealed[:-16]))


class TestWithoutCryptography(TestCase):
    def test_missing_package_is_reported(self):
        """The package is optional, so callers must get the error they handle"""
        with patch.dict("sys.modules", {"cryptography.exceptions": None}):
            with self.assertRaisesRegex(VdatUnavailableError, "cryptography.exceptions"):
                read_vdat("configurations.vdat", [])

    def test_iter_protobuf_fields(self):
        data = field(1, 300) + field(20, b"abc") + field(2, b"") + b"\x19" + bytes(8) + b"\x25" + bytes(4)
        expected = [(1, 300), (20, b"abc"), (2, b""), (3, bytes(8)), (4, bytes(4))]
        self.assertEqual(list(iter_protobuf_fields(data)), expected)

    def test_endless_varint(self):
        with self.assertRaises(ValueError):
            list(iter_protobuf_fields(b"\x08" + b"\xff" * 100 + b"\x01"))


@skipUnless(HAS_CRYPTOGRAPHY, "The optional cryptography package is not installed")
class TestUbisoftVdat(TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.launcher_dir = temp_dir.name
        self.vdat_path = os.path.join(self.launcher_dir, "configurations.vdat")
        os.mkdir(os.path.join(self.launcher_dir, "store"))
        self.write(os.path.join("store", f"{KEY_ID}.bin"), SEALED_BY_WINE)

    def write(self, name, content):
        with open(os.path.join(self.launcher_dir, name), "wb") as f:
            f.write(content)

    def read(self, *user_names):
        return read_vdat(self.vdat_path, [(name, self.launcher_dir) for name in user_names or ["steamuser"]])

    def assert_unreadable(self, *user_names):
        """The files are at fault here, not the system, so it must not be a VdatUnavailableError"""
        with self.assertRaises(VdatError) as raised:
            self.read(*user_names)
        self.assertIs(type(raised.exception), VdatError)

    def test_unseals_key_sealed_by_wine(self):
        self.assertEqual(unprotect_wine_data(SEALED_BY_WINE, "steamuser"), AES_KEY)

    def test_reads_content(self):
        content = b"root:\n  name: Some Game\n" * 1000
        self.write("configurations.vdat", make_vdat(content))
        self.assertEqual(self.read(), content)

    def test_tries_all_users(self):
        self.write("configurations.vdat", make_vdat(b"content"))
        self.assertEqual(self.read("Public", "steamuser"), b"content")

    def test_wrong_user(self):
        self.write("configurations.vdat", make_vdat(b"content"))
        self.assert_unreadable("somebody")

    def test_missing_key(self):
        self.write("configurations.vdat", make_vdat(b"content", key_id="f" * 32))
        self.assert_unreadable()

    def test_key_id_is_not_used_as_a_path(self):
        self.write("configurations.vdat", make_vdat(b"content", key_id=f"../store/{KEY_ID}"))
        self.assert_unreadable()

    def test_damaged_files(self):
        vdat = make_vdat(b"some content")
        for damaged in (b"", b"\x0a", b"not a vdat file", vdat[:-1], vdat[:-1] + bytes([vdat[-1] ^ 1])):
            with self.subTest(damaged=damaged):
                self.write("configurations.vdat", damaged)
                self.assert_unreadable()

    def test_every_truncated_key_file(self):
        self.write("configurations.vdat", make_vdat(b"content"))
        for size in range(len(SEALED_BY_WINE)):
            self.write(os.path.join("store", f"{KEY_ID}.bin"), SEALED_BY_WINE[:size])
            with self.subTest(size=size):
                self.assert_unreadable()

    def test_unavailable_algorithm(self):
        self.write("configurations.vdat", make_vdat(b"content"))
        with patch("lutris.util.ubisoft.vdat.unprotect_wine_data", side_effect=UnsupportedAlgorithm("3DES")):
            with self.assertRaises(VdatUnavailableError):
                self.read()

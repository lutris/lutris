"""Reader for the encrypted ".vdat" files Ubisoft Connect 175 and later keep its caches in.

A .vdat file is a protobuf message holding a key ID, a nonce, a tag and data encrypted with AES-256-GCM.
The key is in "store/<key ID>.bin" in the client's folder and is itself sealed with CryptProtectData. Wine's
version of that function depends on nothing but the Windows user name, so the key can be unsealed without
running Wine."""

import hashlib
import os
import struct
from collections.abc import Iterable, Iterator

# From dlls/crypt32/protectdata.c in Wine
WINE_MAGIC = b"Wine Crypt32 ok\0"
WINE_SECRET = b"I'm hunting wabbits"


class VdatError(Exception):
    """Raised when a .vdat file can't be decrypted"""


class VdatUnavailableError(VdatError):
    """Raised when this system can't decrypt .vdat files at all"""


def iter_protobuf_fields(data: bytes) -> Iterator[tuple[int, int | bytes]]:
    """Yield the (field number, value) pairs of a protobuf message. Varints
    are returned as integers, all other fields as their raw bytes."""
    offset = 0

    def read_varint() -> int:
        nonlocal offset
        value = shift = 0
        while True:
            byte = data[offset]
            offset += 1
            value |= (byte & 0x7F) << shift
            if byte < 0x80:
                return value
            shift += 7
            if shift >= 70:  # 64 bits take 10 bytes at most
                raise ValueError("Invalid protobuf varint")

    while offset < len(data):
        tag = read_varint()
        wire_type = tag & 7
        if wire_type == 0:
            yield tag >> 3, read_varint()
        elif wire_type in (1, 2, 5):
            size = {1: 8, 5: 4}.get(wire_type) or read_varint()
            if offset + size > len(data):
                raise ValueError("Truncated protobuf field")
            yield tag >> 3, data[offset : offset + size]
            offset += size
        else:
            raise ValueError(f"Unsupported protobuf wire type {wire_type}")


def _get_message(data: bytes, field_number: int) -> bytes:
    """Return the first length-delimited field with this number"""
    for number, value in iter_protobuf_fields(data):
        if number == field_number and isinstance(value, bytes):
            return value
    raise ValueError(f"Missing protobuf field {field_number}")


def unprotect_wine_data(blob: bytes, user_name: str) -> bytes:
    """Do what Wine's CryptUnprotectData() does for this Windows user"""
    from cryptography.hazmat.primitives.ciphers import Cipher, modes

    try:
        from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
    except ImportError:  # it was not moved to 'decrepit' yet in older versions
        from cryptography.hazmat.primitives.ciphers.algorithms import TripleDES

    offset = 0

    def read_bytes(size: int) -> bytes:
        nonlocal offset
        if offset + size > len(blob):
            raise ValueError("Truncated key file")
        offset += size
        return blob[offset - size : offset]

    def read_dword() -> int:
        return struct.unpack("<I", read_bytes(4))[0]

    read_dword()  # number of info blocks, always 1
    if read_bytes(len(WINE_MAGIC)) != WINE_MAGIC:
        raise ValueError("The key was not sealed by Wine")
    read_dword()  # same again
    read_bytes(len(WINE_MAGIC))
    read_dword()  # always 0
    read_bytes(read_dword())  # description
    read_bytes(8)  # cipher algorithm and key length, Wine always uses 3DES
    read_bytes(read_dword())  # the magic string once more
    read_bytes(12)  # 0, hash algorithm and hash length, Wine always uses SHA-1
    salt = read_bytes(read_dword())
    encrypted = read_bytes(read_dword())
    fingerprint = read_bytes(read_dword())

    # GetUserNameA() counts the terminating null, so Wine hashes that as well
    digest = hashlib.sha1(user_name.encode() + b"\0" + WINE_SECRET + salt).digest()

    # SHA-1 is too short for a 3DES key, so CryptDeriveKey() stretches it like this
    padded = digest.ljust(64, b"\0")
    key = b"".join(hashlib.sha1(bytes(byte ^ pad for byte in padded)).digest() for pad in (0x36, 0x5C))[:24]

    decryptor = Cipher(TripleDES(key), modes.CBC(bytes(8))).decryptor()
    decrypted = decryptor.update(encrypted) + decryptor.finalize()
    decrypted = decrypted[: -decrypted[-1]]  # the last byte is the length of the padding
    if hashlib.sha1(decrypted).digest() != fingerprint:
        raise ValueError(f"The key was not sealed for the user '{user_name}'")
    return decrypted


def _read_key(key_id: str, launcher_dirs: Iterable[tuple[str, str]]) -> bytes:
    error: Exception | None = None
    for user_name, launcher_dir in launcher_dirs:
        try:
            with open(os.path.join(launcher_dir, "store", f"{key_id}.bin"), "rb") as key_file:
                return unprotect_wine_data(key_file.read(), user_name)
        except (OSError, ValueError, IndexError) as ex:
            error = ex  # another user folder may have the right one
    raise VdatError(f"No usable key: {error}")


def read_vdat(path: str, launcher_dirs: Iterable[tuple[str, str]]) -> bytes:
    """Return the decrypted content of a .vdat file.

    launcher_dirs has the Windows user names to try, each with the path
    of that user's "AppData/Local/Ubisoft Game Launcher"."""
    try:
        from cryptography.exceptions import InvalidTag, UnsupportedAlgorithm
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as ex:
        raise VdatUnavailableError(f"The Python package 'cryptography' can't be used: {ex}") from ex

    try:
        with open(path, "rb") as vdat_file:
            envelope = _get_message(vdat_file.read(), 1)
        header = _get_message(_get_message(envelope, 1), 2)
        encrypted = _get_message(envelope, 2)
        key_id = _get_message(header, 2).decode("ascii")
        if not key_id.isalnum():  # it becomes part of a path
            raise ValueError("Invalid key ID")
        nonce = _get_message(header, 3)
        tag = _get_message(header, 4)
        return AESGCM(_read_key(key_id, launcher_dirs)).decrypt(nonce, encrypted + tag, None)
    except InvalidTag as ex:
        raise VdatError("The file is damaged or the key is wrong") from ex
    except (UnsupportedAlgorithm, ImportError) as ex:
        # Some systems turn off old algorithms like 3DES
        raise VdatUnavailableError(f"Encryption algorithm not available: {ex}") from ex
    except (OSError, ValueError, IndexError) as ex:
        raise VdatError(str(ex)) from ex

"""The shared vault: one blob sealed with a key derived from a passphrase (scrypt, then AES-256-GCM).

The same construction as the migration archive (tools/migrate.py, which takes its key derivation from here), so
the project has one way to turn a passphrase into a key. Used by the person registry (brain/identity, card P3-01,
DEC-017 and DEC-022): the passphrase is typed at the laptop console, the key is derived once when the store is
opened and kept only in memory, and every save is a fresh random nonce under that key.

Layout of a sealed blob: MAGIC (6 bytes), scrypt log2(N) (1 byte), salt (16), nonce (12), then the AES-GCM
ciphertext with its 16-byte tag. The whole header is the associated data, so changing any header byte fails the
tag. Every header field is checked BEFORE scrypt runs: only the expected cost is accepted, so a crafted file cannot
ask scrypt for gigabytes (as H-01 for the archive).

Bytes only: this module never touches a file.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .limits import SCRYPT_LOG_N

SALT_LEN = 16
NONCE_LEN = 12
TAG_LEN = 16
KEY_LEN = 32


class VaultError(ValueError):
    """A sealed blob was refused: wrong passphrase, damaged, truncated, or not one of ours."""


def derive_key(passphrase: str, salt: bytes, log_n: int) -> bytes:
    """The 32-byte key for `passphrase` (scrypt, r=8, p=1)."""
    return Scrypt(salt=salt, length=KEY_LEN, n=2**log_n, r=8, p=1).derive(passphrase.encode("utf-8"))


@dataclass(frozen=True)
class SealedHeader:
    magic: bytes
    log_n: int
    salt: bytes
    nonce: bytes

    @property
    def raw(self) -> bytes:
        return self.magic + bytes([self.log_n]) + self.salt + self.nonce


def header_len(magic: bytes) -> int:
    return len(magic) + 1 + SALT_LEN + NONCE_LEN


def read_header(blob: bytes, magic: bytes, expected_log_n: int) -> SealedHeader:
    """The header of `blob`, checked (magic, length, cost) without deriving anything."""
    if not blob.startswith(magic) or len(blob) < header_len(magic) + TAG_LEN:
        raise VaultError("not one of this project's encrypted files, or it is truncated")
    log_n = blob[len(magic)]
    if log_n != expected_log_n:
        raise VaultError(f"unsupported key cost {log_n} (this build writes and accepts only {expected_log_n}): "
                         "damaged, or not made by this build")
    salt = blob[len(magic) + 1: len(magic) + 1 + SALT_LEN]
    nonce = blob[len(magic) + 1 + SALT_LEN: header_len(magic)]
    return SealedHeader(magic, log_n, salt, nonce)


class Sealer:
    """A key held in memory for one store: open() its blobs, seal() new ones. The passphrase is not kept."""

    def __init__(self, magic: bytes, key: bytes, salt: bytes, log_n: int) -> None:
        if len(key) != KEY_LEN or len(salt) != SALT_LEN:
            raise ValueError("key must be 32 bytes and salt 16")
        self._magic, self._key, self._salt, self._log_n = magic, key, salt, log_n

    @classmethod
    def new(cls, magic: bytes, passphrase: str, *, log_n: int = SCRYPT_LOG_N) -> Sealer:
        """A sealer for a new store: a fresh random salt."""
        salt = os.urandom(SALT_LEN)
        return cls(magic, derive_key(passphrase, salt, log_n), salt, log_n)

    @classmethod
    def for_blob(cls, magic: bytes, blob: bytes, passphrase: str, *,
                 log_n: int = SCRYPT_LOG_N) -> tuple[Sealer, bytes]:
        """Open an existing blob: (the sealer, its plaintext). Raises VaultError before scrypt for a bad header,
        and after it for a wrong passphrase or any changed byte."""
        header = read_header(blob, magic, log_n)
        sealer = cls(magic, derive_key(passphrase, header.salt, header.log_n), header.salt, header.log_n)
        return sealer, sealer.open(blob)

    def open(self, blob: bytes) -> bytes:
        header = read_header(blob, self._magic, self._log_n)
        if header.salt != self._salt:
            raise VaultError("this file was sealed with a different key")
        try:
            return AESGCM(self._key).decrypt(header.nonce, blob[header_len(self._magic):], header.raw)
        except InvalidTag as exc:
            raise VaultError("wrong passphrase, or the file is damaged") from exc

    def seal(self, plaintext: bytes) -> bytes:
        header = SealedHeader(self._magic, self._log_n, self._salt, os.urandom(NONCE_LEN))
        return header.raw + AESGCM(self._key).encrypt(header.nonce, plaintext, header.raw)

    def keyed_hash(self, text: str) -> str:
        """A hex HMAC-SHA256 of `text` under a key derived from this store's key: lets a deletion record say
        "this id was purged" without holding the id itself."""
        sub = hmac.new(self._key, b"keyed-hash-v1", hashlib.sha256).digest()
        return hmac.new(sub, text.encode("utf-8"), hashlib.sha256).hexdigest()

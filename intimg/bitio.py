"""Bit-level writers/readers and bounded byte sources.

All multi-bit fields are packed most-significant-bit first. Readers never index
past their bounded region: every short read raises
:class:`~intimg.errors.TruncatedStreamError` instead of returning a partial
value.
"""

from __future__ import annotations

from typing import Iterable, Iterator

from .errors import TruncatedStreamError

MAX_UNARY_RUN = 1 << 24


class BitWriter:
    """Accumulate arbitrary-width integers into a MSB-first byte stream."""

    __slots__ = ("_out", "_acc", "_nbits", "symbol_bits")

    def __init__(self) -> None:
        self._out = bytearray()
        self._acc = 0
        self._nbits = 0
        #: Number of bits explicitly written (excluding final alignment pad).
        self.symbol_bits = 0

    def write_bits(self, value: int, n: int) -> None:
        if n < 0:
            raise ValueError("bit width must be non-negative")
        if n == 0:
            return
        if value < 0 or value >= (1 << n):
            raise ValueError(f"value {value!r} does not fit in {n} bits")
        self._acc = (self._acc << n) | value
        self._nbits += n
        self.symbol_bits += n
        while self._nbits >= 8:
            self._nbits -= 8
            self._out.append((self._acc >> self._nbits) & 0xFF)
            self._acc &= (1 << self._nbits) - 1

    def write_unary(self, quotient: int) -> None:
        """Write ``quotient`` zero bits followed by a one stop bit."""
        if quotient < 0:
            raise ValueError("unary quotient must be non-negative")
        if quotient:
            self.write_bits(0, quotient)
        self.write_bits(1, 1)

    def finish(self) -> bytes:
        """Flush any pending bits, zero-padding the final byte."""
        out = bytes(self._out)
        if self._nbits:
            out += bytes(((self._acc << (8 - self._nbits)) & 0xFF,))
        return out


class BitReader:
    """Read MSB-first packed fields from a fixed bytes region."""

    __slots__ = ("_data", "_start", "_pos", "_end", "_acc", "_nbits", "symbol_bits")

    def __init__(self, data: bytes, offset: int = 0, length: int | None = None) -> None:
        self._data = data
        self._start = offset
        self._pos = offset
        self._end = len(data) if length is None else offset + length
        if self._end > len(data) or offset < 0:
            raise TruncatedStreamError("bit reader region lies outside the buffer")
        self._acc = 0
        self._nbits = 0
        self.symbol_bits = 0

    def _fill_byte(self) -> None:
        if self._pos >= self._end:
            raise TruncatedStreamError("bitstream truncated while reading")
        self._acc = (self._acc << 8) | self._data[self._pos]
        self._pos += 1
        self._nbits += 8

    def read_bits(self, n: int) -> int:
        if n < 0:
            raise ValueError("bit width must be non-negative")
        if n == 0:
            return 0
        while self._nbits < n:
            self._fill_byte()
        self._nbits -= n
        value = (self._acc >> self._nbits) & ((1 << n) - 1)
        self._acc &= (1 << self._nbits) - 1
        self.symbol_bits += n
        return value

    def read_unary(self) -> int:
        """Read a unary value encoded as zero run + one stop bit."""
        count = 0
        while True:
            if self.read_bits(1) == 1:
                return count
            count += 1
            if count > MAX_UNARY_RUN:
                raise TruncatedStreamError("unary run exceeds sane limit")

    def padding_bits_left(self) -> int:
        """Unused bits in the byte region after all symbol reads."""
        total = (self._end - self._start) * 8
        return total - self.symbol_bits


class Reader:
    """Abstract byte source. ``read(n)`` returns at most n bytes; ``b""`` means EOF."""

    def read(self, n: int) -> bytes:
        raise NotImplementedError


def read_exact(reader: Reader, n: int, what: str = "data") -> bytes:
    """Read exactly n bytes, raising :class:`TruncatedStreamError` at EOF."""
    if n < 0:
        raise ValueError("read length must be non-negative")
    out = bytearray()
    remaining = n
    while remaining > 0:
        chunk = reader.read(remaining)
        if not chunk:
            raise TruncatedStreamError(
                f"stream truncated while reading {what}: wanted {n} bytes, "
                f"got {len(out)}"
            )
        out.extend(chunk)
        remaining -= len(chunk)
    return bytes(out)


class BytesReader(Reader):
    """Read from an in-memory bytes object with strict bounds."""

    __slots__ = ("_data", "_pos")

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0

    def read(self, n: int) -> bytes:
        if n < 0:
            raise ValueError("read length must be non-negative")
        chunk = self._data[self._pos : self._pos + n]
        self._pos += len(chunk)
        return chunk

    @property
    def position(self) -> int:
        return self._pos

    def size(self) -> int:
        return len(self._data)


class ChunkFeed(Reader):
    """Feed a stream as an arbitrary iterable of byte chunks.

    Reads may span chunk boundaries, which exercises the exact-read buffering
    that a real pipe/socket/file-chunk reader needs.
    """

    __slots__ = ("_chunks", "_carry", "_total_read")

    def __init__(self, chunks: Iterable[bytes]) -> None:
        self._chunks: Iterator[bytes] = iter(chunks)
        self._carry = b""
        self._total_read = 0

    def read(self, n: int) -> bytes:
        if n < 0:
            raise ValueError("read length must be non-negative")
        out = bytearray()
        while len(out) < n:
            if not self._carry:
                try:
                    self._carry = next(self._chunks)
                except StopIteration:
                    break
                if not isinstance(self._carry, (bytes, bytearray)):
                    raise TypeError("chunk feed yielded non-bytes")
            need = n - len(out)
            take = self._carry[:need]
            out.extend(take)
            self._carry = self._carry[len(take) :]
        self._total_read += len(out)
        return bytes(out)

    @property
    def total_read(self) -> int:
        return self._total_read


def split_chunks(data: bytes, chunk_size: int) -> list[bytes]:
    """Split ``data`` into fixed-size chunks (chunk_size >= 1)."""
    if chunk_size < 1:
        raise ValueError("chunk_size must be >= 1")
    return [data[i : i + chunk_size] for i in range(0, len(data), chunk_size)]

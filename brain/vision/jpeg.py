"""The media gate for a JPEG still received from a body (card P1-01; DEC-016, DEC-054).

DEC-016 (Jeff, 13 Dec 2026): no separate decoding process for v1; the brain checks headers and sizes itself.
`check_jpeg` walks the marker segments of the file without decoding a pixel, so a hostile file costs no more
than one pass over at most MAX_IMAGE_BYTES:

- at most MAX_IMAGE_BYTES; starts with SOI, ends with EOI and has nothing after it; one SOI only;
- exactly one frame header, baseline, extended or progressive Huffman (SOF0, SOF1, SOF2), 8-bit, with 1 or 3
  components; other kinds (lossless, arithmetic, hierarchical, 12-bit, CMYK) are refused;
- the frame's width and height are not 0, each at most MAX_IMAGE_DIM_PX and together at most MAX_IMAGE_PIXELS
  (a decompression bomb declares huge dimensions in a small file), and equal what the message declared;
- quantisation and Huffman tables come before the first scan; every segment length stays inside the file; at
  most JPEG_SEGMENTS_MAX segments.

It also returns the file without its metadata: every APPn segment (EXIF, XMP, GPS, maker notes, ICC, thumbnails)
and every comment is removed, so nothing reaches the brain beyond what the protocol message carries (DEC-054; the
body strips them too). What it does not do: decode the entropy-coded data. A file that passes can still fail to
decode or show nonsense; a full trial decode needs a decoder library (not installed; doc 20 section 4.12).
"""

from __future__ import annotations

from dataclasses import dataclass

from ..limits import JPEG_SEGMENTS_MAX, MAX_IMAGE_BYTES, MAX_IMAGE_DIM_PX, MAX_IMAGE_PIXELS

SOI, EOI, SOS = 0xD8, 0xD9, 0xDA
DQT, DHT, DRI, COM = 0xDB, 0xC4, 0xDD, 0xFE
SOF_ALLOWED = {0xC0: "baseline", 0xC1: "extended", 0xC2: "progressive"}
SOF_REFUSED = {0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}  # lossless, hierarchical, arithmetic
RST = range(0xD0, 0xD8)
APP = range(0xE0, 0xF0)


class MediaError(ValueError):
    """The bytes are not a JPEG this brain accepts. The message says why, briefly (it may be logged)."""


@dataclass(frozen=True)
class CheckedJpeg:
    data: bytes  # the file without its APPn and COM segments
    width: int
    height: int
    kind: str  # "baseline", "extended" or "progressive"
    components: int
    stripped: int  # how many metadata segments were removed


def _u16(data: bytes, i: int) -> int:
    return (data[i] << 8) | data[i + 1]


def _scan_end(data: bytes, i: int) -> int:
    """The index of the first marker after entropy-coded data starting at i (byte stuffing FF 00 and the restart
    markers belong to the scan). Raises MediaError if the file ends first."""
    n = len(data)
    while True:
        j = data.find(b"\xff", i)
        if j < 0 or j + 1 >= n:
            raise MediaError("the file ends inside a scan (truncated)")
        nxt = data[j + 1]
        if nxt == 0x00 or nxt in RST:
            i = j + 2
        elif nxt == 0xFF:
            i = j + 1  # fill byte before a marker
        else:
            return j


def check_jpeg(data: bytes, *, width: int | None = None, height: int | None = None) -> CheckedJpeg:
    """Check a received JPEG (see the module docstring) and return it without metadata. `width` and `height`, when
    given, must equal the frame header's. Raises MediaError."""
    if not isinstance(data, (bytes, bytearray)):
        raise MediaError("image data must be bytes")
    data = bytes(data)
    n = len(data)
    if n > MAX_IMAGE_BYTES:
        raise MediaError(f"{n} bytes is over the {MAX_IMAGE_BYTES} byte limit")
    if n < 4 or data[0] != 0xFF or data[1] != SOI:
        raise MediaError("not a JPEG (no start-of-image marker)")
    out = bytearray(data[:2])
    i = 2
    segments = 0
    stripped = 0
    frame: tuple[str, int, int, int] | None = None
    seen_dqt = seen_dht = seen_sos = False
    while True:
        if i >= n:
            raise MediaError("the file ends before the end-of-image marker (truncated)")
        if data[i] != 0xFF:
            raise MediaError(f"expected a marker at byte {i}")
        while i < n and data[i] == 0xFF:  # fill bytes
            i += 1
        if i >= n:
            raise MediaError("the file ends inside a marker (truncated)")
        m = data[i]
        start = i - 1
        i += 1
        segments += 1
        if segments > JPEG_SEGMENTS_MAX:
            raise MediaError(f"more than {JPEG_SEGMENTS_MAX} segments")
        if m == EOI:
            if not seen_sos:
                raise MediaError("no image data (end-of-image before any scan)")
            if i != n:
                raise MediaError(f"{n - i} bytes after the end-of-image marker")
            out += b"\xff\xd9"
            break
        if m == SOI:
            raise MediaError("a second start-of-image marker")
        if m == 0x00 or m == 0x01 or m in RST:
            raise MediaError(f"marker FF{m:02X} outside a scan")
        if i + 2 > n:
            raise MediaError("the file ends inside a segment header (truncated)")
        length = _u16(data, i)
        if length < 2 or i + length > n:
            raise MediaError(f"segment FF{m:02X} has a length that does not fit the file")
        body = data[i + 2:i + length]
        end = i + length
        if m in APP or m == COM:
            stripped += 1  # metadata: dropped (EXIF, XMP, GPS, ICC, thumbnails, comments)
            i = end
            continue
        if m in SOF_ALLOWED:
            if frame is not None:
                raise MediaError("more than one frame header")
            if len(body) < 6:
                raise MediaError("frame header too short")
            precision, h, w, nf = body[0], _u16(body, 1), _u16(body, 3), body[5]
            if precision != 8:
                raise MediaError(f"{precision}-bit samples are not accepted (8-bit only)")
            if nf not in (1, 3):
                raise MediaError(f"{nf} colour components are not accepted (1 or 3)")
            if len(body) != 6 + 3 * nf:
                raise MediaError("frame header length does not match its components")
            if w == 0 or h == 0:
                raise MediaError("zero width or height (a DNL height is not accepted)")
            if w > MAX_IMAGE_DIM_PX or h > MAX_IMAGE_DIM_PX or w * h > MAX_IMAGE_PIXELS:
                raise MediaError(f"{w}x{h} is over the {MAX_IMAGE_DIM_PX} pixel or {MAX_IMAGE_PIXELS} pixel-count limit")
            frame = (SOF_ALLOWED[m], w, h, nf)
        elif m in SOF_REFUSED or m == 0xC8 or m == 0xCC or m == 0xDC or m == 0xDE or m == 0xDF:
            raise MediaError(f"JPEG kind FF{m:02X} is not accepted (baseline, extended or progressive Huffman only)")
        elif m == DQT:
            seen_dqt = True
        elif m == DHT:
            seen_dht = True
        elif m == SOS:
            if frame is None:
                raise MediaError("a scan before the frame header")
            if not (seen_dqt and seen_dht):
                raise MediaError("a scan before its quantisation or Huffman tables")
            if not body or len(body) != 4 + 2 * body[0] or not 1 <= body[0] <= frame[3]:
                raise MediaError("scan header does not match its components")
            seen_sos = True
            out += data[start:end]
            i = _scan_end(data, end)
            out += data[end:i]
            continue
        elif m != DRI:
            raise MediaError(f"unexpected marker FF{m:02X}")
        out += data[start:end]
        i = end
    if frame is None:  # unreachable: a scan needs a frame header, and EOI needs a scan
        raise MediaError("no frame header")
    kind, w, h, nf = frame
    if (width is not None and width != w) or (height is not None and height != h):
        raise MediaError(f"declared {width}x{height} but the file is {w}x{h}")
    return CheckedJpeg(bytes(out), w, h, kind, nf, stripped)

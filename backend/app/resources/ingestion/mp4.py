"""Reads the header of MP4 and MOV files, so that no video program has to be installed.

Both are nested boxes: 4 bytes of size, 4 bytes of type, then the content. Files come from
strangers, so every size is checked before it is used.
"""

import struct
from collections.abc import Iterator
from dataclasses import dataclass

VIDEO_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime"}
# What a file of this kind can begin with. Old MOV files have no "ftyp".
_FIRST_BOXES = {b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip"}
_UNKNOWN = {0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF}


class BrokenVideo(Exception):
    pass


@dataclass(frozen=True)
class VideoInfo:
    seconds: float
    has_picture: bool
    has_sound: bool


@dataclass(frozen=True)
class _Box:
    kind: bytes
    start: int  # of the content
    end: int


def is_video(media_type: str) -> bool:
    return media_type in VIDEO_TYPES.values()


def looks_like_video(data: bytes) -> bool:
    return data[4:8] in _FIRST_BOXES


def read_info(data: bytes) -> VideoInfo:
    """Raises BrokenVideo if the header is missing, cut off or without a length."""
    try:
        moov = _find(data, b"moov", 0, len(data))
        header = _find(data, b"mvhd", moov.start, moov.end)
        handlers = {_handler(data, box) for box in _boxes(data, moov.start, moov.end, b"trak")}
        return VideoInfo(_seconds(data, header), b"vide" in handlers, b"soun" in handlers)
    except struct.error as error:
        raise BrokenVideo("the header is cut off") from error


def _seconds(data: bytes, box: _Box) -> float:
    header = data[box.start : box.end]
    # Version 1 has 8-byte numbers, version 0 has 4-byte ones.
    if header[:1] == bytes([1]):
        scale, length = struct.unpack_from(">IQ", header, 20)
    else:
        scale, length = struct.unpack_from(">II", header, 12)
    if not scale or not length or length in _UNKNOWN:
        raise BrokenVideo("the length is missing")
    return length / scale


def _handler(data: bytes, track: _Box) -> bytes:
    media = _find(data, b"mdia", track.start, track.end)
    handler = _find(data, b"hdlr", media.start, media.end)
    return data[handler.start : handler.end][8:12]


def _find(data: bytes, kind: bytes, start: int, end: int) -> _Box:
    box = next(_boxes(data, start, end, kind), None)
    if box is None:
        raise BrokenVideo(f"there is no {kind.decode()}")
    return box


def _boxes(data: bytes, start: int, end: int, kind: bytes) -> Iterator[_Box]:
    while start + 8 <= end:
        size, found = struct.unpack_from(">I4s", data, start)
        header = 8
        if size == 1:  # the real size follows
            (size,) = struct.unpack_from(">Q", data, start + 8)
            header = 16
        elif size == 0:  # up to the end
            size = end - start
        if size < header or start + size > end:
            raise BrokenVideo("a part is cut off")
        if found == kind:
            yield _Box(found, start + header, start + size)
        start += size

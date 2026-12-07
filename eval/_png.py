"""
A PNG writer for generated test images, standard library only.

The image benchmark draws its own charts so that every answer is known exactly
and no fixed picture can be memorised. Python has no image library on this box
(no PIL), and the project adds no dependency, so this writes 8-bit RGB PNGs with
zlib and draws with filled rectangles and a 5x7 bitmap font.
"""

from __future__ import annotations

import struct
import zlib

Colour = tuple[int, int, int]

# 5 wide, 7 high, "#" is ink. Only the characters the tasks draw.
FONT = {
    "0": (".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."),
    "1": ("..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "2": (".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"),
    "3": (".###.", "#...#", "....#", "..##.", "....#", "#...#", ".###."),
    "4": ("...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."),
    "5": ("#####", "#....", "####.", "....#", "....#", "#...#", ".###."),
    "6": (".###.", "#....", "#....", "####.", "#...#", "#...#", ".###."),
    "7": ("#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."),
    "8": (".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."),
    "9": (".###.", "#...#", "#...#", ".####", "....#", "....#", ".###."),
    "A": (".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "B": ("####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."),
    "C": (".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."),
    "D": ("####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."),
    "E": ("#####", "#....", "#....", "####.", "#....", "#....", "#####"),
    "F": ("#####", "#....", "#....", "####.", "#....", "#....", "#...."),
    "G": (".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".###."),
    "H": ("#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
}
GLYPH_W, GLYPH_H = 5, 7


def text_width(text: str, scale: int = 1) -> int:
    """Pixels text() covers: each glyph, with one scaled column between glyphs."""
    return len(text) * GLYPH_W * scale + max(len(text) - 1, 0) * scale


class Canvas:
    def __init__(self, width: int, height: int, background: Colour):
        self.width, self.height = width, height
        self._rows = [bytearray(bytes(background) * width) for _ in range(height)]

    def rect(self, x: int, y: int, w: int, h: int, colour: Colour) -> None:
        """Fill w by h pixels from (x, y). Anything past an edge is clipped."""
        x0, x1 = max(x, 0), min(x + w, self.width)
        if x1 <= x0:
            return
        fill = bytes(colour) * (x1 - x0)
        for row in self._rows[max(y, 0):max(min(y + h, self.height), 0)]:
            row[3 * x0:3 * x1] = fill

    def text(self, x: int, y: int, text: str, colour: Colour, scale: int = 1) -> None:
        """Draw `text` with its top left corner at (x, y). A character with no
        glyph raises KeyError, so a task cannot draw a blank where a label belongs."""
        for ch in text:
            for gy, line in enumerate(FONT[ch]):
                for gx, bit in enumerate(line):
                    if bit == "#":
                        self.rect(x + gx * scale, y + gy * scale, scale, scale, colour)
            x += (GLYPH_W + 1) * scale

    def png(self) -> bytes:
        def chunk(kind: bytes, body: bytes) -> bytes:
            return (struct.pack(">I", len(body)) + kind + body
                    + struct.pack(">I", zlib.crc32(kind + body)))

        # Colour type 2 is RGB, and each row starts with filter byte 0 (none).
        header = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        raw = b"".join(b"\0" + bytes(row) for row in self._rows)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))

"""Draw .claude-plugin/icon.png (512x512): a small phase tree, no dependencies."""

import struct
import zlib
from pathlib import Path

N = 512
BG, LINE = (24, 24, 32), (120, 120, 140)
NODES = [  # (x, y, r, color): root, two phases, leaves (sonnet ●, haiku ◆ colors)
    (256, 110, 46, (217, 119, 87)),
    (150, 270, 36, (230, 230, 235)), (362, 270, 36, (230, 230, 235)),
    (90, 410, 28, (110, 170, 240)), (210, 410, 28, (140, 210, 140)),
    (310, 410, 28, (140, 210, 140)), (420, 410, 28, (110, 170, 240)),
]
EDGES = [(0, 1), (0, 2), (1, 3), (1, 4), (2, 5), (2, 6)]


def seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return ((px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2) ** 0.5


def pixel(x, y):
    for nx, ny, r, c in NODES:
        d = ((x - nx) ** 2 + (y - ny) ** 2) ** 0.5
        if d <= r:
            return c
    for a, b in EDGES:
        if seg_dist(x, y, *NODES[a][:2], *NODES[b][:2]) <= 6:
            return LINE
    corner = 72  # rounded square background
    cx, cy = min(max(x, corner), N - corner), min(max(y, corner), N - corner)
    return BG + (255,) if ((x - cx) ** 2 + (y - cy) ** 2) <= corner ** 2 else (0, 0, 0, 0)


def main():
    rows = b"".join(b"\0" + b"".join(bytes(p if len(p) == 4 else p + (255,)) for p in
                                     (pixel(x + .5, y + .5) for x in range(N))) for y in range(N))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", N, N, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))
    out = Path(__file__).resolve().parents[1] / ".claude-plugin" / "icon.png"
    out.write_bytes(png)
    print(f"wrote {out} ({len(png)} bytes)")


if __name__ == "__main__":
    main()

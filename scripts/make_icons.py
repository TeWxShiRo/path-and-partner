"""Write Midnight Rose PWA and Expo icons without extra image libraries."""

import json
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKENS = json.loads((ROOT / "design" / "tokens.json").read_text())
NAVY = tuple(int(TOKENS["color"]["navy"][i:i + 2], 16) for i in (1, 3, 5)) + (255,)
ROSE = tuple(int(TOKENS["color"]["rose"][i:i + 2], 16) for i in (1, 3, 5)) + (255,)
BLUSH = tuple(int(TOKENS["color"]["blush"][i:i + 2], 16) for i in (1, 3, 5)) + (255,)


def chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def write_png(path: Path, size: int) -> None:
    rows = []
    radius = size * 0.42
    inner = size * 0.18
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            dx, dy = x - size / 2, y - size / 2
            dist = dx * dx + dy * dy
            if dist < inner * inner:
                row.extend(BLUSH)
            elif dist < radius * radius:
                row.extend(ROSE)
            else:
                row.extend(NAVY)
        rows.append(bytes(row))
    raw = b"".join(rows)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


def main() -> None:
    web = ROOT / "web" / "public"
    write_png(web / "icon-192.png", 192)
    write_png(web / "icon-512.png", 512)
    write_png(ROOT / "mobile" / "assets" / "icon.png", 1024)
    print("Wrote Midnight Rose icons")


if __name__ == "__main__":
    main()

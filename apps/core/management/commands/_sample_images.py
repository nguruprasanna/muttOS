"""Draws fictional sample photos for development data (no real images are used)."""

import io
import math
import random

from PIL import Image, ImageDraw, ImageFont

PALETTES = [
    ((255, 183, 77), (230, 81, 0), (61, 30, 10)),  # sunrise saffron
    ((255, 224, 178), (239, 108, 0), (78, 52, 46)),  # morning
    ((179, 229, 252), (2, 119, 189), (30, 40, 60)),  # sky blue
    ((255, 205, 210), (183, 28, 28), (50, 20, 20)),  # kumkum
    ((200, 230, 201), (46, 125, 50), (27, 50, 30)),  # tulasi green
    ((255, 236, 179), (255, 143, 0), (90, 50, 20)),  # festival gold
]


def _gradient(draw: ImageDraw.ImageDraw, w: int, h: int, top: tuple, bottom: tuple) -> None:
    for y in range(h):
        t = y / h
        draw.line(
            [(0, y), (w, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        )


def _gopuram(draw: ImageDraw.ImageDraw, cx: int, base: int, width: int, color: tuple) -> None:
    tiers, tier_h = 6, width // 5
    for i in range(tiers):
        w = width * (1 - i * 0.13)
        y = base - i * tier_h
        draw.polygon(
            [
                (cx - w / 2, y),
                (cx + w / 2, y),
                (cx + w * 0.44, y - tier_h),
                (cx - w * 0.44, y - tier_h),
            ],
            fill=color,
        )
    top = base - tiers * tier_h
    draw.polygon(
        [(cx - width * 0.12, top), (cx + width * 0.12, top), (cx, top - tier_h * 1.4)], fill=color
    )
    draw.rectangle(
        [cx - width * 0.08, base - tier_h * 1.3, cx + width * 0.08, base], fill=(20, 10, 5)
    )


def _lamp(draw: ImageDraw.ImageDraw, cx: int, base: int, size: int, color: tuple) -> None:
    draw.rectangle([cx - size * 0.05, base - size, cx + size * 0.05, base], fill=color)
    for i, r in enumerate((0.35, 0.28, 0.2)):
        y = base - size * (0.3 + i * 0.3)
        draw.ellipse([cx - size * r, y - size * 0.05, cx + size * r, y + size * 0.05], fill=color)
        for k in range(5):
            x = cx - size * r + k * (2 * size * r / 4)
            draw.ellipse([x - 6, y - size * 0.12, x + 6, y - size * 0.05], fill=(255, 214, 0))


def sample_photo(index: int, label: str, size: tuple[int, int] = (1600, 900)) -> bytes:
    rng = random.Random(index)  # noqa: S311 - deterministic art, not security
    w, h = size
    sky, sun, silhouette = PALETTES[index % len(PALETTES)]
    image = Image.new("RGB", size)
    draw = ImageDraw.Draw(image)
    _gradient(draw, w, h, sky, sun)
    r = h * 0.16
    sx, sy = w * (0.25 + 0.5 * rng.random()), h * 0.42
    draw.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(255, 241, 118))
    for k in range(12):  # rays
        a = k * math.pi / 6
        draw.line(
            [
                (sx + math.cos(a) * r * 1.2, sy + math.sin(a) * r * 1.2),
                (sx + math.cos(a) * r * 1.6, sy + math.sin(a) * r * 1.6),
            ],
            fill=(255, 241, 118),
            width=6,
        )
    ground = int(h * 0.78)
    draw.rectangle([0, ground, w, h], fill=silhouette)
    if index % 3 == 2:
        _lamp(draw, w // 2, ground, int(h * 0.55), silhouette)
    else:
        _gopuram(draw, int(w * (0.35 + 0.3 * rng.random())), ground, int(w * 0.28), silhouette)
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", int(h * 0.05))
    except OSError:
        font = ImageFont.load_default()
    draw.text((w * 0.04, h * 0.86), f"{label} · sample photo", fill=(255, 255, 255), font=font)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=82)
    return buffer.getvalue()

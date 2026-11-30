"""Fictional sample photos for development data, painted procedurally with depth, glow
and bokeh so the sample sites look realistic. No real photographs are used."""

from __future__ import annotations

import io
import math
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont


def _vgradient(w: int, h: int, stops: list[tuple[float, tuple[int, int, int]]]) -> Image.Image:
    img = Image.new("RGB", (w, h))
    px = img.load()
    assert px is not None
    for y in range(h):
        t = y / (h - 1)
        for i in range(len(stops) - 1):
            (t0, c0), (t1, c1) = stops[i], stops[i + 1]
            if t0 <= t <= t1:
                k = (t - t0) / (t1 - t0 or 1)
                color = tuple(int(c0[j] + (c1[j] - c0[j]) * k) for j in range(3))
                break
        for x in range(w):
            px[x, y] = color
    return img


def _glow(
    base: Image.Image, cx: float, cy: float, r: float, color: tuple, strength: int = 200
) -> None:
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse([cx - r, cy - r, cx + r, cy + r], fill=(*color, strength))
    layer = layer.filter(ImageFilter.GaussianBlur(r * 0.6))
    base.paste(layer, (0, 0), layer)


def _gopuram(draw: ImageDraw.ImageDraw, cx: float, base: float, width: float, color: tuple) -> None:
    tiers, tier_h = 7, width / 5.2
    for i in range(tiers):
        w = width * (1 - i * 0.115)
        y = base - i * tier_h
        draw.polygon(
            [
                (cx - w / 2, y),
                (cx + w / 2, y),
                (cx + w * 0.45, y - tier_h),
                (cx - w * 0.45, y - tier_h),
            ],
            fill=color,
        )
    top = base - tiers * tier_h
    draw.polygon(
        [(cx - width * 0.1, top), (cx + width * 0.1, top), (cx, top - tier_h * 1.5)], fill=color
    )


def temple_dusk(w: int, h: int, rng: random.Random) -> Image.Image:
    img = _vgradient(
        w,
        h,
        [(0, (38, 22, 70)), (0.45, (196, 84, 60)), (0.72, (255, 176, 92)), (1, (255, 214, 150))],
    )
    img = img.convert("RGBA")
    for _ in range(90):  # stars
        x, y = rng.random() * w, rng.random() * h * 0.35
        ImageDraw.Draw(img).ellipse(
            [x, y, x + 2, y + 2], fill=(255, 240, 220, rng.randint(80, 200))
        )
    _glow(img, w * 0.62, h * 0.66, h * 0.32, (255, 214, 140), 230)
    far = Image.new("RGBA", img.size, (0, 0, 0, 0))
    _gopuram(ImageDraw.Draw(far), w * 0.25, h * 0.86, w * 0.16, (120, 60, 70, 150))
    _gopuram(ImageDraw.Draw(far), w * 0.82, h * 0.88, w * 0.12, (120, 60, 70, 140))
    img.alpha_composite(far.filter(ImageFilter.GaussianBlur(3)))
    near = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(near)
    _gopuram(d, w * 0.52, h * 0.92, w * 0.3, (48, 22, 24, 255))
    d.rectangle([0, h * 0.9, w, h], fill=(36, 18, 20, 255))
    for i in range(14):  # lamps along the wall
        x = w * (0.08 + i * 0.065)
        _glow(near, x, h * 0.9, 10, (255, 190, 90), 255)
    img.alpha_composite(near)
    return img.convert("RGB")


def diya_bokeh(w: int, h: int, rng: random.Random) -> Image.Image:
    img = _vgradient(w, h, [(0, (26, 12, 8)), (1, (60, 24, 10))]).convert("RGBA")
    bokeh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    bd = ImageDraw.Draw(bokeh)
    for _ in range(70):
        r = rng.uniform(h * 0.02, h * 0.08)
        x, y = rng.random() * w, rng.random() * h * 0.75
        c = rng.choice([(255, 170, 60), (255, 120, 40), (255, 210, 120), (240, 90, 60)])
        bd.ellipse([x - r, y - r, x + r, y + r], fill=(*c, rng.randint(50, 140)))
    img.alpha_composite(bokeh.filter(ImageFilter.GaussianBlur(h * 0.012)))
    d = ImageDraw.Draw(img)
    for i in range(7):  # row of diyas in focus
        cx, base = w * (0.12 + i * 0.13), h * 0.86
        _glow(img, cx, base - h * 0.09, h * 0.07, (255, 200, 90), 220)
        d.pieslice(
            [cx - h * 0.07, base - h * 0.08, cx + h * 0.07, base + h * 0.04],
            0,
            180,
            fill=(150, 70, 30),
        )
        d.polygon(
            [
                (cx, base - h * 0.16),
                (cx + h * 0.018, base - h * 0.06),
                (cx - h * 0.018, base - h * 0.06),
            ],
            fill=(255, 236, 170),
        )
    return img.convert("RGB")


def marigold(w: int, h: int, rng: random.Random) -> Image.Image:
    img = _vgradient(w, h, [(0, (255, 244, 224)), (1, (246, 214, 170))]).convert("RGBA")
    blur = Image.new("RGBA", img.size, (0, 0, 0, 0))
    _glow(blur, w * 0.8, h * 0.2, h * 0.3, (255, 200, 120), 160)
    img.alpha_composite(blur)
    d = ImageDraw.Draw(img)
    for strand in range(5):
        x0 = w * (0.12 + strand * 0.19)
        for k in range(16):
            y = h * (0.02 + k * 0.06)
            x = x0 + math.sin(k / 2.2 + strand) * w * 0.012
            r = h * 0.032
            c = (250, 140 + rng.randint(-20, 30), 20) if (k + strand) % 3 else (255, 196, 30)
            for p in range(10):
                a = p * math.pi / 5
                d.ellipse(
                    [
                        x + math.cos(a) * r * 0.45 - r * 0.6,
                        y + math.sin(a) * r * 0.45 - r * 0.6,
                        x + math.cos(a) * r * 0.45 + r * 0.6,
                        y + math.sin(a) * r * 0.45 + r * 0.6,
                    ],
                    fill=c,
                )
            d.ellipse([x - r * 0.35, y - r * 0.35, x + r * 0.35, y + r * 0.35], fill=(200, 90, 10))
            if k % 4 == 3:
                d.polygon(
                    [(x, y + r), (x + r * 1.4, y + r * 1.8), (x, y + r * 2.6)], fill=(60, 120, 50)
                )
    return img.convert("RGB")


def lotus_pond(w: int, h: int, rng: random.Random) -> Image.Image:
    img = _vgradient(
        w, h, [(0, (190, 226, 230)), (0.5, (120, 186, 196)), (1, (40, 96, 110))]
    ).convert("RGBA")
    d = ImageDraw.Draw(img)
    for _ in range(40):  # lily pads
        x, y, r = (
            rng.random() * w,
            h * (0.45 + rng.random() * 0.55),
            rng.uniform(h * 0.04, h * 0.09),
        )
        d.pieslice([x - r, y - r * 0.45, x + r, y + r * 0.45], 20, 340, fill=(46, 120, 70))
    for i in range(5):  # lotuses
        cx, cy, s = w * (0.15 + i * 0.18), h * (0.55 + (i % 2) * 0.12), h * 0.09
        _glow(img, cx, cy - s * 0.4, s * 1.4, (255, 220, 235), 120)
        for a in (-50, -25, 0, 25, 50):
            rad = math.radians(a - 90)
            px, py = cx + math.cos(rad) * s, cy + math.sin(rad) * s
            d.polygon(
                [
                    (cx, cy),
                    (px - s * 0.25, py + s * 0.2),
                    (px, py - s * 0.1),
                    (px + s * 0.25, py + s * 0.2),
                ],
                fill=(236, 120 + abs(a), 170),
            )
    return img.convert("RGB")


PAINTERS = [temple_dusk, diya_bokeh, marigold, lotus_pond, temple_dusk, diya_bokeh]


def sample_photo(index: int, label: str, size: tuple[int, int] = (1600, 1000)) -> bytes:
    rng = random.Random(index * 7 + 3)  # noqa: S311 - deterministic art, not security
    w, h = size
    img = PAINTERS[index % len(PAINTERS)](w, h, rng)
    draw = ImageDraw.Draw(img)
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", int(h * 0.024))
    except OSError:
        font = ImageFont.load_default()
    draw.text((w * 0.02, h * 0.955), f"{label} · sample image", fill=(255, 255, 255), font=font)
    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", quality=86)
    return buffer.getvalue()

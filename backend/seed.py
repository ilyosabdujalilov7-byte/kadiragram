"""Seed script generating demo users, gorgeous Pillow artwork, posts, stories, and social interactions."""

from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .auth import hash_password
from .database import UPLOADS_DIR, get_db

Color = Tuple[int, int, int]


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _lerp_color(c1: Color, c2: Color, t: float) -> Color:
    return (
        int(_lerp(c1[0], c2[0], t)),
        int(_lerp(c1[1], c2[1], t)),
        int(_lerp(c1[2], c2[2], t)),
    )


def _multi_gradient(width: int, height: int, stops: list[tuple[float, Color]]) -> Image.Image:
    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img)
    for y in range(height):
        pos = y / max(height - 1, 1)
        color = stops[-1][1]
        for i in range(len(stops) - 1):
            p1, c1 = stops[i]
            p2, c2 = stops[i + 1]
            if p1 <= pos <= p2:
                local_t = (pos - p1) / max(p2 - p1, 1e-6)
                color = _lerp_color(c1, c2, local_t)
                break
        draw.line([(0, y), (width, y)], fill=color)
    return img


def _add_glow(img: Image.Image, cx: int, cy: int, radius: int, color: Color, alpha: int = 180) -> Image.Image:
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=(*color, alpha))
    overlay = overlay.filter(ImageFilter.GaussianBlur(radius=max(10, radius // 2)))
    base = img.convert("RGBA")
    return Image.alpha_composite(base, overlay).convert("RGB")


def _add_bokeh(img: Image.Image, rng: random.Random, count: int, palette: list[Color]) -> Image.Image:
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = img.size
    for _ in range(count):
        r = rng.randint(18, 95)
        x = rng.randint(0, w)
        y = rng.randint(0, h)
        c = rng.choice(palette)
        a = rng.randint(25, 75)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(*c, a))
    overlay = overlay.filter(ImageFilter.GaussianBlur(radius=14))
    return Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")


def _draw_mountains(
    img: Image.Image,
    rng: random.Random,
    base_y: float,
    amplitude: float,
    color: Color,
    steps: int = 160,
    seed_offset: float = 0.0,
) -> None:
    w, h = img.size
    draw = ImageDraw.Draw(img, "RGBA")
    points = [(0, h)]
    freq1 = rng.uniform(2.0, 4.0)
    freq2 = rng.uniform(6.0, 10.0)
    for i in range(steps + 1):
        t = i / steps
        x = int(t * w)
        ridge = (
            math.sin(t * math.pi * freq1 + seed_offset) * 0.55
            + math.cos(t * math.pi * freq2 + seed_offset * 1.7) * 0.25
            + math.sin(t * math.pi * 17 + seed_offset * 3.1) * 0.08
        )
        y = int(base_y - ridge * amplitude)
        points.append((x, y))
    points.append((w, h))
    draw.polygon(points, fill=(*color, 255))


def _save_scene(path: Path, size: tuple[int, int], scene: str, seed: int) -> None:
    rng = random.Random(seed)
    w, h = size

    if scene == "mountains_sunset":
        img = _multi_gradient(
            w,
            h,
            [
                (0.0, (43, 28, 86)),
                (0.32, (164, 67, 117)),
                (0.58, (246, 130, 86)),
                (0.78, (255, 205, 118)),
                (1.0, (255, 224, 158)),
            ],
        )
        img = _add_glow(img, int(w * 0.52), int(h * 0.52), int(w * 0.24), (255, 232, 160), 210)
        d = ImageDraw.Draw(img)
        sr = int(w * 0.115)
        d.ellipse((w * 0.52 - sr, h * 0.52 - sr, w * 0.52 + sr, h * 0.52 + sr), fill=(255, 245, 205))
        _draw_mountains(img, rng, h * 0.66, h * 0.10, (124, 52, 92), seed_offset=0.6)
        _draw_mountains(img, rng, h * 0.74, h * 0.09, (78, 32, 69), seed_offset=2.1)
        _draw_mountains(img, rng, h * 0.84, h * 0.075, (39, 18, 46), seed_offset=4.2)

    elif scene == "night_city":
        img = _multi_gradient(
            w,
            h,
            [
                (0.0, (8, 12, 34)),
                (0.45, (18, 31, 74)),
                (0.72, (46, 48, 114)),
                (1.0, (18, 14, 38)),
            ],
        )
        d = ImageDraw.Draw(img)
        for _ in range(90):
            sx, sy = rng.randint(0, w), rng.randint(0, int(h * 0.55))
            r = rng.choice([1, 1, 2])
            bright = rng.randint(180, 255)
            d.ellipse((sx - r, sy - r, sx + r, sy + r), fill=(bright, bright, 255))
        img = _add_glow(img, int(w * 0.78), int(h * 0.2), int(w * 0.12), (210, 225, 255), 160)
        d = ImageDraw.Draw(img)
        mr = int(w * 0.055)
        d.ellipse((w * 0.78 - mr, h * 0.2 - mr, w * 0.78 + mr, h * 0.2 + mr), fill=(240, 245, 255))
        # Distant skyline
        horizon = int(h * 0.74)
        x = 0
        while x < w:
            bw = rng.randint(int(w * 0.045), int(w * 0.11))
            bh = rng.randint(int(h * 0.12), int(h * 0.38))
            col = rng.choice([(18, 22, 48), (24, 28, 60), (14, 18, 40)])
            d.rectangle((x, horizon - bh, x + bw - 3, horizon), fill=col)
            for wy in range(horizon - bh + 16, horizon - 12, 22):
                for wx in range(x + 8, x + bw - 14, 16):
                    if rng.random() < 0.42:
                        wc = rng.choice([(255, 214, 122), (116, 216, 255), (255, 134, 194)])
                        d.rectangle((wx, wy, wx + 8, wy + 12), fill=wc)
            x += bw
        # Reflective water
        water = _multi_gradient(
            w,
            h - horizon,
            [(0.0, (28, 24, 62)), (0.5, (18, 16, 44)), (1.0, (9, 8, 24))],
        )
        img.paste(water, (0, horizon))
        d = ImageDraw.Draw(img)
        for _ in range(140):
            rx = rng.randint(0, w)
            ry = rng.randint(horizon + 4, h - 6)
            rw = rng.randint(14, 64)
            rc = rng.choice([(255, 182, 118), (92, 212, 255), (235, 112, 196)])
            d.line([(rx - rw // 2, ry), (rx + rw // 2, ry)], fill=rc, width=2)

    elif scene == "desert_stars":
        img = _multi_gradient(
            w,
            h,
            [
                (0.0, (7, 15, 36)),
                (0.35, (19, 44, 79)),
                (0.62, (58, 94, 122)),
                (0.78, (184, 132, 108)),
                (1.0, (124, 72, 54)),
            ],
        )
        d = ImageDraw.Draw(img)
        for _ in range(160):
            sx, sy = rng.randint(0, w), rng.randint(0, int(h * 0.62))
            r = rng.choice([1, 1, 1, 2, 3])
            c = rng.choice([(255, 255, 255), (210, 232, 255), (255, 238, 200)])
            d.ellipse((sx - r, sy - r, sx + r, sy + r), fill=c)
        # Crescent moon with transparent cutout so sky gradient blends cleanly
        mx, my, mr = int(w * 0.24), int(h * 0.22), int(w * 0.065)
        img = _add_glow(img, mx, my, mr * 2, (255, 232, 185), 140)
        moon_layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        md = ImageDraw.Draw(moon_layer)
        md.ellipse((mx - mr, my - mr, mx + mr, my + mr), fill=(255, 244, 214, 255))
        md.ellipse(
            (
                mx - mr + int(mr * 0.52),
                my - mr - int(mr * 0.14),
                mx + mr + int(mr * 0.52),
                my + mr - int(mr * 0.14),
            ),
            fill=(0, 0, 0, 0),
        )
        img = Image.alpha_composite(img.convert("RGBA"), moon_layer).convert("RGB")
        _draw_mountains(img, rng, h * 0.72, h * 0.07, (198, 134, 96), seed_offset=1.1)
        _draw_mountains(img, rng, h * 0.80, h * 0.08, (148, 86, 60), seed_offset=3.4)
        _draw_mountains(img, rng, h * 0.90, h * 0.06, (82, 42, 32), seed_offset=5.2)

    elif scene == "pastel_arches":
        img = _multi_gradient(
            w,
            h,
            [
                (0.0, (246, 224, 212)),
                (0.5, (238, 198, 178)),
                (1.0, (214, 152, 128)),
            ],
        )
        d = ImageDraw.Draw(img)
        # Sun orb
        img = _add_glow(img, int(w * 0.74), int(h * 0.26), int(w * 0.18), (255, 238, 222), 160)
        d = ImageDraw.Draw(img)
        d.ellipse((w * 0.64, h * 0.16, w * 0.84, h * 0.36), fill=(255, 247, 238))
        # Outer terracotta arch
        d.rounded_rectangle((w * 0.16, h * 0.26, w * 0.84, h * 1.05), radius=int(w * 0.34), fill=(208, 118, 92))
        d.rounded_rectangle((w * 0.26, h * 0.36, w * 0.74, h * 1.05), radius=int(w * 0.24), fill=(244, 220, 204))
        # Inner sage block + steps
        d.rounded_rectangle((w * 0.36, h * 0.48, w * 0.64, h * 1.05), radius=int(w * 0.14), fill=(98, 134, 124))
        d.rectangle((0, int(h * 0.84), w, h), fill=(176, 94, 72))
        d.rectangle((w * 0.24, int(h * 0.78), w * 0.76, int(h * 0.84)), fill=(228, 174, 146))
        d.rectangle((w * 0.30, int(h * 0.72), w * 0.70, int(h * 0.78)), fill=(240, 198, 176))

    elif scene == "ocean_sunset":
        img = _multi_gradient(
            w,
            h,
            [
                (0.0, (255, 118, 118)),
                (0.28, (255, 168, 112)),
                (0.50, (255, 226, 152)),
                (0.54, (64, 112, 164)),
                (0.75, (28, 62, 116)),
                (1.0, (14, 30, 68)),
            ],
        )
        img = _add_glow(img, w // 2, int(h * 0.48), int(w * 0.24), (255, 240, 180), 210)
        d = ImageDraw.Draw(img)
        sr = int(w * 0.12)
        d.pieslice((w // 2 - sr, h * 0.50 - sr, w // 2 + sr, h * 0.50 + sr), 180, 360, fill=(255, 248, 218))
        # Sun shimmer on ocean
        for y in range(int(h * 0.52), h, 10):
            prog = (y - h * 0.52) / max(h * 0.48, 1)
            spread = int(w * (0.08 + prog * 0.26))
            col = _lerp_color((255, 238, 170), (255, 148, 112), prog)
            d.line([(w // 2 - spread, y), (w // 2 + spread, y)], fill=col, width=4)
        # Soft waves
        for i, col in enumerate([(34, 78, 134), (24, 54, 104), (16, 36, 76)]):
            _draw_mountains(img, rng, h * (0.70 + i * 0.11), h * 0.025, col, seed_offset=i * 2.5)

    elif scene == "botanical":
        img = _multi_gradient(
            w,
            h,
            [
                (0.0, (24, 62, 48)),
                (0.55, (16, 46, 38)),
                (1.0, (10, 28, 24)),
            ],
        )
        img = _add_glow(img, int(w * 0.25), int(h * 0.22), int(w * 0.34), (186, 232, 162), 110)
        overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(overlay)
        leaves = [
            (w * 0.22, h * 0.62, w * 0.28, -32, (46, 118, 86, 225)),
            (w * 0.78, h * 0.56, w * 0.30, 38, (64, 142, 102, 215)),
            (w * 0.50, h * 0.72, w * 0.24, 8, (86, 166, 116, 210)),
            (w * 0.16, h * 0.30, w * 0.20, -45, (108, 184, 130, 175)),
            (w * 0.84, h * 0.24, w * 0.22, 48, (36, 98, 72, 200)),
        ]
        for cx, cy, rad, angle, color in leaves:
            leaf = Image.new("RGBA", (int(rad * 2.4), int(rad * 3.0)), (0, 0, 0, 0))
            ld = ImageDraw.Draw(leaf)
            ld.ellipse((rad * 0.4, rad * 0.2, rad * 2.0, rad * 2.8), fill=color)
            ld.line([(rad * 1.2, rad * 0.3), (rad * 1.2, rad * 2.85)], fill=(210, 242, 210, 110), width=4)
            rotated = leaf.rotate(angle, resample=Image.BICUBIC, expand=True)
            overlay.alpha_composite(rotated, (int(cx - rotated.width / 2), int(cy - rotated.height / 2)))
        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        img = _add_bokeh(img, rng, 18, [(212, 248, 178), (255, 242, 174), (112, 210, 152)])

    elif scene == "synthwave":
        img = _multi_gradient(
            w,
            h,
            [
                (0.0, (24, 12, 58)),
                (0.35, (98, 22, 116)),
                (0.60, (226, 48, 128)),
                (0.62, (38, 14, 72)),
                (1.0, (12, 6, 34)),
            ],
        )
        img = _add_glow(img, w // 2, int(h * 0.42), int(w * 0.28), (255, 116, 172), 185)
        sun_layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(sun_layer)
        sr = int(w * 0.19)
        cx, cy = w // 2, int(h * 0.44)
        for y in range(cy - sr, cy + sr):
            t = (y - (cy - sr)) / max(2 * sr, 1)
            dy = y - cy
            if abs(dy) > sr:
                continue
            if t > 0.48 and ((y // 16) % 2 == 0):
                continue
            half_w = int(math.sqrt(max(0, sr * sr - dy * dy)))
            col = _lerp_color((255, 244, 130), (255, 42, 126), t)
            sd.line([(cx - half_w, y), (cx + half_w, y)], fill=(*col, 255))
        img = Image.alpha_composite(img.convert("RGBA"), sun_layer).convert("RGB")
        # Perspective grid
        d = ImageDraw.Draw(img)
        horizon = int(h * 0.62)
        d.line([(0, horizon), (w, horizon)], fill=(255, 122, 220), width=4)
        for i in range(-10, 11):
            d.line([(w // 2, horizon), (w // 2 + i * int(w * 0.16), h)], fill=(214, 68, 226), width=2)
        for row in range(1, 12):
            t = (row / 11) ** 1.8
            y = int(horizon + t * (h - horizon))
            d.line([(0, y), (w, y)], fill=(86, 224, 255), width=2)

    elif scene == "coffee_minimal":
        img = _multi_gradient(
            w,
            h,
            [
                (0.0, (244, 236, 224)),
                (0.6, (228, 210, 188)),
                (1.0, (198, 172, 144)),
            ],
        )
        d = ImageDraw.Draw(img)
        # Soft tabletop shadow
        overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        cx, cy = int(w * 0.50), int(h * 0.50)
        od.ellipse((cx - w * 0.24, cy - w * 0.22, cx + w * 0.34, cy + w * 0.34), fill=(92, 62, 42, 65))
        overlay = overlay.filter(ImageFilter.GaussianBlur(radius=30))
        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        d = ImageDraw.Draw(img)
        # Saucer
        r_saucer = int(w * 0.30)
        d.ellipse((cx - r_saucer, cy - r_saucer, cx + r_saucer, cy + r_saucer), fill=(250, 246, 240))
        d.ellipse((cx - r_saucer + 18, cy - r_saucer + 18, cx + r_saucer - 18, cy + r_saucer - 18), outline=(222, 210, 196), width=5)
        # Cup handle
        d.rounded_rectangle((cx + int(w * 0.16), cy - int(w * 0.04), cx + int(w * 0.27), cy + int(w * 0.04)), radius=20, fill=(246, 242, 234))
        # Cup rim & espresso
        r_cup = int(w * 0.20)
        d.ellipse((cx - r_cup, cy - r_cup, cx + r_cup, cy + r_cup), fill=(255, 252, 248))
        r_coffee = int(w * 0.175)
        d.ellipse((cx - r_coffee, cy - r_coffee, cx + r_coffee, cy + r_coffee), fill=(116, 72, 46))
        # Latte art heart (solid fill)
        r_latte = int(w * 0.085)
        d.ellipse((cx - r_latte, cy - r_latte - 12, cx + 6, cy + 16), fill=(244, 230, 210))
        d.ellipse((cx - 6, cy - r_latte - 12, cx + r_latte, cy + 16), fill=(244, 230, 210))
        d.polygon(
            [
                (cx - r_latte + 10, cy - 14),
                (cx + r_latte - 10, cy - 14),
                (cx, cy + int(r_latte * 1.12)),
            ],
            fill=(244, 230, 210),
        )
        # Minimal book corner
        d.rectangle((0, int(h * 0.80), int(w * 0.42), h), fill=(122, 86, 62))
        d.line([(0, int(h * 0.83)), (int(w * 0.40), int(h * 0.83))], fill=(238, 224, 206), width=4)

    elif scene == "aurora_lake":
        img = _multi_gradient(
            w,
            h,
            [
                (0.0, (6, 18, 32)),
                (0.45, (14, 48, 66)),
                (0.68, (18, 38, 52)),
                (1.0, (6, 14, 24)),
            ],
        )
        img = _add_bokeh(img, rng, 14, [(56, 255, 198), (94, 186, 255), (176, 108, 255)])
        d = ImageDraw.Draw(img)
        for _ in range(110):
            sx, sy = rng.randint(0, w), rng.randint(0, int(h * 0.6))
            d.ellipse((sx, sy, sx + 2, sy + 2), fill=(225, 248, 255))
        _draw_mountains(img, rng, h * 0.68, h * 0.08, (10, 22, 34), seed_offset=2.7)
        _draw_mountains(img, rng, h * 0.78, h * 0.04, (6, 16, 26), seed_offset=0.4)

    else:  # abstract_waves
        img = _multi_gradient(
            w,
            h,
            [
                (0.0, (88, 64, 232)),
                (0.5, (236, 72, 153)),
                (1.0, (251, 146, 60)),
            ],
        )
        img = _add_bokeh(img, rng, 16, [(255, 255, 255), (255, 214, 140), (144, 196, 255)])

    img.save(str(path), format="JPEG", quality=92, optimize=True)


def _save_avatar(path: Path, initials: str, c1: Color, c2: Color) -> None:
    size = 360
    img = _multi_gradient(size, size, [(0.0, c1), (1.0, c2)])
    img = _add_glow(img, 90, 90, 120, (255, 255, 255), 85)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arialbd.ttf", 140)
    except Exception:
        try:
            font = ImageFont.truetype("DejaVuSans-Bold.ttf", 140)
        except Exception:
            font = ImageFont.load_default()
    bbox = draw.textbbox((0, 0), initials, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text(
        ((size - tw) / 2, (size - th) / 2 - bbox[1] * 0.55),
        initials,
        font=font,
        fill=(255, 255, 255),
    )
    img.save(str(path), format="JPEG", quality=92)


def seed_if_empty() -> None:
    with get_db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count > 0:
            return

    avatars_dir = UPLOADS_DIR / "avatars"
    posts_dir = UPLOADS_DIR / "posts"
    stories_dir = UPLOADS_DIR / "stories"
    avatars_dir.mkdir(parents=True, exist_ok=True)
    posts_dir.mkdir(parents=True, exist_ok=True)
    stories_dir.mkdir(parents=True, exist_ok=True)

    demo_users = [
        {
            "username": "azizbek",
            "email": "azizbek@pixgram.uz",
            "full_name": "Azizbek Karimov",
            "bio": "📸 Fotograf & Sayohatchi | Toshkent 🇺🇿\nTog'lar, quyosh botishi va chiroyli kadrlar.",
            "website": "https://azizbek.uz",
            "avatar_file": "azizbek.jpg",
            "initials": "AK",
            "colors": ((249, 115, 22), (219, 39, 119)),
            "is_verified": 1,
        },
        {
            "username": "malika",
            "email": "malika@pixgram.uz",
            "full_name": "Malika Rustamova",
            "bio": "🎨 UI/UX Dizayner | Minimalizm va kofe ishqibozi ☕\nHar bir detal muhim.",
            "website": "https://malikadesign.uz",
            "avatar_file": "malika.jpg",
            "initials": "MR",
            "colors": ((139, 92, 246), (236, 72, 153)),
            "is_verified": 1,
        },
        {
            "username": "jasur",
            "email": "jasur@pixgram.uz",
            "full_name": "Jasur Alimov",
            "bio": "💻 Python & FastAPI Developer\nKechki kodlash, neon estetikasi va ochiq manba.",
            "website": "https://jasur.dev",
            "avatar_file": "jasur.jpg",
            "initials": "JA",
            "colors": ((14, 165, 233), (99, 102, 241)),
            "is_verified": 0,
        },
        {
            "username": "madina",
            "email": "madina@pixgram.uz",
            "full_name": "Madina Nurmatova",
            "bio": "🌿 Tabiat va raqamli san'at\nYorug'lik, ranglar va ilhom.",
            "website": "",
            "avatar_file": "madina.jpg",
            "initials": "MN",
            "colors": ((16, 185, 129), (20, 184, 166)),
            "is_verified": 0,
        },
    ]

    pw_hash = hash_password("password123")
    now = datetime.now(timezone.utc)
    user_ids: dict[str, int] = {}

    with get_db() as conn:
        for i, u in enumerate(demo_users):
            avatar_path = avatars_dir / u["avatar_file"]
            _save_avatar(avatar_path, u["initials"], u["colors"][0], u["colors"][1])
            created = (now - timedelta(days=30 - i * 4)).isoformat()
            cur = conn.execute(
                """
                INSERT INTO users (username, email, full_name, password_hash, bio, website, avatar_url, is_verified, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    u["username"],
                    u["email"],
                    u["full_name"],
                    pw_hash,
                    u["bio"],
                    u["website"],
                    f"/uploads/avatars/{u['avatar_file']}",
                    u["is_verified"],
                    created,
                ),
            )
            user_ids[u["username"]] = cur.lastrowid

        # Follow relationships
        follow_pairs = [
            ("azizbek", "malika"),
            ("azizbek", "madina"),
            ("malika", "azizbek"),
            ("malika", "jasur"),
            ("jasur", "azizbek"),
            ("jasur", "malika"),
            ("madina", "azizbek"),
            ("madina", "malika"),
            ("madina", "jasur"),
        ]
        for follower, following in follow_pairs:
            conn.execute(
                "INSERT INTO follows (follower_id, following_id, created_at) VALUES (?, ?, ?)",
                (user_ids[follower], user_ids[following], (now - timedelta(days=10)).isoformat()),
            )

        # Posts
        demo_posts = [
            (
                "azizbek",
                "post_mountains.jpg",
                "mountains_sunset",
                101,
                "Chimyon tog'larida unutilmas quyosh botishi! 🌄 Ranglar xuddi suratdek... #tabiat #toshkent #sayohat",
                "Chimyon, Toshkent viloyati",
                "warm",
                timedelta(hours=1, minutes=20),
            ),
            (
                "malika",
                "post_coffee.jpg",
                "coffee_minimal",
                102,
                "Yangi loyihani boshlashdan oldin bir finjon issiq latte ☕✨ Oddiylikda go'zallik bor. #dizayn #kofe #minimalizm",
                "Toshkent, O'zbekiston",
                "normal",
                timedelta(hours=4, minutes=10),
            ),
            (
                "jasur",
                "post_night_city.jpg",
                "night_city",
                103,
                "Tungi shahar chiroqlari va kodlash uchun eng zo'r ilhom 🌃🚀 #dasturlash #toshkent #python",
                "Tashkent City",
                "cool",
                timedelta(hours=7, minutes=45),
            ),
            (
                "madina",
                "post_botanical.jpg",
                "botanical",
                104,
                "Yashillik va tonggi quyosh nurlari kayfiyatni ko'taradi 🌿💚 #tabiat #sanat #ilhom",
                "Botanika bog'i",
                "vivid",
                timedelta(hours=13),
            ),
            (
                "malika",
                "post_arches.jpg",
                "pastel_arches",
                105,
                "Minimalist arxitektura va issiq terracotta ranglar uyg'unligi 🏛️ #arxitektura #dizayn #estetika",
                "Samarqand",
                "fade",
                timedelta(days=1, hours=3),
            ),
            (
                "jasur",
                "post_synthwave.jpg",
                "synthwave",
                106,
                "Weekend eksperiment: retro neon ranglar va musiqiy atmosfera 🎧⚡ #neon #dasturlash #design",
                "Studio Lab",
                "dramatic",
                timedelta(days=1, hours=11),
            ),
            (
                "azizbek",
                "post_desert.jpg",
                "desert_stars",
                107,
                "Qizilqum cho'lida yulduzli osmon ✨ Bu sokinlikni so'z bilan ta'riflab bo'lmaydi. #sayohat #tun #yulduzlar",
                "Qizilqum",
                "cool",
                timedelta(days=2, hours=5),
            ),
            (
                "madina",
                "post_ocean.jpg",
                "ocean_sunset",
                108,
                "Oltin soat va sokin to'lqinlar 🌊 Har bir kun yangi imkoniyat. #quyosh #dengiz #ilhom",
                "Dam olish maskani",
                "warm",
                timedelta(days=3),
            ),
        ]

        post_ids: list[tuple[int, str]] = []
        for username, filename, scene, seed, caption, location, flt, age in demo_posts:
            _save_scene(posts_dir / filename, (1080, 1080), scene, seed)
            cur = conn.execute(
                """
                INSERT INTO posts (user_id, image_url, caption, location, filter_name, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    user_ids[username],
                    f"/uploads/posts/{filename}",
                    caption,
                    location,
                    flt,
                    (now - age).isoformat(),
                ),
            )
            post_ids.append((cur.lastrowid, username))

        # Likes & bookmarks
        likes_map = {
            0: ["malika", "jasur", "madina"],
            1: ["azizbek", "jasur", "madina"],
            2: ["azizbek", "malika"],
            3: ["azizbek", "malika", "jasur"],
            4: ["azizbek", "madina"],
            5: ["malika", "azizbek"],
            6: ["malika", "jasur", "madina"],
            7: ["azizbek", "malika", "jasur"],
        }
        for idx, likers in likes_map.items():
            pid, owner = post_ids[idx]
            for j, liker in enumerate(likers):
                conn.execute(
                    "INSERT INTO likes (user_id, post_id, created_at) VALUES (?, ?, ?)",
                    (user_ids[liker], pid, (now - timedelta(minutes=25 + j * 10)).isoformat()),
                )
                if liker != owner and j == 0:
                    conn.execute(
                        """
                        INSERT INTO notifications (recipient_id, actor_id, type, post_id, message, is_read, created_at)
                        VALUES (?, ?, 'like', ?, 'postingizga like bosdi', 0, ?)
                        """,
                        (user_ids[owner], user_ids[liker], pid, (now - timedelta(minutes=30)).isoformat()),
                    )

        conn.execute(
            "INSERT INTO bookmarks (user_id, post_id, created_at) VALUES (?, ?, ?)",
            (user_ids["azizbek"], post_ids[1][0], now.isoformat()),
        )

        # Comments
        sample_comments = [
            (0, "malika", "Juda chiroyli kadr chiqibdi! Ranglar ajoyib 😍"),
            (0, "jasur", "Qaysi soatda suratga olgansiz? Zo'r!"),
            (1, "azizbek", "Minimalizm darajasi 10/10 ☕"),
            (2, "madina", "Toshkent kechasi chindan ham boshqacha chiroyli!"),
            (3, "malika", "Juda sokin va tabiiy ko'rinadi 🌿"),
            (4, "azizbek", "Samarqand ruhi sezilib turibdi!"),
            (6, "malika", "Osmon buncha tiniq! ✨"),
        ]
        for idx, commenter, body in sample_comments:
            pid, owner = post_ids[idx]
            conn.execute(
                "INSERT INTO comments (post_id, user_id, body, created_at) VALUES (?, ?, ?, ?)",
                (pid, user_ids[commenter], body, (now - timedelta(minutes=45 - idx * 4)).isoformat()),
            )
            if commenter != owner:
                conn.execute(
                    """
                    INSERT INTO notifications (recipient_id, actor_id, type, post_id, message, is_read, created_at)
                    VALUES (?, ?, 'comment', ?, ?, 0, ?)
                    """,
                    (
                        user_ids[owner],
                        user_ids[commenter],
                        pid,
                        f"izoh qoldirdi: \"{body[:48]}\"",
                        (now - timedelta(minutes=20)).isoformat(),
                    ),
                )

        # Active Stories (24h expiry)
        demo_stories = [
            ("azizbek", "story_aurora.jpg", "aurora_lake", 201, "Yangi sayohatga tayyorgarlik ✨"),
            ("malika", "story_pastel.jpg", "pastel_arches", 202, "Bugungi dizayn palitrasi 🎨"),
            ("jasur", "story_synth.jpg", "synthwave", 203, "Kadiragram backend ishga tushdi! 🚀"),
            ("madina", "story_ocean.jpg", "ocean_sunset", 204, "Oltin soat lahzalari 🌅"),
        ]
        expires = (now + timedelta(hours=24)).isoformat()
        for idx, (username, filename, scene, seed, caption) in enumerate(demo_stories):
            _save_scene(stories_dir / filename, (720, 1280), scene, seed)
            conn.execute(
                """
                INSERT INTO stories (user_id, image_url, caption, filter_name, created_at, expires_at)
                VALUES (?, ?, ?, 'normal', ?, ?)
                """,
                (
                    user_ids[username],
                    f"/uploads/stories/{filename}",
                    caption,
                    (now - timedelta(minutes=15 + idx * 35)).isoformat(),
                    expires,
                ),
            )


def _save_animated_reel(path: Path, theme: str, seed: int = 1) -> None:
    """Create a smooth 9:16 looping animated WebP reel using Pillow."""
    w, h = 420, 746
    n_frames = 22
    rng = random.Random(seed)
    frames: list[Image.Image] = []

    if theme == "sunset_pulse":
        base = _multi_gradient(
            w,
            h,
            [
                (0.0, (24, 16, 62)),
                (0.38, (152, 54, 118)),
                (0.68, (248, 126, 84)),
                (1.0, (44, 20, 56)),
            ],
        )
        orbs = [(rng.uniform(0.1, 0.9), rng.uniform(0.1, 0.9), rng.randint(14, 38), rng.uniform(0.4, 1.2)) for _ in range(14)]
        for i in range(n_frames):
            t = (i / n_frames) * math.tau
            frame = base.copy()
            sy = int(h * (0.48 + math.sin(t) * 0.025))
            frame = _add_glow(frame, w // 2, sy, int(w * (0.28 + 0.04 * math.sin(t))), (255, 224, 148), 195)
            d = ImageDraw.Draw(frame)
            sr = int(w * 0.145)
            d.ellipse((w // 2 - sr, sy - sr, w // 2 + sr, sy + sr), fill=(255, 244, 206))
            # Moving bokeh orbs
            ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            od = ImageDraw.Draw(ov)
            for bx, by, br, spd in orbs:
                px = int((bx + 0.05 * math.sin(t + spd * 4)) * w)
                py = int(((by - (i / n_frames) * 0.18) % 1.0) * h)
                od.ellipse((px - br, py - br, px + br, py + br), fill=(255, 232, 185, 58))
            ov = ov.filter(ImageFilter.GaussianBlur(radius=8))
            frame = Image.alpha_composite(frame.convert("RGBA"), ov).convert("RGB")
            # Mountains
            _draw_mountains(frame, random.Random(10), h * 0.68, h * 0.075, (92, 34, 72), seed_offset=0.5)
            _draw_mountains(frame, random.Random(20), h * 0.78, h * 0.065, (42, 16, 42), seed_offset=2.2)
            frames.append(frame)

    elif theme == "neon_drive":
        base = _multi_gradient(
            w,
            h,
            [
                (0.0, (12, 8, 36)),
                (0.38, (76, 18, 98)),
                (0.56, (226, 48, 128)),
                (0.58, (30, 10, 62)),
                (1.0, (10, 6, 28)),
            ],
        )
        horizon = int(h * 0.56)
        for i in range(n_frames):
            phase = i / n_frames
            frame = base.copy()
            frame = _add_glow(frame, w // 2, int(h * 0.41), 115, (255, 118, 178), 165)
            d = ImageDraw.Draw(frame)
            sr = 76
            cx, cy = w // 2, int(h * 0.42)
            d.ellipse((cx - sr, cy - sr, cx + sr, cy + sr), fill=(255, 198, 124))
            d.line([(0, horizon), (w, horizon)], fill=(255, 130, 224), width=3)
            for k in range(-8, 9):
                d.line([(w // 2, horizon), (w // 2 + k * 78, h)], fill=(200, 68, 232), width=2)
            for row in range(12):
                p = ((row + phase) / 12) ** 1.9
                y = int(horizon + p * (h - horizon))
                d.line([(0, y), (w, y)], fill=(78, 226, 255), width=2)
            frames.append(frame)

    elif theme == "ocean_glow":
        base = _multi_gradient(
            w,
            h,
            [
                (0.0, (12, 24, 58)),
                (0.35, (24, 96, 132)),
                (0.62, (36, 176, 172)),
                (1.0, (8, 32, 62)),
            ],
        )
        for i in range(n_frames):
            t = (i / n_frames) * math.tau
            frame = base.copy()
            gx = int(w * (0.5 + 0.14 * math.sin(t)))
            gy = int(h * (0.32 + 0.04 * math.cos(t)))
            frame = _add_glow(frame, gx, gy, 110, (132, 255, 224), 175)
            d = ImageDraw.Draw(frame)
            for layer, (by, col) in enumerate(
                [(0.64, (28, 116, 146)), (0.74, (20, 78, 118)), (0.85, (10, 42, 76))]
            ):
                pts = [(0, h)]
                for s in range(45):
                    x = int((s / 44) * w)
                    y = int(h * by + math.sin(s * 0.28 + t + layer * 1.4) * (16 + layer * 5))
                    pts.append((x, y))
                pts.append((w, h))
                d.polygon(pts, fill=col)
            frames.append(frame)

    else:  # starry_night
        base = _multi_gradient(
            w,
            h,
            [
                (0.0, (6, 12, 28)),
                (0.45, (18, 38, 72)),
                (0.75, (72, 62, 108)),
                (1.0, (24, 18, 42)),
            ],
        )
        stars = [(rng.randint(8, w - 8), rng.randint(8, int(h * 0.68)), rng.uniform(0, math.tau)) for _ in range(70)]
        for i in range(n_frames):
            t = (i / n_frames) * math.tau
            frame = base.copy()
            d = ImageDraw.Draw(frame)
            for sx, sy, ph in stars:
                b = int(165 + 90 * math.sin(t + ph))
                r = 2 if b > 235 else 1
                d.ellipse((sx - r, sy - r, sx + r, sy + r), fill=(b, b, 255))
            # Shooting star sweep
            prog = (i / n_frames)
            if prog < 0.55:
                p = prog / 0.55
                x1 = int(w * (0.1 + 0.72 * p))
                y1 = int(h * (0.14 + 0.26 * p))
                d.line([(x1 - 54, y1 - 20), (x1, y1)], fill=(255, 250, 224), width=3)
            _draw_mountains(frame, random.Random(31), h * 0.74, h * 0.08, (46, 36, 74), seed_offset=1.3)
            _draw_mountains(frame, random.Random(32), h * 0.85, h * 0.06, (20, 14, 34), seed_offset=3.1)
            frames.append(frame)

    frames[0].save(
        str(path),
        format="WEBP",
        save_all=True,
        append_images=frames[1:],
        duration=85,
        loop=0,
        quality=82,
    )


def seed_reels_if_empty() -> None:
    with get_db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM reels").fetchone()[0]
        if count > 0:
            return
        users = conn.execute("SELECT id, username FROM users").fetchall()
        if not users:
            return
        user_map = {r["username"]: r["id"] for r in users}
        fallback_uid = users[0]["id"]

    reels_dir = UPLOADS_DIR / "reels"
    reels_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)

    demo_reels = [
        (
            "azizbek",
            "reel_sunset.webp",
            "sunset_pulse",
            301,
            "Oltin soatda tog'lar orasida sokin atmosfera 🌄✨ #reels #tabiat #sayohat",
            "Azizbek · Sunset Chill Mix",
            1480,
            timedelta(hours=2),
        ),
        (
            "jasur",
            "reel_neon.webp",
            "neon_drive",
            302,
            "Kechki kodlash kayfiyati ⚡ Neon va synthwave ritmlari! #dasturlash #python #neon",
            "Synthwave Radio · Night Code",
            2150,
            timedelta(hours=6),
        ),
        (
            "madina",
            "reel_ocean.webp",
            "ocean_glow",
            303,
            "To'lqinlar harakati va sokinlik 🌊 #estetika #ilhom #reels",
            "Madina · Ocean Ambient",
            980,
            timedelta(hours=11),
        ),
        (
            "malika",
            "reel_stars.webp",
            "starry_night",
            304,
            "Yulduzli tun va orzular ✨ Sizga qaysi rang yoqdi? #tun #dizayn #art",
            "Malika · Midnight Lo-Fi",
            1730,
            timedelta(days=1),
        ),
    ]

    with get_db() as conn:
        for username, filename, theme, seed, caption, audio_name, views, age in demo_reels:
            target = reels_dir / filename
            _save_animated_reel(target, theme, seed)
            uid = user_map.get(username, fallback_uid)
            cur = conn.execute(
                """
                INSERT INTO reels (user_id, media_url, media_type, caption, audio_name, views_count, created_at)
                VALUES (?, ?, 'animated', ?, ?, ?, ?)
                """,
                (uid, f"/uploads/reels/{filename}", caption, audio_name, views, (now - age).isoformat()),
            )
            rid = cur.lastrowid
            # Add sample likes & a comment
            for other_name, other_id in user_map.items():
                if other_id != uid:
                    conn.execute(
                        "INSERT OR IGNORE INTO reel_likes (user_id, reel_id, created_at) VALUES (?, ?, ?)",
                        (other_id, rid, now.isoformat()),
                    )
            first_other = next((oid for oid in user_map.values() if oid != uid), None)
            if first_other:
                conn.execute(
                    "INSERT INTO reel_comments (reel_id, user_id, body, created_at) VALUES (?, ?, ?, ?)",
                    (rid, first_other, "Juda zo'r chiqibdi! 🔥", now.isoformat()),
                )

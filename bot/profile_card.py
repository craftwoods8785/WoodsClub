import io
import os
import glob
import requests
from PIL import Image, ImageDraw, ImageFont, ImageFilter

GOLD = (232, 194, 82, 255)
GOLD_BRIGHT = (255, 225, 130, 255)
BLACK = (7, 7, 9, 255)
CHARCOAL = (18, 18, 21, 255)
MUTED = (160, 155, 145, 255)
WHITE = (248, 245, 238, 255)


def _font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "/data/data/com.termux/files/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/data/data/com.termux/files/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "/data/data/com.termux/files/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf" if bold else "/data/data/com.termux/files/usr/share/fonts/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size), True
            except (ImportError, OSError):
                pass

    patterns = [
        "/data/data/com.termux/files/usr/share/fonts/**/*.ttf",
        "/data/data/com.termux/files/usr/share/fonts/**/*.otf",
        "/system/fonts/*.ttf",
        "/system/fonts/*.otf",
    ]
    for pattern in patterns:
        for path in glob.glob(pattern, recursive=True):
            name = os.path.basename(path).lower()
            if bold and "bold" not in name and "medium" not in name:
                continue
            try:
                return ImageFont.truetype(path, size), True
            except (ImportError, OSError):
                continue

    return ImageFont.load_default(), False


def _safe_text(text, unicode_font):
    text = str(text)
    if unicode_font:
        return text
    # Pillow's built-in bitmap fallback is Latin-1 only when FreeType is
    # unavailable (common with some Termux builds). Preserve readable text.
    return text.encode("latin-1", "replace").decode("latin-1")


def _fit_text(draw, text, font, max_width, unicode_font):
    text = _safe_text(text, unicode_font)
    if draw.textbbox((0, 0), text, font=font)[2] <= max_width:
        return text
    value = text
    while len(value) > 1 and draw.textbbox((0, 0), value + "...", font=font)[2] > max_width:
        value = value[:-1]
    return value + "..."


def _avatar(url, size=190):
    try:
        response = requests.get(url, timeout=8)
        response.raise_for_status()
        image = Image.open(io.BytesIO(response.content)).convert("RGBA")
        image.thumbnail((size, size), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        x = (size - image.width) // 2
        y = (size - image.height) // 2
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
        canvas.paste(image, (x, y), mask.crop((x, y, x + image.width, y + image.height)))
        return canvas
    except Exception:
        return Image.new("RGBA", (size, size), (35, 35, 38, 255))


def _progress(draw, x, y, width, height, current, level, color=GOLD):
    # WoodsClub levels use 100 XP per level.
    level_start = max(0, (max(1, int(level)) - 1) * 100)
    into = max(0, int(current) - level_start)
    fraction = min(1.0, into / 100.0)
    draw.rounded_rectangle((x, y, x + width, y + height), radius=height // 2, fill=(48, 45, 39, 255))
    fill_width = max(height, int(width * fraction)) if fraction > 0 else 0
    if fill_width:
        draw.rounded_rectangle((x, y, x + fill_width, y + height), radius=height // 2, fill=color)


def build_profile_card(username, avatar_url, global_xp, global_level, server_xp=None, server_level=None, server_name=None, global_rank=None, server_rank=None):
    W, H = 1200, 630
    image = Image.new("RGBA", (W, H), BLACK)
    draw = ImageDraw.Draw(image)

    # Luxury black background with subtle gold atmospheric shine.
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((700, -180, 1370, 500), fill=(170, 125, 25, 42))
    gd.ellipse((-260, 300, 500, 980), fill=(105, 75, 20, 22))
    glow = glow.filter(ImageFilter.GaussianBlur(70))
    image.alpha_composite(glow)

    draw.rounded_rectangle((24, 24, W - 24, H - 24), radius=32, fill=CHARCOAL, outline=(118, 91, 37, 210), width=2)
    draw.line((55, 130, W - 55, 130), fill=(103, 80, 35, 150), width=1)

    avatar = _avatar(avatar_url)
    avatar_x, avatar_y = 68, 172
    draw.ellipse((avatar_x - 7, avatar_y - 7, avatar_x + 197, avatar_y + 197), outline=GOLD_BRIGHT, width=6)
    image.alpha_composite(avatar, (avatar_x, avatar_y))

    title_font, title_unicode = _font(42, True)
    name_font, name_unicode = _font(34, True)
    label_font, label_unicode = _font(19, True)
    value_font, value_unicode = _font(30, True)
    small_font, small_unicode = _font(18, False)
    footer_font, footer_unicode = _font(17, True)
    credit_font, credit_unicode = _font(16, False)

    draw.text((68, 58), "WOODSCLUB", font=title_font, fill=GOLD_BRIGHT)
    draw.text((68, 105), "PROFILE | RANK CARD", font=label_font, fill=MUTED)

    safe_name = _fit_text(draw, username, name_font, 690, name_unicode)
    draw.text((315, 178), safe_name, font=name_font, fill=WHITE)
    draw.text((315, 222), "GLOBAL NETWORK", font=label_font, fill=GOLD)
    draw.text((315, 257), f"Level {int(global_level)}  |  {int(global_xp):,} XP", font=value_font, fill=WHITE)
    if global_rank:
        draw.text((315, 300), f"Network Rank  #{int(global_rank)}", font=small_font, fill=MUTED)

    if server_name:
        server_label = _fit_text(draw, server_name.upper(), label_font, 700, label_unicode)
        draw.text((315, 352), server_label, font=label_font, fill=GOLD)
        draw.text((315, 386), f"Level {int(server_level or 0)}  |  {int(server_xp or 0):,} XP", font=value_font, fill=WHITE)
        if server_rank:
            draw.text((315, 429), f"Server Rank  #{int(server_rank)}", font=small_font, fill=MUTED)

    _progress(draw, 315, 492, 760, 18, global_xp, global_level)
    draw.text((315, 518), f"Global XP progress | {int(global_xp) % 100}/100", font=small_font, fill=MUTED)

    draw.text((68, 566), "GLOBAL | AI | ECONOMY", font=footer_font, fill=(139, 116, 65, 255))
    draw.text((W - 350, 566), "Made by Himanshu", font=credit_font, fill=MUTED)

    output = io.BytesIO()
    image.convert("RGB").save(output, format="PNG", optimize=True)
    output.seek(0)
    return output

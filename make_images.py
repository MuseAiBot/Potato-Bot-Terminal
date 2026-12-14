#!/usr/bin/env python3
"""Generate README images locally. Dark terminal theme, real PNG files."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1280, 640
BG = (12, 10, 8)
PANEL = (24, 20, 14)
AMBER = (255, 176, 32)
CYAN = (0, 229, 255)
GREEN = (57, 255, 140)
WHITE = (245, 240, 230)
DIM = (175, 165, 150)
OUT = Path(__file__).resolve().parent / "images"


def font(size, bold=False, mono=False):
    if mono:
        names = ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf" if bold
                 else "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"]
    else:
        names = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
                 else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def base(title, sub):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    for x in range(0, W, 64):
        d.line([(x, 0), (x, H)], fill=(30, 25, 16))
    for y in range(0, H, 64):
        d.line([(0, y), (W, y)], fill=(30, 25, 16))
    d.rectangle([0, 0, W, 10], fill=AMBER)
    d.text((60, 44), title, font=font(62, True), fill=WHITE)
    d.text((60, 124), sub, font=font(30), fill=AMBER)
    return img, d


def terminal(d, x, y, w, h, lines):
    d.rounded_rectangle([x, y, x + w, y + h], radius=18, fill=PANEL,
                        outline=AMBER, width=3)
    d.ellipse([x + 24, y + 20, x + 44, y + 40], fill=(255, 95, 86))
    d.ellipse([x + 56, y + 20, x + 76, y + 40], fill=(255, 189, 46))
    d.ellipse([x + 88, y + 20, x + 108, y + 40], fill=GREEN)
    cy = y + 66
    for text, color in lines:
        d.text((x + 32, cy), text, font=font(27, mono=True), fill=color)
        cy += 42


def main():
    OUT.mkdir(exist_ok=True)

    img, d = base("POTATO BOT TERMINAL", "A bot console. Not a login as you.")
    terminal(d, 60, 200, 1160, 380, [
        ("$ python3 potato.py demo", GREEN),
        ("$ python3 potato.py groups", WHITE),
        ("  group:11370003     group1", CYAN),
        ("  channel:12345673   main channel", CYAN),
        ('$ python3 potato.py send --to channel:12345673 "test"', WHITE),
        ("  DRY RUN, nothing sent. Add --yes to execute.", AMBER),
    ])
    img.save(OUT / "potato-bot-terminal.png")

    img, d = base("BOTFATHER SETUP", "You create the bot. The token stays yours.")
    steps = [
        "1. Open Potato, search @BotFather",
        "2. Send /newbot",
        "3. Send a nick, then a username",
        "4. BotFather replies with your token",
        "5. python3 potato.py setup  (hidden prompt)",
        "6. python3 potato.py check  (getMe proof)",
    ]
    cy = 220
    for step in steps:
        d.text((80, cy), step, font=font(36, True), fill=WHITE)
        cy += 64
    img.save(OUT / "botfather-setup.png")

    img, d = base("CHAT ADDRESSES", "Word first. No bare chat_type numbers.")
    rows = [
        ("user:20216742", "chat_type 1, direct message", CYAN),
        ("group:11370003", "chat_type 2, standard group", GREEN),
        ("channel:12345673", "chat_type 3, channel", AMBER),
        ("super:12345672", "chat_type 3, supergroup", WHITE),
    ]
    cy = 230
    for addr, meaning, color in rows:
        d.text((80, cy), addr, font=font(38, True, mono=True), fill=color)
        d.text((640, cy + 4), meaning, font=font(30), fill=DIM)
        cy += 88
    img.save(OUT / "chat-addresses.png")

    print("wrote 3 images to", OUT)


if __name__ == "__main__":
    main()

"""Draws the Daily Brief icon (icon.ico + assets/icon.png) with Pillow.

A deep-navy tile with a soft blue glow, a white "front page" with headline bars,
and a gold rising-chart line with a star: news + markets at a glance.

    python packaging/make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
S = 1024  # draw big, scale down for crisp small sizes


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(len(a)))


def tile() -> Image.Image:
    # diagonal gradient: midnight navy -> royal blue
    grad = Image.new("RGBA", (S, S))
    top, bottom = (9, 22, 48, 255), (24, 88, 196, 255)
    px = grad.load()
    for y in range(S):
        for x in range(S):
            px[x, y] = lerp(top, bottom, min(1.0, (x * 0.35 + y * 0.65) / S))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((24, 24, S - 24, S - 24), radius=220, fill=255)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(grad, (0, 0), mask)
    # soft glow behind the page
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((170, 150, 880, 860), fill=(90, 170, 255, 90))
    glow = glow.filter(ImageFilter.GaussianBlur(90))
    out = Image.alpha_composite(out, Image.composite(glow, Image.new("RGBA", (S, S)), mask))
    return out


def page(img: Image.Image) -> None:
    d = ImageDraw.Draw(img)
    # shadow
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((250, 230, 790, 830), radius=56, fill=(0, 0, 0, 110))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(28)), (10, 22))
    d.rounded_rectangle((240, 210, 780, 810), radius=56, fill=(250, 252, 255, 255))
    # masthead + headline bars
    d.rounded_rectangle((300, 280, 720, 340), radius=18, fill=(12, 30, 66, 255))
    for i, w in enumerate((420, 330, 290)):
        y = 395 + i * 62
        d.rounded_rectangle((300, y, 300 + w, y + 30), radius=15, fill=(176, 190, 214, 255))
    # rising market line in gold
    pts = [(300, 735), (395, 680), (470, 708), (565, 615), (650, 640), (735, 545)]
    d.line(pts, fill=(255, 190, 40, 255), width=34, joint="curve")
    for p in pts[1:-1]:
        d.ellipse((p[0] - 17, p[1] - 17, p[0] + 17, p[1] + 17), fill=(255, 190, 40, 255))
    # star at the peak: "top today"
    cx, cy, r1, r2 = 735, 545, 62, 26
    import math
    star = []
    for k in range(10):
        ang = -math.pi / 2 + k * math.pi / 5
        r = r1 if k % 2 == 0 else r2
        star.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    d.polygon(star, fill=(255, 214, 90, 255), outline=(200, 130, 0, 255))


def main() -> None:
    img = tile()
    page(img)
    (ROOT / "assets").mkdir(exist_ok=True)
    img.resize((512, 512), Image.LANCZOS).save(ROOT / "assets" / "icon.png")
    img.save(ROOT / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote icon.ico and assets/icon.png")


if __name__ == "__main__":
    main()

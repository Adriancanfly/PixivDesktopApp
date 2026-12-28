"""Generate the application icon (assets/app.ico + assets/app.png).

Run from the repository root:  python tools/make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
ASSETS.mkdir(parents=True, exist_ok=True)

SIZE = 1024
SS = 2  # supersampling factor for crisp edges
W = SIZE * SS


def lerp(a, b, t):
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))


def build() -> Image.Image:
    # Diagonal blue -> violet gradient matching the in-app brand mark.
    grad = Image.new("RGB", (W, W))
    gd = ImageDraw.Draw(grad)
    stops = [(0.0, (77, 178, 255)), (0.45, (10, 132, 255)), (1.0, (191, 90, 242))]
    for y in range(W):
        for x in range(0, W, 4):
            t = min(1.0, max(0.0, (x + y) / (2.0 * W)))
            if t <= 0.45:
                c = lerp(stops[0][1], stops[1][1], t / 0.45)
            else:
                c = lerp(stops[1][1], stops[2][1], (t - 0.45) / 0.55)
            gd.rectangle([x, y, x + 3, y + 1], fill=c)

    mask = Image.new("L", (W, W), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W - 1, W - 1], radius=int(W * 0.235), fill=255)
    icon = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    icon.paste(grad, (0, 0), mask)

    # Soft top-left glass highlight.
    shine = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shine)
    sd.ellipse([-W * 0.25, -W * 0.55, W * 0.85, W * 0.38], fill=(255, 255, 255, 46))
    icon = Image.alpha_composite(icon, Image.composite(shine, Image.new("RGBA", (W, W), (0, 0, 0, 0)), mask))

    draw = ImageDraw.Draw(icon)
    s = W / 24.0

    def p(x, y):
        return (x * s, y * s)

    # Brand mountain silhouette.
    draw.polygon([p(4, 17), p(9.6, 6.2), p(13.8, 13.0), p(16.6, 8.0), p(20.5, 17)], fill=(255, 255, 255, 255))
    draw.ellipse([p(15.2, 3.6), p(18.6, 7.0)], fill=(255, 255, 255, 255))

    # Subtle inner rim highlight.
    inset = int(W * 0.012)
    draw.rounded_rectangle(
        [inset, inset, W - 1 - inset, W - 1 - inset],
        radius=int(W * 0.235) - inset,
        outline=(255, 255, 255, 90),
        width=max(2, int(W * 0.008)),
    )
    return icon.resize((SIZE, SIZE), Image.Resampling.LANCZOS)


def main():
    icon = build()
    icon.save(ASSETS / "app.png")
    icon.save(
        ASSETS / "app.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print("wrote", ASSETS / "app.ico", "and", ASSETS / "app.png")


if __name__ == "__main__":
    main()

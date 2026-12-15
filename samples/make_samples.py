"""Generate the synthetic sample pairs (no brand photos, fully redistributable).

Run:  python samples/make_samples.py
Writes PNGs next to this script.  The product is an invented striped bottle
("AURA") drawn with Pillow primitives, so the images carry no third-party
rights.  Four cases:

  same_pose_change   same product, rotated/scaled/shifted, new background,
                     warmer + brighter lighting          -> expect PASS
  wrong_colour       red body instead of blue            -> expect FLAG
  wrong_pattern      polka dots instead of stripes       -> expect FLAG
  extra_part         two ear-tip triangles added on top  -> expect FLAG
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance

HERE = Path(__file__).resolve().parent
W, H = 360, 300


def draw_product(body=(36, 84, 196), pattern="stripes", extra_part=False):
    """Draw the product on a transparent layer, centred."""
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cx = W // 2
    # cap
    d.rounded_rectangle([cx - 34, 52, cx + 34, 92], 8, fill=(24, 28, 40, 255))
    d.rectangle([cx - 34, 84, cx + 34, 92], fill=(200, 205, 215, 255))
    # neck + shoulders + body
    d.polygon([(cx - 30, 92), (cx + 30, 92), (cx + 74, 128), (cx - 74, 128)],
              fill=body + (255,))
    d.rounded_rectangle([cx - 74, 124, cx + 74, 262], 18, fill=body + (255,))
    # pattern clipped to the body via a mask
    mask = Image.new("L", (W, H), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([cx - 74, 124, cx + 74, 262], 18, fill=255)
    pat = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    pd = ImageDraw.Draw(pat)
    light = tuple(min(255, c + 120) for c in body) + (255,)
    if pattern == "stripes":
        for i in range(-8, 14):
            x = cx - 90 + i * 18
            pd.line([(x, 268), (x + 70, 118)], fill=light, width=7)
    elif pattern == "dots":
        for row, y in enumerate(range(138, 258, 26)):
            for x in range(cx - 58 + (13 if row % 2 else 0), cx + 66, 26):
                pd.ellipse([x - 8, y - 8, x + 8, y + 8], fill=light)
    # keep pattern only where drawn AND inside the body outline
    pat.putalpha(Image.composite(pat.getchannel("A"),
                                 Image.new("L", (W, H), 0), mask))
    layer.alpha_composite(pat)
    d = ImageDraw.Draw(layer)
    # label with logo dot + wordmark (visible text/logo stand-in)
    d.rounded_rectangle([cx - 46, 168, cx + 46, 224], 8, fill=(248, 248, 246, 255))
    d.ellipse([cx - 34, 180, cx - 12, 202], fill=body + (255,))
    d.text((cx - 4, 182), "AURA", fill=(24, 28, 40, 255))
    d.rectangle([cx - 34, 208, cx + 34, 213], fill=(150, 155, 165, 255))
    if extra_part:
        # ear-tip triangles the real product does not have
        d.polygon([(cx - 66, 60), (cx - 30, 60), (cx - 58, 8)],
                  fill=(24, 28, 40, 255))
        d.polygon([(cx + 30, 60), (cx + 66, 60), (cx + 58, 8)],
                  fill=(24, 28, 40, 255))
    return layer


def compose(layer, bg, scale=1.0, angle=0.0, offset=(0, 0), brightness=1.0,
            warm=False):
    img = Image.new("RGB", (W, H), bg)
    lay = layer
    if scale != 1.0:
        lay = lay.resize((int(W * scale), int(H * scale)), Image.BILINEAR)
    if angle:
        lay = lay.rotate(angle, resample=Image.BILINEAR, expand=False)
    x = (W - lay.width) // 2 + offset[0]
    y = (H - lay.height) // 2 + offset[1]
    img.paste(lay, (x, y), lay)
    if brightness != 1.0:
        img = ImageEnhance.Brightness(img).enhance(brightness)
    if warm:
        r, g, b = img.split()
        img = Image.merge("RGB", (r.point(lambda v: min(255, int(v * 1.07))),
                                  g, b.point(lambda v: int(v * 0.93))))
    return img


def main():
    reference = compose(draw_product(), bg=(232, 230, 224))
    reference.save(HERE / "reference.png")
    cases = {
        # same product: smaller, tilted, shifted, new background, warm light
        "same_pose_change": compose(draw_product(), bg=(206, 218, 228),
                                    scale=0.8, angle=7, offset=(26, 10),
                                    brightness=1.1, warm=True),
        "wrong_colour": compose(draw_product(body=(198, 40, 40)),
                                bg=(232, 230, 224)),
        "wrong_pattern": compose(draw_product(pattern="dots"),
                                 bg=(232, 230, 224)),
        "extra_part": compose(draw_product(extra_part=True),
                              bg=(232, 230, 224)),
    }
    for name, img in cases.items():
        img.save(HERE / f"{name}.png")
        print("wrote", name + ".png")
    print("wrote reference.png")


if __name__ == "__main__":
    main()

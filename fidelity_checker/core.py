"""Product fidelity scoring: rendered frame vs. reference product photo.

Approach in plain language
--------------------------
For each image we first separate the product from the background (the
background colour is estimated from the image corners; pixels far from every
corner colour are treated as product).  We then compare the two products
three independent ways, so that one kind of change cannot hide behind the
others:

* Colour   -- the dominant product colour (compared in CIE Lab space, which
              matches human colour perception better than raw RGB) plus a
              coarse colour histogram of all product pixels.
* Pattern  -- texture inside the product outline: a brightness histogram,
              a rotation-tolerant Local Binary Pattern (LBP) histogram, a
              gradient-orientation (HOG-lite) histogram and edge density.
              Brightness is normalised first, so a lighting change does not
              look like a pattern change.
* Shape    -- the product outline (mask), normalised to a fixed square so
              scale and position do not matter, compared by overlap (IoU),
              aspect ratio and fill ratio.  An added or missing part changes
              the outline and is caught here.

The overall score is a weighted geometric mean of the three sub-scores with
hard caps: if any single aspect is clearly wrong, the total is capped below
a typical pass threshold no matter how good the other aspects are.  That
keeps the false-pass rate low -- a wrong-colour product with the right shape
must not pass.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

NORM = 64  # normalised product crop is NORM x NORM pixels

# --------------------------------------------------------------------------
# small numeric helpers (stdlib only)
# --------------------------------------------------------------------------


def _clamp(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def _hist_intersection(a: list[float], b: list[float]) -> float:
    """1.0 when two normalised histograms are identical, 0.0 when disjoint."""
    return sum(min(x, y) for x, y in zip(a, b))


def _normalise(hist: list[float]) -> list[float]:
    total = sum(hist)
    if total <= 0:
        return [0.0] * len(hist)
    return [h / total for h in hist]


def rgb_to_lab(r: int, g: int, b: int) -> tuple[float, float, float]:
    """sRGB (0-255) -> CIE L*a*b* (D65)."""

    def pivot(c: float) -> float:
        c /= 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    rr, gg, bb = pivot(r), pivot(g), pivot(b)
    x = (rr * 0.4124 + gg * 0.3576 + bb * 0.1805) / 0.95047
    y = rr * 0.2126 + gg * 0.7152 + bb * 0.0722
    z = (rr * 0.0193 + gg * 0.1192 + bb * 0.9505) / 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116

    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def delta_e(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> float:
    l1, a1, b1 = rgb_to_lab(*c1)
    l2, a2, b2 = rgb_to_lab(*c2)
    return math.sqrt((l1 - l2) ** 2 + (a1 - a2) ** 2 + (b1 - b2) ** 2)


_BASIC_COLOURS = {
    "black": (0, 0, 0), "white": (255, 255, 255), "gray": (128, 128, 128),
    "red": (220, 30, 30), "orange": (240, 130, 20), "yellow": (240, 220, 40),
    "green": (40, 170, 60), "teal": (0, 150, 150), "blue": (40, 80, 220),
    "purple": (130, 60, 200), "pink": (240, 150, 190), "brown": (140, 90, 50),
}


def colour_name(rgb: tuple[int, int, int]) -> str:
    """Nearest everyday colour name, for human-readable diff notes."""
    return min(_BASIC_COLOURS, key=lambda n: delta_e(rgb, _BASIC_COLOURS[n]))


# --------------------------------------------------------------------------
# product extraction
# --------------------------------------------------------------------------


@dataclass
class Product:
    image: Image.Image            # original RGB image
    mask: Image.Image             # "L" image, 255 = product, 0 = background
    bbox: tuple[int, int, int, int]
    dominant: tuple[int, int, int]
    colour_hist: list[float]      # 64-bin normalised histogram of product px
    norm_rgb: Image.Image         # bbox crop resized to NORM x NORM
    norm_mask: list[list[bool]]   # NORM x NORM product outline
    aspect: float                 # bbox width / height
    fill: float                   # product pixels / bbox area
    coverage: float               # product pixels / whole frame


def _corner_colours(img: Image.Image) -> list[tuple[int, int, int]]:
    w, h = img.size
    pts = [(2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3),
           (w // 2, 2), (w // 2, h - 3), (2, h // 2), (w - 3, h // 2)]
    return [img.getpixel((max(0, min(w - 1, x)), max(0, min(h - 1, y))))
            for x, y in pts]


def extract_product(path: str | Path) -> Product:
    """Load an image and separate the product from a roughly plain background."""
    try:
        img = Image.open(path).convert("RGB")
    except Exception as exc:  # unreadable / not an image
        raise ValueError(f"cannot read image {path}: {exc}") from exc
    # Work at a bounded size: fast on CPU, plenty for colour/pattern/shape.
    img.thumbnail((512, 512))
    w, h = img.size
    corners = _corner_colours(img)
    px = img.load()
    mask = Image.new("L", (w, h), 0)
    mpx = mask.load()
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            # distance to the *nearest* background colour tolerates gradients
            d = min((r - cr) ** 2 + (g - cg) ** 2 + (b - cb) ** 2
                    for cr, cg, cb in corners)
            if d > 38 ** 2:
                mpx[x, y] = 255
    # Fill interior holes (e.g. a white label on a light background is
    # background-coloured but is still part of the product): flood-fill the
    # background from the borders; anything unreachable is product interior.
    seen = bytearray(w * h)
    stack = [(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)] + \
            [(0, y) for y in range(h)] + [(w - 1, y) for y in range(h)]
    while stack:
        x, y = stack.pop()
        if seen[y * w + x] or mpx[x, y]:
            continue
        seen[y * w + x] = 1
        if x > 0:
            stack.append((x - 1, y))
        if x < w - 1:
            stack.append((x + 1, y))
        if y > 0:
            stack.append((x, y - 1))
        if y < h - 1:
            stack.append((x, y + 1))
    for y in range(h):
        for x in range(w):
            if not mpx[x, y] and not seen[y * w + x]:
                mpx[x, y] = 255
    bbox = mask.getbbox()
    if bbox is None:
        raise ValueError(
            f"no product found in {path}: every pixel matches the background "
            "colour sampled from the corners (product may fill the frame or "
            "match the background)")
    # dominant colour + coarse histogram over product pixels
    buckets: dict[tuple[int, int, int], int] = {}
    hist = [0.0] * 64
    count = 0
    for y in range(bbox[1], bbox[3]):
        for x in range(bbox[0], bbox[2]):
            if mpx[x, y]:
                r, g, b = px[x, y]
                key = (r // 32 * 32 + 16, g // 32 * 32 + 16, b // 32 * 32 + 16)
                buckets[key] = buckets.get(key, 0) + 1
                hist[(r // 64) * 16 + (g // 64) * 4 + (b // 64)] += 1
                count += 1
    if count < 50:
        raise ValueError(f"product in {path} is only {count} px; too small to score")
    dominant = max(buckets, key=buckets.get)  # type: ignore[arg-type]
    crop = img.crop(bbox)
    norm_rgb = crop.resize((NORM, NORM), Image.BILINEAR)
    norm_mask_img = mask.crop(bbox).resize((NORM, NORM), Image.NEAREST)
    nm = norm_mask_img.load()
    norm_mask = [[bool(nm[x, y]) for x in range(NORM)] for y in range(NORM)]
    bw, bh = bbox[2] - bbox[0], bbox[3] - bbox[1]
    return Product(
        image=img, mask=mask, bbox=bbox, dominant=dominant,
        colour_hist=_normalise(hist), norm_rgb=norm_rgb, norm_mask=norm_mask,
        aspect=bw / bh, fill=count / (bw * bh), coverage=count / (w * h),
    )


# --------------------------------------------------------------------------
# pattern / texture features on the normalised crop
# --------------------------------------------------------------------------


def _gray_grid(p: Product) -> list[list[float]]:
    px = p.norm_rgb.load()
    return [[0.299 * px[x, y][0] + 0.587 * px[x, y][1] + 0.114 * px[x, y][2]
             for x in range(NORM)] for y in range(NORM)]


def _pattern_features(p: Product) -> dict[str, list[float] | float]:
    gray = _gray_grid(p)
    vals = [gray[y][x] for y in range(NORM) for x in range(NORM)
            if p.norm_mask[y][x]]
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    std = math.sqrt(var) or 1.0
    # brightness-normalised gray: lighting changes cancel out
    z = [[(gray[y][x] - mean) / std for x in range(NORM)] for y in range(NORM)]

    bright = [0.0] * 16
    for y in range(NORM):
        for x in range(NORM):
            if p.norm_mask[y][x]:
                bright[max(0, min(15, int((z[y][x] + 2.0) / 4.0 * 16)))] += 1

    # rotation-tolerant LBP: smallest rotation of the 8-neighbour code
    lbp = [0.0] * 36  # popcount x transitions summary bins (see below)
    offsets = [(-1, -1), (0, -1), (1, -1), (1, 0),
               (1, 1), (0, 1), (-1, 1), (-1, 0)]
    for y in range(1, NORM - 1):
        for x in range(1, NORM - 1):
            if not p.norm_mask[y][x]:
                continue
            bits = [1 if z[y + dy][x + dx] >= z[y][x] - 0.05 else 0
                    for dx, dy in offsets]
            transitions = sum(bits[i] != bits[(i + 1) % 8] for i in range(8))
            # uniform patterns (<=2 transitions) binned by popcount,
            # non-uniform patterns share the last bins: classic uniform-LBP
            idx = sum(bits) if transitions <= 2 else 9 + min(transitions, 8)
            lbp[idx] += 1

    hog = [0.0] * 9
    edge_px = 0
    inner = 0
    for y in range(1, NORM - 1):
        for x in range(1, NORM - 1):
            if not p.norm_mask[y][x]:
                continue
            inner += 1
            gx = z[y][x + 1] - z[y][x - 1]
            gy = z[y + 1][x] - z[y - 1][x]
            mag = math.hypot(gx, gy)
            if mag > 0.35:
                edge_px += 1
            if mag > 0.05:
                ang = math.degrees(math.atan2(gy, gx)) % 180.0
                pos = ang / 20.0
                lo = int(pos) % 9
                frac = pos - int(pos)
                hog[lo] += mag * (1 - frac)          # soft binning tolerates
                hog[(lo + 1) % 9] += mag * frac      # small pose rotations
    return {
        "bright": _normalise(bright),
        "lbp": _normalise(lbp),
        "hog": _normalise(hog),
        "edge_density": edge_px / max(inner, 1),
    }


# --------------------------------------------------------------------------
# scoring
# --------------------------------------------------------------------------


@dataclass
class PairResult:
    pair_id: str
    score: float
    colour: float
    pattern: float
    shape: float
    verdict: str                  # "pass" | "flag"
    threshold: float
    notes: list[str] = field(default_factory=list)
    ref_dominant: tuple[int, int, int] = (0, 0, 0)
    frame_dominant: tuple[int, int, int] = (0, 0, 0)

    def as_dict(self) -> dict:
        return {
            "id": self.pair_id,
            "score": round(self.score, 1),
            "sub_scores": {
                "dominant_colour": round(self.colour, 1),
                "pattern_texture": round(self.pattern, 1),
                "shape_proportion": round(self.shape, 1),
            },
            "verdict": self.verdict,
            "threshold": self.threshold,
            "notes": self.notes,
            "reference_dominant_colour": list(self.ref_dominant),
            "frame_dominant_colour": list(self.frame_dominant),
        }


def _ratio_sim(a: float, b: float) -> float:
    return min(a, b) / max(a, b) if max(a, b) > 0 else 1.0


def _solidity(mask: list[list[bool]]) -> float:
    """Mask area / convex-hull area.  Added protrusions (ear tips, handles
    that should not be there) create concave notches and drop solidity,
    while a plain pose change barely moves it."""
    pts = sorted({(x, y) for y in range(NORM) for x in range(NORM)
                  if mask[y][x]})
    if len(pts) < 3:
        return 1.0

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[int, int]] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list[tuple[int, int]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    hull = lower[:-1] + upper[:-1]
    hull_area = abs(sum(
        hull[i][0] * hull[(i + 1) % len(hull)][1]
        - hull[(i + 1) % len(hull)][0] * hull[i][1]
        for i in range(len(hull)))) / 2
    return len(pts) / hull_area if hull_area else 1.0


def compare(ref: Product, frame: Product, pair_id: str,
            threshold: float = 70.0) -> PairResult:
    notes: list[str] = []

    # ---- colour -----------------------------------------------------------
    de = delta_e(ref.dominant, frame.dominant)
    dom_score = _clamp(100.0 - de * 2.4)
    hist_score = _hist_intersection(ref.colour_hist, frame.colour_hist) * 100
    colour = 0.55 * dom_score + 0.45 * hist_score
    ref_name, frame_name = colour_name(ref.dominant), colour_name(frame.dominant)
    if de > 18:
        notes.append(
            f"dominant colour shifted {ref_name} -> {frame_name} "
            f"(Lab deltaE {de:.0f})")
    elif de > 8:
        notes.append(f"dominant colour slightly shifted (Lab deltaE {de:.0f})")

    # ---- pattern ----------------------------------------------------------
    fa, fb = _pattern_features(ref), _pattern_features(frame)
    pattern = 100.0 * (
        0.35 * _hist_intersection(fa["bright"], fb["bright"])  # type: ignore[arg-type]
        + 0.35 * _hist_intersection(fa["lbp"], fb["lbp"])     # type: ignore[arg-type]
        + 0.20 * _hist_intersection(fa["hog"], fb["hog"])     # type: ignore[arg-type]
        + 0.10 * _ratio_sim(fa["edge_density"], fb["edge_density"])  # type: ignore[arg-type]
    )
    if pattern < 65:
        notes.append("pattern/texture differs (stripes, dots, logo or print "
                      "do not match the reference)")
    ea, eb = fa["edge_density"], fb["edge_density"]  # type: ignore[assignment]
    if eb < 0.55 * ea:
        notes.append("pattern detail missing in frame (far fewer edges "
                      "than the reference)")
    elif eb > 1.8 * ea and ea > 0.01:
        notes.append("extra pattern detail in frame (far more edges "
                      "than the reference)")

    # ---- shape ------------------------------------------------------------
    inter = union = only_ref = only_frame = 0
    for y in range(NORM):
        for x in range(NORM):
            a, b = ref.norm_mask[y][x], frame.norm_mask[y][x]
            inter += a and b
            union += a or b
            only_ref += a and not b
            only_frame += b and not a
    iou = inter / union if union else 1.0
    aspect_sim = _ratio_sim(ref.aspect, frame.aspect)
    fill_sim = _ratio_sim(ref.fill, frame.fill)
    # IoU is mapped steeply: a genuinely same outline scores ~0.85+ even
    # after a pose change, an added/missing part drops it well below 0.7.
    iou_score = _clamp((iou - 0.35) / 0.60 * 100)
    ref_solidity = _solidity(ref.norm_mask)
    frame_solidity = _solidity(frame.norm_mask)
    solidity_score = _clamp(100 - abs(ref_solidity - frame_solidity) * 450)
    shape = (0.50 * iou_score + 0.30 * solidity_score
             + 0.10 * aspect_sim * 100 + 0.10 * fill_sim * 100)
    # Report only the dominant side: an added part also shifts the
    # normalised outline, which would otherwise read as "missing" too.
    if shape < 75 and max(only_frame, only_ref) > 0.15 * max(inter, 1):
        if frame_solidity < ref_solidity - 0.08:
            # new concave notches in the outline = something sticks out
            notes.append("extra part suspected: frame outline has new "
                         "protrusions the reference does not")
        elif only_frame >= only_ref:
            notes.append("extra part suspected: frame outline has area the "
                         "reference does not")
        else:
            notes.append("missing part suspected: reference outline has "
                         "area the frame does not")
    if aspect_sim < 0.8:
        notes.append(f"proportions changed (aspect {ref.aspect:.2f} -> "
                      f"{frame.aspect:.2f})")
    if frame.coverage < 0.02:
        notes.append("product is tiny in the frame (<2% of pixels); "
                     "score is low-confidence, human review advised")

    # ---- overall: geometric mean + hard caps (low false-pass) -------------
    eps = 1.0
    score = math.exp(0.35 * math.log(colour + eps)
                     + 0.35 * math.log(pattern + eps)
                     + 0.30 * math.log(shape + eps)) - eps
    # No single aspect may be clearly wrong: a wrong colour, pattern or
    # outline caps the total below the default pass threshold even when the
    # other two aspects match perfectly.
    weakest = min(colour, pattern, shape)
    if weakest < 50:
        score = min(score, 49.0)
    elif weakest < 65:
        score = min(score, 64.0)
    score = _clamp(score)
    if not notes:
        notes.append("no significant divergence detected")
    return PairResult(
        pair_id=pair_id, score=score, colour=colour, pattern=pattern,
        shape=shape, verdict="pass" if score >= threshold else "flag",
        threshold=threshold, notes=notes,
        ref_dominant=ref.dominant, frame_dominant=frame.dominant,
    )


def score_pair(ref_path: str | Path, frame_path: str | Path, pair_id: str,
               threshold: float = 70.0) -> tuple[PairResult, Product, Product]:
    ref = extract_product(ref_path)
    frame = extract_product(frame_path)
    return compare(ref, frame, pair_id, threshold), ref, frame


# --------------------------------------------------------------------------
# difference visualisation
# --------------------------------------------------------------------------


def _font(size: int) -> ImageFont.ImageFont:
    for candidate in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                      "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def save_diff_image(ref: Product, frame: Product, result: PairResult,
                    out_path: str | Path) -> Path:
    """Annotated panel: reference | frame | outline difference + verdict."""
    panel_w, panel_h, header = 260, 260, 118
    canvas = Image.new("RGB", (panel_w * 3 + 16, panel_h + header + 8),
                       (250, 250, 250))
    draw = ImageDraw.Draw(canvas)
    title = (f"{result.pair_id}: {result.verdict.upper()}  "
             f"score {result.score:.0f}/100 (threshold {result.threshold:.0f})")
    draw.text((10, 8), title, fill=(20, 20, 20), font=_font(19))
    sub = (f"colour {result.colour:.0f}   pattern {result.pattern:.0f}   "
           f"shape {result.shape:.0f}")
    draw.text((10, 36), sub, fill=(60, 60, 60), font=_font(16))
    # dominant-colour swatches
    draw.rectangle([10, 60, 42, 82], fill=result.ref_dominant,
                   outline=(0, 0, 0))
    draw.text((48, 63), f"ref {colour_name(result.ref_dominant)}",
              fill=(20, 20, 20), font=_font(14))
    draw.rectangle([170, 60, 202, 82], fill=result.frame_dominant,
                   outline=(0, 0, 0))
    draw.text((208, 63), f"frame {colour_name(result.frame_dominant)}",
              fill=(20, 20, 20), font=_font(14))
    note = result.notes[0] if result.notes else ""
    draw.text((10, 90), note[:96], fill=(170, 30, 30), font=_font(14))

    def paste(img: Image.Image, slot: int, label: str) -> None:
        thumb = img.copy()
        thumb.thumbnail((panel_w - 8, panel_h - 28))
        x = 4 + slot * (panel_w + 4) + (panel_w - 8 - thumb.width) // 2
        canvas.paste(thumb, (x, header + 24))
        draw.text((8 + slot * (panel_w + 4), header + 2), label,
                  fill=(20, 20, 20), font=_font(15))

    paste(ref.image, 0, "reference photo")
    paste(frame.image, 1, "rendered frame")
    # outline difference: green = both, red = frame only (extra part),
    # blue = reference only (missing part)
    diff = Image.new("RGB", (NORM, NORM), (255, 255, 255))
    dpx = diff.load()
    for y in range(NORM):
        for x in range(NORM):
            a, b = ref.norm_mask[y][x], frame.norm_mask[y][x]
            if a and b:
                dpx[x, y] = (150, 220, 150)
            elif b:
                dpx[x, y] = (235, 60, 60)
            elif a:
                dpx[x, y] = (60, 90, 235)
    paste(diff.resize((panel_w - 40, panel_h - 60), Image.NEAREST), 2,
          "outline diff (red=extra)")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    return out

# Product Fidelity Checker

An offline tool that scores whether the product shown in a rendered or
generated video frame still matches the original product photo — colour,
pattern/texture, and shape/proportions — so a wrong-colour render, a changed
pattern, or an invented extra part (ear tips on earbuds, a handle that was
never there) is caught **before** publishing instead of after.

No paid APIs, no credentials, no network. Runs on an ordinary CPU in about a
second per pair.

## Quick start

```bash
pip install -r requirements.txt          # Pillow only (see Dependencies)
python -m fidelity_checker samples/manifest.json --out sample_output
```

Output on the included sample set:

```
same_pose_change: PASS score=88 (colour 94, pattern 86, shape 85) - no significant divergence detected
wrong_colour: FLAG score=49 (colour 13, pattern 97, shape 100) - dominant colour shifted blue -> red (Lab deltaE 112)
wrong_pattern: FLAG score=64 (colour 95, pattern 55, shape 100) - pattern/texture differs (...)
extra_part: FLAG score=64 (colour 97, pattern 84, shape 60) - extra part suspected: frame outline has new protrusions (...)
```

Each run writes into the output directory:

| File | Contents |
|---|---|
| `report.json` | machine-readable scores, sub-scores, verdicts, notes |
| `report.csv` | the same, one row per pair, for spreadsheets |
| `summary.txt` | human-readable one-block-per-pair summary |
| `diffs/<id>_diff.png` | annotated panel: reference, frame, outline difference (red = area only in frame, blue = area only in reference), dominant-colour swatches, scores and the top divergence note |

## Input: the manifest

Pairs are listed in a CSV or JSON manifest. Image paths are relative to the
manifest file. An optional `expected` field (`pass`/`flag`) is carried into
the report, which is handy for regression sample sets.

JSON (`samples/manifest.json`):

```json
{"pairs": [
  {"id": "shot-01", "reference": "product.png", "frame": "frame_0001.png"},
  {"id": "shot-02", "reference": "product.png", "frame": "frame_0002.png", "expected": "pass"}
]}
```

CSV (`samples/manifest.csv`):

```csv
id,reference,frame,expected
shot-01,product.png,frame_0001.png,pass
```

A malformed manifest (bad JSON, a missing `reference`/`frame`, a missing
image file, an empty pair list) fails fast with a clear one-line error and
exit code 2 — no traceback, no partial report.

The pass threshold is configurable: `--threshold 75` (default 70). Raise it
for hero shots, lower it for fast-moving scenes where pose changes are
extreme.

## How the score works (plain language)

For each image the tool first separates the product from the background: the
background colour is sampled from the image corners, pixels far from every
corner colour are product, and interior holes (a white label on a light
background) are filled back in. The product is then compared three
independent ways, so one kind of change cannot hide behind the others:

1. **Dominant-colour match.** The most common product colour in each image,
   compared in CIE Lab space (which tracks human colour perception far
   better than raw RGB — blue→teal is a smaller step than blue→red), plus a
   coarse colour histogram over all product pixels. The diff note names the
   shift in everyday words: *"dominant colour shifted blue -> red"*.
2. **Pattern/texture similarity.** Inside the product outline, after
   normalising brightness so a lighting change does not look like a pattern
   change: a brightness histogram, a uniform Local Binary Pattern histogram
   (fine texture: stripes vs. dots vs. plain), a gradient-orientation
   histogram with soft binning (stripe direction, tolerant of small pose
   rotations), and edge density (catches "pattern missing" and "extra print
   invented"). A changed logo or wordmark shows up here as texture change;
   the tool does not OCR the text.
3. **Shape/proportion similarity.** The product outline normalised to a
   fixed square (so scale and position do not matter), compared by overlap
   (IoU), **solidity** (outline area ÷ convex-hull area — an added part
   creates concave notches and drops solidity, while a plain pose change
   barely moves it), aspect ratio, and fill ratio.

The overall 0–100 score is a weighted geometric mean of the three
sub-scores (colour 35%, pattern 35%, shape 30%) with **hard caps**: if any
single aspect is clearly wrong (sub-score below 65, or below 50 for a
stronger cap), the total is capped below the default pass threshold no
matter how perfect the other aspects are. That is a deliberate
low-false-pass design: a red product with exactly the right shape and
pattern must still flag, because publishing it is the expensive mistake.
The trade-off is more false flags on extreme pose changes — those cost a
human glance, not a re-shoot.

Pose, scale, background and lighting changes are tolerated by design:
background is segmented away, the outline is size/position-normalised,
pattern features are brightness-normalised, and gradient orientations are
soft-binned. What is *not* tolerated is exactly what should flag: wrong
colour, missing/extra part, changed pattern.

## Sample set

`samples/` contains a synthetic product (an invented striped "AURA" bottle
drawn with Pillow primitives — no brand photos, nothing third-party, freely
redistributable) and four frames:

| Pair | What changed | Expected |
|---|---|---|
| `same_pose_change` | smaller, tilted 7°, shifted, new background, warmer + brighter light | pass (88) |
| `wrong_colour` | blue body rendered red | flag (49) |
| `wrong_pattern` | stripes rendered as polka dots | flag (64) |
| `extra_part` | two ear-tip triangles added on top | flag (64) |

Regenerate them any time with `python samples/make_samples.py`.
`sample_output/` holds the report and diff panels from a real run.

## Tests

```bash
python -m unittest discover -s tests -v
```

18 tests, fully offline against the included samples: pass/flag correctness
on all four cases, no false pass, sub-scores present and in range, diff
images and report files written, CSV + JSON manifests, malformed-manifest
errors (bad JSON, missing field, empty list, missing image, bad `expected`),
identical-image sanity, and threshold configurability.

## Dependencies

Python 3.11+ and exactly one third-party package:

- **Pillow** (`requirements.txt`) — image loading/saving and drawing the
  annotated diff panels. Everything else (Lab conversion, histograms, LBP,
  HOG-lite, convex hull, segmentation) is hand-written standard library, on
  purpose: the method stays readable, auditable, and free of model weights
  or licence questions. No pretrained models are used.

## Honest limits — when a human must still decide

- **Background assumption.** Segmentation expects a roughly plain background
  whose colour appears at the image corners, and a product that does not
  touch the frame edges. Busy lifestyle backgrounds, a hand holding the
  product, or a product cropped by the frame edge will corrupt the outline
  and can produce false flags (or, worse, mask a real change). Crop to the
  product region first when you can.
- **Heavy occlusion.** If most of the product is hidden behind another
  object, colour/pattern are measured on what remains and shape is
  meaningless. The score cannot know what it cannot see.
- **Tiny products.** Below roughly 2% of frame pixels the tool still scores
  but adds a low-confidence note; treat those verdicts as advisory.
- **Reflective / transparent materials.** Chrome, glass and glossy plastic
  take their colour from the environment, so dominant colour and texture
  legitimately change with lighting and background. Expect false flags;
  judge these by eye.
- **Same-colour swaps.** A different product variant in the same colour,
  pattern family and silhouette (e.g. two black earbud models) can pass.
  This tool checks fidelity of appearance, not product identity; it does
  not read logos or text (no OCR), so a subtly wrong wordmark in the right
  colours may slip through the texture score.
- **Extreme pose.** A product rotated to a genuinely different face (front
  vs. back label) will flag on pattern/shape even though it is the same
  product. That is the safe direction, but it means flagged ≠ wrong —
  flagged means "a human should look".
- **Thresholds are calibrated on synthetic samples.** The caps and weights
  separate the included cases with margin, but real renders differ. Run the
  tool on a handful of your own known-good and known-bad frames and set
  `--threshold` from that before trusting it in a pipeline.

## Layout

```
fidelity_checker/
  core.py    segmentation, colour/pattern/shape scoring, diff panels
  cli.py     manifest loading (CSV/JSON), report writing, CLI
samples/     synthetic reference + 4 frames, manifests, generator script
sample_output/  report + diff panels from running on the samples
tests/       offline unittest suite
```

## License

MIT. The sample images are generated by `samples/make_samples.py` and are
free to redistribute. No credentials are asked for or stored, ever; there
are no API keys, cookies, or network calls anywhere in this tool.

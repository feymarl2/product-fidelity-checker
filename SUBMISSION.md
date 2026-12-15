# Submission — Product Fidelity Checker (TSK-8EN8B3BC)

Repository (same code as this zip): https://github.com/feymarl2/product-fidelity-checker

## What is included

- `fidelity_checker/` — the tool (`core.py`: segmentation + colour/pattern/
  shape scoring + annotated diff panels; `cli.py`: CSV/JSON manifest,
  report writing). Python 3.11+, one dependency (Pillow), fully offline,
  no credentials, no paid APIs, no model weights.
- `samples/` — synthetic reference product + 4 frames (same product
  different pose, wrong colour, wrong pattern, extra part), JSON + CSV
  manifests, and the generator script. Images are drawn with Pillow
  primitives; no brand photos, freely redistributable.
- `sample_output/` — report.json / report.csv / summary.txt and the four
  annotated diff panels from a real run.
- `tests/` — 18 offline unittests.
- `README.md` — approach in plain language, honest limits, dependency
  justification. `LICENSE` — MIT.

## Run it

```bash
pip install -r requirements.txt
python -m fidelity_checker samples/manifest.json --out sample_output
python -m unittest discover -s tests -v
```

## Verified results on the sample set (threshold 70)

| Pair | Score | Colour | Pattern | Shape | Verdict |
|---|---:|---:|---:|---:|---|
| same_pose_change | 88 | 94 | 86 | 85 | PASS |
| wrong_colour | 49 | 13 | 97 | 100 | FLAG — "dominant colour shifted blue -> red (Lab deltaE 112)" |
| wrong_pattern | 64 | 95 | 55 | 100 | FLAG — pattern/texture differs |
| extra_part | 64 | 97 | 84 | 60 | FLAG — extra part suspected (new protrusions) |

All 18 tests pass offline. Malformed manifests fail with a clear one-line
error and exit code 2.

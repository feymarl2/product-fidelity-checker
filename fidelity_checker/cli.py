"""Command-line interface: manifest in, report + diff images out.

Usage:
    python -m fidelity_checker samples/manifest.json --out sample_output
    python -m fidelity_checker pairs.csv --threshold 75

Manifest formats
----------------
JSON: a list of {"id": ..., "reference": ..., "frame": ...} objects, or an
      object with a "pairs" list of the same.  An optional "expected" field
      ("pass"/"flag") is carried into the report for sample sets.
CSV:  header row with id,reference,frame[,expected] columns.

Image paths are resolved relative to the manifest file.  A malformed
manifest fails fast with a clear message and exit code 2 -- no traceback,
no partial report.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from .core import save_diff_image, score_pair


class ManifestError(ValueError):
    """Raised for any malformed manifest; message is shown to the user."""


def load_manifest(path: str | Path) -> list[dict]:
    path = Path(path)
    if not path.is_file():
        raise ManifestError(f"manifest not found: {path}")
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ManifestError(f"manifest {path} is not valid JSON: {exc}") from exc
        rows = data.get("pairs") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise ManifestError(
                f"manifest {path}: expected a JSON list of pairs or an "
                'object with a "pairs" list')
    elif suffix == ".csv":
        with path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames is None or not {
                    "reference", "frame"} <= {f.strip() for f in reader.fieldnames}:
                raise ManifestError(
                    f"manifest {path}: CSV needs at least 'reference' and "
                    f"'frame' columns, got {reader.fieldnames}")
            rows = list(reader)
    else:
        raise ManifestError(
            f"manifest {path}: unsupported type '{suffix}' (use .json or .csv)")

    if not rows:
        raise ManifestError(f"manifest {path}: contains no pairs")
    pairs = []
    for i, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ManifestError(f"manifest {path} row {i}: expected an object "
                                f"with reference/frame, got {type(row).__name__}")
        ref = str(row.get("reference") or "").strip()
        frame = str(row.get("frame") or "").strip()
        if not ref or not frame:
            raise ManifestError(
                f"manifest {path} row {i}: 'reference' and 'frame' are both "
                f"required (got reference={ref!r}, frame={frame!r})")
        pair = {
            "id": str(row.get("id") or f"pair-{i}"),
            "reference": ref,
            "frame": frame,
        }
        expected = str(row.get("expected") or "").strip().lower()
        if expected:
            if expected not in ("pass", "flag"):
                raise ManifestError(
                    f"manifest {path} row {i}: expected must be 'pass' or "
                    f"'flag', got {expected!r}")
            pair["expected"] = expected
        pairs.append(pair)
    return pairs


def run(manifest: str | Path, out_dir: str | Path,
        threshold: float = 70.0) -> dict:
    manifest = Path(manifest)
    out_dir = Path(out_dir)
    pairs = load_manifest(manifest)
    base = manifest.resolve().parent
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for pair in pairs:
        ref_path = (base / pair["reference"]).resolve()
        frame_path = (base / pair["frame"]).resolve()
        for label, p in (("reference", ref_path), ("frame", frame_path)):
            if not p.is_file():
                raise ManifestError(
                    f"pair {pair['id']}: {label} image not found: {p}")
        result, ref, frame = score_pair(ref_path, frame_path, pair["id"],
                                        threshold)
        diff_name = f"{pair['id']}_diff.png"
        save_diff_image(ref, frame, result, out_dir / "diffs" / diff_name)
        entry = result.as_dict()
        entry["diff_image"] = f"diffs/{diff_name}"
        if "expected" in pair:
            entry["expected"] = pair["expected"]
            entry["correct"] = entry["verdict"] == pair["expected"]
        results.append(entry)

    report = {"threshold": threshold, "pairs": results}
    (out_dir / "report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    with (out_dir / "report.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "score", "dominant_colour", "pattern_texture",
                         "shape_proportion", "verdict", "expected", "notes"])
        for r in results:
            writer.writerow([r["id"], r["score"],
                             r["sub_scores"]["dominant_colour"],
                             r["sub_scores"]["pattern_texture"],
                             r["sub_scores"]["shape_proportion"],
                             r["verdict"], r.get("expected", ""),
                             "; ".join(r["notes"])])
    lines = [f"Product fidelity report (threshold {threshold:.0f})", ""]
    for r in results:
        lines.append(
            f"{r['id']}: {r['verdict'].upper()} score={r['score']:.0f} "
            f"colour={r['sub_scores']['dominant_colour']:.0f} "
            f"pattern={r['sub_scores']['pattern_texture']:.0f} "
            f"shape={r['sub_scores']['shape_proportion']:.0f}")
        for note in r["notes"]:
            lines.append(f"    - {note}")
    (out_dir / "summary.txt").write_text("\n".join(lines) + "\n",
                                         encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fidelity_checker",
        description="Score rendered frames against reference product photos.")
    parser.add_argument("manifest", help="CSV or JSON manifest of image pairs")
    parser.add_argument("--out", default="fidelity_output",
                        help="output directory (default: fidelity_output)")
    parser.add_argument("--threshold", type=float, default=70.0,
                        help="pass threshold 0-100 (default: 70)")
    args = parser.parse_args(argv)
    if not 0 <= args.threshold <= 100:
        parser.error("--threshold must be between 0 and 100")
    try:
        report = run(args.manifest, args.out, args.threshold)
    except (ManifestError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for r in report["pairs"]:
        print(f"{r['id']}: {r['verdict'].upper()} score={r['score']:.0f} "
              f"(colour {r['sub_scores']['dominant_colour']:.0f}, "
              f"pattern {r['sub_scores']['pattern_texture']:.0f}, "
              f"shape {r['sub_scores']['shape_proportion']:.0f}) "
              f"- {'; '.join(r['notes'])}")
    print(f"report written to {args.out}/ (report.json, report.csv, "
          f"summary.txt, diffs/)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

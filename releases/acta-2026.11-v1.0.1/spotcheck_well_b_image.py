"""Reproduce the spot check using an authorized image and Well-B LAS file."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def measure(image_path, las_path):
    # Coordinates are in the 1384 x 1825 reference rendering (x right, y down).
    # Original JPEG 6919 x 9126; the labeled depths and visible 2.5 m ticks
    # fix the depth grid. These seven paired picks were retained
    # for visually separable magenta DT and green DTS before reading the LAS.
    picks = [(2677.5, 578), (2685.0, 722), (2690.0, 819), (2692.5, 867),
             (2697.5, 963), (2702.5, 1060), (2712.5, 1252)]
    left, right = 446, 678
    image = Image.open(image_path).convert("RGB")
    if image.size != (6919, 9126):
        raise ValueError("The spot-check coordinates are registered to the supplied Well-B image")
    im = np.asarray(image.resize((1384, 1825), Image.Resampling.LANCZOS)).astype(np.int16)
    lines = las_path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    start = next(i for i, line in enumerate(lines) if line.lstrip().upper().startswith("~A "))
    columns = lines[start].split()[1:]
    data = np.loadtxt(lines[start + 1:])
    depth = data[:, columns.index("DEPTH")]
    assert len(depth) == 329 and np.all(np.diff(depth) > 0)

    def sample(y, curve):
        r, g, b = im[y, 448:674].T
        mask = ((r - g > 23) & (b - g > 25) & (b - r > 14)) if curve == "DT" else (
            (g - r > 22) & (g - b > 32))
        hits = np.flatnonzero(mask) + 448
        groups = [v for v in np.split(hits, np.flatnonzero(np.diff(hits) > 2) + 1) if len(v) >= 2]
        return float(np.mean(groups[0])) if len(groups) == 1 else None

    entries = []
    for md, y in picks:
        for curve, mnemonic in [("DT", "DT"), ("DTS", "DTSM" if "DTSM" in columns else "DTS")]:
            x = sample(y, curve)
            if x is None:
                raise ValueError(f"Could not locate a unique {curve} trace at {md:g} m")
            val = 40 + 200 * (x - left) / (right - left)
            ref = float(np.interp(md, depth, data[:, columns.index(mnemonic)]))
            xs = [sample(yy, curve) for yy in range(y - 2, y + 3)]
            assert sum(z is not None for z in xs) >= 3
            variants = [40 + 200 * (z-l)/(u-l) for z in xs if z is not None
                        for l in (left-2, left+2) for u in (right-2, right+2)]
            entries.append(dict(depth=md, curve=curve, x=x, y=y, image=val, las=ref,
                                difference=val-ref, reading_envelope=max(abs(t-val) for t in variants)))
    summary = dict(n_depths=len(picks), image_sha256=sha(image_path), las_sha256=sha(las_path),
                   track_limits_us_per_ft=[40,240], reference_raster_px=[1384,1825],
                   registration_pixels=2, summary={})
    for c in ("DT", "DTS"):
        sub = [j for j in entries if j["curve"] == c]
        summary["summary"][c] = dict(
            median_absolute_difference_us_per_ft=round(float(np.median([abs(j["difference"]) for j in sub])),2),
            max_absolute_difference_us_per_ft=round(max(abs(j["difference"]) for j in sub),2),
            max_reading_envelope_us_per_ft=round(max(j["reading_envelope"] for j in sub),2))
    return summary, entries


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("image", type=Path)
    p.add_argument("las", type=Path)
    p.add_argument("aggregate_json", type=Path)
    p.add_argument("--private-detail", type=Path, help="Optional local output containing depth-level values")
    a = p.parse_args()
    s, detail = measure(a.image, a.las)
    a.aggregate_json.write_text(json.dumps(s, indent=2) + "\n", encoding="utf-8")
    if a.private_detail:
        a.private_detail.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")

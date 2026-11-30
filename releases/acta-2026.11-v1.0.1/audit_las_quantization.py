"""Check numerical grid alignment in the supplied LAS files without rescaling."""
import argparse
import csv
import hashlib
from pathlib import Path
import re

import numpy as np


def audit(path, label):
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    start = next(i for i, line in enumerate(lines) if line.lstrip().upper().startswith("~A "))
    columns = lines[start].split()[1:]
    data = np.loadtxt(lines[start + 1:])
    checksum = hashlib.sha256(path.read_bytes()).hexdigest()
    for col in ("DT", "DTS", "NPHI"):
        actual = col if col in columns else "DTSM"
        values = data[:, columns.index(actual)]
        assert np.isfinite(values).all()
        hits = np.count_nonzero(np.abs(values - np.rint(23 * values) / 23) <= 1e-7)
        track = next((re.match(rf"\s*CURVE:\s*{actual}\s+(\S+)\s+(\S+)", ln)
                      for ln in lines[:start]
                      if re.match(rf"\s*CURVE:\s*{actual}\s+(\S+)\s+(\S+)", ln)), None)
        yield dict(well=label, curve=col, las_mnemonic=actual, las_rows=len(values),
                   aligned_rows=int(hits), spacing="1/23", absolute_tolerance=1e-7,
                   header_plot_min=float(track[1]) if track else "",
                   header_plot_max=float(track[2]) if track else "",
                   las_sha256=checksum)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("well_a", type=Path)
    parser.add_argument("well_b", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    records = list(audit(args.well_a, "Well-A")) + list(audit(args.well_b, "Well-B"))
    with args.output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


if __name__ == "__main__":
    main()

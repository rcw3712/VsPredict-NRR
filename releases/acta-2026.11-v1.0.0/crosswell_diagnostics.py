"""Reproduce the retrospective audit and conditional uncertainty summaries."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from PIL import Image, ImageDraw, ImageFont


def read_las(path):
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    start = next(i for i, line in enumerate(lines) if line.lstrip().upper().startswith("~A "))
    return pd.DataFrame(np.loadtxt(lines[start + 1:]), columns=lines[start].split()[1:]).rename(columns={"DTSM": "DTS"})


def read_well(path):
    frame = pd.read_excel(path)
    frame.columns = frame.columns.str.split().str[0]
    return frame


def rows(frame, features):
    return frame.loc[:, features].to_numpy()


def windows(values, size):
    return sliding_window_view(values, size, axis=0).transpose(0, 2, 1)


def sequence_scan(a, b, size):
    window_a, window_b = windows(a, size), windows(b, size)
    a_centered = window_a - window_a.mean(axis=1, keepdims=True)
    b_centered = window_b - window_b.mean(axis=1, keepdims=True)
    a_norm = np.linalg.norm(a_centered, axis=1)
    min_distance = np.inf
    max_correlation = -np.inf
    amplitude_010 = amplitude_025 = shape_098 = shape_0995 = 0
    for raw, centered in zip(window_b, b_centered):
        # A pair passes only if each channel satisfies the window RMS limit.
        dist = np.sqrt(np.mean((window_a - raw) ** 2, axis=1)).max(axis=1)
        min_distance = min(min_distance, float(dist.min()))
        amplitude_010 += np.count_nonzero(dist <= .10)
        amplitude_025 += np.count_nonzero(dist <= .25)
        norm = a_norm * np.linalg.norm(centered, axis=0)
        corr = np.divide(np.sum(a_centered * centered, axis=1), norm, out=np.full_like(norm, -np.inf), where=norm > 0).min(axis=1)
        max_correlation = max(max_correlation, float(corr.max()))
        shape_098 += np.count_nonzero(corr >= .98)
        shape_0995 += np.count_nonzero(corr >= .995)
    return dict(window=size, pairs=len(window_a)*len(window_b), min_max_channel_rms=min_distance,
                amplitude_010=amplitude_010, amplitude_025=amplitude_025,
                max_min_channel_r=max_correlation, shape_098=shape_098, shape_0995=shape_0995)


def metrics(y, p):
    error = p-y
    y_centered = y-y.mean(axis=-1, keepdims=True)
    p_centered = p-p.mean(axis=-1, keepdims=True)
    yt = np.mean(y_centered**2, axis=-1)
    pt = np.mean(p_centered**2, axis=-1)
    cov = np.mean(y_centered*p_centered, axis=-1)
    mse = np.mean(error**2, axis=-1)
    bias = np.mean(error, axis=-1)
    slope = cov / yt
    return dict(R2=1-mse/yt, RMSE=np.sqrt(mse), MAE=np.mean(abs(error), axis=-1), bias=bias,
                centered_RMSE=np.sqrt(np.maximum(mse-bias*bias, 0)),
                r=cov/np.sqrt(yt*pt), slope=slope, intercept=p.mean(axis=-1)-slope*y.mean(axis=-1))


def csv_write(path, records):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def rank_correlation(x, y):
    return float(pd.Series(x).rank().corr(pd.Series(y).rank()))


def draw_figure(out, dt, residual, quartiles):
    width, height = 4320, 1740
    canvas = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(canvas)
    regular = ImageFont.truetype("arial.ttf", 61)
    bold = ImageFont.truetype("arialbd.ttf", 70)
    blue, orange = "#315c83", "#9c492b"
    xmin = np.floor(dt.min())
    xmax = np.ceil(dt.max())
    ymin = min(-.2, np.floor(residual.min()*5)/5)
    ymax = max(1., np.ceil(residual.max()*5)/5)
    for i, (left, right) in enumerate(((230, 2040), (2430, 4240))):
        top, bottom = 180, 1330
        low, high = (ymin, ymax) if i == 0 else (0, max(1., ymax))

        def xy(x, y):
            return (left+(x-xmin)/(xmax-xmin)*(right-left),
                    bottom-(y-low)/(high-low)*(bottom-top))

        for x in range(int(xmin), int(xmax)+1):
            px, _ = xy(x, low)
            draw.line((px, top, px, bottom), fill="#e4e8ec", width=3)
            draw.text((px, bottom+36), str(x), fill="black", font=regular, anchor="mt")
        for y in np.arange(low, high+.01, .2):
            _, py = xy(xmin, y)
            draw.line((left, py, right, py), fill="#e4e8ec", width=3)
            draw.text((left-26, py), f"{0 if abs(y)<1e-8 else y:.1f}", fill="black", font=regular, anchor="rm")
        draw.line((left, top, left, bottom, right, bottom), fill="#222222", width=4)
        if i == 0:
            _, zero = xy(xmin, 0)
            draw.line((left, zero, right, zero), fill="#727272", width=5)
            for x, y in zip(dt, residual):
                px, py = xy(x, y)
                draw.ellipse((px-10, py-10, px+10, py+10), fill="#7093ac")
        else:
            for key, color, label, y_text in [
                ("rmse", orange, "RMSE", 300), ("mean_residual", blue, "Mean residual", 400)
            ]:
                points = [xy(row["median_distance"], row[key]) for row in quartiles]
                draw.line(points, fill=color, width=10)
                for px, py in points:
                    box = (px-17, py-17, px+17, py+17)
                    (draw.ellipse if key == "rmse" else draw.rectangle)(box, fill=color)
                draw.line((left+45, y_text, left+125, y_text), fill=color, width=9)
                draw.text((left+150, y_text), label, fill="black", font=regular, anchor="lm")
        title = ["(a) Ridge stacker residuals", "(b) Error by DT excess"][i]
        draw.text(((left+right)/2, 85), title, fill="black", font=bold, anchor="mm")
        xlabel = ["DT above Well-A maximum (Well-A SD)", "Median DT excess per quarter (Well-A SD)"][i]
        draw.text(((left+right)/2, 1560), xlabel, fill="black", font=regular, anchor="mm")
        ylabel = ["Predicted minus measured Vs (km/s)", "Error (km/s)"][i]
        label_strip = Image.new("RGBA", (1200, 84))
        ImageDraw.Draw(label_strip).text((600, 40), ylabel, fill="black", font=regular, anchor="mm")
        rotated = label_strip.rotate(90, expand=True)
        canvas.paste(rotated, (left-217, int((top+bottom)/2-600)), rotated)
    canvas.resize((2520, 1015), Image.Resampling.LANCZOS).save(out/"Fig10_support_residuals.png", dpi=(350,350))
    canvas.save(out/"Fig10_support_residuals.tif", dpi=(600,600), compression="tiff_lzw")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("las_dir", type=Path)
    parser.add_argument("pipeline_root", type=Path)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "Analysis")
    for name in ("r1-manifest", "e1-manifest", "c1-manifest", "r1-bootstrap", "e1-predictions", "c1-predictions"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--references", type=Path, default=Path(__file__).with_name("ALIAS_MANIFEST.csv"))
    parser.add_argument("--fingerprints", type=Path, default=Path(__file__).with_name("results.json"))
    args = parser.parse_args()
    out = args.out
    if args.fingerprints.resolve() == (out / "results.json").resolve():
        parser.error("--out must not overwrite the reference results.json")
    root = args.pipeline_root
    inputs = {
        "Well-A LAS": args.las_dir / "Well_log-A.las",
        "Well-B LAS": args.las_dir / "Well_log-B.jpg.las",
        "Well-A model input": root / "data/Well-A.xlsx",
        "Well-B model input": root / "data/Well-B.xlsx",
        "E1 predictions": args.e1_predictions,
        "C1 predictions": args.c1_predictions,
        "R1 bootstrap": args.r1_bootstrap,
    }
    with args.references.open(encoding="utf-8-sig", newline="") as f:
        listed = list(csv.DictReader(f))
    aliases = {r["ALIAS"]: r["REFERENCE_MANIFEST_SHA256"] for r in listed}
    if len(listed) != 3 or set(aliases) != {"R1", "E1", "C1"}:
        parser.error("the alias manifest must contain exactly one row each for R1, E1, and C1")
    expected = json.loads(args.fingerprints.read_text(encoding="utf-8"))["input_sha256"]
    manifests = {"R1": args.r1_manifest, "E1": args.e1_manifest, "C1": args.c1_manifest}

    def verify(files, hashes):
        for name, path in files.items():
            if not path.is_file():
                parser.error(f"missing authorized file for {name}")
            if hashlib.sha256(path.read_bytes()).hexdigest() != hashes.get(name):
                parser.error(f"SHA-256 mismatch for {name}; computations not run")

    verify(manifests, aliases)
    verify(inputs, expected)
    out.mkdir(parents=True, exist_ok=True)
    a, b = (read_las(inputs[f"Well-{w} LAS"]) for w in "AB")
    a_input, b_input = (read_well(inputs[f"Well-{w} model input"]) for w in "AB")
    features = ["GR", "DT", "NPHI", "RHOB"]
    matched = ["DEPTH", *features, "DTS"]
    np.testing.assert_allclose(rows(a, matched), rows(a_input, matched), atol=1e-7, rtol=0)
    all_a, all_b = rows(a_input, matched), rows(b_input, matched)
    exact = ((abs(all_b[:, None, :-1]-all_a[None, :, :-1]) <= 1e-6).all(axis=2)
             & (abs(304.8/all_b[:, None, -1]-304.8/all_a[None, :, -1]) <= 1e-6))
    copied = exact.any(axis=1)
    assert len(a) == len(b_input) == 492 and len(b) == 329 and copied.sum() == 163
    assert np.all(exact.sum(axis=1) <= 1)
    np.testing.assert_allclose(rows(b, matched), all_b[~copied], atol=1e-7, rtol=0)
    for depth in (a.DEPTH, b.DEPTH, b_input.DEPTH[copied]):
        np.testing.assert_allclose(np.diff(depth), .1524, atol=1e-6, rtol=0)

    pred = pd.read_csv(inputs["E1 predictions"])
    comparison = pd.read_csv(inputs["C1 predictions"])
    pred = pred.loc[pred.IS_POPA.eq(1)].sort_values("DEPTH")
    comparison = comparison.loc[comparison.IS_POPA.eq(1)].set_index("ROW_ID").loc[pred.ROW_ID]
    assert pred.ROW_ID.is_unique and comparison.index.is_unique and len(pred) == len(b)
    np.testing.assert_allclose(pred["DEPTH"], b.DEPTH, atol=1e-7, rtol=0)
    for col in ["DEPTH", "VS_MEASURED", "IS_POPB", "PRED_RIDGE_STACKER", "PRED_DIRECT_RIDGE"]:
        np.testing.assert_allclose(pred[col], comparison[col], atol=1e-10, rtol=0)
    y = pred.VS_MEASURED.to_numpy()
    np.testing.assert_allclose(y, 304.8 / b.DTS, atol=1e-8, rtol=0)
    models = {
        "Gaussian kernel": pred.PRED_PNN, "MLFFNN": pred.PRED_MLFFNN, "DFFNN": pred.PRED_DFFNN,
        "CNN1D": pred.PRED_CNN1D, "Ridge stacker": pred.PRED_RIDGE_STACKER,
        "I-CNN": comparison.PRED_I_CNN, "Hybrid I-CNN": comparison.PRED_HYBRID_I_CNN,
        "Direct Ridge": pred.PRED_DIRECT_RIDGE,
    }
    np.testing.assert_allclose([metrics(y, p.to_numpy())["R2"] for p in models.values()],
                               [-3.3387, -3.5039, -214.6054, -142.1181, -2.7331, -.7273, -.0881, .6831], atol=6e-5)

    mu, sd = a[features].mean(), a[features].std(ddof=1)
    za, zb = rows((a[features]-mu)/sd, features), rows((b[features]-mu)/sd, features)
    copy_z = rows((b_input.loc[copied, features]-mu)/sd, features)
    record_audit, sequence_audit = [], []
    for label, columns in [("All four", [0, 1, 2, 3]), ("Without DT", [0, 2, 3])]:
        x, z = za[:, columns], zb[:, columns]
        nearest = np.abs(z[:, None, :] - x[None, :, :]).max(axis=2).min(axis=1)
        record_audit.append(dict(predictors=label, n=len(z), minimum=float(nearest.min()),
                                 tolerance_001=int((nearest <= .01).sum()),
                                 tolerance_010=int((nearest <= .10).sum()),
                                 tolerance_025=int((nearest <= .25).sum())))
        for size in (16, 32, 64):
            sequence_audit.append(dict(predictors=label, **sequence_scan(x, z, size)))
    control = sequence_scan(za, copy_z, 32)
    assert control["amplitude_010"] >= len(copy_z)-31 and control["shape_0995"] >= len(copy_z)-31
    csv_write(out / "near_duplicate_rows.csv", record_audit)
    csv_write(out / "shifted_sequence_screen.csv", sequence_audit)

    distance = np.maximum(np.maximum(za.min(axis=0)-zb, zb-za.max(axis=0)), 0)
    dt = distance[:, 1]
    assert np.all(dt > 0) and np.all(b.DT.to_numpy() > a.DT.max())
    box = np.linalg.norm(distance, axis=1)
    nearest4 = np.linalg.norm(zb[:, None]-za[None, :], axis=2).min(axis=1)
    nearest3 = np.linalg.norm(zb[:, None, [0,2,3]]-za[None, :, [0,2,3]], axis=2).min(axis=1)
    scores, confidence, relations, edge = [], [], [], []
    for label, vector in models.items():
        p = vector.to_numpy()
        scores.append(dict(model=label, **metrics(y, p)))
        for name, dist in [("DT excess", dt), ("Box distance", box), ("Nearest four", nearest4), ("Nearest without DT", nearest3)]:
            relations.append(dict(model=label, predictor_distance=name,
                                  rho_signed=rank_correlation(dist, p-y),
                                  rho_absolute=rank_correlation(dist, abs(p-y))))
        if label in {"CNN1D", "I-CNN", "Hybrid I-CNN"}:
            edge.append(dict(model=label, n=len(y)-15, **metrics(y[8:-7], p[8:-7])))
    for block in (10, 20, 30, 40):
        rng = np.random.default_rng(20261130 + block)
        start = rng.integers(0, len(y), size=(3000, (len(y)+block-1)//block))
        ids = ((start[..., None] + np.arange(block)) % len(y)).reshape(3000, -1)[:, :len(y)]
        for label, vector in models.items():
            for name, draws in metrics(y[ids], vector.to_numpy()[ids]).items():
                valid = np.isfinite(draws)
                assert valid.any()
                lo, hi = np.quantile(draws[valid], [.025, .975])
                confidence.append(dict(model=label, block=block, metric=name, lower=lo, upper=hi,
                                       valid=int(valid.sum()), invalid=int((~valid).sum())))
    for name, data in [("popa_metrics", scores), ("popa_block_intervals", confidence),
                       ("support_residual_associations", relations), ("window_edge_sensitivity", edge)]:
        csv_write(out / f"{name}.csv", data)
    canonical = pd.read_csv(inputs["R1 bootstrap"]).loc[lambda f: f.POPULATION.eq("Pop_A")].iloc[0]
    p = models["Ridge stacker"].to_numpy()
    e = p-y
    dt_idx = np.array_split(np.argsort(dt, kind="stable"), 4)
    quartiles = [dict(n=len(i), median_distance=float(np.median(dt[i])),
                      mean_residual=float(e[i].mean()), rmse=float(np.sqrt(np.mean(e[i]**2)))) for i in dt_idx]
    draw_figure(out, dt, e, quartiles)
    summary = dict(input_sha256={key: hashlib.sha256(path.read_bytes()).hexdigest() for key, path in inputs.items()},
                   rows=record_audit, sequences=sequence_audit, positive_control=control, metrics=scores,
                   intervals=confidence, associations=relations, edge=edge, quartiles=quartiles,
                   dt=dict(a_min=float(a.DT.min()), a_max=float(a.DT.max()), b_min=float(b.DT.min()),
                           b_max=float(b.DT.max()), min_excess=float(dt.min()), max_excess=float(dt.max()),
                           below_source_vs=int((y < (304.8/a.DTS).min()).sum())),
                   canonical_bootstrap={key: float(canonical[key]) for key in ["RIDGE_R2_LO","RIDGE_R2_HI","DR_R2_LO","DR_R2_HI","N_VALID","N_INVALID"]})
    (out/"results.json").write_text(json.dumps(summary, indent=2, allow_nan=False, default=lambda value: value.item())+"\n", encoding="utf-8")
    print(f"Verified source joins and wrote diagnostics for {len(y)} Pop-A rows.")


if __name__ == "__main__":
    main()

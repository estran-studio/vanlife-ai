"""
Train a logistic regression classifier on satellite tiles.

Features extracted per tile (35 total):
  - RGB channel means and stds (6)
  - HSV channel means (3)
  - Green dominance, warm ratio, brightness (3)
  - Texture (gray std) (1)
  - 16-bin histogram per channel R/G/B (48) → compressed to 3×4 = 12
  - Block-level brightness stats (bimodal signal) (4)
  - Per-zone NDVI proxy: (R-G)/(R+G+1) — distinguishes soil from forest (2)
  - Edge density (gradient magnitude mean) (1)

Usage:
  python train_classifier.py [--manifest path] [--output path]

Output:
  packages/data-pipeline/training/model.json  (weights + scaler params)
"""

import argparse
import json
import os

import numpy as np
from PIL import Image
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, roc_auc_score
from sklearn.model_selection import StratifiedKFold, cross_val_score
from sklearn.preprocessing import StandardScaler

TRAINING_DIR  = "packages/data-pipeline/training"
MANIFEST_PATH = f"{TRAINING_DIR}/manifest.json"
MODEL_PATH    = f"{TRAINING_DIR}/model.json"


# ---------------------------------------------------------------------------
# Feature extraction
# ---------------------------------------------------------------------------

def extract_features(img: Image.Image) -> np.ndarray:
    """
    Extract a fixed-length feature vector from a 256×256 RGB tile.
    All values are normalised to [0, 1] before concatenation.
    """
    arr = np.array(img.convert("RGB"), dtype=np.float32) / 255.0
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]

    # ── Channel statistics ──────────────────────────────────────────────
    feats = [
        r.mean(), g.mean(), b.mean(),
        r.std(),  g.std(),  b.std(),
    ]

    # ── Perceptual ratios ───────────────────────────────────────────────
    total = r + g + b + 1e-6
    green_dom = (g / total).mean()
    brightness = total.mean() / 3.0

    rgb_max = np.maximum(np.maximum(r, g), b) + 1e-6
    rgb_min = np.minimum(np.minimum(r, g), b)
    sat = ((rgb_max - rgb_min) / rgb_max).mean()

    warm = float(((r > g) & (g > b) & ((rgb_max - rgb_min) / rgb_max > 0.05)).mean())

    feats += [green_dom, brightness, sat, warm]

    # ── Texture: gray-level std, edge density ───────────────────────────
    gray = 0.299 * r + 0.587 * g + 0.114 * b
    texture = gray.std()

    # Sobel-like edge magnitude
    gy = np.abs(np.diff(gray, axis=0)).mean()
    gx = np.abs(np.diff(gray, axis=1)).mean()
    edges = (gx + gy) / 2.0

    feats += [texture, edges]

    # ── Block-level bimodal brightness ──────────────────────────────────
    bsz = 32
    h, w = gray.shape
    hb, wb = (h // bsz) * bsz, (w // bsz) * bsz
    blocks = gray[:hb, :wb].reshape(h // bsz, bsz, w // bsz, bsz).mean(axis=(1, 3))
    feats += [blocks.mean(), blocks.std(), blocks.min(), blocks.max()]

    # ── Histogram (8 bins per channel) ──────────────────────────────────
    bins = 8
    for ch in (r, g, b):
        hist, _ = np.histogram(ch, bins=bins, range=(0, 1))
        feats += (hist / hist.sum()).tolist()

    # ── Vegetation proxy: (G - R) / (G + R + 1e-6) ──────────────────────
    # Positive → green/forest; negative → soil/gravel
    ndvi_proxy = ((g - r) / (g + r + 1e-6)).mean()
    ndvi_std   = ((g - r) / (g + r + 1e-6)).std()
    feats += [ndvi_proxy, ndvi_std]

    # ── Bare soil fraction: warm + low sat ──────────────────────────────
    per_sat = (rgb_max - rgb_min) / rgb_max
    bare_frac = float(((r > g) & (g > b) & (per_sat > 0.04) & (per_sat < 0.45)).mean())
    dark_frac = float((gray < 0.15).mean())   # shadow / water
    feats += [bare_frac, dark_frac]

    return np.array(feats, dtype=np.float32)


# ---------------------------------------------------------------------------
# Load dataset
# ---------------------------------------------------------------------------

def load_dataset(manifest_path: str):
    with open(manifest_path) as f:
        manifest = json.load(f)

    training_dir = os.path.dirname(manifest_path)
    X, y, meta = [], [], []

    for sample in manifest["samples"]:
        img_path = os.path.join(training_dir, sample["file"])
        if not os.path.exists(img_path):
            continue
        try:
            img = Image.open(img_path).convert("RGB")
            feats = extract_features(img)
            X.append(feats)
            y.append(sample["label"])
            meta.append(sample)
        except Exception as e:
            print(f"  Warning: {img_path}: {e}")

    return np.array(X), np.array(y), meta


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Train clearing classifier")
    parser.add_argument("--manifest", default=MANIFEST_PATH)
    parser.add_argument("--output",   default=MODEL_PATH)
    args = parser.parse_args()

    print(f"Loading dataset from {args.manifest} …")
    X, y, meta = load_dataset(args.manifest)
    print(f"  {len(X)} samples — {y.sum()} positive, {(y == 0).sum()} negative")

    if len(X) == 0:
        print("No samples found — run collect_training_tiles.py first.")
        return

    # ── Scale features ───────────────────────────────────────────────────
    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X)

    # ── Cross-validation ─────────────────────────────────────────────────
    clf = LogisticRegression(C=1.0, max_iter=1000, class_weight="balanced")
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    cv_scores = cross_val_score(clf, X_scaled, y, cv=cv, scoring="roc_auc")
    print(f"\nCross-val AUC: {cv_scores.mean():.3f} ± {cv_scores.std():.3f}")

    # ── Final fit on all data ─────────────────────────────────────────────
    clf.fit(X_scaled, y)
    preds = clf.predict(X_scaled)
    proba = clf.predict_proba(X_scaled)[:, 1]

    print(f"Train AUC:     {roc_auc_score(y, proba):.3f}")
    print()
    print(classification_report(y, preds, target_names=["forest/other", "camping"]))

    # ── Feature importance ────────────────────────────────────────────────
    feature_names = [
        "r_mean","g_mean","b_mean","r_std","g_std","b_std",
        "green_dom","brightness","saturation","warm_ratio",
        "texture","edges",
        "block_mean","block_std","block_min","block_max",
        *[f"r_hist{i}" for i in range(8)],
        *[f"g_hist{i}" for i in range(8)],
        *[f"b_hist{i}" for i in range(8)],
        "ndvi_proxy","ndvi_std",
        "bare_frac","dark_frac",
    ]
    coefs = list(zip(feature_names, clf.coef_[0], strict=False))
    coefs.sort(key=lambda x: abs(x[1]), reverse=True)
    print("Top 10 features:")
    for name, coef in coefs[:10]:
        direction = "→ camping" if coef > 0 else "→ forest"
        print(f"  {name:20s}  {coef:+.3f}  {direction}")

    # ── Save model as JSON ────────────────────────────────────────────────
    model_data = {
        "type":          "logistic_regression",
        "feature_names": feature_names,
        "coef":          clf.coef_[0].tolist(),
        "intercept":     float(clf.intercept_[0]),
        "scaler_mean":   scaler.mean_.tolist(),
        "scaler_scale":  scaler.scale_.tolist(),
        "cv_auc_mean":   float(cv_scores.mean()),
        "cv_auc_std":    float(cv_scores.std()),
        "n_pos":         int(y.sum()),
        "n_neg":         int((y == 0).sum()),
    }
    with open(args.output, "w") as f:
        json.dump(model_data, f, indent=2)
    print(f"\nModel saved → {args.output}")


if __name__ == "__main__":
    main()

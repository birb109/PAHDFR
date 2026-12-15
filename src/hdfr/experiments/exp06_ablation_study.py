from __future__ import annotations

import csv
import json
from pathlib import Path

INPUT = Path("results/exp03/exp03_pair_predictions.csv")
OUT = Path("results/exp06")
THRESHOLD = 0.55

def number(row, key):
    try:
        return float(row.get(key, 0) or 0)
    except (TypeError, ValueError):
        return 0.0

def predict_score(score, row):
    # Preserve the same exact-URL/canonical-URL override
    # used by the full EXP03 Proposed HDFR model.
    if row.get("same_url", "").strip().lower() in ("1", "true", "yes") or \
       row.get("same_canonical", "").strip().lower() in ("1", "true", "yes"):
        score = max(score, 0.82)
    return score >= THRESHOLD

def metrics(rows, predictor):
    tp = fp = fn = tn = 0
    for row in rows:
        actual = row["ground_truth"].strip().lower() == "same"
        predicted = bool(predictor(row))
        if predicted and actual:
            tp += 1
        elif predicted and not actual:
            fp += 1
        elif not predicted and actual:
            fn += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "n_pairs": len(rows), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": precision, "recall": recall, "f1": f1,
        "threshold": THRESHOLD,
    }

with INPUT.open("r", encoding="utf-8-sig", newline="") as f:
    all_rows = list(csv.DictReader(f))

rows = [
    r for r in all_rows
    if r.get("split") == "all"
    and r.get("ground_truth", "").strip().lower() in ("same", "different")
]
if not rows:
    raise SystemExit("ERROR: No labeled rows found in EXP03 predictions.")

def full(r):
    return number(r, "proposed_score")

def without_content(r):
    return (
        0.55 * number(r, "identity_score")
        + 0.10 * number(r, "title_similarity")
        + 0.10 * number(r, "provenance_score")
    ) / 0.75

def without_provenance(r):
    return (
        0.55 * number(r, "identity_score")
        + 0.25 * number(r, "content_similarity")
        + 0.10 * number(r, "title_similarity")
    ) / 0.90

def without_identity(r):
    return (
        0.25 * number(r, "content_similarity")
        + 0.10 * number(r, "title_similarity")
        + 0.10 * number(r, "provenance_score")
    ) / 0.45

variants = [
    ("Full Proposed HDFR", full),
    ("Without Content", without_content),
    ("Without Provenance", without_provenance),
    ("Without Identity", without_identity),
    ("Identity-only", lambda r: number(r, "identity_score")),
]

results = []
for name, score_fn in variants:
    m = metrics(rows, lambda r, fn=score_fn: predict_score(fn(r), r))
    m["method"] = name
    m["status"] = "recomputed_with_consistent_url_canonical_override"
    results.append(m)

OUT.mkdir(parents=True, exist_ok=True)
fields = [
    "method", "n_pairs", "tp", "fp", "fn", "tn",
    "precision", "recall", "f1", "threshold", "status"
]
with (OUT / "exp06_ablation_metrics.csv").open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(results)

summary = {
    "experiment": "EXP06 Ablation Study",
    "input": str(INPUT),
    "n_pairs": len(rows),
    "threshold": THRESHOLD,
    "url_canonical_override_applied_consistently": True,
    "results": results,
    "interpretation": (
        "Ablation variants use renormalized remaining component weights. "
        "The exact URL/canonical URL override is applied consistently to all variants. "
        "Interpret unchanged metrics as no demonstrated incremental contribution "
        "at this threshold on this labeled sample."
    ),
}
(OUT / "exp06_summary.json").write_text(
    json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
)

print(f"EXP06 corrected: {len(rows)} labeled pairs, {len(results)} variants")
for r in results:
    print(
        f'{r["method"]:<22} '
        f'TP={r["tp"]:>2} FP={r["fp"]:>2} '
        f'FN={r["fn"]:>2} TN={r["tn"]:>2} '
        f'P={r["precision"]:.4f} R={r["recall"]:.4f} F1={r["f1"]:.4f}'
    )
print("Updated:", OUT / "exp06_ablation_metrics.csv")
print("Updated:", OUT / "exp06_summary.json")

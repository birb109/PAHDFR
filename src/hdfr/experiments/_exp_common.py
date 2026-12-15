from __future__ import annotations
import csv, re, hashlib, math
from pathlib import Path
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlparse

ROOT = Path(".")
A = ROOT / "data/dataset_a"
OUT = ROOT / "results"

def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))

def write_csv(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

def write_json(path, obj):
    import json
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")

def parse_dt(value):
    if not value:
        return None
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d
    except (ValueError, TypeError):
        return None

def day(value):
    d = parse_dt(value)
    return d.date().isoformat() if d else ""

def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

class HTMLInfo(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = False
        self.h1 = False
        self.in_title = False
        self.in_h1 = False
        self.title_parts, self.h1_parts = [], []
    def handle_starttag(self, tag, attrs):
        if tag.lower() == "title": self.in_title = True
        if tag.lower() == "h1" and not self.h1: self.in_h1 = True
    def handle_endtag(self, tag):
        if tag.lower() == "title": self.in_title = False
        if tag.lower() == "h1":
            self.in_h1 = False
            self.h1 = True
    def handle_data(self, data):
        if self.in_title: self.title_parts.append(data)
        if self.in_h1: self.h1_parts.append(data)
    @property
    def title_text(self):
        return " ".join(" ".join(self.title_parts).split())
    @property
    def h1_text(self):
        return " ".join(" ".join(self.h1_parts).split())

def html_info(path):
    p = HTMLInfo()
    try:
        p.feed(Path(path).read_text(encoding="utf-8", errors="ignore"))
    except OSError:
        pass
    return p.title_text, p.h1_text

def host(url):
    try:
        return (urlparse(url).hostname or "").lower().removeprefix("www.")
    except Exception:
        return ""

def metrics(tp, fp, fn):
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": precision, "recall": recall, "f1": f1,
            "tp": tp, "fp": fp, "fn": fn}

def pair_features(a, b):
    ha, hb = host(a.get("source_uri", "")), host(b.get("source_uri", ""))
    ta = a.get("_title", "")
    tb = b.get("_title", "")
    if not ta and a.get("html_path"):
        hp = A / a["html_path"]
        if hp.exists():
            ta = html_info(hp)[0]
    if not tb and b.get("html_path"):
        hp = A / b["html_path"]
        if hp.exists():
            tb = html_info(hp)[0]
    ta = (ta or a.get("source_name", "")).casefold()
    tb = (tb or b.get("source_name", "")).casefold()
    ca, cb = a.get("content_hash", ""), b.get("content_hash", "")
    same_host = bool(ha and hb and ha == hb)
    same_title = bool(ta and tb and ta == tb)
    same_hash = bool(ca and cb and ca == cb)
    da, db = parse_dt(a.get("capture_time")), parse_dt(b.get("capture_time"))
    days = abs((da - db).total_seconds()) / 86400 if da and db else None
    temporal = math.exp(-days / 365.0) if days is not None else 0.5
    return {"same_host": int(same_host), "same_title": int(same_title),
            "same_hash": int(same_hash), "temporal": temporal,
            "has_metadata": int(bool(ha and ta and da))}

def score_pair(f, temporal=True, content=True, confidence=True, uncertainty=True):
    parts, weights = [], []
    parts.append((f["same_host"], 0.35))
    parts.append((f["same_title"], 0.30))
    if content: parts.append((f["same_hash"], 0.20))
    if temporal: parts.append((f["temporal"], 0.15))
    if confidence:
        factor = 0.5 + 0.5 * f["has_metadata"]
        parts = [(v * factor, w) for v, w in parts]
    if uncertainty and not f["has_metadata"]:
        return None
    total = sum(w for _, w in parts)
    return sum(v * w for v, w in parts) / total if total else 0.0

def pair_eval(labels, snapshots, threshold=.65, **kwargs):
    byid = {x["artifact_id"]: x for x in snapshots}
    tp = fp = fn = skipped = 0
    out = []
    for lab in labels:
        a, b = byid.get(lab.get("artifact_id_1")), byid.get(lab.get("artifact_id_2"))
        y = lab.get("same_entity", "").strip().lower()
        if not a or not b or y not in {"0", "1", "true", "false", "yes", "no"}:
            skipped += 1
            continue
        truth = y in {"1", "true", "yes"}
        f = pair_features(a, b)
        s = score_pair(f, **kwargs)
        pred = (s is not None and s >= threshold)
        tp += int(pred and truth)
        fp += int(pred and not truth)
        fn += int(not pred and truth)
        out.append({"artifact_id_1": a["artifact_id"], "artifact_id_2": b["artifact_id"],
                    "true_same_entity": int(truth), "score": "" if s is None else round(s, 6),
                    "predicted_same_entity": int(pred), "skipped_uncertain": int(s is None)})
    m = metrics(tp, fp, fn)
    m["skipped_labels"] = skipped
    return m, out

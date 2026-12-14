"""EXP05 — Evidence integrity and provenance audit; read-only database access."""
from __future__ import annotations
import argparse,csv,hashlib,json,sqlite3
from pathlib import Path

def sha256(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):h.update(chunk)
    return h.hexdigest()
def write(path,rows):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",encoding="utf-8",newline="") as f:
        fields=list(dict.fromkeys(k for r in rows for k in r)) or ["status","reason"]
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
def run(database,project_root,output_dir):
    root=Path(project_root);out=Path(output_dir);out.mkdir(parents=True,exist_ok=True)
    con=sqlite3.connect(f"file:{Path(database).resolve()}?mode=ro",uri=True);con.row_factory=sqlite3.Row
    cols={r["name"] for r in con.execute("PRAGMA table_info(artifacts)")}
    rows=[dict(r) for r in con.execute("SELECT * FROM artifacts")]
    con.close()
    report=[]
    required=("artifact_id","source_uri","archive_uri","capture_time","collection_time","content_hash","storage_path")
    for a in rows:
        missing=[k for k in required if k in cols and not a.get(k)]
        raw=a.get("storage_path");p=Path(raw) if raw else None
        if p and not p.is_absolute():p=root/p
        actual=sha256(p) if p and p.is_file() else None
        expected=str(a.get("content_hash") or "").lower() or None
        report.append({"artifact_id":a.get("artifact_id"),"source":a.get("source"),
          "missing_fields":";".join(missing),"payload_exists":bool(p and p.is_file()),
          "stored_hash":expected,"calculated_local_payload_hash":actual,
          "hash_comparison":("match" if expected==actual else "mismatch_unexplained")
             if expected and actual else "not_verifiable",
          "interpretation":"Hash mismatch is an integrity discrepancy, not proof of tampering."})
    write(out/"exp05_artifact_audit.csv",report)
    summary=[{"metric":"artifacts_audited","value":len(report)},
      {"metric":"payloads_missing","value":sum(not r["payload_exists"] for r in report)},
      {"metric":"hash_matches","value":sum(r["hash_comparison"]=="match" for r in report)},
      {"metric":"hash_discrepancies_unexplained","value":sum(r["hash_comparison"]=="mismatch_unexplained" for r in report)},
      {"metric":"hash_not_verifiable","value":sum(r["hash_comparison"]=="not_verifiable" for r in report)}]
    write(out/"exp05_metrics.csv",summary);return summary
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--db",required=True);p.add_argument("--project-root",default=".")
    p.add_argument("--out",default="results/exp05");a=p.parse_args()
    print(json.dumps(run(a.db,a.project_root,a.out),indent=2))

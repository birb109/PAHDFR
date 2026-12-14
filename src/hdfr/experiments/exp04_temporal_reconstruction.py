"""EXP04 — Compare capture-time, event-time-only and provenance-aware timelines.

Only rows explicitly marked adjudicated/verified/approved in the label CSV are
used as ground truth. Capture time is a deliberately naive baseline, never
relabelled as event time in the proposed method.
"""
from __future__ import annotations
import argparse,csv,json,sqlite3
from datetime import datetime,timezone
from pathlib import Path


def _read(path):
    with Path(path).open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def _write(path,rows):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fields=list(dict.fromkeys(k for r in rows for k in r)) or ["status","reason"]
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
def _dt(value):
    if value in (None,""):return None
    s=str(value).strip()
    try:
        if len(s)==8 and s.isdigit():x=datetime.strptime(s,"%Y%m%d")
        elif len(s)==14 and s.isdigit():x=datetime.strptime(s,"%Y%m%d%H%M%S")
        else:x=datetime.fromisoformat(s.replace("Z","+00:00"))
        return x.replace(tzinfo=x.tzinfo or timezone.utc).astimezone(timezone.utc)
    except (ValueError,TypeError):return None
def _verified(row):
    return str(row.get("adjudication_status","")).strip().casefold() in {"verified","adjudicated","approved","confirmed"}
def _event_list(database,run_id):
    con=sqlite3.connect(f"file:{Path(database).resolve()}?mode=ro",uri=True);con.row_factory=sqlite3.Row
    timelines=[]
    for r in con.execute("SELECT timeline_json FROM algorithm3_timelines WHERE run_id=?",(run_id,)):
        try:
            obj=json.loads(r["timeline_json"] or "{}")
            timelines.append(obj if isinstance(obj,dict) else {"events":obj})
        except (ValueError,TypeError):pass
    unresolved=[]
    try:
        unresolved=[json.loads(r[0]) for r in con.execute("SELECT claim_json FROM algorithm3_unresolved_claims WHERE run_id=?",(run_id,))]
    except sqlite3.OperationalError:pass
    con.close()
    events=[e for t in timelines for e in t.get("events",[]) if isinstance(e,dict)]
    return events,unresolved

def _capture_time(event):
    values=[]
    for p in event.get("provenance",[]) or []:
        if isinstance(p,dict):
            # provenance uses capture_time; never reinterpret as event_time
            d=_dt(p.get("capture_time"))
            if d:values.append(d)
    return min(values) if values else None

def _observation_baseline_events(database,algorithm3_run_id,mode):
    """Build independent simple baselines from saved A2 observations, read-only."""
    con=sqlite3.connect(f"file:{Path(database).resolve()}?mode=ro",uri=True);con.row_factory=sqlite3.Row
    run=con.execute("SELECT algorithm2_run_id FROM algorithm3_runs WHERE run_id=?",(algorithm3_run_id,)).fetchone()
    if not run:
        con.close();return []
    a2=run["algorithm2_run_id"]
    artifact_cols={r["name"] for r in con.execute("PRAGMA table_info(artifacts)")}
    capture_by_artifact={}
    if "capture_time" in artifact_cols:
        capture_by_artifact={r["artifact_id"]:r["capture_time"] for r in con.execute("SELECT artifact_id,capture_time FROM artifacts")}
    grouped={}
    for r in con.execute("SELECT observation_id,artifact_id,attributes_json,event_time FROM algorithm2_observations WHERE run_id=?",(a2,)):
        try:attrs=json.loads(r["attributes_json"] or "{}")
        except (ValueError,TypeError):attrs={}
        source_event_id=str(attrs.get("event_id") or attrs.get("claim_id") or "").strip()
        if not source_event_id:continue
        if mode=="capture_time":stamp=_dt(capture_by_artifact.get(r["artifact_id"]))
        else:stamp=_dt(r["event_time"] or attrs.get("event_time"))
        if stamp:grouped.setdefault(source_event_id,[]).append(stamp)
    con.close()
    result=[]
    for event_id,times in grouped.items():
        ordered=sorted(times);stamp=ordered[(len(ordered)-1)//2]
        result.append({"event_identity_key":event_id,
          "baseline_timestamp":stamp.isoformat() if mode=="capture_time" else None,
          "event_time":stamp.isoformat() if mode=="event_time_only" else None,
          "temporal_basis":"capture_time_baseline" if mode=="capture_time" else "event_time_without_provenance",
          "provenance":[],"supporting_artifacts":[]})
    return result

def _score_variant(name,events,unresolved,gt,mode):
    predicted={}
    for e in events:
        # Prefer the source-provided event identity key; generated event_id is a fallback.
        eid=str(e.get("event_identity_key") or e.get("event_id") or "")
        if not eid:continue
        if mode=="capture_time":t=_dt(e.get("baseline_timestamp"))
        elif mode=="event_time_only":t=_dt(e.get("event_time"))
        else:
            basis=e.get("temporal_basis")
            provenance=e.get("provenance") or []
            t=_dt(e.get("event_time")) if basis in {"explicit_event_time","explicit_event_time_interval_intersection"} and provenance else None
        if t:predicted[eid]=(t,e)
    gt_by_id={str(g["event_id"]):_dt(g.get("event_time")) for g in gt if g.get("event_id")}
    matched=set(predicted)&set(gt_by_id)
    tp=len(matched);fp=max(0,len(predicted)-tp);fn=max(0,len(gt_by_id)-tp)
    p=tp/(tp+fp) if tp+fp else 0.;r=tp/(tp+fn) if tp+fn else 0.
    errors=[abs((predicted[k][0]-gt_by_id[k]).total_seconds()) for k in matched if gt_by_id[k]]
    # Ordering accuracy is measured over all matched pairs with distinct ground-truth times.
    ids=sorted(matched,key=lambda k:gt_by_id[k] or datetime.max.replace(tzinfo=timezone.utc))
    comparable=correct=0
    for i in range(len(ids)):
        for j in range(i+1,len(ids)):
            a,b=ids[i],ids[j]
            if gt_by_id[a] and gt_by_id[b] and predicted[a][0] != predicted[b][0]:
                comparable+=1;correct += predicted[a][0] < predicted[b][0]
    conflicts=sum(str(e.get("evidence_status"))=="conflicting_evidence" or bool(e.get("temporal_conflict")) for e in events)
    unresolved_event_count=sum(1 for e in events if not _dt(e.get("baseline_timestamp") if mode=="capture_time" else e.get("event_time")))
    traceable=sum(bool(e.get("provenance")) and bool(e.get("supporting_artifacts") or e.get("contradicting_artifacts") or e.get("mentioning_artifacts")) for e in events)
    return {"method":name,"status":"computed_with_adjudicated_ground_truth","ground_truth_events":len(gt_by_id),
      "predicted_events_with_time":len(predicted),"matched_events":tp,"event_precision":p,"event_recall":r,
      "event_f1":2*p*r/(p+r) if p+r else 0.,"temporal_mae_seconds":sum(errors)/len(errors) if errors else "N/A",
      "ordering_accuracy":correct/comparable if comparable else "N/A","conflict_events":conflicts,
      "unresolved_events_without_time":unresolved_event_count,"unresolved_claim_count":len(unresolved),
      "unresolved_claim_rate":len(unresolved)/(len(events)+len(unresolved)) if events or unresolved else "N/A",
      "conflict_rate":conflicts/len(events) if events else "N/A",
      "traceability_rate":traceable/len(events) if events else "N/A",
      "note":"Capture-time is a naive comparator only; it is not asserted to be event time." if mode=="capture_time" else ""}

def run(database,algorithm3_run_id,labels_csv,output_dir):
    out=Path(output_dir);out.mkdir(parents=True,exist_ok=True)
    all_labels=_read(labels_csv)
    labels=[r for r in all_labels if _verified(r) and r.get("event_id") and _dt(r.get("event_time"))]
    events,unresolved=_event_list(database,algorithm3_run_id)
    capture_baseline=_observation_baseline_events(database,algorithm3_run_id,"capture_time")
    event_time_baseline=_observation_baseline_events(database,algorithm3_run_id,"event_time_only")
    rows=[]
    if not labels:
        rows=[{"method":m,"status":"ground_truth_unavailable","event_precision":"N/A","event_recall":"N/A","event_f1":"N/A","temporal_mae_seconds":"N/A","ordering_accuracy":"N/A","reason":"No rows with verified/adjudicated/approved event_id and event_time. Internal diagnostics are still exported separately."}
              for m in ("Capture-Time Baseline","Event-Time without Provenance","Proposed Provenance-Aware")]
    else:
        rows=[_score_variant("Capture-Time Baseline",capture_baseline,[],labels,"capture_time"),
              _score_variant("Event-Time without Provenance",event_time_baseline,[],labels,"event_time_only"),
              _score_variant("Proposed Provenance-Aware",events,unresolved,labels,"proposed")]
    internal=[{"metric":"timeline_event_count","value":len(events)},
      {"metric":"unresolved_claim_count","value":len(unresolved)},
      {"metric":"conflicting_event_count","value":sum(e.get("evidence_status")=="conflicting_evidence" or bool(e.get("temporal_conflict")) for e in events)},
      {"metric":"events_with_provenance","value":sum(bool(e.get("provenance")) for e in events)},
      {"metric":"verified_ground_truth_event_count","value":len(labels)}]
    matches=[]
    for e in events:
        matches.append({"event_id":e.get("event_id"),"predicted_event_time":e.get("event_time"),
          "temporal_basis":e.get("temporal_basis"),"evidence_status":e.get("evidence_status"),
          "provenance_count":len(e.get("provenance") or []),"supporting_artifact_count":len(e.get("supporting_artifacts") or []),
          "contradicting_artifact_count":len(e.get("contradicting_artifacts") or [])})
    _write(out/"exp04_metrics.csv",rows);_write(out/"exp04_internal_diagnostics.csv",internal);_write(out/"exp04_event_audit.csv",matches)
    return rows

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--db",required=True);p.add_argument("--algorithm3-run-id",required=True)
    p.add_argument("--labels",required=True);p.add_argument("--out",default="results/exp04")
    a=p.parse_args();print(json.dumps(run(a.db,a.algorithm3_run_id,a.labels,a.out),indent=2))

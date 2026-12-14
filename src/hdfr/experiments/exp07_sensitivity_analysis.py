"""EXP07 — One-factor-at-a-time sensitivity on saved labeled observations.

Perturbations are applied to the already extracted Algorithm 2 observations for
the labeled artifact subset. The production correlator is rerun; collection and
entity extraction are not. Event time is never replaced by capture time.
"""
from __future__ import annotations
import argparse,csv,json,sqlite3,sys,hashlib
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from pathlib import Path


def _load_api(root):
    root=str(Path(root).resolve())
    if root not in sys.path:sys.path.insert(0,root)
    from src.hdfr.collection.algorithm.algorithm_2 import EntityObservation,Provenance,correlate_archived_entities
    import csv
    def load_labels(path,column_a=None,column_b=None,column_label=None):
        with Path(path).open(encoding="utf-8-sig",newline="") as f: source=list(csv.DictReader(f))
        if not source:return []
        headers=list(source[0])
        def pick(explicit,aliases):
            if explicit:
                if explicit not in headers:raise ValueError(f"Label column {explicit!r} not found; columns={headers}")
                return explicit
            for key in aliases:
                if key in headers:return key
            raise ValueError(f"Cannot identify artifact-pair label columns; columns={headers}")
        ca=pick(column_a,("artifact_id_a","artifact_a","left_artifact_id","artifact_id_1"))
        cb=pick(column_b,("artifact_id_b","artifact_b","right_artifact_id","artifact_id_2"))
        cl=pick(column_label,("label","match_label","match_type","same_entity","is_match"))
        out=[]
        for row in source:
            raw=str(row.get(cl) or "").strip().casefold()
            label="same" if raw in {"same","match","positive","same_entity","1","true","yes"} else "different" if raw in {"different","non_match","non-match","negative","different_entity","0","false","no"} else "ambiguous"
            a=str(row.get(ca) or "").strip();b=str(row.get(cb) or "").strip()
            if a and b and label in {"same","different"}:out.append({"artifact_id_a":a,"artifact_id_b":b,"label":label,"split":row.get("split","all")})
        return out
    return EntityObservation,Provenance,correlate_archived_entities,load_labels

def _load_saved(database,run_id,labels):
    con=sqlite3.connect(f"file:{Path(database).resolve()}?mode=ro",uri=True);con.row_factory=sqlite3.Row
    cfg=con.execute("SELECT threshold,half_life_days,temporal_weight,cluster_strategy FROM algorithm2_runs WHERE run_id=?",(run_id,)).fetchone()
    if cfg is None:con.close();raise ValueError(f"Algorithm 2 run not found: {run_id}")
    aids=sorted({x for r in labels for x in (r["artifact_id_a"],r["artifact_id_b"])})
    if not aids:con.close();return [],{},dict(cfg)
    marks=','.join('?' for _ in aids)
    artifacts={r["artifact_id"]:dict(r) for r in con.execute(f"SELECT * FROM artifacts WHERE artifact_id IN ({marks})",aids)}
    rows=[dict(r) for r in con.execute(f"SELECT observation_id,artifact_id,entity_type,attributes_json,event_time,event_time_end,extraction_confidence FROM algorithm2_observations WHERE run_id=? AND artifact_id IN ({marks}) ORDER BY observation_id",[run_id,*aids])]
    con.close();return rows,artifacts,dict(cfg)

def _make_observations(rows,artifacts,E,P):
    obs=[];obs_to_artifact={}
    for r in rows:
        a=artifacts.get(r["artifact_id"],{})
        try:attrs=json.loads(r.get("attributes_json") or "{}")
        except (ValueError,TypeError):attrs={}
        prov=P(str(a.get("source") or "unknown"),str(a.get("source_uri") or ""),str(a.get("archive_uri") or ""),a.get("capture_time"),str(r["artifact_id"]),a.get("content_hash"))
        o=E(str(r["observation_id"]),str(r["entity_type"]),attrs,prov,r.get("event_time"),r.get("event_time_end"),float(r.get("extraction_confidence") or 0))
        obs.append(o);obs_to_artifact[o.observation_id]=str(r["artifact_id"])
    return obs,obs_to_artifact

def _clusters(obs,obs_to_artifact,result):
    aid_clusters={}
    for i,cluster in enumerate(result.clusters):
        for oid in cluster:
            aid=obs_to_artifact.get(oid)
            if aid:aid_clusters.setdefault(aid,set()).add(i)
    pred=set();aids=list(aid_clusters)
    for i,a in enumerate(aids):
        for b in aids[i+1:]:
            if aid_clusters[a]&aid_clusters[b]:pred.add(tuple(sorted((a,b))))
    return pred

def _metrics(labels,predicted,present):
    truth={tuple(sorted((r["artifact_id_a"],r["artifact_id_b"]))):r["label"]=="same" for r in labels}
    tp=fp=fn=tn=0
    for (a,b),same in truth.items():
        hit=(a in present and b in present and tuple(sorted((a,b))) in predicted)
        if same and hit:tp+=1
        elif same:fn+=1
        elif hit:fp+=1
        else:tn+=1
    p=tp/(tp+fp) if tp+fp else 0.;r=tp/(tp+fn) if tp+fn else 0.
    return {"n_labeled_pairs":len(truth),"tp":tp,"fp":fp,"fn":fn,"tn":tn,"precision":p,"recall":r,"f1":2*p*r/(p+r) if p+r else 0.}

def run(database,run_id,labels_csv,project_root=".",output_dir="results/exp07",column_a=None,column_b=None,column_label=None):
    E,P,correlate,load_labels=_load_api(project_root)
    labels=load_labels(labels_csv,column_a,column_b,column_label);labels=[r for r in labels if r["label"] in {"same","different"}]
    out=Path(output_dir);out.mkdir(parents=True,exist_ok=True)
    if not labels:
        rows=[{"parameter":x,"status":"ground_truth_unavailable","reason":"EXP07 requires adjudicated artifact-pair labels; no synthetic values are substituted."} for x in ("correlation_threshold","temporal_half_life_days","evidence_confidence_threshold","missing_metadata_rate","capture_timestamp_noise_days","archive_coverage","near_duplicate_rate")]
        _write(out/"exp07_sensitivity.csv",rows);return rows
    saved,artifacts,cfg=_load_saved(database,run_id,labels);base,obs_to_artifact=_make_observations(saved,artifacts,E,P)
    if not base:raise ValueError("No Algorithm 2 observations found for the labeled artifact IDs in this run.")
    threshold=float(cfg["threshold"]);half=float(cfg["half_life_days"]);tw=float(cfg["temporal_weight"]);strategy=str(cfg.get("cluster_strategy") or "contradiction_aware")
    base_present=set(obs_to_artifact.values());rows=[]
    def evaluate(parameter,value,observations,*,threshold_value=threshold,half_value=half,confidence_present=None,extra_labels=None,note=""):
        result=correlate(observations,threshold=threshold_value,half_life_days=half_value,temporal_weight=tw,cluster_strategy=strategy)
        present=set(obs_to_artifact.values()) if confidence_present is None else set(confidence_present)
        # For synthetic near-duplicate artifacts, add their artifact IDs from the perturbed input.
        present.update(o.provenance.artifact_id for o in observations)
        combined=labels+(extra_labels or [])
        pred=_clusters(observations,obs_to_artifact if not extra_labels else {**obs_to_artifact,**{o.observation_id:o.provenance.artifact_id for o in observations}},result)
        rows.append({"parameter":parameter,"value":value,**_metrics(combined,pred,present),"status":"computed_saved_observations",
          "source_run_id":run_id,"algorithm2_threshold":threshold,"algorithm2_half_life_days":half,"temporal_weight":tw,
          "note":note or "One-factor-at-a-time perturbation of saved observations; extraction not rerun."})
    # 1. Correlation threshold.
    for value in sorted({.30,.50,.60,.72,.85,.90,threshold}):evaluate("correlation_threshold",value,base,threshold_value=value)
    # 2. Temporal half-life: capture-time differences are contextual only.
    for value in sorted({30,90,180,365,730,int(half)}):evaluate("temporal_half_life_days",value,base,half_value=float(value))
    # 3. Confidence threshold: filter observations below a declared eligibility floor.
    for value in (0,.3,.5,.7,.85):
        kept=[o for o in base if float(o.extraction_confidence)>=value]
        evaluate("evidence_confidence_threshold",value,kept,confidence_present={o.provenance.artifact_id for o in kept},note="Eligibility filter on saved extraction confidence; not a claim that confidence is calibrated probability.")
    # 4. Missing metadata: deterministically mask optional identity attributes.
    for rate in (0,.1,.25,.5,.75):
        ranked=sorted(base,key=lambda o:hashlib.sha256(o.observation_id.encode("utf-8")).hexdigest())
        masked_ids={o.observation_id for o in ranked[:int(len(base)*rate)]};masked=[]
        for o in base:
            attrs=dict(o.attributes)
            if o.observation_id in masked_ids:attrs={}
            masked.append(replace(o,attributes=attrs))
        evaluate("missing_metadata_rate",rate,masked)
    # 5. Timestamp noise: perturb capture_timestamp only; preserve event_time as-is.
    for days in (0,1,7,30,90):
        noisy=[]
        for i,o in enumerate(base):
            raw=o.provenance.capture_timestamp
            try:
                t=raw if isinstance(raw,datetime) else datetime.fromisoformat(str(raw).replace("Z","+00:00"))
                t=t.replace(tzinfo=t.tzinfo or timezone.utc)+timedelta(days=days if i%2 else -days)
            except (ValueError,TypeError):t=raw
            noisy.append(replace(o,provenance=replace(o.provenance,capture_timestamp=t)))
        evaluate("capture_timestamp_noise_days",days,noisy,note="Noise added only to archive capture timestamps; event_time is unchanged and never inferred from capture time.")
    # 6. Archive coverage: remove deterministic observation share; omitted labeled artifacts count as misses.
    for coverage in (1,.9,.75,.5,.25):
        ranked=sorted(base,key=lambda o:hashlib.sha256(o.observation_id.encode("utf-8")).hexdigest())
        count=int(len(base)*coverage);subset=ranked[:count]
        evaluate("archive_coverage",coverage,subset,confidence_present={o.provenance.artifact_id for o in subset})
    # 7. Near-duplicate distractors: near-identical content but conflicting stable IDs are labeled different.
    for rate in (0,.1,.25,.5):
        observations=list(base);mapping=dict(obs_to_artifact);extra=[];n=int(min(10,len(base))*rate)
        duplicate_sources=sorted(base,key=lambda o:hashlib.sha256(o.observation_id.encode("utf-8")).hexdigest())[:n]
        for i,source in enumerate(duplicate_sources):
            aid=f"synthetic-near-duplicate-{i:03d}"
            source_attrs=dict(source.attributes);source_attrs["id"]=f"CONTROL-SOURCE-{i:03d}"
            clone_attrs=dict(source_attrs);clone_attrs["id"]=f"SYNTHETIC-DISTINCT-{i:03d}"
            if "registration_id" in source_attrs:
                source_attrs["registration_id"]=f"CONTROL-SOURCE-{i:03d}"
                clone_attrs["registration_id"]=f"SYNTHETIC-DISTINCT-{i:03d}"
            source_index=next(j for j,o in enumerate(observations) if o.observation_id==source.observation_id)
            observations[source_index]=replace(source,attributes=source_attrs)
            prov=replace(source.provenance,artifact_id=aid,original_url=f"https://fixture.invalid/{aid}",capture_uri=f"https://archive.invalid/{aid}")
            clone=replace(source,observation_id=aid,attributes=clone_attrs,provenance=prov)
            observations.append(clone);mapping[aid]=aid
            extra.append({"artifact_id_a":source.provenance.artifact_id,"artifact_id_b":aid,"label":"different","split":"controlled"})
        result=correlate(observations,threshold=threshold,half_life_days=half,temporal_weight=tw,cluster_strategy=strategy)
        pred=_clusters(observations,mapping,result);present={o.provenance.artifact_id for o in observations}
        rows.append({"parameter":"near_duplicate_rate","value":rate,**_metrics(labels+extra,pred,present),"status":"computed_saved_observations_with_controlled_distractors",
          "source_run_id":run_id,"algorithm2_threshold":threshold,"algorithm2_half_life_days":half,"temporal_weight":tw,
          "n_distractors":n,"note":"Synthetic distractors are explicitly labeled different and carry conflicting stable identifiers; original payloads are untouched."})
    _write(out/"exp07_sensitivity.csv",rows);return rows

def _write(path,rows):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        fields=list(dict.fromkeys(k for r in rows for k in r)) or ["status","reason"]
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--db",required=True);p.add_argument("--run-id",required=True);p.add_argument("--labels",required=True)
    p.add_argument("--project-root",default=".");p.add_argument("--out",default="results/exp07")
    p.add_argument("--column-a");p.add_argument("--column-b");p.add_argument("--column-label")
    a=p.parse_args();print(json.dumps(run(a.db,a.run_id,a.labels,a.project_root,a.out,a.column_a,a.column_b,a.column_label),indent=2))

"""EXP06 — Ablation study on saved, labeled Algorithm 2 observations.

Only the observations attached to adjudicated artifact pairs are loaded. Each
variant reruns the production correlator on this small saved subset; collection
and entity extraction are never repeated.
"""
from __future__ import annotations
import argparse,csv,json,sqlite3,sys
from dataclasses import replace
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
    artifact_ids=sorted({x for r in labels for x in (r["artifact_id_a"],r["artifact_id_b"])})
    if not artifact_ids:con.close();return [],{},dict(cfg)
    marks=','.join('?' for _ in artifact_ids)
    artifacts={r["artifact_id"]:dict(r) for r in con.execute(f"SELECT * FROM artifacts WHERE artifact_id IN ({marks})",artifact_ids)}
    rows=[dict(r) for r in con.execute(f"SELECT observation_id,artifact_id,entity_type,attributes_json,event_time,event_time_end,extraction_confidence FROM algorithm2_observations WHERE run_id=? AND artifact_id IN ({marks})",[run_id,*artifact_ids])]
    con.close()
    return rows,artifacts,dict(cfg)

def _make_observations(rows,artifacts,EntityObservation,Provenance):
    observations=[];obs_to_artifact={}
    for r in rows:
        a=artifacts.get(r["artifact_id"],{})
        try:attrs=json.loads(r.get("attributes_json") or "{}")
        except (ValueError,TypeError):attrs={}
        p=Provenance(str(a.get("source") or "unknown"),str(a.get("source_uri") or ""),
          str(a.get("archive_uri") or ""),a.get("capture_time"),str(r["artifact_id"]),a.get("content_hash"))
        o=EntityObservation(str(r["observation_id"]),str(r["entity_type"]),attrs,p,
          r.get("event_time"),r.get("event_time_end"),float(r.get("extraction_confidence") or 0))
        observations.append(o);obs_to_artifact[o.observation_id]=str(r["artifact_id"])
    return observations,obs_to_artifact

def _clusters_from_edges(observation_ids,edges):
    parent={x:x for x in observation_ids}
    def find(x):
        while parent[x]!=x:parent[x]=parent[parent[x]];x=parent[x]
        return x
    for a,b in edges:
        if a in parent and b in parent:parent[find(b)]=find(a)
    groups={}
    for x in parent:groups.setdefault(find(x),set()).add(x)
    return list(groups.values())

def _predicted_pairs(result,obs_to_artifact,variant):
    if variant=="Without Uncertainty Handling":
        # Ablate uncertainty at cluster aggregation: treat review edges as links.
        edges=[(r["observation_a"],r["observation_b"]) for r in result.pair_evidence if r.get("decision") in {"correlate","review"}]
        clusters=_clusters_from_edges(obs_to_artifact,edges)
    else:clusters=[set(c) for c in result.clusters]
    artifact_clusters={}
    for i,cluster in enumerate(clusters):
        for oid in cluster:
            aid=obs_to_artifact.get(oid)
            if aid:artifact_clusters.setdefault(aid,set()).add(i)
    pairs=set()
    aids=list(artifact_clusters)
    for i,a in enumerate(aids):
        for b in aids[i+1:]:
            if artifact_clusters[a]&artifact_clusters[b]:pairs.add(tuple(sorted((a,b))))
    return pairs,len(clusters)

def _metrics(labels,predicted):
    truth={tuple(sorted((r["artifact_id_a"],r["artifact_id_b"]))):r["label"]=="same" for r in labels}
    tp=sum(v and k in predicted for k,v in truth.items());fp=sum((not v) and k in predicted for k,v in truth.items());fn=sum(v and k not in predicted for k,v in truth.items());tn=sum((not v) and k not in predicted for k,v in truth.items())
    p=tp/(tp+fp) if tp+fp else 0.;r=tp/(tp+fn) if tp+fn else 0.
    return {"n_labeled_pairs":len(truth),"tp":tp,"fp":fp,"fn":fn,"tn":tn,"precision":p,"recall":r,"f1":2*p*r/(p+r) if p+r else 0.}

def run(database,run_id,labels_csv,project_root=".",output_dir="results/exp06",column_a=None,column_b=None,column_label=None):
    E,P,correlate,load_labels=_load_api(project_root)
    labels=load_labels(labels_csv,column_a,column_b,column_label);labels=[r for r in labels if r["label"] in {"same","different"}]
    out=Path(output_dir);out.mkdir(parents=True,exist_ok=True)
    if not labels:
        rows=[{"variant":v,"status":"ground_truth_unavailable","reason":"EXP06 requires adjudicated artifact-pair labels; no synthetic values are substituted."} for v in ("Full HDFR","Without Temporal Compatibility","Without Content-Aware Change Detection","Without Evidence Confidence Modeling","Without Uncertainty Handling")]
        _write(out/"exp06_ablation_metrics.csv",rows);return rows
    saved,artifacts,cfg=_load_saved(database,run_id,labels);base,obs_to_artifact=_make_observations(saved,artifacts,E,P)
    if not base:raise ValueError("No Algorithm 2 observations found for the labeled artifact IDs in this run.")
    threshold=float(cfg["threshold"]);half_life=float(cfg["half_life_days"]);tw=float(cfg["temporal_weight"]);strategy=str(cfg.get("cluster_strategy") or "contradiction_aware")
    stable={"id","identifier","registration_id","email"}
    variants=[
      ("Full HDFR",base,tw,False,"All configured components enabled."),
      ("Without Temporal Compatibility",base,0.0,False,"Temporal contribution disabled by setting temporal_weight=0."),
      ("Without Content-Aware Change Detection",[replace(o,attributes={k:v for k,v in o.attributes.items() if k in stable}) for o in base],tw,False,"Name/domain/alias/former-name content evidence removed; stable identifiers retained."),
      ("Without Evidence Confidence Modeling",[replace(o,extraction_confidence=1.0) for o in base],tw,False,"Extraction confidence neutralized to 1.0."),
      ("Without Uncertainty Handling",base,tw,True,"Review edges are accepted during cluster aggregation; demonstrates the effect of removing uncertainty-aware review gating."),
    ]
    rows=[]
    for name,observations,temporal_weight,ablate_uncertainty,note in variants:
        result=correlate(observations,threshold=threshold,half_life_days=half_life,temporal_weight=temporal_weight,
          cluster_strategy=strategy,review_margin=.15)
        predicted,n_clusters=_predicted_pairs(result,obs_to_artifact,name if ablate_uncertainty else "")
        rows.append({"variant":name,"status":"computed_saved_observations",**_metrics(labels,predicted),
          "cluster_count_on_labeled_subset":n_clusters,"candidate_pair_count":len(result.pair_evidence),
          "algorithm2_threshold":threshold,"half_life_days":half_life,"temporal_weight":temporal_weight,
          "cluster_strategy":strategy,"note":note,"source_run_id":run_id})
    _write(out/"exp06_ablation_metrics.csv",rows)
    return rows

def _write(path,rows):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        fields=list(dict.fromkeys(k for r in rows for k in r)) or ["status","reason"]
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--db",required=True);p.add_argument("--run-id",required=True);p.add_argument("--labels",required=True)
    p.add_argument("--project-root",default=".");p.add_argument("--out",default="results/exp06")
    p.add_argument("--column-a");p.add_argument("--column-b");p.add_argument("--column-label")
    a=p.parse_args();print(json.dumps(run(a.db,a.run_id,a.labels,a.project_root,a.out,a.column_a,a.column_b,a.column_label),indent=2))

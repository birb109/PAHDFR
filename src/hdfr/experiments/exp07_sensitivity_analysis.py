import csv, json, argparse, math
from pathlib import Path

def num(r,k):
    try: return float(r.get(k) or 0)
    except (TypeError,ValueError): return 0.0

def evaluate(rows, score_fn, threshold):
    tp=fp=fn=tn=0
    for r in rows:
        truth=str(r["ground_truth"]).strip().lower()=="same"
        pred=score_fn(r)>=threshold
        if truth and pred: tp+=1
        elif not truth and pred: fp+=1
        elif truth and not pred: fn+=1
        else: tn+=1
    p=tp/(tp+fp) if tp+fp else 0
    rec=tp/(tp+fn) if tp+fn else 0
    f=2*p*rec/(p+rec) if p+rec else 0
    return dict(n_pairs=len(rows),tp=tp,fp=fp,fn=fn,tn=tn,
                precision=p,recall=rec,f1=f)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--predictions",default="results/exp03/exp03_pair_predictions.csv")
    ap.add_argument("--out",default="results/exp07")
    a=ap.parse_args()
    with open(a.predictions,encoding="utf-8-sig",newline="") as f:
        rows=[r for r in csv.DictReader(f) if r.get("split")=="all" and r.get("ground_truth") in ("same","different")]
    if not rows: raise SystemExit("EXP03 predictions contain no labeled rows.")
    output=[]
    for threshold in (.45,.50,.55,.60,.65):
        m=evaluate(rows,lambda r:num(r,"proposed_score"),threshold)
        output.append({"parameter":"decision_threshold","value":threshold,
          "method":"Proposed HDFR","status":"computed_from_exp03_cached_features",**m})
    for half_life in (90,365,730,1825,3650):
        def temporal(r):
            distance=max(0,num(r,"capture_distance_days"))
            t=math.exp(-math.log(2)*distance/half_life)
            return .85*num(r,"identity_score")+.15*t
        m=evaluate(rows,temporal,.55)
        output.append({"parameter":"temporal_half_life_days","value":half_life,
          "method":"Temporal-aware","status":"computed_from_exp03_cached_features",**m})
    out=Path(a.out); out.mkdir(parents=True,exist_ok=True)
    with (out/"exp07_sensitivity_metrics.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(output[0])); w.writeheader(); w.writerows(output)
    (out/"exp07_summary.json").write_text(json.dumps({
      "status":"completed_from_exp03_cached_features","n_pairs":len(rows),
      "configurations":len(output),"thresholds":[.45,.50,.55,.60,.65],
      "temporal_half_life_days":[90,365,730,1825,3650],
      "note":"Threshold sensitivity evaluates Proposed score. Half-life sensitivity recomputes temporal compatibility from cached capture distances."
    },indent=2),encoding="utf-8")
    print(f"EXP07 completed: {len(rows)} pairs, {len(output)} configurations")
    for r in output: print(r["parameter"],r["value"],"F1=",round(r["f1"],4))

if __name__=="__main__": main()

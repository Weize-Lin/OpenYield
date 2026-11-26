"""Independent offline recomputation of frozen study records."""
import csv
import hashlib
import importlib.util
import itertools
import json
import math
from pathlib import Path
import statistics
import sys

import numpy as np
from scipy.special import log_ndtr, logsumexp
from scipy.stats import multivariate_normal, norm

ROOT=Path(__file__).resolve().parents[3]
STUDY=ROOT/"outputs/research_study_20261126"


def target_logpdf(points, means, sigma):
    x=np.asarray(points)
    terms=norm.logpdf(x,loc=means,scale=sigma)
    terms[:,1::3]-=log_ndtr(means[1::3]/sigma[1::3])
    result=terms.sum(axis=1)
    result[(x[:,1::3]<=0).any(axis=1)]=-np.inf
    return result


def proposal_logpdf(points, obj):
    kind=obj["kind"]
    if kind=="gaussian":
        return np.asarray(multivariate_normal(obj["means"],obj["covariance"]).logpdf(points)).reshape(-1)
    if kind=="diagonal_gaussian_mixture":
        terms=[]
        for w,mu,var in zip(obj["weights"],obj["means"],obj["variances"]):
            if w:
                terms.append(math.log(w)+norm.logpdf(points,loc=mu,scale=np.sqrt(var)).sum(axis=1))
        return logsumexp(terms,axis=0)
    if kind=="defensive_mixture":
        t=obj["target"]
        log_p=target_logpdf(points,np.array(t["means"]),np.array(t["sigma"]))
        log_q=proposal_logpdf(points,obj["proposal"])
        return np.logaddexp(math.log(obj["target_fraction"])+log_p,math.log1p(-obj["target_fraction"])+log_q)
    raise ValueError(kind)


def uploaded_logpdf(points, history, mu, sigma, count):
    failed=[x for x,o in history if o not in ("pass","unclassified")]
    failed.sort(key=lambda x: float(np.square((np.asarray(x)-mu)/sigma).sum()))
    centers=[]
    for point in failed[:count]:
        z=(np.asarray(point)-mu)/sigma
        z[1::3]=0
        length=float(np.linalg.norm(z))
        centers.append(mu+z*sigma*min(1.,1.5/length) if length else mu.copy())
    if not centers:
        return target_logpdf(points,mu,sigma)
    terms=[math.log(.5)+target_logpdf(points,mu,sigma)]
    terms.extend(math.log(.5/len(centers))+target_logpdf(points,c,sigma) for c in centers)
    return logsumexp(terms,axis=0)


def verify(row):
    path=Path(row["source"]["summary"])
    raw=path.read_bytes()
    assert hashlib.sha256(raw).hexdigest()==row["source"]["summary_sha256"]
    summary=json.loads(raw)
    folder=path.parent
    data=list(csv.DictReader((folder/"samples.csv").open()))
    assert len(data)==row["cost"]["xyce_submitted"], path
    if row["status"] not in ("complete","budget_stopped","stopped"):
        return dict(estimator=row["estimator"],seed=row["seed"],state=row["status"],
                    verified_estimate=False)
    n=0
    fails=[]
    errors=[]
    files=list(folder.glob("estimation_*.npz"))
    for p in sorted(files):
        with np.load(p,allow_pickle=False) as batch:
            assert str(batch["status"])=="evaluated",p
            x=batch["samples"]
            pval=proposal_logpdf(x,json.loads(str(batch["proposal_json"])))
            assert np.allclose(pval,batch["log_g"],rtol=1e-10,atol=1e-10)
            nominal=np.array(summary["nominal_parameters"])
            tval=target_logpdf(x,nominal,np.abs(nominal)*summary["relative_std"])
            assert np.allclose(tval,batch["log_f"],rtol=1e-10,atol=1e-10)
            errors.append(float(np.max(np.abs(pval-batch["log_g"]))))
            n+=len(x)
            fails.extend((tval-pval)[batch["indicator"]].tolist())
    uploaded=folder/"plugin-batches.jsonl"
    if uploaded.is_file():
        events=[json.loads(line) for line in uploaded.read_text().splitlines()]
        history=[]
        for submitted,observed in zip(events[::2],events[1::2]):
            assert submitted["status"]=="submitted" and observed["status"]=="classified"
            mu=np.tile(summary["nominal_parameters_per_cell"],
                       summary["dimensions"]//len(summary["nominal_parameters_per_cell"]))
            pval=target_logpdf(submitted["samples"],mu,np.abs(mu)*summary["relative_std"])
            assert np.allclose(pval,submitted["log_p"],rtol=1e-12,atol=1e-12)
            expected_q=uploaded_logpdf(submitted["samples"],history,mu,np.abs(mu)*summary["relative_std"],
                                      1 if row["estimator"]=="single_center_is" else 3)
            assert np.allclose(expected_q,submitted["log_q"],rtol=1e-11,atol=1e-11)
            errors.append(float(np.max(np.abs(expected_q-np.array(submitted["log_q"])))))
            weights=pval-expected_q
            assert np.exp(weights).max() <= 2. + 1e-10
            history.extend(zip(submitted["samples"],observed["outcomes"]))
            assert np.allclose(weights,observed["log_weight"],rtol=1e-12,atol=1e-12)
            n+=len(weights)
            fails.extend(w for w,outcome in zip(weights,observed["outcomes"]) if outcome!="pass")
    if files or uploaded.is_file():
        assert n==row["cost"]["formal_draws"],path
        value=float(np.exp(logsumexp(fails)-math.log(n))) if fails else 0.
    else:
        n=len(data)
        count=sum(r["outcome"]!="pass" for r in data)
        value=count/n
    assert math.isclose(value,row["pfail_estimate"],rel_tol=1e-10,abs_tol=1e-12),(path,value,row["pfail_estimate"])
    return dict(estimator=row["estimator"],seed=row["seed"],state=row["status"],
                formal_draws=n,recomputed=value,verified_estimate=True,
                max_log_density_difference=max(errors) if errors else None)


def paired(group,a,b):
    ref=group["reference"]
    ra={r["seed"]:r for r in group["runs"] if r["estimator"]==a}
    rb={r["seed"]:r for r in group["runs"] if r["estimator"]==b}
    if ra.keys()!=rb.keys() or any(not r["linear_usable"] for r in [*ra.values(),*rb.values()]):
        return dict(a=a,b=b,status="incomplete")
    seeds=sorted(ra)
    xa=np.array([ra[s]["pfail_estimate"] for s in seeds])
    xb=np.array([rb[s]["pfail_estimate"] for s in seeds])
    center=ref["estimate"]
    def delta(p):
        return float(np.mean(np.abs(xa-p)-np.abs(xb-p)))
    lo,hi=ref["interval"]
    knots=[lo,hi]+[v for v in [*xa,*xb] if lo<v<hi]
    # Exact conditional resampling over six paired seeds (6**6 draws), fixed reference point.
    d=np.abs(xa-center)-np.abs(xb-center)
    indices=np.array(list(itertools.product(range(len(d)),repeat=len(d))))
    ci=np.quantile(d[indices].mean(axis=1),[.025,.975]).tolist()
    limits=[delta(v) for v in knots]
    return dict(a=a,b=b,status="descriptive",mean_error_difference_a_minus_b=delta(center),
                paired_resampling_95=ci,reference_interval_range=[min(limits),max(limits)],
                robust_direction=(ci[1]<0 and max(limits)<0) or (ci[0]>0 and min(limits)>0))


def main():
    state=json.loads((STUDY/"study.json").read_text())
    assert state["phase"]=="complete",state["phase"]
    cases=[]
    audit=[]
    for cfg in state["configs"]:
        name=cfg["experiment"]["case"]
        result=state["results"][name]
        doc=json.loads((Path(result["directory"])/"analysis/analysis.json").read_text())
        group=doc["groups"][0]
        ref=group["reference"]
        k=n=0
        reference=state["entries"][name+" reference1024"]
        ref_doc=json.loads((Path(reference["directory"])/"analysis/analysis.json").read_text())
        for r in ref_doc["groups"][0]["runs"]:
            summary=json.loads(Path(r["source"]["summary"]).read_text())
            k+=summary["failure_count"];n+=summary["returned_rows"]
            audit.append(dict(case=name,reference=True,**verify(r)))
        assert n==1024 and math.isclose(k/n,ref["estimate"])
        assert ref["status"]=="available" and ref["provenance_complete"]
        for row in group["runs"]:
            assert not row["plan_issues"] and not row["cost_issues"]
            assert row["reference_source_match"]=="same"
            assert row["cost"]["xyce_submitted"]<=48
            audit.append(dict(case=name,reference=False,**verify(row)))
        methods=[]
        for method in group["methods"]:
            rows=[r for r in group["runs"] if r["estimator"]==method["estimator"]]
            methods.append(dict(
                estimator=method["estimator"],planned=method["total_runs"],valid=method["linear_metrics_runs"],
                no_estimate=method["no_estimate_runs"],mean=method["mean_estimate"],std=method["seed_std"],
                mae=method["mean_absolute_error"],rmse=method["rmse"],
                submitted=sum(r["cost"]["xyce_submitted"] for r in rows),
                returned=sum(r["cost"]["xyce_returned"] for r in rows),
                formal_draws=sum(r["cost"]["formal_draws"] or 0 for r in rows),
                details=[dict(seed=r["seed"],status=r["status"],detail=r["detail"],estimate=r["pfail_estimate"])
                         for r in rows if not r["linear_usable"]],
                reference_verified=all(r["reference_source_match"]=="same" for r in rows),
                warnings={w:sum(w in r["warnings"] for r in rows)
                          for w in sorted({w for r in rows for w in r["warnings"]})}))
        pairs=[paired(group,a,b) for a,b in itertools.combinations([m["estimator"] for m in methods],2)]
        cases.append(dict(case=name,reference=dict(failure_count=k,samples=n,estimate=ref["estimate"],
                           interval=ref["interval"]),methods=methods,pairs=pairs,job=result["job"]))
    (STUDY/"independent-audit.json").write_text(json.dumps(audit,indent=2))
    report=dict(revision=state["revision"],cases=cases,
                verified_runs=len(audit),interpretation="Exploratory comparison under fixed conditions and settings; pair intervals are conditional on six seeds.")
    (STUDY/"report.json").write_text(json.dumps(report,indent=2))
    with (STUDY/"summary.csv").open("w",newline="") as f:
        rows=[dict(case=c["case"],**{k:v for k,v in m.items() if k not in ("details","warnings")})
              for c in cases for m in c["methods"]]
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()

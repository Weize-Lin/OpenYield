"""Frozen budgets, independent references, one candidate per comparison."""
import copy
import csv
import difflib
import json
import math
from pathlib import Path
import secrets
import statistics
import threading
import time
import uuid


def write(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    tmp.replace(path)


def rule_check(path, case="analytic", dimension=3):
    """Known-answer probe for the uploaded IS contract, using a positive mobility coordinate."""
    from statistics import NormalDist
    from yield_estimation.evaluation.uploaded import sandbox, validate_response
    mu = [0., 1., 0.] * (dimension // 3)
    means = []
    hits = []
    for seed in range(8):
        weights, terms, history = [], [], []
        for offset in (0, 16, 32):
            req = dict(schema_version=1, seed=92000+seed, budget=48, offset=offset,
                       count=16, remaining=48-offset, history=history,
                       parameters=dict(means=mu, sigma=[1.]*dimension, positive_u0=True,
                                       order=["vth0","u0","voff"]*(dimension//3)),
                       circuit=dict(case=case, operation="analytic", array=[1,1,False], target=[0,0]),
                       failure_rule=dict(metric="x0", operator=">", threshold=1., unit="standardized"))
            rows, densities = validate_response(sandbox(path, req), 16, dimension)
            for row, q in zip(rows, densities):
                lp = -sum((x-m)**2 for x,m in zip(row,mu))/2 - dimension*math.log(2*math.pi)/2
                lp -= dimension//3 * math.log(NormalDist().cdf(1))
                weight = math.exp(lp-q)
                weights.append(weight)
                terms.append(weight if row[0] > 1 else 0.)
                history.append(dict(parameters=row, measurement=row[0], outcome="failure" if row[0]>1 else "pass"))
        means.append(statistics.mean(weights))
        hits.append(statistics.mean(terms))
    def probe(values, target, ceiling):
        actual = statistics.mean(values)
        spread = 3 * statistics.stdev(values) / math.sqrt(len(values))
        state = "inconclusive" if spread > ceiling else ("pass" if abs(actual-target) <= max(spread, ceiling/4) else "mismatch")
        return dict(observed=actual, expected=target, three_se=spread, state=state)
    mass = probe(means, 1., .25)
    event = probe(hits, 1-NormalDist().cdf(1), .10)
    return dict(samples=384, weight_mass=mass, event=event, passed=all(v["state"]=="pass" for v in (mass,event)))


def learn_shift(directory, direction):
    """Ridge regression on development measurements. Choose one bounded non-mobility shift."""
    import numpy as np
    from sklearn.linear_model import Ridge
    summary = json.loads((directory/"run_summary.json").read_text())
    rows = list(csv.DictReader((directory/"samples.csv").open()))
    vectors, margins = [], []
    for row in rows:
        value = list(row.values())[3]
        if value:
            matrix = np.load(directory/row["batch"]/"samples.npy", allow_pickle=False)
            vectors.append(matrix[int(row["xyce_run"])])
            margins.append(float(value))
    if len(vectors) < 6:
        raise ValueError("可用开发测量不足 6 条，无法拟合候选。")
    x = np.asarray(vectors)
    nominal = np.tile(summary["nominal_parameters_per_cell"], x.shape[1]//len(summary["nominal_parameters_per_cell"]))
    z = (x-nominal) / (np.abs(nominal)*summary["relative_std"])
    y = np.asarray(margins)
    if np.std(y) == 0:
        return dict(index=0, shift=0., observations=len(y), reason="开发测量没有变化")
    fit = Ridge(alpha=len(y)/2).fit(z, direction*(y-y.mean())/y.std())
    coef = np.asarray(fit.coef_).copy()
    coef[1::3] = 0
    index = int(np.argmax(np.abs(coef)))
    return dict(index=index, shift=round(float(np.clip(2*coef[index], -1., 1.)),6),
                observations=len(y), reason="向开发测量预测的失效方向移动")


def candidate_source(source, shifts, template=None):
    marker = "            value = rng.gauss(mean, sd)"
    template = template or source
    change = ("            index_to_shift, displacement = SHIFTS.get(request['circuit']['case'], (-1, 0.0))\n"
              "            if index == index_to_shift:\n                mean += displacement * sd\n")
    learned = "SHIFTS = "+repr(shifts)+"\n"+template.replace(marker+"\n            if", change+marker+"\n            if",1)
    if source == template:
        return learned
    # Alternate whole batches. The density is conditional on the selected batch
    # strategy, which is fixed by offset; each strategy must cover the full target.
    return (source + "\n_original_batch = sample_batch\n" +
            learned.replace("def sample_batch(request):", "def _learned_batch(request):") +
            "\ndef sample_batch(request):\n"
            "    if request['offset'] == 0:\n"
            "        return _original_batch(request)\n"
            "    return _learned_batch(request)\n")


def summarize(group):
    ref = group["reference"]
    result = []
    for method in group["methods"]:
        result.append({key: method.get(key) for key in ("estimator","total_runs","mean_estimate","seed_std",
              "mean_absolute_error","error_runs","no_estimate_runs","weight_warning_runs","errors_with_unverified_or_different_source")})
    # Small fixed-budget comparisons are descriptive. Reference uncertainty and repeated-seed
    # variability are reported separately; neither justifies automatically selecting a winner.
    paired = {name: {r['seed']: r for r in group['runs'] if r['estimator']==name}
              for name in ("original","candidate")}
    verdict = "证据不足，暂缓选优。"
    delta = None
    a,b = paired["original"],paired["candidate"]
    eligible = (ref.get("status")=="available" and ref.get("provenance_complete") and
                a.keys()==b.keys() and len(a)>=3 and all(
                    r.get("reference_source_match")=="same" and r.get("absolute_error") is not None
                    and r["cost"]["xyce_submitted"]==r["cost"]["budget"] and not r.get("plan_issues")
                    for r in [*a.values(), *b.values()]))
    if eligible:
        seeds = sorted(a)
        def difference(reference):
            return statistics.mean(abs(b[k]['pfail_estimate']-reference) -
                                   abs(a[k]['pfail_estimate']-reference) for k in seeds)
        low,high = ref['interval']
        knots = [low,high]+[r['pfail_estimate'] for r in [*a.values(),*b.values()]
                             if low < r['pfail_estimate'] < high]
        differences = [difference(x) for x in knots]
        observed = difference(ref['estimate'])
        delta = dict(candidate_minus_original_mae=observed, min_over_reference_interval=min(differences),
                     max_over_reference_interval=max(differences), paired_seeds=seeds)
        if max(differences)<0:
            verdict="本批候选误差较小，参考区间内方向一致。建议增加种子后人工决定。"
        elif min(differences)>0:
            verdict="本批原版误差较小，参考区间内方向一致。建议保留原版待复验。"
        else:
            verdict="参考区间内出现持平或优劣方向改变，本批证据不足以选优。"
    return dict(paired=delta, reference={k:ref.get(k) for k in ("status","estimate","samples","failure_count","interval","provenance_complete")},
                methods=result, conclusion=verdict)


class Reviews:
    def __init__(self, jobs):
        self.jobs = jobs
        self.root = jobs.output_root/"_accuracy"
        self.root.mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.worker = None
        for path in self.root.glob("*/record.json"):
            rec = json.loads(path.read_text())
            if rec["state"] == "running":
                rec.update(state="interrupted", error="服务已重启，请查看已保存任务。")
                write(path,rec)

    def records(self):
        with self.lock:
            return [json.loads(p.read_text()) for p in sorted(self.root.glob("*/record.json"),
                    key=lambda p:p.stat().st_mtime, reverse=True)]

    def start(self, configs, mnis, baseline=None):
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise ValueError("已有候选复测正在运行")
            if any(j["status"] in ("running","cancelling") for j in self.jobs.listing()):
                raise ValueError("请等待当前实验完成")
            version = self.jobs._check_runnable()["git_revision"]
            template = (Path(__file__).parent/"examples/target_sampler.py").read_text()
            base = template if baseline is None else baseline
            from yield_estimation.evaluation.uploaded import register_source
            digest = register_source(self.jobs.output_root/"_algorithms", base)
            folder = self.root/uuid.uuid4().hex
            folder.mkdir()
            seeds = []
            while len(seeds)<7:
                val = 1 + secrets.randbelow(2**30)
                if val not in seeds:
                    seeds.append(val)
            rec = dict(id=folder.name, state="running", stage="准备开发数据", revision=version, jobs=[],
                       decision="待人工决定", configs=configs, development_seeds=seeds[:2],
                       reference_seeds=seeds[2:4], test_seeds=seeds[4:], budget=12,
                       reference_budget=32, development_budget=16, results={}, rules={})
            (folder/"baseline.py").write_text(base)
            rec["baseline_sha256"]=digest
            write(folder/"record.json",rec)
            self.worker=threading.Thread(target=self._work,args=(folder,rec,mnis),daemon=True)
            self.worker.start()
            return folder.name

    def decide(self, identifier, choice):
        with self.lock:
            if choice not in ("保留原版","保留候选供后续研究","证据不足，暂缓"):
                raise ValueError("无效的评审决定")
            if not isinstance(identifier,str) or len(identifier)!=32 or any(c not in "0123456789abcdef" for c in identifier):
                raise ValueError("无效评审批次")
            path=self.root/identifier/"record.json"
            rec=json.loads(path.read_text())
            if rec["state"]!="complete":
                raise ValueError("复测尚未完成")
            rec["decision"]=choice
            rec.setdefault("decision_history",[]).append(dict(choice=choice, time=time.time()))
            write(path,rec)
            return rec

    def _work(self, folder, rec, mnis):
        from yield_estimation.evaluation.uploaded import checked_source
        def save():
            with self.lock:
                write(folder/"record.json",rec)
        def execute(stage, config, references=()):
            if self.jobs.closing:
                raise RuntimeError("服务正在关闭")
            rec["stage"]=stage
            save()
            job=self.jobs.start(dict(name=stage+" · "+folder.name[:6],config=config,
                                     references=list(references),time_limit_seconds=1500))
            rec["jobs"].append(dict(stage=stage,id=job["id"]))
            save()
            while self.jobs.jobs[job["id"]]["status"] in ("running","cancelling"):
                time.sleep(.4)
            job=self.jobs.snapshot(job["id"])
            if not job.get("analysis"):
                raise ValueError(stage+" 没有分析结果，请检查原始任务")
            return job
        def mc(config, seed, budget):
            return dict(copy.deepcopy(config),seeds=[seed],budget_per_algorithm=budget,max_algorithm_draws=budget)
        try:
            template=(Path(__file__).parent/"examples/target_sampler.py").read_text()
            base=(folder/"baseline.py").read_text()
            shifts={}
            for i,cfg in enumerate(rec["configs"]):
                case=cfg["experiment"]["case"]
                dev=execute("开发 "+case,mc(cfg,rec["development_seeds"][i],rec["development_budget"]))
                row=dev["analysis"]["groups"][0]["runs"][0]
                if not row.get("linear_usable"):
                    raise ValueError("开发仿真未完整返回")
                learn=learn_shift(Path(row["source"]["summary"]).parent, -1 if "snm" in case else 1)
                shifts[case]=(learn["index"],learn["shift"])
                rec.setdefault("development",{})[case]=learn
                save()
            candidate=candidate_source(base,shifts,template)
            (folder/"baseline.py").write_text(base)
            (folder/"candidate.py").write_text(candidate)
            rec["diff"]="".join(difflib.unified_diff(base.splitlines(True),candidate.splitlines(True),
                                                      fromfile="baseline.py",tofile="candidate.py"))
            profiles=[]
            for label,source in (("original",base),("candidate",candidate)):
                profile=self.jobs.upload({"source":source})["profile"]
                profile["id"]=label
                profiles.append(profile)
                path=checked_source(self.jobs.output_root/"_algorithms",profile["plugin_sha256"])
                for cfg in rec["configs"]:
                    circuit=cfg["experiment"]["circuit"]
                    from yield_estimation.evaluation.run import access_case_dimensions
                    dimension=access_case_dimensions(circuit)
                    case=cfg["experiment"]["case"]
                    check=rule_check(path,case,dimension)
                    rec["rules"][label+"/"+case]=check
                    save()
                    if not check["passed"]:
                        raise ValueError("已知答案检查未通过或不确定，已记录检查结果")
            rec["profiles"]=profiles
            save()
            for i,cfg in enumerate(rec["configs"]):
                case=cfg["experiment"]["case"]
                refjob=execute("独立参考 "+case,mc(cfg,rec["reference_seeds"][i],rec["reference_budget"]))
                refrow=refjob["analysis"]["groups"][0]["runs"][0]
                if not refrow.get("linear_usable"):
                    raise ValueError("独立参考不完整")
                config=copy.deepcopy(cfg)
                config.update(seeds=rec["test_seeds"],budget_per_algorithm=rec["budget"],
                              max_algorithm_draws=rec["budget"],estimators=[*config["estimators"],mnis,*profiles])
                scored=execute("预留种子复测 "+case,config,[str(Path(refrow["source"]["summary"]).parent)])
                report=summarize(scored["analysis"]["groups"][0])
                rec["results"][case]=report
                save()
                if report["reference"]["status"]!="available":
                    raise ValueError("参考与复测工况不匹配")
            rec.update(state="complete",stage="等待人工决定")
        except Exception as exc:
            rec.update(state="error",error=str(exc))
        finally:
            save()

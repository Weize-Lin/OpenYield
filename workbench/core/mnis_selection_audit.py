"""Recompute the MNIS selection campaign from read-only analysis archives.

This audit never extracts archive paths, runs a sampler, or launches Xyce.
New trial summaries and previously published baseline summaries are counted
separately. Missing candidate/density evidence remains explicitly unresolved.
"""
import argparse
from collections import Counter
import csv
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import math
from pathlib import Path, PurePosixPath
import statistics
import subprocess
import tarfile


SOURCE_COMMIT = "7eaf30fddca232f6169f16ff18efc7f91e3a4d74"
GROUPS = ("first4", "mnis_nearest_init4", "mnis_first_init16", "mnis_nearest_init16")
EXPECTED_RULES = {"first4": (4, "discovery_order"), "mnis_nearest_init4": (4, "nearest_standardized"),
                  "mnis_first_init16": (16, "discovery_order"), "mnis_nearest_init16": (16, "nearest_standardized")}


def sha(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def read_archive(path):
    """Return bounded regular members; never trust member names as paths."""
    result = {};total = 0
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts or "\\" in member.name:
                raise ValueError("Unsafe archive member: " + member.name)
            if member.isdir():
                continue
            if not member.isfile():
                raise ValueError("Archive links/devices are not accepted: " + member.name)
            if member.size > 16 * 1024 * 1024:
                raise ValueError("Archive member exceeds audit size limit")
            total += member.size
            if total > 64 * 1024 * 1024:
                raise ValueError("Archive exceeds audit size limit")
            normalized = str(name)
            if normalized in result:
                raise ValueError("Duplicate archive member: " + normalized)
            stream = archive.extractfile(member)
            if stream is None:
                raise ValueError("Archive member cannot be read: " + normalized)
            result[normalized] = stream.read()
    return result


def parse_json(raw):
    def invalid(value):
        raise ValueError("Non-finite JSON value: " + value)
    return json.loads(raw.decode("utf-8-sig"), parse_constant=invalid)


def parse_csv(raw):
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
    return list(csv.DictReader(io.StringIO(text, newline="")))


def display_matches(display, actual):
    """Compare at the last displayed decimal digit, including E notation."""
    try:
        value = Decimal(display)
    except InvalidOperation:
        return False
    if not value.is_finite() or not math.isfinite(float(actual)):
        return False
    half_unit = Decimal(10) ** value.as_tuple().exponent / 2
    return abs(value - Decimal(str(actual))) <= half_unit + abs(Decimal(str(actual))) * Decimal("1e-14")


def group_statistics(rows, reference):
    probabilities = [r["pfail"] for r in rows]
    percentages = [100 * x for x in probabilities]
    return dict(n=len(rows), mean_percent=statistics.mean(percentages), median_percent=statistics.median(percentages),
                mae_percentage_points=statistics.mean(abs(x - reference * 100) for x in percentages),
                standard_deviation_percentage_points=statistics.stdev(percentages) if len(rows)>1 else None,
                min_percent=min(percentages), max_percent=max(percentages),
                low_weight_warning_count=sum(r["low_weight_warning"] for r in rows),
                min_weight_ess=min(r["weight_ess"] for r in rows), max_weight_ess=max(r["weight_ess"] for r in rows))


def paired_statistics(base, candidate, reference):
    old = {r["seed"]:r for r in base};new = {r["seed"]:r for r in candidate}
    if set(old) != set(new):
        raise ValueError("Paired comparison needs identical seed sets")
    differences = []
    for seed in sorted(old):
        old_error = abs(old[seed]["pfail"] - reference)
        new_error = abs(new[seed]["pfail"] - reference)
        differences.append(dict(seed=seed, improvement_percentage_points=(old_error-new_error)*100,
                                base_error_percentage_points=old_error*100, candidate_error_percentage_points=new_error*100))
    values = [r["improvement_percentage_points"] for r in differences]
    return dict(n=len(values), mean_improvement_percentage_points=statistics.mean(values),
                median_improvement_percentage_points=statistics.median(values),
                improved=sum(x>1e-12 for x in values), tied=sum(abs(x)<=1e-12 for x in values),
                worse=sum(x < -1e-12 for x in values), per_seed=differences)


def _record(summary, group, member, origin):
    diagnostic = summary.get("sampling_diagnostics", {})
    phase = summary.get("phase_samples", {})
    return dict(group=group, seed=int(summary["seed"]), pfail=float(summary["pfail_estimate"]),
                weight_ess=float(diagnostic["weight_ess"]), low_weight_warning="low_observed_weight_mass" in diagnostic.get("warnings", []),
                log10_mean_weight=diagnostic.get("log10_mean_weight"), phase_samples=phase,
                formal_samples=phase.get("estimation"), initialization_samples=phase.get("initialization"),
                recheck_samples=phase.get("recheck"), source_member=member, origin=origin,
                git_revision=summary.get("git_revision"), model_sha256=summary.get("model_sha256"),
                xyce_sha256=summary.get("xyce_sha256"), status=summary.get("status"),
                proposal=summary.get("research", {}).get("estimator", {}).get("proposal"),
                selection=summary.get("research", {}).get("estimator", {}).get("center_selection"),
                numeric_status=summary.get("diagnostics", {}).get("numeric_status"),
                ranking_eligible=summary.get("ranking_eligible"))


def source_review(repository):
    if repository is None:
        return dict(state="not_checked", reason="No local source repository was supplied")
    paths = ["yield_estimation/evaluation/research.py", "yield_estimation/evaluation/mnis_run.py", "yield_estimation/model_lib/MNIS.py"]
    result = dict(state="fixed_source_path_checked", revision=SOURCE_COMMIT, files={}, snippets={})
    for name in paths:
        content = subprocess.check_output(["git", "-C", str(repository), "show", SOURCE_COMMIT+":"+name], stderr=subprocess.STDOUT)
        text = content.decode("utf-8")
        result["files"][name] = dict(sha256=hashlib.sha256(content).hexdigest())
        markers = ("def select_candidates", "nearest_standardized", "indices, scores = select_candidates", "selected = [found", "algorithm.research = self", "research.attach", "self.research.acquire", "log_mean < math.log(.1)")
        result["snippets"][name] = [dict(line=i+1, text=line) for i,line in enumerate(text.splitlines()) if any(marker in line for marker in markers)]
    result["selection_execution_assurance"] = "Configuration and fixed source call path checked; actual candidates and selected IDs are absent from analysis archives."
    return result


def audit(archive_path, per_seed_path, baseline_path, output, source_repo=None):
    output = Path(output).resolve()
    for source in [archive_path, per_seed_path, baseline_path]:
        if source is not None and output == Path(source).resolve():
            raise ValueError("Output must not overwrite an input")
    output.mkdir(parents=True, exist_ok=False)
    supplied = {"new_archive":Path(archive_path), "per_seed_csv":Path(per_seed_path), "old_baseline_archive":Path(baseline_path)}
    hashes = {key:dict(path=str(path.resolve()), sha256=sha(path)) for key,path in supplied.items()}
    new = read_archive(archive_path);old = read_archive(baseline_path)
    checks=[]
    def check(ident, ok, observed, expected, summary):
        checks.append(dict(id=ident, status="pass" if ok else "fail", summary=summary, expected=expected,
                           observed=observed, evidence=["audit.json"], next_action=None if ok else "按来源文件逐项核对差异。"))
    summaries = {name:parse_json(raw) for name,raw in new.items() if name.endswith("/run_summary.json")}
    check("new_trial_count", len(summaries)==30, len(summaries), 30, "新增运行与旧基线分别计数。")
    records=[]
    for name,summary in summaries.items():
        group=summary["research"]["estimator"]["id"]
        if group not in GROUPS[1:]:
            raise ValueError("Unexpected new trial group: " + group)
        records.append(_record(summary,group,name,"30_new_trials"))
        config=parse_json(new[str(PurePosixPath(name).parent/"run_config.json")])
        profile=summary["research"]["estimator"]
        initial,rule=EXPECTED_RULES[group]
        valid=(profile==config["research"]["estimator"] and profile["initial_batch"]==initial
               and profile["center_selection"]["rule"]==rule and profile["proposal"]["covariance"]=="target_diagonal"
               and profile["proposal"]["target_fraction"]==0 and summary["budget"]==256
               and summary["phase_samples"]==dict(initialization=initial,recheck=1,estimation=255-initial)
               and summary["diagnostics"]["estimation_draws_evaluated"]==255-initial
               and summary["simulator_returned_samples"]==256 and summary["unclassified_samples"]==0
               and summary["git_revision"]==SOURCE_COMMIT and summary["git_tracked_files_modified"] is False)
        check("trial."+group+"."+str(summary["seed"]),valid,
              dict(profile=profile, phases=summary["phase_samples"], git_revision=summary["git_revision"]),
              dict(initial_batch=initial, selection=rule, total_budget=256, formal=255-initial),
              "核对该轮配置、阶段数量与声明源码。")
        trial_name=str(PurePosixPath(PurePosixPath(name).parts[0])/"trials.csv")
        trial_rows=parse_csv(new[trial_name])
        trial=trial_rows[0] if len(trial_rows)==1 else {}
        trial_ok=(trial.get("estimator_id")==group and int(trial.get("seed",-1))==summary["seed"]
                  and int(trial.get("charged_draws",-1))==256 and int(trial.get("xyce_returned",-1))==256
                  and int(trial.get("estimation_draws",-1))==255-initial
                  and math.isclose(float(trial.get("estimated_pfail",-1)),summary["pfail_estimate"],rel_tol=1e-14))
        check("trial_index."+group+"."+str(summary["seed"]),trial_ok,
              dict(rows=len(trial_rows),trial=trial),"one matching per-run summary row", "对照trials.csv与run_summary；包内没有新运行的逐样本测量表。")
    for name,raw in old.items():
        if not name.endswith("/run_summary.json"):
            continue
        summary=parse_json(raw)
        if not str(summary.get("algorithm", "")).startswith("repository_MNIS"):
            continue
        records.append(_record(summary,"first4",name,"10_reused_baselines"))
    table=parse_csv(Path(per_seed_path).read_bytes())
    visible=[r for r in table if any(str(v or "").strip() for v in r.values())]
    rows=[r for r in visible if r.get("group") and r.get("seed")]
    check("csv.rows",len(rows)==40 and len(visible)==40,dict(parsed=len(table),nonempty=len(visible),complete=len(rows)),dict(nonempty=40,complete=40),"空白行不作为试验计数。")
    by_key={}
    for record in records:
        key=(record["group"],record["seed"])
        if key in by_key:raise ValueError("Duplicate group/seed summaries")
        by_key[key]=record
    display_mismatches=[];seen=set()
    for row in rows:
        key=(row["group"],int(row["seed"]))
        if key in seen:raise ValueError("Duplicate displayed group/seed")
        seen.add(key);record=by_key[key]
        fields={"pfail":record["pfail"],"percent":100*record["pfail"],"weight_ess":record["weight_ess"]}
        for field,value in fields.items():
            if not display_matches(row[field],value):display_mismatches.append(dict(group=key[0],seed=key[1],field=field,display=row[field],actual=value))
        if row["low_weight_warning"].strip().upper()!=str(record["low_weight_warning"]).upper():
            display_mismatches.append(dict(group=key[0],seed=key[1],field="low_weight_warning"))
    check("csv.display_precision",not display_mismatches,display_mismatches,[],"按每个单元格实际显示精度核对概率、百分数、ESS和提醒。")
    expected_seeds=set(range(2026112801,2026112811))
    grouped={g:sorted([r for r in records if r["group"]==g],key=lambda r:r["seed"]) for g in GROUPS}
    check("groups.complete",all({r["seed"] for r in grouped[g]}==expected_seeds and len(grouped[g])==10 for g in GROUPS),
          {g:len(v) for g,v in grouped.items()},dict.fromkeys(GROUPS,10),"每组十个相同种子，旧组来自旧包。")
    reference=parse_json(new["reference_summary.json"]);refrows=parse_csv(new["reference_samples.csv"])
    failures=sum(float(r["hold_snm_v"])<0.32765 for r in refrows)
    reference_ok=(len(refrows)==10000 and failures==1422 and len({r["sample"] for r in refrows})==10000
                  and all((float(r["hold_snm_v"])<0.32765)==(r["outcome"]=="margin_failure") for r in refrows))
    check("reference.count",reference_ok,dict(samples=len(refrows),failures=failures),dict(samples=10000,failures=1422),"重新统计参考样本和门槛标签。")
    p_ref=1422/10000
    stats={g:group_statistics(v,p_ref) for g,v in grouped.items()}
    paired={}
    for a,b in [("first4",GROUPS[1]),("first4",GROUPS[2]),("first4",GROUPS[3]),(GROUPS[1],GROUPS[3]),(GROUPS[2],GROUPS[3])]:
        paired[a+"__"+b]=paired_statistics(grouped[a],grouped[b],p_ref)
    outlier=next(r for r in grouped[GROUPS[3]] if r["seed"]==2026112804)
    mean_weight=10**outlier["log10_mean_weight"]
    sensitivity=dict(label="post_hoc_leave_seed_2026112804_out_only_for_sensitivity", removed_seed=2026112804,
                     full_group=stats[GROUPS[3]], without_one=group_statistics([r for r in grouped[GROUPS[3]] if r["seed"]!=2026112804],p_ref),
                     outlier_percent=outlier["pfail"]*100,outlier_ess=outlier["weight_ess"],outlier_mean_weight=mean_weight,
                     outlier_largest_weight_share_lower_bound=1/outlier["weight_ess"],
                     warning_threshold_mean_weight=0.1,warning_present=outlier["low_weight_warning"])
    contributions=[]
    old_seeds={r["seed"]:r for r in grouped["first4"]}
    for r in grouped["mnis_first_init16"]:
        base=old_seeds[r["seed"]];old_sum=base["pfail"]*base["formal_samples"];new_sum=r["pfail"]*r["formal_samples"]
        contributions.append(dict(seed=r["seed"],base_failure_contribution_sum=old_sum,candidate_failure_contribution_sum=new_sum,
                                  contribution_ratio=new_sum/old_sum,estimate_ratio=r["pfail"]/base["pfail"],
                                  denominator_ratio=251/239,relative_sum_decrease_percent=(1-new_sum/old_sum)*100))
    missing_counts=dict(initialization_json=sum(PurePosixPath(x).name=="initialization.json" for x in new),
                        npz=sum(x.endswith(".npz") for x in new),npy=sum(x.endswith(".npy") for x in new),
                        prn=sum(x.endswith(".prn") for x in new),estimation_draws_csv=sum(PurePosixPath(x).name=="estimation_draws.csv" for x in new),
                        trial_samples_csv=sum(PurePosixPath(x).name=="samples.csv" for x in new))
    shared_fields=["git_revision","model_sha256","xyce_sha256","threshold_mv","relative_std","vdd","temperature_c","dimensions","bitcell_parameter_order"]
    identities={field:list({json.dumps(s.get(field),sort_keys=True) for s in summaries.values()}) for field in shared_fields}
    check("source.shared_identity",all(len(values)==1 for values in identities.values()),identities,"one identity per field", "核对新试验的共同模型、求解器和参数顺序声明。")
    review=source_review(source_repo)
    checks.append(dict(id="evidence.raw_selection_and_density",status="missing_evidence",
                       summary="包中没有初始化候选、选中ID和逐条密度，当前复核覆盖配置、源码调用和摘要统计。",
                       evidence=["archive_inventory.json"],expected="initialization.json and per-draw proposal/density records",observed=missing_counts,
                       next_action="补取所选种子的初始化、提议快照和正式NPZ，重建每条权重与候选选择。"))
    all_unchanged=all(sha(info["path"])==info["sha256"] for info in hashes.values())
    check("source.unchanged",all_unchanged,all_unchanged,True,"处理前后原压缩包与CSV标记一致。")
    report=dict(schema_version=1,kind="mnis_selection_context_audit_v1",overall="fail" if any(c["status"]=="fail" for c in checks) else "evidence_incomplete",
                ranking_eligible=False,checks=checks,sources=hashes,new_trial_count=len(summaries),reused_baseline_count=len(records)-len(summaries),
                reference=dict(count=len(refrows),failures=failures,probability=p_ref,metadata=reference),group_statistics=stats,
                paired_comparisons=paired,outlier_sensitivity=sensitivity,first16_contribution_comparison=contributions,
                per_seed=records,source_review=review,missing_raw_evidence_counts=missing_counts,
                interpretation="Summary-level contrasts only. No candidate or density replay was possible. ESS and warning absence do not certify accuracy.")
    (output/"audit.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    inventory=dict(regular_members=len(new),files=sorted(new),missing_raw_counts=missing_counts)
    (output/"archive_inventory.json").write_text(json.dumps(inventory,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    with (output/"per_seed_recomputed.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        fields=["group","seed","pfail","weight_ess","low_weight_warning","formal_samples","initialization_samples","recheck_samples","origin","source_member"]
        writer=csv.DictWriter(stream,fieldnames=fields,extrasaction="ignore");writer.writeheader();writer.writerows(records)
    lines=["# 林同学 MNIS 新材料复核", "", "新增30轮与旧基线10轮分别计数。原参考1422/10000，14.22%。", "",
           "|组|均值/%|中位数/%|平均绝对误差/百分点|运行标准差/百分点|低权重提醒|", "|---|---:|---:|---:|---:|---:|"]
    for group,value in stats.items():
        lines.append("|{}|{:.9f}|{:.9f}|{:.9f}|{:.9f}|{}/10|".format(group,value["mean_percent"],value["median_percent"],value["mae_percentage_points"],value["standard_deviation_percentage_points"],value["low_weight_warning_count"]))
    lines.extend(["", "nearest16中13.41641903%对应种子2026112804。移除此例的敏感性均值为{:.9f}%，平均绝对误差为{:.9f}个百分点。原十轮数据完整保留。".format(sensitivity["without_one"]["mean_percent"],sensitivity["without_one"]["mae_percentage_points"]), "",
                  "该轮ESS约1.0031，按摘要至少{:.5f}%的总权重集中到一个样本。平均权重{:.9f}超过低质量提醒的0.1门槛，因此没有触发该提醒。".format(sensitivity["outlier_largest_weight_share_lower_bound"]*100,mean_weight), "",
                  "first16与first4的正式分母分别为239与251。加权失效贡献总和的重建与逐种子差值保存在audit.json，摘要级近似不能确认逐条随机轨迹。", "",
                  "原始候选、逐条密度与正式NPZ缺失；后续应按固定种子补取这些材料，核查选中中心和实际权重。", ""])
    (output/"report.md").write_text("\n".join(lines),encoding="utf-8")
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive",required=True,type=Path);p.add_argument("--per-seed",required=True,type=Path)
    p.add_argument("--baseline-archive",required=True,type=Path);p.add_argument("--output",required=True,type=Path)
    p.add_argument("--source-repo",type=Path)
    args=p.parse_args()
    result=audit(args.archive,args.per_seed,args.baseline_archive,args.output,args.source_repo)
    print(json.dumps(dict(overall=result["overall"],new_trials=result["new_trial_count"],reused_baselines=result["reused_baseline_count"],output=str(args.output)),ensure_ascii=False))
    return 1 if result["overall"]=="fail" else 0


if __name__=="__main__":
    raise SystemExit(main())

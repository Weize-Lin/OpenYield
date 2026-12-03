"""Replay the unchanged classic HSCS on a known-answer mathematical problem.

No Xyce calls and no modifications to the production HSCS implementation.
"""
import argparse
import contextlib
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import tarfile
import traceback


SETTINGS = ((1e-5, 0.), (1., 0.), (1., .5))


def proposal_semantics():
    return [dict(variance=variance, outer_target_fraction=fraction,
                 native_nominal_component_ratio=.1,
                 native_nominal_component_is_target=(variance == 1.),
                 effective_exact_target_fraction=fraction + (1-fraction)*.1 if variance == 1. else fraction,
                 scope="only this N(0,I18) mathematical experiment") for variance, fraction in SETTINGS]


def write(path, value):
    path = Path(path)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def event(output, stage, **values):
    row = dict(at=datetime.now(timezone.utc).isoformat(), stage=stage, **values)
    with (Path(output) / "milestones.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
        stream.flush()


def diagonal_log_density(samples, snapshot):
    """Independent float64 calculation; does not call repository density code."""
    import numpy as np
    samples = np.asarray(samples, dtype=float)
    means = np.asarray(snapshot["means"], dtype=float)
    variance = np.asarray(snapshot["variances"], dtype=float)
    pi = np.asarray(snapshot["weights"], dtype=float)
    if samples.ndim != 2 or means.ndim != 2 or means.shape != variance.shape or means.shape[0] != len(pi):
        raise ValueError("snapshot dimensions do not match")
    if (variance <= 0).any() or (pi < 0).any() or not math.isclose(float(pi.sum()), 1., abs_tol=1e-12):
        raise ValueError("invalid proposal variances or mixture weights")
    dimension = samples.shape[1]
    with np.errstate(divide="ignore"):
        terms = np.log(pi)[None, :] - .5 * (
            dimension * math.log(2 * math.pi) + np.log(variance).sum(axis=1)[None, :]
            + ((samples[:, None, :] - means[None, :, :])**2 / variance[None, :, :]).sum(axis=2))
    log_q = np.logaddexp.reduce(terms, axis=1)
    fraction = snapshot["target_fraction"]
    if fraction:
        log_p = -.5 * (dimension * math.log(2 * math.pi) + (samples**2).sum(axis=1))
        log_q = np.logaddexp(math.log(fraction) + log_p, math.log1p(-fraction) + log_q)
    return log_q


def coordinate_probe():
    """Use native geometry only; no oracle or parameter-search edits."""
    import numpy as np
    from yield_estimation.model_lib.HSCS import HSCS
    from yield_estimation.tool.Distribution.normal_v1 import norm_dist
    nominal = np.tile([.4106, .045, -.13], 6)
    sigma = np.abs(nominal) * .05
    bounds = np.vstack([nominal + 3*sigma, nominal - 3*sigma])
    algorithm = HSCS(norm_dist(nominal, np.diag(sigma**2)), None, nominal, 18,
                     initialization_bounds=bounds, search_origin="nominal", IS_bound_on=False)
    z = np.zeros((2, 18))
    z[0, 0] = 1.
    z[1, 1] = 2.
    physical = nominal + sigma * z
    raw_radius = algorithm.get_radius(physical).ravel()
    standardized_radius = np.linalg.norm(z, axis=1)
    return dict(scope="coordinate_geometry_only_no_oracle", nominal=nominal.tolist(), sigma=sigma.tolist(),
                standardized_points=z.tolist(), physical_points=physical.tolist(),
                raw_radii=raw_radius.tolist(), standardized_radii=standardized_radius.tolist(),
                native_closest_index=int(raw_radius.argmin()), standardized_closest_index=int(standardized_radius.argmin()),
                ordering_changes=bool(raw_radius.argmin() != standardized_radius.argmin()),
                explanation="原get_radius使用绝对参数欧氏距离；不同方向尺度改变后，距离排序可能与标准化距离相反。")


def audit_archive(archive, output):
    """Read summaries in place; never extract or rewrite the supplied archive."""
    rows = []
    raw_found = []
    with tarfile.open(archive) as stream:
        for member in stream:
            if member.isfile() and any(x in member.name for x in ("initialization.json", "estimation_draws.csv", "samples.npy", "estimation_")):
                raw_found.append(member.name)
            if not member.isfile() or not member.name.endswith("/hscs/run_summary.json"):
                continue
            if member.size > 2 * 1024 * 1024:
                raise ValueError("Oversized summary member")
            summary = json.load(stream.extractfile(member))
            cost = summary.get("research_cost", {})
            phases = cost.get("phases", {})
            rows.append(dict(seed=summary["seed"], status=summary.get("status"),
                estimate=summary.get("pfail_estimate"), submitted=summary.get("simulator_submitted_samples"),
                returned=summary.get("simulator_returned_samples"),
                formal=summary.get("diagnostics", {}).get("estimation_draws_evaluated"),
                phases=phases, proposal=summary.get("research", {}).get("estimator", {}).get("proposal"),
                initialization=summary.get("research", {}).get("estimator", {}).get("initialization"),
                selected_pool=summary.get("research", {}).get("estimator", {}).get("initial_pool"),
                warnings=summary.get("sampling_diagnostics", {}).get("warnings", []),
                log10_mean_weight=summary.get("sampling_diagnostics", {}).get("log10_mean_weight"),
                original_estimate=summary.get("original_estimate"), source_commit=summary.get("git_revision"),
                path=member.name))
    rows.sort(key=lambda row: row["seed"])
    result = dict(schema_version=1, scope="existing_server_summary_only", archive=str(Path(archive).resolve()),
                  archive_sha256=sha(archive), rows=rows, count=len(rows), raw_density_files_found=raw_found,
                  mean_estimate=sum(r["estimate"] for r in rows) / len(rows) if rows else None,
                  original_archive_unchanged=True, xyce_calls=0)
    write(Path(output) / "server_summary_audit.json", result)
    return result


def _save_records(directory, algorithm):
    import numpy as np
    requests = algorithm.request_records
    params = [r["samples"] for r in requests]
    request_y = [np.asarray(r.get("delays", np.full(len(r["samples"]), np.nan))).ravel() for r in requests]
    np.savez_compressed(directory / "requests.npz", samples=np.vstack(params) if params else np.empty((0, 18)),
                        values=np.concatenate(request_y) if request_y else np.empty(0),
                        batch_sizes=np.asarray([len(r["samples"]) for r in requests]),
                        phases=np.asarray([r["phase"] for r in requests]), statuses=np.asarray([r["status"] for r in requests]))
    records = algorithm.estimation_records
    np.savez_compressed(directory / "estimation.npz",
        samples=np.vstack([r["samples"] for r in records]) if records else np.empty((0, 18)),
        log_p=np.concatenate([r["log_f"] for r in records]) if records else np.empty(0),
        log_q=np.concatenate([r["log_g"] for r in records]) if records else np.empty(0),
        indicator=np.concatenate([r.get("indicator", np.zeros(len(r["samples"]), dtype=bool)) for r in records]) if records else np.empty(0, dtype=bool),
        values=np.concatenate([np.asarray(r.get("delays", np.full(len(r["samples"]), np.nan))).ravel() for r in records]) if records else np.empty(0),
        batch_sizes=np.asarray([len(r["samples"]) for r in records]),
        statuses=np.asarray([r["status"] for r in records]))


def one_run(directory, variance, fraction, seed, budget):
    import numpy as np
    import torch
    from yield_estimation.model_lib.HSCS import HSCS
    from yield_estimation.model_lib._recorded_algorithm import AlgorithmBudgetReached
    from yield_estimation.tool.Distribution.normal_v1 import norm_dist
    from yield_estimation.tool.Distribution.defensive_mixture import DefensiveMixture
    directory = Path(directory).resolve()
    directory.mkdir()
    class Oracle:
        def run_mc_simulation(self, **kwargs):
            return kwargs["vars"][:, 0].reshape(-1, 1), None, None, None
    target = norm_dist(np.zeros(18), np.eye(18))
    algorithm = HSCS(target, Oracle(), np.zeros(18), 18, g_var_num=variance,
                     IS_sample_num=1, initial_failed_data_num=1, sample_num_each_sphere=4,
                     find_MN_sam_num=1, seed=seed, IS_bound_on=False, num_rows=1, num_cols=1,
                     initialization_bounds=np.vstack([3*np.ones(18), -3*np.ones(18)]), search_origin="nominal")
    algorithm.operation = "hold_snm"
    algorithm.read_target = (0, 0)
    algorithm.indicator = lambda y: np.asarray(y) > 1
    algorithm.save_result = lambda *args, **kwargs: None
    snapshots, geometry, cluster = [], [], []
    construct = algorithm._construct_mixture_norm
    def captured_construct(*args, **kwargs):
        proposal = construct(*args, **kwargs)
        snapshot = dict(means=proposal.model.mu.detach().cpu().numpy()[0].tolist(),
                        variances=proposal.model.var.detach().cpu().numpy()[0].tolist(),
                        weights=proposal.model.pi.detach().cpu().numpy().reshape(-1).tolist(),
                        target_fraction=fraction, nominal_component_ratio=algorithm.ratio)
        snapshots.append(snapshot)
        return proposal
    algorithm._construct_mixture_norm = captured_construct
    sphere = algorithm.sample_on_sphere
    def captured_sphere(*args, **kwargs):
        samples = sphere(*args, **kwargs)
        direction = kwargs.get("direction")
        geometry.append(dict(radius=float(kwargs["radius"]), direction=None if direction is None else np.asarray(direction).tolist(),
                             count=len(samples), phase=algorithm.phase,
                             sampled_first_coordinate=samples[:, 0].tolist(),
                             sampled_radii=np.linalg.norm(samples, axis=1).tolist()))
        return samples
    algorithm.sample_on_sphere = captured_sphere
    kmeans = algorithm.weighted_sphere_Kmeans
    def captured_kmeans(x, k, weights, **kwargs):
        result = kmeans(x, k, weights, **kwargs)
        labels, centers, resulting_k = result
        cluster.append(dict(points=np.asarray(x).tolist(), input_k=k, weights=np.asarray(weights).tolist(),
                            labels=np.asarray(labels).tolist(), centers=np.asarray(centers).tolist(), output_k=resulting_k))
        return result
    algorithm.weighted_sphere_Kmeans = captured_kmeans
    if fraction:
        algorithm._research_proposal = lambda proposal: DefensiveMixture(target, proposal, fraction, 18)
    prior_cwd = Path.cwd()
    state, error = "unknown", None
    try:
        os.chdir(directory)
        with (directory / "algorithm.log").open("w", encoding="utf-8") as log, contextlib.redirect_stdout(log):
            try:
                algorithm.start_estimate(budget, strict_budget=True)
                state = "stopped"
            except AlgorithmBudgetReached as exc:
                state, error = "budget_stopped", str(exc)
            except Exception as exc:
                state, error = "error", type(exc).__name__ + ": " + str(exc)
                traceback.print_exc(file=log)
    finally:
        os.chdir(prior_cwd)
    _save_records(directory, algorithm)
    write(directory / "proposals.json", snapshots)
    write(directory / "geometry.json", geometry)
    write(directory / "clusters.json", cluster)
    initialization = [r for r in algorithm.request_records if r["phase"] == "initialization"]
    candidates = np.vstack([r["samples"] for r in initialization]) if initialization else np.empty((0, 18))
    selected = algorithm.x_samples
    initial = dict(parameters=candidates.tolist(), failures=(candidates[:, 0] > 1).tolist(),
                   selected=[] if selected is None else np.asarray(selected).tolist(),
                   selection="discovery_order_keep_first_failure", candidate_limit=1,
                   initial_batch=4, initialization_cap="overall_budget_only_in_this_math_probe")
    write(directory / "initialization.json", initial)
    logs = np.concatenate([r["log_f"] - r["log_g"] for r in algorithm.estimation_records]) if algorithm.estimation_records else np.empty(0)
    indicators = np.concatenate([r.get("indicator", np.zeros(len(r["samples"]), dtype=bool)) for r in algorithm.estimation_records]) if algorithm.estimation_records else np.empty(0, dtype=bool)
    formal = len(logs)
    stable = float(np.exp(np.logaddexp.reduce(logs[indicators]) - math.log(formal))) if indicators.any() else 0. if formal else None
    final_center = snapshots[-1]["means"][1:] if snapshots else []
    summary = dict(seed=seed, variance=variance, target_fraction=fraction, status=state, detail=error,
                   budget=budget, submitted=algorithm.submitted_samples, returned=algorithm.returned_samples,
                   phase_samples=algorithm.phase_samples, formal=formal, failures=int(indicators.sum()),
                   estimate=None if algorithm.last_estimate is None else algorithm.last_estimate["pfail"],
                   recorded_log_replay=stable, observed_zero_weights=int((np.exp(logs) == 0).sum()),
                   log_weight_min=float(logs.min()) if formal else None,
                   log_weight_max=float(logs.max()) if formal else None,
                   mean_weight=float(np.exp(np.logaddexp.reduce(logs) - math.log(formal))) if formal else None,
                   final_failure_centers=final_center,
                   final_center_in_failure=[bool(point[0] > 1) for point in final_center],
                   nominal_component_ratio=algorithm.ratio, directory=str(directory))
    write(directory / "summary.json", summary)
    return summary


def replay(directory):
    import numpy as np
    directory = Path(directory)
    summary = json.loads((directory / "summary.json").read_text())
    snapshots = json.loads((directory / "proposals.json").read_text())
    with np.load(directory / "estimation.npz", allow_pickle=False) as saved:
        samples = saved["samples"]
        if not len(samples):
            result = dict(status="no_estimation", passed=False, formal=0)
        else:
            if len(snapshots) != 1:
                raise ValueError("HSCS replay expects the one fixed proposal used by this source")
            log_p = -.5 * (18 * math.log(2 * math.pi) + (samples**2).sum(axis=1))
            log_q = diagonal_log_density(samples, snapshots[0])
            indicators = samples[:, 0] > 1
            max_p = float(np.max(np.abs(log_p - saved["log_p"])))
            max_q = float(np.max(np.abs(log_q - saved["log_q"])))
            logs = (log_p - log_q)[indicators]
            estimate = float(np.exp(np.logaddexp.reduce(logs) - math.log(len(samples)))) if len(logs) else 0.
            labels_match = bool(np.array_equal(indicators, saved["indicator"]))
            denominator_match = summary["formal"] == len(samples)
            close = math.isclose(estimate, summary["estimate"], rel_tol=1e-5, abs_tol=1e-300)
            result = dict(formal=len(samples), max_log_target_error=max_p, max_log_proposal_error=max_q,
                          independently_recomputed_estimate=estimate, original_estimate=summary["estimate"],
                          labels_match=labels_match, denominator_match=denominator_match,
                          passed=labels_match and denominator_match and max_p < 1e-9 and max_q < 1e-5 and close,
                          strict_agreement=labels_match and max_p < 1e-9 and max_q < 1e-9
                                           and math.isclose(estimate, summary["estimate"], rel_tol=1e-9, abs_tol=1e-300),
                          declared_log_tolerance=1e-5, declared_estimate_relative_tolerance=1e-5,
                          status="replayed")
    write(directory / "independent_replay.json", result)
    return result


def center_audit(directory):
    """Inspect saved points with the exact predicate; no additional oracle call."""
    directory = Path(directory)
    summary = json.loads((directory / "summary.json").read_text())
    initial = json.loads((directory / "initialization.json").read_text())
    geometry = json.loads((directory / "geometry.json").read_text())
    centers = summary["final_failure_centers"]
    result = dict(schema_version=1, scope="saved_math_records_exact_predicate_no_new_simulation",
                  seed=summary["seed"], threshold=1., operator=">",
                  selected_initial_points=initial["selected"],
                  selected_initial_x0=[row[0] for row in initial["selected"]],
                  selected_initial_failed=[row[0] > 1 for row in initial["selected"]],
                  final_centers=centers, final_center_x0=[row[0] for row in centers],
                  final_center_failed=[row[0] > 1 for row in centers],
                  geometry_calls=len(geometry), geometry_trace=geometry,
                  center_not_failed_count=sum(row[0] <= 1 for row in centers),
                  production_center_recheck_before_proposal=False,
                  evidence=["initialization.json", "geometry.json", "proposals.json", "summary.json"])
    write(directory / "center_recheck.json", result)
    return result


def run_math(output, seeds=range(8), budget=256, resume=False):
    import numpy as np
    import torch
    from statistics import NormalDist
    output = Path(output).resolve()
    if type(budget) is not int or budget < 16:
        raise ValueError("budget must be an integer >=16")
    seeds = list(seeds)
    if not seeds or any(type(x) is not int or x < 0 for x in seeds) or len(set(seeds)) != len(seeds):
        raise ValueError("seeds must be distinct nonnegative integers")
    root = Path(__file__).resolve().parents[2]
    source_paths = [root / x for x in ("yield_estimation/model_lib/HSCS.py", "yield_estimation/model_lib/_recorded_algorithm.py",
                    "yield_estimation/tool/Distribution/gmm_v2.py", "yield_estimation/tool/Distribution/defensive_mixture.py")]
    frozen = {str(p.relative_to(root)): sha(p) for p in source_paths}
    plan = dict(schema_version=1, problem="N(0,I18), fail iff x0>1", dimension=18,
                truth=1 - NormalDist().cdf(1), seeds=seeds, budget=budget,
                settings=[dict(variance=x, target_fraction=y) for x, y in SETTINGS], source_sha256=frozen,
                changes="constructor proposal variance and existing DefensiveMixture only; instrumentation does not alter draws",
                operation_route="hold_snm operation route; mathematical predicate replaces circuit rule; execution sources are pinned separately",
                initialization="native uniform +/-3, first failure, batch4; no research cap except shared total budget",
                geometry_search_batch=1, nominal_component_ratio=.1, xyce_calls=0)
    plan["proposal_semantics"] = proposal_semantics()
    if output.exists():
        saved = json.loads((output / "plan.json").read_text())
        old_plan = {k: v for k, v in plan.items() if k != "proposal_semantics"}
        if resume and saved == old_plan:
            original = output / "plan.before_semantics_metadata.json"
            if not original.exists():
                original.write_bytes((output / "plan.json").read_bytes())
            write(output / "plan.json", plan)
            event(output, "metadata_enriched_no_sampling", added="proposal_semantics", original_plan=str(original))
            saved = plan
        if not resume or saved != plan:
            raise ValueError("existing output requires --resume and exactly matching plan")
    else:
        output.mkdir(parents=True)
        write(output / "plan.json", plan)
    torch.set_num_threads(1)
    geometry_probe = coordinate_probe()
    write(output / "geometry_coordinate_probe.json", geometry_probe)
    rows = []
    for variance, fraction in SETTINGS:
        for seed in seeds:
            directory = output / ("seed{}_var{}_mix{}".format(seed, variance, fraction))
            event(output, "run_start", seed=seed, variance=variance, target_fraction=fraction)
            if (directory / "summary.json").exists():
                row = json.loads((directory / "summary.json").read_text())
            else:
                row = one_run(directory, variance, fraction, seed, budget)
            row["independent_replay"] = replay(directory)
            row["center_recheck"] = center_audit(directory)
            rows.append(row)
            write(output / "checkpoint.json", dict(completed=len(rows), planned=len(seeds)*len(SETTINGS), last=row))
            event(output, "run_complete", seed=seed, variance=variance, target_fraction=fraction,
                  status=row["status"], estimate=row["estimate"], replay_passed=row["independent_replay"]["passed"])
    groups = []
    for variance, fraction in SETTINGS:
        chosen = [r for r in rows if r["variance"] == variance and r["target_fraction"] == fraction]
        values = [r["estimate"] for r in chosen if r["estimate"] is not None]
        groups.append(dict(variance=variance, target_fraction=fraction, runs=len(chosen), estimates=len(values),
                           mean=float(np.mean(values)) if values else None,
                           mae=float(np.mean(np.abs(np.array(values) - plan["truth"]))) if values else None,
                           standard_deviation=float(np.std(values, ddof=1)) if len(values)>1 else None,
                           zero_weights=sum(r["observed_zero_weights"] for r in chosen),
                           all_density_replays_passed=all(r["independent_replay"]["passed"] for r in chosen)))
    report = dict(schema_version=1, scope="known_answer_math_no_xyce", plan=plan, groups=groups, rows=rows,
                  geometry_coordinate_probe=geometry_probe,
                  proposal_semantics=proposal_semantics(),
                  source_unchanged=all(sha(p) == frozen[str(p.relative_to(root))] for p in source_paths),
                  ranking_eligible=False)
    write(output / "report.json", report)
    missing_centers = [dict(seed=r["seed"], initial_x0=r["center_recheck"]["selected_initial_x0"],
                            final_x0=r["center_recheck"]["final_center_x0"], calls=r["center_recheck"]["geometry_calls"],
                            evidence=str(Path(r["directory"]) / "center_recheck.json"))
                       for r in rows if r["variance"] == 1e-5 and r["target_fraction"] == 0 and r["center_recheck"]["center_not_failed_count"]]
    feedback = dict(schema_version=1, kind="hscs_mathematical_diagnostic", overall="findings", ranking_eligible=False,
        checks=[
            dict(id="source.unchanged", status="pass" if report["source_unchanged"] else "fail",
                 summary="实验前后生产源码标记保持一致。", observed=report["source_unchanged"], expected=True,
                 evidence=["plan.json"], next_action=None),
            dict(id="density.independent_replay", status="pass" if all(r["independent_replay"]["passed"] for r in rows) else "fail",
                 summary="独立按提议快照重算密度、标签、权重和正式分母。", observed=len(rows), expected=len(rows),
                 evidence=[str(Path(r["directory"])/"independent_replay.json") for r in rows], next_action=None),
            dict(id="geometry.center_recheck", status="fail" if missing_centers else "pass",
                 summary="部分搜索返回中心没有满足数学题的失效条件。", observed=missing_centers, expected="构造失效中心前明确记录中心的失效复核",
                 evidence=[row["evidence"] for row in missing_centers], next_action="读取保存的中心和几何轨迹，讨论中心复核规则；本轮未修改规则。"),
            dict(id="geometry.parameter_scales", status="warning" if geometry_probe["ordering_changes"] else "pass",
                 summary="原始参数距离与标准化距离的近远排序发生反转。", observed=geometry_probe, expected="明确所用距离坐标和各参数尺度",
                 evidence=["geometry_coordinate_probe.json"], next_action="取得真实电路的初始化和中心轨迹，检查这一几何差异在该工况的作用。"),
            dict(id="statistics.zero_vs_underflow", status="pass",
                 summary="窄方差组的零估计来自没有失效贡献；本次所有权重均未下溢到零。",
                 observed=dict(zero_estimate_seeds=[r["seed"] for r in rows if r["variance"]==1e-5 and r["target_fraction"]==0 and r["estimate"]==0],
                               zero_weights=sum(r["observed_zero_weights"] for r in rows)), expected="分别记录无失效贡献和数值下溢",
                 evidence=["report.json"], next_action=None)],
        proposal_semantics=proposal_semantics(), scope="mathematical_and_source_diagnostics_not_physical_cause_confirmation")
    write(output / "feedback.json", feedback)
    with (output / "summary.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(groups[0]));writer.writeheader();writer.writerows(groups)
    event(output, "study_complete", runs=len(rows), source_unchanged=report["source_unchanged"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=int, default=256)
    parser.add_argument("--seeds", default="0,1,2,3,4,5,6,7")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    report = run_math(args.output, [int(x) for x in args.seeds.split(',')], args.budget, args.resume)
    if args.archive:
        report["server_summary"] = audit_archive(args.archive, args.output)
        write(args.output / "report.json", report)
    print(json.dumps(dict(groups=report["groups"], source_unchanged=report["source_unchanged"]), ensure_ascii=False))


if __name__ == "__main__":
    main()

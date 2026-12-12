"""Diagnostic entry for repository AIS/ACS/HSCS; explicit proposal variance, no clipping."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import shutil

import numpy as np
from yield_estimation.evaluation.solver_provenance import xyce_fingerprint
from yield_estimation.evaluation.outcomes import MeasurementRule
from .research import InitializationInsufficient, ResearchRun, SimulationBudgetReached
from yield_estimation.evaluation.common import (
    read_config, evaluation_circuit_options, validate_algorithm_case, build_evaluation_case, configured_initialization,
    RecordedAccessTestbench, source_revision, PARAMETER_FORMAT, functional_failure_key,
)
from yield_estimation.model_lib.AIS import AIS
from yield_estimation.model_lib.ACS import ACS
from yield_estimation.model_lib.HSCS import HSCS
from yield_estimation.model_lib._recorded_algorithm import AlgorithmBudgetReached
from .diagnostics import weight_summary, sampling_diagnostics


def run(config, output, initial_batch=2, initial_failures=1, estimation_batch=1,
        algorithm_name="ais", proposal_variance=1.0):
    if algorithm_name not in ("ais", "acs", "hscs"):
        raise ValueError("Choose ais, acs or hscs")
    if not math.isfinite(proposal_variance) or proposal_variance <= 0:
        raise ValueError("proposal variance must be positive and finite")
    for count in (initial_batch, initial_failures, estimation_batch):
        if type(count) is not int or count < 1:
            raise ValueError("MNIS batch sizes and initial failure count must be positive integers")
    if algorithm_name == "ais" and estimation_batch % initial_failures:
        raise ValueError("AIS estimation batch must be a multiple of initial failure count")
    options = evaluation_circuit_options(config)
    operation = options["operation"]
    rule = MeasurementRule(operation, config)
    validate_algorithm_case(options, algorithm_name, config)
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    rows, cols, _ = options["array"]
    settings = dict(initial_batch=initial_batch, initial_failures=initial_failures,
                    estimation_batch=estimation_batch, strict_budget=True,
                    skip_zero_target=False, legacy_clipping=False,
                    proposal_variance=proposal_variance, algorithm=algorithm_name,
                    search_measurement_policy="configured_operation_and_target_no_auxiliary_write")
    if algorithm_name == "hscs":
        settings["failure_region_search"] = dict(operation=operation, target=options["target"],
                                                 threshold=rule.threshold_value, unit=rule.unit)
    (output / "run_config.json").write_text(json.dumps(config, indent=2))
    (output / "algorithm_settings.json").write_text(json.dumps(settings, indent=2))
    (output / "samples.csv").write_text(f"sample,batch,xyce_run,{rule.column},outcome\n")
    revision, dirty = source_revision()
    summary = dict(config, algorithm="repository_" + algorithm_name.upper() + "_configured_proposal",
                   git_revision=revision, git_tracked_files_modified=dirty,
                   budget_basis="submitted_requests_including_recheck",
                   config_batch_size_note="MC setting; adaptive algorithm uses algorithm_settings.json",
                   process_param_format=PARAMETER_FORMAT, settings=settings, operation=operation, **rule.metadata())
    profile = config.get("research", {}).get("estimator", {})
    if "configuration_name" in profile:
        summary.update(configuration_name=profile["configuration_name"],
                       display_name=profile["algorithm"].upper()+" · "+profile["configuration_name"],
                       resolved_parameters=profile["parameters"])
    algorithm = recorder = research = None
    original_dir = Path.cwd()
    error = None
    status = "incomplete"
    try:
        xyce = shutil.which("Xyce")
        if not xyce:
            raise RuntimeError("Xyce not found; activate openyield")
        summary.update(xyce_fingerprint(xyce))
        means, target, bench = build_evaluation_case(config, options, output, summary)
        summary["nominal_parameters"] = means.tolist()
        if "research" in config:
            research = ResearchRun(config, output, target, summary, rule)
        paper_settings = research.profile.get("paper_settings") if research else None
        if paper_settings:
            radius=max(paper_settings.get("radii",[paper_settings.get("box_sigma",4.)]))
            bounds=np.vstack([means+radius*target.sigma, means-radius*target.sigma])
            proposal_variance=target.sigma ** 2
            settings["proposal_variance"]=proposal_variance.tolist()
            summary["sourced_method_settings"]=paper_settings
            summary["method_coordinates"]="affine process standardized; physical target unchanged"
        else:
            bounds = configured_initialization(config, target, summary)
        recorder = RecordedAccessTestbench(bench, output, config)
        if research and research.profile["mode"] == "variant" and not paper_settings:
            proposal = research.profile["proposal"]
            if proposal["covariance"] == "target_diagonal":
                proposal_variance = target.sigma ** 2
            proposal_variance = proposal_variance * proposal["std_scale"] ** 2
        if algorithm_name == "ais":
            algorithm = AIS(target, recorder, 1, False, len(means),
                            g_cal_num=proposal_variance, initial_failed_data_num=initial_failures,
                            num_generate_each_norm=estimation_batch // initial_failures,
                            sample_num_each_sphere=initial_batch, seed=config["seed"], initialization_bounds=bounds)
        elif algorithm_name == "acs":
            algorithm = ACS(recorder, len(means), 1, False, target, proposal_variance,
                            initial_failures, initial_batch, estimation_batch, 10, config["seed"],
                            initialization_bounds=bounds)
        else:
            search_origin = config.get("hscs_search_origin", "legacy")
            algorithm = HSCS(target, recorder, means, len(means), g_var_num=proposal_variance,
                IS_sample_num=estimation_batch, initial_failed_data_num=initial_failures,
                sample_num_each_sphere=initial_batch, find_MN_sam_num=1, seed=config["seed"],
                IS_bound_on=False, num_rows=rows, num_cols=cols,
                initialization_bounds=bounds, search_origin=search_origin)
            summary["search_origin"] = search_origin
        algorithm.read_target = tuple(options["target"])
        algorithm.operation = operation
        algorithm.threshold = rule.threshold
        algorithm.indicator = rule.failures
        if paper_settings:
            from yield_estimation.model_lib.paper_common import configure_paper_run
            configure_paper_run(algorithm, paper_settings)
        if research:
            research.attach(algorithm, recorder)
        os.chdir(output)
        algorithm.start_estimate(research.draw_limit if research else config["budget"], strict_budget=True)
        status = "stopped"
    except InitializationInsufficient as exc:
        status = "initialization_insufficient"
        error = str(exc)
    except (AlgorithmBudgetReached, SimulationBudgetReached) as exc:
        status = "budget_stopped"
        error = str(exc)
    except (Exception, KeyboardInterrupt) as exc:
        status = "error"
        error = type(exc).__name__ + ": " + str(exc)
    finally:
        os.chdir(original_dir)
    for i, record in enumerate(getattr(algorithm, "request_records", [])):
        np.savez(output / f"request_{i:04d}.npz", **record)
    runtime=getattr(algorithm,"paper_runtime",None)
    if runtime:
        summary["method_basis"]=runtime.basis
        stops=[row for row in runtime.trace if row['event']=='stop']
        summary['method_stop_reason']=stops[-1]['reason'] if stops else None
        summary['formal_sample_count_policy']='completed formal batches only; initialization/search excluded'
        summary['stopping_scope']='fixed budget cap; data-dependent inability to construct next distribution is retained, no unbiasedness/CI claim for stopped runs'
        summary["algorithm"]="sourced_"+runtime.name.upper()
        summary["method_adaptations"]=["affine process coordinates and original positive-u0 target", "fixed total cost with whole-batch rejection", "charged center recheck", "descriptive contribution error; no precision stopping"]
    records = getattr(algorithm, "estimation_records", [])
    for i, record in enumerate(records):
        np.savez(output / f"estimation_{i:04d}.npz", **record)
    stats = weight_summary(records)
    if research:
        summary["research_cost"] = research.ledger(algorithm)
        if status == "budget_stopped" and stats["numeric_status"] == "no_estimation":
            status = "no_estimation_samples"
    # A partial estimate remains diagnostic only when any requested simulation failed.
    summary.update(status=status, detail=error, diagnostics=stats,
        sampling_diagnostics=sampling_diagnostics(records),
        algorithm_requested_samples=getattr(algorithm, "submitted_samples", 0),
        phase_samples=getattr(algorithm, "phase_samples", {}),
        zero_target_samples=getattr(algorithm, "zero_target_samples", 0),
        simulator_submitted_samples=recorder.submitted if recorder else 0,
        simulator_returned_samples=recorder.returned if recorder else 0,
        auxiliary_write_submitted=getattr(recorder, "write_submitted", 0),
        auxiliary_write_returned=getattr(recorder, "write_returned", 0),
        original_estimate=getattr(algorithm, "last_estimate", None),
        pfail_estimate=stats["log_domain_pfail"] if status != "error" else None,
        log10_pfail=stats["log10_pfail"] if status != "error" else None,
        ranking_eligible=False)
    summary["unclassified_samples"] = recorder.submitted - recorder.returned if recorder else 0
    if rule.is_snm:
        summary["margin_failures"] = recorder.margin_failures if recorder else 0
    else:
        summary[functional_failure_key(operation)] = recorder.functional_failures if recorder else 0
        summary["timing_failures"] = recorder.timing_failures if recorder else 0
    with (output / "estimation_draws.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["round", "draw", "target_supported", "round_status", rule.column,
                         "failure_indicator", "log_target_density", "log_proposal_density"])
        for i, record in enumerate(records):
            for j, supported in enumerate(record["support"]):
                evaluated = record["status"] == "evaluated"
                delay = record["delays"][j]
                writer.writerow([i, j, bool(supported), record["status"],
                    float(delay) if supported and np.isfinite(delay) else "",
                    bool(record["indicator"][j]) if supported and evaluated else "",
                    float(record["log_f"][j]), float(record["log_g"][j])])
    original = summary["original_estimate"]
    if original:
        summary["original_estimate"] = {k: str(v) if isinstance(v, float) and not math.isfinite(v) else v for k, v in original.items()}
    (output / "run_summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False))
    text = [f"# {algorithm_name.upper()} 接入诊断", "",
        f"- 测评：{operation}，{rule.metric} {rule.operator} {rule.threshold_value:g} {rule.unit} 判为超限",
        f"- 状态：{status}；说明：{error}",
        f"- 版本：{revision}；未提交改动：{dirty}",
        f"- 预算：{config['budget']}；提交请求：{summary['algorithm_requested_samples']}",
        f"- 阶段计数：{summary['phase_samples']}",
        f"- 实际送入仿真：{summary['simulator_submitted_samples']}；返回：{summary['simulator_returned_samples']}",
        f"- 抽样方差：{proposal_variance}（算法设置，不是目标工艺分布）",
        f"- 数值状态：{stats['numeric_status']}；估计：{summary['pfail_estimate']}；log10：{summary['log10_pfail']}",
        f"- 抽样诊断：{summary['sampling_diagnostics']}", "",
        "调用仓库原算法类，增加预算与记录；AIS 修正每批多抽样时的分母。",
        "没有更换初始均匀抽样或中心更新方法。方差由用户显式选择，实际设置在 algorithm_settings.json。",
        "初始化、复测、估算全部计入预算。预算不足执行完整下一批时停止。",
        "非法参数和无法判定的仿真不会当成通过或电路失效，不会补抽。",
        "request_*.npz 保留每次请求，estimation_*.npz 和 estimation_draws.csv 保留估算密度与标签。",
        "samples.csv 记录实际仿真。原公式结果在 original_estimate，对数核对值另列。",
        "这是接入测试，不是算法排名。少量样本下即使进程成功，也可能没有可靠估计。"]
    if algorithm_name == "hscs":
        text += ["", "HSCS搜索使用与本次测评相同的操作、目标单元和判据；读测评不再调用末行末列辅助写。旧混用搜索的结果应使用原记录源码复现；这不是未经改变的历史HSCS策略。"]
        text += ["", f"该用例使用 {operation} 进行初始化、失效区域搜索和最终估算，"
                 "搜索样本计入预算，最终概率仅用估算阶段的样本计算。"]
    if "parameters" in profile:
        from .algorithm_config import report_lines
        text = report_lines(summary)
    (output / "report.md").write_text("\n".join(text) + "\n", encoding="utf-8")
    print(json.dumps({key: summary[key] for key in ("status", "algorithm_requested_samples",
          "simulator_submitted_samples", "simulator_returned_samples", "zero_target_samples",
          "pfail_estimate", "log10_pfail", "diagnostics")}, indent=2))
    print("report=" + str(output / "report.md"))
    return 1 if status == "error" else 0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--initial-batch", type=int, default=2)
    p.add_argument("--initial-failures", type=int, default=1)
    p.add_argument("--estimation-batch", type=int, default=1)
    p.add_argument("--algorithm", choices=("ais", "acs", "hscs"), required=True)
    p.add_argument("--proposal-variance", type=float, default=1.0)
    a = p.parse_args()
    try:
        return run(read_config(a.config), a.output_dir, a.initial_batch, a.initial_failures, a.estimation_batch,
                   a.algorithm, a.proposal_variance)
    except (OSError, ValueError) as exc:
        p.exit(2, str(exc) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())


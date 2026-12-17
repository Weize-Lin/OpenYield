"""Direct MC entry; shared circuit and process services live in common.py.

Existing imports from this module remain supported for saved experiment scripts.
"""
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import sys
import time

import csv
import numpy as np
from .research import ResearchRun, InitializationInsufficient, SimulationBudgetReached
from .diagnostics import weight_summary, sampling_diagnostics
from yield_estimation.model_lib.MNIS import MNIS, MNISBudgetReached
from yield_estimation.model_lib.AIS import AIS
from yield_estimation.model_lib.ACS import ACS
from yield_estimation.model_lib.HSCS import HSCS
from yield_estimation.model_lib._recorded_algorithm import AlgorithmBudgetReached

from yield_estimation.model_lib.MC import MC
from sram_compiler.version import VERSION
from .solver_provenance import xyce_fingerprint
from .outcomes import MeasurementRule
from .common import (
    configure_circuit, build_testbench, circuit_defaults, normalize_circuit_options,
    ROOT,
    CASE,
    CONFIGURABLE_CASE,
    WRITE_CASE,
    CASE_OPERATIONS,
    ROWS,
    COLS,
    TARGET,
    PARAMETER_FORMAT,
    FIELDS,
    read_config,
    normalize_config,
    evaluation_circuit_options,
    access_case_dimensions,
    validate_algorithm_case,
    configured_initialization,
    build_evaluation_case,
    nominal_parameters,
    IndependentProcess,
    RecordedAccessTestbench,
    RecordedReadTestbench,
    wilson_interval,
    write_report,
    source_revision,
    functional_failure_key,
)


def run_evaluation(config, output):
    started = time.monotonic()
    options = evaluation_circuit_options(config)
    profile = config.get("research", {}).get("estimator", {})
    is_upload = profile.get("algorithm") == "upload"
    if is_upload:
        validate_algorithm_case(options, "upload", config)
    operation = options["operation"]
    mode = options["variation_mode"]
    rule = MeasurementRule(operation, config)
    output.mkdir(parents=True, exist_ok=False)
    (output / "run_config.json").write_text(
        json.dumps(config, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    (output / "samples.csv").write_text(
        f"sample,batch,xyce_run,{rule.column},outcome\n", encoding="utf-8",
    )
    revision, modified = source_revision()
    summary = dict(
        config, algorithm={"custom": "repository_MC", "nominal": "xyce_nominal",
                           "shared": "xyce_shared_lhs", "per-device": "xyce_per_device_lhs"}[mode],
        compiler_version=VERSION,
        operation=operation, cell_type=options["cell_type"], **rule.metadata(),
        git_revision=revision, git_tracked_files_modified=modified,
        rows=options["array"][0], cols=options["array"][1], target=options["target"],
        process_param_format=PARAMETER_FORMAT, variation_mode=mode,
    )
    if "configuration_name" in profile:
        summary.update(configuration_name=profile["configuration_name"],
                       display_name=profile["algorithm"].upper()+" · "+profile["configuration_name"],
                       resolved_parameters=profile["parameters"])
    if not rule.is_snm:
        summary["delay_metric"] = rule.metric
    recorder = None
    error = None
    estimate, log_estimate, warnings = None, None, []
    original_dir = Path.cwd()
    try:
        xyce=shutil.which('Xyce')
        if not xyce:raise RuntimeError('Xyce not found; activate openyield')
        summary.update(xyce_fingerprint(xyce),backend='xyce')
        means,process,testbench=build_evaluation_case(config,options,output,summary)
        recorder = RecordedAccessTestbench(testbench, output, config)
        if is_upload:
            from .uploaded import evaluate
            summary["algorithm"] = "uploaded_importance_sampling"
            estimate, log_estimate, warnings = evaluate(config, options, rule, process, recorder, output, summary)
        elif mode != "custom":
            row, col = options["target"]
            recorder.run_mc_simulation(operation=operation, target_row=row, target_col=col,
                                       mc_runs=config["budget"], vars=None)
        else:
            _run_custom_mc(config, options, rule, means, process, recorder, output)
        if recorder.returned != config["budget"]:
            raise RuntimeError("Observed sample count does not match the requested budget")
    except KeyboardInterrupt:
        error = "KeyboardInterrupt: evaluation interrupted"
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        os.chdir(original_dir)

    submitted = recorder.submitted if recorder else 0
    returned = recorder.returned if recorder else 0
    functional = recorder.functional_failures if recorder else 0
    timing = recorder.timing_failures if recorder else 0
    margin = recorder.margin_failures if recorder else 0
    failures = functional + timing + margin
    complete = error is None
    summary.update(
        status="complete" if complete else "incomplete", error=error,
        requested_samples=submitted, returned_rows=returned,
        evidence_recording_errors=recorder.evidence_recording_errors if recorder else [],
        unclassified_samples=submitted - returned, passed_samples=returned - failures,
        timing_failures=timing, failure_count=failures,
        pfail_estimate=failures / returned if complete and mode != "nominal" and not is_upload else None,
        pfail_interval=wilson_interval(failures, returned) if complete and mode == "custom" and not is_upload else None,
        wall_seconds=time.monotonic() - started,
    )
    if is_upload:
        summary.update(pfail_estimate=estimate if complete else None,
                       log10_pfail=log_estimate if complete else None,
                       algorithm_requested_samples=summary.get("plugin_requested_samples", 0),
                       diagnostics={"estimation_draws_evaluated": returned},
                       sampling_diagnostics={"warnings": warnings})
        if complete and estimate is None:
            summary["diagnostics"]["numeric_status"] = "underflow" if log_estimate < 0 else "overflow"
    if mode == "nominal":
        summary["nominal_outcome"] = ("failure" if failures else "pass") if complete else "unclassified"
    if rule.is_snm:
        summary["margin_failures"] = margin
    else:
        summary[functional_failure_key(operation)] = functional
    if "research" in config:
        context = config["research"]
        summary["research_cost"] = dict(budget_unit=context["budget_unit"], xyce_cap=config["budget"],
            algorithm_draw_cap=context["max_algorithm_draws"], phases={"estimation": dict(
                algorithm_charged_draws=summary.get("algorithm_requested_samples", submitted),
                xyce_submitted=submitted, xyce_returned=returned)})
    if 'storage' in config:
        from .storage import record_storage
        record_storage(summary,output,config['storage'])
    (output / "run_summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    write_report(output, summary)
    for key in ("status", "requested_samples", "returned_rows", "unclassified_samples",
                "failure_count", "pfail_estimate"):
        print(f"{key}={summary[key]}")
    print(f"report={output / 'report.md'}")
    if error is not None:
        print(error, file=sys.stderr)
    return 0 if complete else 1


def _run_custom_mc(config, options, rule, means, process, recorder, output):
    algorithm = MC(
        f_norm=process, mc_testbench=recorder, means=means, feature_num=means.size,
        IS_bound_num=1, initial_num=config["batch_size"], sample_num=config["batch_size"],
        seed=config["seed"], target=options["target"], use_legacy_bounds=False,
        operation=options["operation"],
    )
    algorithm.threshold = rule.threshold
    algorithm.indicator = rule.failures
    os.chdir(output)
    estimates, _ = algorithm.start_estimate(max_num=config["budget"], fixed_budget=True)
    with (output/'convergence.csv').open('w',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['total_parameter_queries','formal_samples','contributing_samples','pfail'])
        for i,value in enumerate(estimates,1):
            count=min(i*config['batch_size'],config['budget'])
            writer.writerow([count,count,count,float(value)])
    failures = recorder.functional_failures + recorder.timing_failures + recorder.margin_failures
    if recorder.returned != config["budget"] or not math.isclose(
        estimates[-1], failures / recorder.returned,
    ):
        raise RuntimeError("MC estimate and recorded outcomes are inconsistent")


def run_importance(config, output, initial_batch=2, initial_failures=1, estimation_batch=1,
        algorithm_name="ais", proposal_variance=1.0, *, dependencies=None):
    services = dependencies or globals()
    build_case = services.get('build_evaluation_case', build_evaluation_case)
    recorder_type = services.get('RecordedAccessTestbench', RecordedAccessTestbench)
    fingerprint = services.get('xyce_fingerprint', xyce_fingerprint)
    revision_reader = services.get('source_revision', source_revision)
    if algorithm_name not in ("mnis", "ais", "acs", "hscs", "efial", "fusis", "opt"):
        raise ValueError("Choose mnis, ais, acs or hscs")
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
    settings["skip_zero_target"] = algorithm_name == "mnis"
    if algorithm_name == "hscs":
        settings["failure_region_search"] = dict(operation=operation, target=options["target"],
                                                 threshold=rule.threshold_value, unit=rule.unit)
    (output / "run_config.json").write_text(json.dumps(config, indent=2))
    (output / ("mnis_settings.json" if algorithm_name=="mnis" else "algorithm_settings.json")).write_text(json.dumps(settings, indent=2))
    (output / "samples.csv").write_text(f"sample,batch,xyce_run,{rule.column},outcome\n")
    revision, dirty = revision_reader()
    proposal_mode = config.get('mnis_proposal_covariance', 'legacy')
    target_fraction = config.get('mnis_target_fraction', 0.)
    implementation = ('repository_MNIS_defensive_mixture' if target_fraction else
        'repository_MNIS_original_proposal' if proposal_mode == 'legacy' else 'repository_MNIS_configured_proposal')
    summary = dict(config, algorithm=implementation if algorithm_name == 'mnis' else "repository_" + algorithm_name.upper() + "_configured_proposal",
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
        xyce=services['shutil'].which('Xyce')
        if not xyce:raise RuntimeError('Xyce not found; activate openyield')
        summary.update(fingerprint(xyce),backend='xyce')
        means,target,bench=build_case(config,options,output,summary)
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
        recorder = recorder_type(bench, output, config)
        if research and research.profile["mode"] == "variant" and not paper_settings:
            proposal = research.profile["proposal"]
            if proposal["covariance"] == "target_diagonal":
                proposal_variance = target.sigma ** 2
            proposal_variance = proposal_variance * proposal["std_scale"] ** 2
        if algorithm_name == 'mnis':
            if paper_settings:
                proposal_mode = 'target_diagonal'
            variances = target.sigma ** 2 if proposal_mode == 'target_diagonal' else None
            if research and research.profile['mode'] == 'variant' and not paper_settings and 'legacy_variance' in research.profile['proposal']:
                variances = np.full(len(means), research.profile['proposal']['legacy_variance'])
            summary['proposal_covariance'] = proposal_mode
            algorithm = MNIS(recorder,target,len(means),means,.01,initial_failures,initial_batch,
                estimation_batch,13,.24,1,seed=config['seed'],IS_bound_on=False,
                target=options['target'],operation=operation,initialization_bounds=bounds,
                proposal_variance=variances,target_fraction=target_fraction)
        elif algorithm_name == "ais":
            algorithm = AIS(target, recorder, 1, False, len(means),
                            g_cal_num=proposal_variance, initial_failed_data_num=initial_failures,
                            num_generate_each_norm=estimation_batch // initial_failures,
                            sample_num_each_sphere=initial_batch, seed=config["seed"], initialization_bounds=bounds)
        elif algorithm_name == "acs":
            algorithm = ACS(recorder, len(means), 1, False, target, proposal_variance,
                            initial_failures, initial_batch, estimation_batch, 10, config["seed"],
                            initialization_bounds=bounds)
        elif algorithm_name in ('efial','fusis','opt'):
            from importlib import import_module
            cls=getattr(import_module('yield_estimation.model_lib.'+algorithm_name.upper()),algorithm_name.upper())
            algorithm=cls(target,recorder,seed=config['seed'],operation=operation,target_cell=options['target'])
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
        kwargs = dict(strict_budget=True)
        if algorithm_name == 'mnis':kwargs['skip_zero_target'] = True
        algorithm.start_estimate(research.draw_limit if research else config["budget"], **kwargs)
        status = "stopped"
    except InitializationInsufficient as exc:
        status = "initialization_insufficient"
        error = str(exc)
    except (MNISBudgetReached, AlgorithmBudgetReached, SimulationBudgetReached) as exc:
        status = "budget_stopped"
        error = str(exc)
    except (Exception, KeyboardInterrupt) as exc:
        status = "error"
        error = type(exc).__name__ + ": " + str(exc)
    finally:
        os.chdir(original_dir)
    if not getattr(algorithm,"paper_runtime",None):
        for i, record in enumerate(getattr(algorithm,"request_records",[])):
            np.savez_compressed(output/f"request_{i:04d}.npz",**record)
    summary["algorithm_internal_model"]=getattr(algorithm,"model_metrics",None)
    runtime=getattr(algorithm,"paper_runtime",None)
    if runtime:
        summary["method_basis"]=runtime.basis
        stops=[row for row in runtime.trace if row['event']=='stop']
        summary['method_stop_reason']=stops[-1]['reason'] if stops else None
        summary['formal_sample_count_policy']='target pilot plus completed formal batches; pilot counted once' if algorithm_name in ('efial','fusis','opt') else 'completed formal batches only; initialization/search excluded'
        summary['stopping_scope']='fixed budget cap; data-dependent inability to construct next distribution is retained, no unbiasedness/CI claim for stopped runs'
        summary["algorithm"]="sourced_"+runtime.name.upper()
        summary["method_adaptations"]=["affine process coordinates and original positive-u0 target", "fixed total cost with whole-batch rejection", "charged center recheck", "descriptive contribution error; no precision stopping"]
    records = getattr(algorithm, "estimation_records", [])
    for i, record in enumerate(records):
        np.savez_compressed(output / f"estimation_{i:04d}.npz", **record)
    stats = weight_summary(records)
    curve=output/'paper_estimates.csv'
    with (output/'convergence.csv').open('w',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['total_parameter_queries','formal_samples','contributing_samples','pfail'])
        if curve.exists():
            pilot=sum(len(rec['samples']) for rec in records if rec.get('stage')=='pilot' and rec['status']=='evaluated')
            with curve.open() as source:
                for row in csv.DictReader(source):
                    n=int(row['formal_draws']);writer.writerow([row['charged_draws'],n,n+pilot,row['pfail']])
    current_mnis = bool(algorithm_name == "mnis" and research and research.profile.get("parameters") is not None)
    if current_mnis:
        ready = getattr(algorithm, "estimate_ready", False)
        summary["formal_sample_count_policy"] = "target pilot and complete formal mixture each contribute once"
        summary["formal_samples"] = sum(len(r["samples"]) for r in records
                                        if r.get("stage") == "formal" and r["status"] == "evaluated")
        summary["contributing_samples"] = stats["estimation_draws_evaluated"] if ready else 0
        stats["contributing_draws_evaluated"] = stats["estimation_draws_evaluated"]
        stats["pilot_draws_evaluated"] = sum(len(r["samples"]) for r in records
                                              if r.get("stage") == "pilot" and r["status"] == "evaluated")
        stats["estimation_draws_evaluated"] = summary["formal_samples"]
        stats["supported_estimation_draws"] = sum(int(r["support"].sum()) for r in records
                                                  if r.get("stage") == "formal" and r["status"] == "evaluated")
        target_fraction = research.profile["parameters"]["target_fraction"]
        formal_plan = next((e for e in runtime.trace if e["event"] == "formal_plan"), {}) if runtime else {}
        summary["actual_target_fraction"] = formal_plan.get("actual_target_fraction")
        summary["method_adaptations"] = ["target pilot contributes once", "minimum-norm failure or disclosed worst-pilot fallback",
                                         "scaled center and complete fixed Gaussian/target quota"]
        if not ready:
            stats.update(log_domain_pfail=None, log10_pfail=None, numeric_status="incomplete_formal_quota")
            if status != "error":
                status = "incomplete"
    if algorithm_name in ('efial','fusis','opt'):
        summary['formal_samples']=sum(len(rec['samples']) for rec in records if rec.get('stage')!='pilot' and rec['status']=='evaluated')
        summary['contributing_samples']=stats['estimation_draws_evaluated']
        stats['pilot_draws_evaluated']=sum(len(rec['samples']) for rec in records if rec.get('stage')=='pilot' and rec['status']=='evaluated')
        stats['contributing_draws_evaluated']=summary['contributing_samples']
        stats['estimation_draws_evaluated']=summary['formal_samples']
        stats['supported_estimation_draws']=sum(int(rec['support'].sum()) for rec in records if rec.get('stage')!='pilot' and rec['status']=='evaluated')
        summary['target_mixture_draws']=sum(int(rec.get('from_target',np.zeros(len(rec['samples']),bool)).sum()) for rec in records if rec.get('stage')!='pilot' and rec['status']=='evaluated')
        summary['method_adaptations']=['configured positive-u0 target pilot contributes once', 'source fixed-budget engineering adaptation; paper differences documented', 'trained proposal density frozen before current batch', 'nonfinite/failed batches retained; no filtering or clipping']
    if research:
        summary["research_cost"] = research.ledger(algorithm)
        if status == "budget_stopped" and stats["numeric_status"] == "no_estimation":
            status = "no_estimation_samples"
    if algorithm_name == 'mnis':
        summary['mnis_target_fraction'] = target_fraction
        summary['target_mixture_draws'] = sum(int(r['from_target'].sum()) for r in records
            if 'from_target' in r and (not current_mnis or r.get('stage') == 'formal'))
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
    if 'storage' in config:
        from .storage import record_storage
        record_storage(summary,output,config['storage'])
    (output / "run_summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False))
    text = [f"# {algorithm_name.upper()} · {profile.get('configuration_name', '历史配置')}",
        f"状态：{status}；说明：{error}", f"原测评要求：{rule.metric} {rule.operator} {rule.threshold_value:g} {rule.unit}",
        f"阶段请求：{summary['phase_samples']}；实际返回：{summary['simulator_returned_samples']}",
        f"估计：{summary['pfail_estimate']}；诊断：{stats}",
        "完整配置、源码、实际密度与贡献分别见run_config.json、run_summary.json和estimation_*.npz。",
        "初始化、复查和搜索计费；正式分母遵循所选算法，MNIS目标先导贡献单独记录。"]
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument('--algorithm',choices=('mc','mnis','ais','acs','hscs','efial','fusis','opt'),default='mc')
    parser.add_argument('--initial-batch',type=int,default=2)
    parser.add_argument('--initial-failures',type=int,default=1)
    parser.add_argument('--estimation-batch',type=int,default=1)
    parser.add_argument('--proposal-variance',type=float,default=1.)
    args = parser.parse_args()
    try:
        config = read_config(args.config)
        if args.algorithm == 'mc':return run_evaluation(config,args.output_dir.resolve())
        return run_importance(config,args.output_dir.resolve(),args.initial_batch,args.initial_failures,
                              args.estimation_batch,args.algorithm,args.proposal_variance)
    except (OSError, ValueError, RuntimeError, KeyError, OverflowError) as exc:
        parser.exit(2, f"MC evaluation: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())

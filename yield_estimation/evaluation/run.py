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
        xyce = shutil.which("Xyce")
        if xyce is None:
            raise RuntimeError("Activate the openyield environment with Xyce on PATH")
        summary.update(xyce_fingerprint(xyce))
        means, process, testbench = build_evaluation_case(config, options, output, summary)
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
    failures = recorder.functional_failures + recorder.timing_failures + recorder.margin_failures
    if recorder.returned != config["budget"] or not math.isclose(
        estimates[-1], failures / recorder.returned,
    ):
        raise RuntimeError("MC estimate and recorded outcomes are inconsistent")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        config = read_config(args.config)
        return run_evaluation(config, args.output_dir.resolve())
    except (OSError, ValueError, RuntimeError, KeyError, OverflowError) as exc:
        parser.exit(2, f"MC evaluation: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())

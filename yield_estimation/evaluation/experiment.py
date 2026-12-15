"""Run a versioned OpenYield algorithm experiment from Python or JSON."""

import argparse
import csv
import json
from pathlib import Path
import subprocess
import sys
import time

from ._process_limits import forward_termination, run_limited
from .analysis_plan import analysis_manifest, planned_trials, run_location
from .research_settings import parse_research_context, positive_int, require_keys
from .common import ROOT, evaluation_circuit_options, normalize_config, source_revision, validate_algorithm_case



def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def normalize_experiment(config):
    """Resolve experiment settings and validate every estimator before starting Xyce."""
    if not isinstance(config, dict):
        config = json.loads(Path(config).read_text(encoding="utf-8"))
    require_keys(config, ("schema_version", "experiment", "budget_unit", "budget_per_algorithm",
                          "max_algorithm_draws", "estimators", "seeds", "execution", "storage", "backend", "layout"), "experiment envelope")
    if type(config.get("schema_version")) is not int or config["schema_version"] != 1:
        raise ValueError("Use schema_version 1")
    base = config.get("experiment")
    if not isinstance(base, dict) or set(base) & {
        "budget", "seed", "research", "initialization_sigma", "hscs_search_origin",
        "mnis_proposal_covariance", "mnis_target_fraction",
    }:
        raise ValueError("experiment contains only shared circuit, process and failure settings")
    budget = positive_int(config.get("budget_per_algorithm"), "budget_per_algorithm")
    unit = config.get("budget_unit", "algorithm_draws")
    max_draws = config.get("max_algorithm_draws", budget if unit == "algorithm_draws" else None)
    seeds = config.get("seeds", [0])
    if (not isinstance(seeds, list) or not seeds or any(type(seed) is not int for seed in seeds)
            or len(set(seeds)) != len(seeds)):
        raise ValueError("seeds must be a nonempty list of distinct integers")
    estimators = config.get("estimators")
    if not isinstance(estimators, list) or not estimators:
        raise ValueError("estimators must be a nonempty array")
    profiles = [parse_research_context(dict(budget_unit=unit, max_algorithm_draws=max_draws,
                                             estimator=item), budget)["estimator"]
                for item in estimators]
    if len({item["id"].casefold() for item in profiles}) != len(profiles):
        raise ValueError("Estimator ids must be unique")
    normalized = normalize_config(dict(base, budget=budget, seed=seeds[0]))
    normalized["circuit"] = evaluation_circuit_options(normalized)
    for key in ("seed", "budget"):
        normalized.pop(key)
    result = dict(schema_version=1, experiment=normalized, budget_unit=unit,
                  budget_per_algorithm=budget, max_algorithm_draws=max_draws,
                  seeds=list(seeds), estimators=profiles)
    from .storage import normalize_storage
    if 'storage' in config:result['storage']=normalize_storage(config['storage'])
    if 'backend' in config:
        from .backends import normalize_backend
        result['backend']=normalize_backend(config['backend'])
        if result['backend']['kind']=='predicted_snm' and unit!='algorithm_draws':
            raise ValueError('Prediction tasks use algorithm_draws, not an Xyce sample budget')
    if 'layout' in config:
        if config['layout']!='runs_v2':raise ValueError('Unknown output layout')
        result['layout']='runs_v2'
    if "execution" in config:
        execution = config["execution"]
        keys = ("task_timeout_seconds", "experiment_timeout_seconds", "task_kill_grace_seconds", "experiment_kill_grace_seconds", "order")
        require_keys(execution, keys, "execution")
        result["execution"] = {key: positive_int(execution.get(key), key) for key in keys if key != "order"}
        order = execution.get("order", "estimator_major")
        if order not in ("estimator_major", "seed_major"):
            raise ValueError("execution.order must be estimator_major or seed_major")
        result["execution"]["order"] = order
    for _, _, child in child_configs(result):
        child = normalize_config(child)
        profile = child["research"]["estimator"]
        options = evaluation_circuit_options(child)
        if "paper_settings" in profile and options["variation_mode"] != "custom":
            raise ValueError("Sourced algorithms require the explicit custom target process")
        validate_algorithm_case(options, profile["algorithm"], child)
        if profile["mode"] == "reference" and options["variation_mode"] != "custom":
            raise ValueError("Reference direct MC requires custom sampling; use mode legacy for simulator-managed or nominal runs")
    return result


def child_configs(config):
    for entry, profile in planned_trials(config):
        seed = entry["seed"]
        child = dict(config["experiment"], seed=seed, budget=config["budget_per_algorithm"],
                     research=dict(budget_unit=config["budget_unit"],
                                   max_algorithm_draws=config["max_algorithm_draws"], estimator=profile))
        if 'storage' in config:child['storage']=config['storage']
        if 'backend' in config:child['backend']=config['backend']
        if profile["algorithm"] == "mc" and "parameters" in profile:
            child["batch_size"] = profile["parameters"]["batch_size"]
        if profile["algorithm"] != "mc" and profile["mode"] == "variant" and "paper_settings" not in profile:
            # Candidate acquisition has its own radius. This is only the
            # default bound supplied to constructors with no historical file.
            if profile["initialization"]["method"] != "legacy":
                child["initialization_sigma"] = 3.
            if profile["algorithm"] == "mnis":
                child["mnis_proposal_covariance"] = profile["proposal"]["covariance"]
                child["mnis_target_fraction"] = profile["proposal"]["target_fraction"]
            if profile["algorithm"] == "hscs":
                child["hscs_search_origin"] = profile["hscs_search_origin"]
        yield profile, seed, child


def result_row(profile, seed, folder, algorithm, code, summary):
    status = summary.get("status", "runner_error")
    warnings = list(summary.get("sampling_diagnostics", {}).get("warnings", []))
    probability = summary.get("pfail_estimate") if not code else None
    if probability is not None and probability > 1:
        warnings.append("estimate_above_one")
    result = dict(estimator_id=profile["id"], algorithm=algorithm, mode=profile["mode"], seed=seed,
                configuration_name=profile.get("configuration_name"),
                display_name=(algorithm.upper()+" · "+profile["configuration_name"]) if "configuration_name" in profile else profile["id"],
                status=status, exit_code=code,
                estimated_pfail=probability,
                log10_pfail=summary.get("log10_pfail") if not code else None,
                charged_draws=summary.get("algorithm_requested_samples", summary.get("requested_samples")),
                xyce_submitted=summary.get("simulator_submitted_samples", summary.get("requested_samples")),
                xyce_returned=summary.get("simulator_returned_samples", summary.get("returned_rows")),
                estimation_draws=summary.get("diagnostics", {}).get("estimation_draws_evaluated",
                        summary.get("returned_rows") if algorithm == "mc" else None),
                warnings="; ".join(warnings),
                detail=summary.get("detail", summary.get("error")),
                run=f"{folder.as_posix()}/{algorithm}", process_log=f"{folder.as_posix()}/process.log")

    return result


def task_command(config,output,algorithm,profile):
    """The only normal task command; each child keeps its own working directory."""
    command=[sys.executable,'-B','-m','yield_estimation.evaluation.run','--config',str(config),'--output-dir',str(output)]
    if algorithm not in ('mc','upload'):
        command+=['--algorithm',algorithm,'--initial-batch',str(profile.get('initial_batch',2)),
                  '--initial-failures',str(profile.get('initial_failures',1)),
                  '--estimation-batch',str(profile.get('estimation_batch',1)),
                  '--proposal-variance',str(profile.get('proposal',{}).get('legacy_variance',1.))]
    return command


def run_experiment(config, output_dir, *, reference_runs=()):
    """Freeze the experiment and execute each registered estimator in a fresh process."""
    config = normalize_experiment(config)
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=False)
    experiment_file = output / "experiment.json"
    write_json(experiment_file, config)
    write_json(output / "analysis_manifest.json", analysis_manifest(config, experiment_file, reference_runs))
    revision, dirty = source_revision()
    trials, jobs = [], []
    limits = config.get("execution")
    # Materialize the full plan before the first child, so interruption loses no tasks.
    for profile, seed, child in child_configs(config):
        run_relative=run_location(config,profile,seed)
        relative=run_relative.parent
        folder = output / relative
        folder.mkdir(parents=True)
        child_path = folder / "config.json"
        write_json(child_path, child)
        name = profile["algorithm"]
        command = task_command(child_path,output/run_relative,name,profile)
        write_json(folder / "command.json", command)
        row = result_row(profile, seed, relative, name, None, {"status": "not_started"})
        row["run"]=run_relative.as_posix()
        trials.append(row)
        audit = dict(schema_version=1, estimator_id=profile["id"], seed=seed, state="not_started",
                     limits=limits, exit_code=None, wall_seconds=0.)
        if limits:
            write_json(folder / "execution.json", audit)
        jobs.append((profile, seed, folder, relative, name, command, audit))

    def save_trials():
        with (output/'convergence.csv').open('w',newline='') as stream:
            keys=['estimator_id','algorithm','seed','total_parameter_queries','formal_samples','contributing_samples','pfail']
            writer=csv.DictWriter(stream,fieldnames=keys);writer.writeheader()
            for trial in trials:
                curve=output/trial['run']/'convergence.csv'
                if curve.exists():
                    with curve.open() as source:
                        for row in csv.DictReader(source):writer.writerow(dict(row,estimator_id=trial['estimator_id'],algorithm=trial['algorithm'],seed=trial['seed']))
        with (output / "trials.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(trials[0]))
            writer.writeheader()
            writer.writerows(trials)
        write_json(output / "experiment_summary.json", dict(git_revision=revision,
            git_tracked_files_modified=dirty, trials=trials, ranking_eligible=False))

    save_trials()
    deadline = time.monotonic() + limits["experiment_timeout_seconds"] if limits else None
    interrupted = False
    with forward_termination(bool(limits)):
        for index, (profile, seed, folder, relative, name, command, audit) in enumerate(jobs):
            state, code = "complete", None
            started = time.monotonic()
            if limits and (interrupted or started >= deadline):
                state = "not_started_after_interrupt" if interrupted else "not_started_after_experiment_timeout"
                code = 130 if interrupted else 124
            else:
                if limits:
                    audit.update(state="running")
                    write_json(folder / "execution.json", audit)
                try:
                    with (folder / "process.log").open("wb") as stream:
                        if limits:
                            code, state = run_limited(command, stream, ROOT, limits, deadline)
                        else:
                            code = subprocess.run(command, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT).returncode
                except KeyboardInterrupt:
                    if not limits:
                        raise
                    code, state, interrupted = 130, "interrupted", True
                except OSError as error:
                    code, state = 127, "launch_error"
                    audit["error"] = str(error)
            if limits:
                audit.update(state=state, exit_code=code, wall_seconds=time.monotonic() - started)
                write_json(folder / "execution.json", audit)
            run_relative=run_location(config,profile,seed)
            summary_file = output/run_relative/"run_summary.json"
            try:
                summary = json.loads(summary_file.read_text(encoding="utf-8")) if summary_file.exists() else {}
                if not isinstance(summary, dict):
                    summary = {}
            except (ValueError, UnicodeError):
                summary = {}
            row = result_row(profile, seed, relative, name, code, summary)
            if limits and state != "complete":
                if state != "process_failed" or row["status"] in ("complete", "budget_stopped", "stopped", "runner_error"):
                    row.update(status=state, estimated_pfail=None, log10_pfail=None)
            row["run"]=run_relative.as_posix()
            trials[index] = row
            save_trials()
            print(f"{profile['id']} seed={seed} {row['status']} p={row['estimated_pfail']} "
                  f"draws={row['charged_draws']} xyce={row['xyce_submitted']}", flush=True)
    result = dict(git_revision=revision, git_tracked_files_modified=dirty, trials=trials,
                  ranking_eligible=False)
    write_json(output / "experiment_summary.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--reference-run", action="append", type=Path, default=[],
                        help="Pin an existing independent MC run for offline analysis; repeat for multiple runs")
    args = parser.parse_args()
    try:
        result = run_experiment(args.config, args.output_dir, reference_runs=args.reference_run)
    except (OSError, ValueError) as exc:
        parser.exit(2, str(exc) + "\n")
    return int(any(row["exit_code"] or row["status"] == "runner_error" for row in result["trials"]))


if __name__ == "__main__":
    raise SystemExit(main())

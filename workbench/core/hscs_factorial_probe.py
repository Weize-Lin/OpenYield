"""Bounded 2x2 HSCS mathematical study, reusing both completed zero-mix cells."""
import argparse
import csv
import hashlib
import importlib
import importlib.util
import json
import math
from pathlib import Path


def frozen_config():
    return dict(schema_version=1, variance=1e-5, native_nominal_ratio=.1,
                budget=256, seeds=list(range(8)), outer_fractions=[0., .5], center_check=[False, True])


def validate_config(value):
    expected = frozen_config()
    if not isinstance(value, dict) or set(value) != set(expected):
        raise ValueError("the factorial config must contain exactly the frozen fields")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("schema_version must be integer 1")
    if type(value["budget"]) is not int or value["budget"] != 256:
        raise ValueError("budget is frozen at integer 256")
    for key in ("variance", "native_nominal_ratio"):
        if type(value[key]) not in (int, float) or not math.isfinite(value[key]) or value[key] != expected[key]:
            raise ValueError(key + " differs from the frozen setting")
    if (not isinstance(value["seeds"], list) or any(type(x) is not int for x in value["seeds"])
            or value["seeds"] != list(range(8))):
        raise ValueError("seeds are frozen at integers 0 through 7")
    if (not isinstance(value["outer_fractions"], list) or len(value["outer_fractions"]) != 2
            or any(type(x) not in (int, float) or not math.isfinite(x) for x in value["outer_fractions"])
            or value["outer_fractions"] != [0., .5]):
        raise ValueError("outer_fractions are frozen at numeric 0 and .5")
    if (not isinstance(value["center_check"], list) or len(value["center_check"]) != 2
            or any(type(x) is not bool for x in value["center_check"])
            or value["center_check"] != [False, True]):
        raise ValueError("center_check must be exactly [false, true]")
    return json.loads(json.dumps(value, allow_nan=False))


def imported(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def weight_bound(directory):
    import numpy as np
    directory = Path(directory)
    with np.load(directory / "estimation.npz", allow_pickle=False) as data:
        logs = data["log_p"] - data["log_q"]
        if not len(logs) or not np.isfinite(logs).all():
            raise ValueError("missing or nonfinite formal log weights")
        maximum = float(np.max(logs))
        result = dict(schema_version=1, scope="saved_half_target_mixture_log_weights",
                      samples=len(logs), theoretical_maximum=2., absolute_log_tolerance=1e-10,
                      maximum_logweight=maximum, maximum_weight=float(np.exp(maximum)),
                      passed=bool(maximum <= math.log(2.) + 1e-10),
                      derivation="q=.5*p+.5*g implies p/q<=2 on target support")
    return result


def _selection(rows):
    result = {}
    for row in rows:
        seed = row.get("seed")
        if type(seed) is not int or seed not in range(8) or seed in result:
            raise ValueError("reused cell must have one row for each integer seed0..7")
        result[seed] = row
    if set(result) != set(range(8)):
        raise ValueError("reused cell is incomplete")
    return result


def run_study(output, baseline_root, center_root, config=None, resume=False):
    import numpy as np
    import torch
    config = validate_config(frozen_config() if config is None else config)
    output, baseline_root, center_root = (Path(x).resolve() for x in (output, baseline_root, center_root))
    for original in (baseline_root, center_root):
        if output == original or original in output.parents or output in original.parents:
            raise ValueError("output must be separate from both reused evidence trees")
    audit = imported(Path(__file__).with_name("hscs_audit.py"), "factorial_native_audit")
    candidate_module = imported(Path(__file__).with_name("hscs_verified_center_probe.py"), "factorial_center_candidate")
    baseline_file, center_file = baseline_root / "report.json", center_root / "report.json"
    old = json.loads(baseline_file.read_text());verified = json.loads(center_file.read_text())
    if (old["plan"]["problem"] != "N(0,I18), fail iff x0>1" or old["plan"]["budget"] != 256
            or old["plan"]["seeds"] != config["seeds"]):
        raise ValueError("original baseline problem does not match the frozen config")
    if (verified.get("candidate") != candidate_module.NAME or verified["plan"]["variance"] != config["variance"]
            or verified["plan"]["outer_target_fraction"] != 0 or verified["plan"]["budget"] != 256
            or verified["plan"]["seeds"] != config["seeds"]):
        raise ValueError("the completed center-only candidate has different settings")
    off = _selection([r for r in old["rows"] if r.get("variance") == 1e-5 and r.get("target_fraction") == 0])
    on = _selection(verified["rows"])
    root = Path(__file__).resolve().parents[2]
    frozen = old["plan"]["source_sha256"]
    if verified["plan"]["original_source_sha256"] != frozen or any(sha(root/rel) != digest for rel,digest in frozen.items()):
        raise ValueError("production sources do not match both reused cells")
    plan = dict(schema_version=1, config=config, problem=old["plan"]["problem"], truth=old["plan"]["truth"],
                reused_reports={str(baseline_file):sha(baseline_file), str(center_file):sha(center_file)},
                source_sha256=frozen, factorial_source_sha256=sha(__file__),
                reused_math_samples=4096, new_math_sample_cap=4096, xyce_calls=0,
                cell_execution={"off_mix0":"reused", "on_mix0":"reused", "off_mix0.5":"new", "on_mix0.5":"new"},
                half_mixture_effective_exact_target_fraction=.5,
                unchanged="variance, native mixture, initialization, geometry, target, failure predicate, seeds and total budget")
    if output.exists():
        if not resume or json.loads((output/"plan.json").read_text()) != plan:
            raise ValueError("existing output requires --resume and an identical frozen plan")
    else:
        output.mkdir(parents=True);audit.write(output/"plan.json", plan)
    torch.set_num_threads(1)
    rows = []
    for center_check in (False, True):
        source_rows = on if center_check else off
        label = "on_mix0" if center_check else "off_mix0"
        for seed in range(8):
            original = source_rows[seed]
            source_summary = Path(original["directory"]) / ("candidate_summary.json" if center_check else "summary.json")
            snapshot = output / (label+"_reused_seed{}.json".format(seed))
            if not snapshot.exists():snapshot.write_bytes(source_summary.read_bytes())
            row = dict(cell=label, center_check=center_check, outer_fraction=0., seed=seed, reused=True,
                estimate=original["candidate_estimate"] if center_check else original["estimate"],
                formal=original["candidate_formal"] if center_check else original["formal"],
                paid=original["total_submitted"] if center_check else original["submitted"],
                verification_samples=original["verification_samples"] if center_check else 0,
                independent_replay_passed=bool(original["independent_replay"]["passed"]),
                source_summary=str(source_summary), source_summary_sha256=sha(source_summary),
                records=original["directory"], newly_charged_samples=0)
            if row["paid"] != 256 or row["estimate"] is None or not row["independent_replay_passed"]:
                raise ValueError("reused run lacks a complete verified result")
            rows.append(row)
            audit.event(output,"cell_reused",cell=label,seed=seed,source_summary_sha256=row["source_summary_sha256"])
    native_module = importlib.import_module("yield_estimation.model_lib.HSCS")
    native = native_module.HSCS
    for center_check in (False, True):
        label = "on_mix0.5" if center_check else "off_mix0.5"
        cell = output/label;cell.mkdir(exist_ok=True)
        for seed in range(8):
            directory=cell/("seed{}".format(seed))
            audit.event(output,"new_run_start",cell=label,seed=seed)
            if (directory/"factorial_summary.json").exists():
                row=json.loads((directory/"factorial_summary.json").read_text())
            else:
                if center_check:
                    instances=[];candidate=candidate_module.make_verified_class(native,instances)
                    summary=candidate_module.call_auditor_with_candidate(audit,candidate,directory,1e-5,.5,seed,256)
                    decisions=instances[0].center_verification_records
                    audit.write(directory/"center_verification.json",decisions)
                else:
                    summary=audit.one_run(directory,1e-5,.5,seed,256)
                replay=audit.replay(directory)
                bound=weight_bound(directory);audit.write(directory/"weight_bound.json",bound)
                base_directory=Path(off[seed]["directory"])
                controls={name:json.loads((directory/name).read_text())==json.loads((base_directory/name).read_text())
                          for name in ("initialization.json","geometry.json","clusters.json")}
                if not all(controls.values()):raise RuntimeError("initialization or geometry changed before the two controlled factors")
                verification=summary["phase_samples"].get("center_verification",0)
                expected_formal=off[seed]["formal"]-int(center_check)
                if (summary["submitted"] != 256 or summary["formal"] != expected_formal
                        or verification != int(center_check)):
                    raise RuntimeError("fixed budget or paid verification denominator differs from plan")
                row=dict(cell=label,center_check=center_check,outer_fraction=.5,seed=seed,reused=False,
                         estimate=summary["estimate"],formal=summary["formal"],paid=summary["submitted"],
                         verification_samples=verification,newly_charged_samples=summary["submitted"],
                         independent_replay_passed=replay["passed"],weight_bound=bound,
                         frozen_initialization_geometry=controls,phase_samples=summary["phase_samples"],records=str(directory))
                audit.write(directory/"factorial_summary.json",row)
            rows.append(row)
            audit.write(output/"checkpoint.json",dict(completed_rows=len(rows),planned_rows=32,
                        newly_charged_samples=sum(r["newly_charged_samples"] for r in rows),latest=row))
            audit.event(output,"new_run_complete",cell=label,seed=seed,estimate=row["estimate"],
                        paid=row["paid"],formal=row["formal"],max_weight=row["weight_bound"]["maximum_weight"])
    cells=[]
    for label in ("off_mix0","on_mix0","off_mix0.5","on_mix0.5"):
        selected=[r for r in rows if r["cell"]==label]
        values=np.asarray([r["estimate"] for r in selected],dtype=float)
        if not np.isfinite(values).all():raise RuntimeError("no-estimate or nonfinite run must be inspected before aggregate scoring")
        cells.append(dict(cell=label,runs=8,mean=float(np.mean(values)),median=float(np.median(values)),
                          mae=float(np.mean(np.abs(values-plan["truth"]))),
                          standard_deviation=float(np.std(values,ddof=1)),
                          formal_samples=sum(r["formal"] for r in selected),paid_samples=sum(r["paid"] for r in selected),
                          verification_samples=sum(r["verification_samples"] for r in selected),
                          newly_charged_samples=sum(r["newly_charged_samples"] for r in selected),
                          zero_estimate_seeds=[r["seed"] for r in selected if r["estimate"]==0]))
    result=dict(schema_version=1,kind="hscs_bounded_factorial_math",ranking_eligible=False,plan=plan,cells=cells,rows=rows,
                newly_charged_samples=sum(r["newly_charged_samples"] for r in rows),
                all_density_replays_passed=all(r["independent_replay_passed"] for r in rows),
                half_mixture_weight_bound_passed=all(r["weight_bound"]["passed"] for r in rows if not r["reused"]),
                production_source_unchanged=all(sha(root/rel)==digest for rel,digest in frozen.items()),
                reused_reports_unchanged=all(sha(path)==digest for path,digest in plan["reused_reports"].items()))
    if result["newly_charged_samples"]!=4096:raise RuntimeError("new mathematical cost differs from frozen cap")
    audit.write(output/"report.json",result)
    with (output/"cells.csv").open("w",newline="",encoding="utf-8") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(cells[0]));writer.writeheader();writer.writerows(cells)
    feedback=dict(schema_version=1,kind="hscs_factorial_feedback",overall="findings",ranking_eligible=False,
        checks=[dict(id="cost.bound",status="pass",summary="只新增两个半目标混合单元，4096次数学响应。",expected=4096,observed=result["newly_charged_samples"],evidence=["report.json"],next_action=None),
                dict(id="density.replay",status="pass" if result["all_density_replays_passed"] else "fail",summary="各组密度独立复算记录已核对。",observed=result["all_density_replays_passed"],expected=True,evidence=["report.json"],next_action=None),
                dict(id="mixture.weight_bound",status="pass" if result["half_mixture_weight_bound_passed"] else "fail",summary="外层50%目标混合的正式样本满足权重不超过2。",observed=max(r["weight_bound"]["maximum_weight"] for r in rows if not r["reused"]),expected=2.,evidence=["report.json"],next_action=None)],
        scope="known_answer_mathematical_factorial_not_physical_circuit_validation")
    audit.write(output/"feedback.json",feedback)
    audit.event(output,"factorial_complete",new_math_calls=4096,xyce_calls=0)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-root",type=Path,required=True)
    parser.add_argument("--center-root",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--config",type=Path)
    parser.add_argument("--resume",action="store_true")
    args=parser.parse_args()
    config=validate_config(json.loads(args.config.read_text())) if args.config else None
    report=run_study(args.output,args.baseline_root,args.center_root,config,args.resume)
    print(json.dumps(dict(cells=report["cells"],new_math_calls=report["newly_charged_samples"],
                         half_mixture_weight_bound_passed=report["half_mixture_weight_bound_passed"]),ensure_ascii=False))


if __name__=="__main__":main()

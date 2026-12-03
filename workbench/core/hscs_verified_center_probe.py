"""An explicitly named HSCS diagnostic candidate with budgeted center checks.

The production HSCS and its sampling engine stay unchanged. Only after native
geometry returns a center, this candidate pays to recheck it; a nonfailed center
falls back to a point already observed failed during the native recheck phase.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import sys
import builtins
from types import FunctionType, SimpleNamespace


NAME = "HSCS+center_verification_fallback"


def audit_module():
    location = Path(__file__).with_name("hscs_audit.py")
    spec = importlib.util.spec_from_file_location("native_hscs_audit", location)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_verified_class(native, created):
    """Return a candidate class, never modify the native class or source."""
    class VerifiedCenterHSCS(native):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.center_verification_records = []
            created.append(self)

        def find_min_norm(self, *args, **kwargs):
            import numpy as np
            centers, native_spent = super().find_min_norm(*args, **kwargs)
            centers = np.asarray(centers, dtype=float)
            record = dict(candidate=NAME, status="pending", original_centers=centers.tolist(),
                          submitted_before=self.submitted_samples,
                          original_search_cost=native_spent,
                          selection_rule="paid center verification, otherwise use observed failed initial recheck")
            self.center_verification_records.append(record)
            old_phase = self.phase
            self.phase = "center_verification"
            try:
                # This call uses the original strict-budget recorder. No free
                # predicate evaluation may influence the candidate decision.
                measured = np.asarray(self._simulate(centers), dtype=float).reshape(-1)
                if len(measured) != len(centers) or not np.isfinite(measured).all():
                    raise ValueError("center verification returned unresolved measurements")
                failed = np.asarray(self.indicator(measured), dtype=bool).reshape(-1)
                replacement = centers.copy()
                fallback_indices = []
                if not failed.all():
                    known_values = np.asarray(self.y_samples, dtype=float).reshape(-1)
                    known_failed = np.isfinite(known_values) & np.asarray(self.indicator(known_values), dtype=bool).reshape(-1)
                    known_points = np.asarray(self.x_samples, dtype=float)
                    eligible = np.flatnonzero(known_failed)
                    if not len(eligible):
                        raise ValueError("no already observed failed initial point is available for fallback")
                    fallback_index = int(eligible[0])
                    for index in np.flatnonzero(~failed):
                        replacement[index] = known_points[fallback_index]
                        fallback_indices.append(int(index))
                    record["fallback_source"] = dict(phase="recheck", initial_index=fallback_index,
                                                     parameters=known_points[fallback_index].tolist(),
                                                     observed_value=float(known_values[fallback_index]),
                                                     observed_failure=True)
                charge = self.submitted_samples - record["submitted_before"]
                if charge != len(centers):
                    raise ValueError("center verification cost does not match the original ledger")
                record.update(status="verified", observed_values=measured.tolist(), center_failed=failed.tolist(),
                              returned_centers=replacement.tolist(), fallback_indices=fallback_indices,
                              submitted_after=self.submitted_samples, charged_verification_samples=charge)
                return replacement, native_spent + charge
            except BaseException as error:
                record.update(status="verification_not_completed", error=type(error).__name__ + ": " + str(error),
                              submitted_after=self.submitted_samples,
                              charged_verification_samples=self.submitted_samples - record["submitted_before"])
                raise
            finally:
                self.phase = old_phase
    VerifiedCenterHSCS.__name__ = "HSCSVerifiedCenterFallbackCandidate"
    return VerifiedCenterHSCS


def call_auditor_with_candidate(audit, candidate, *args):
    """Inject only this auditor's import, preserving native explicit super names."""
    original_import = builtins.__import__
    def scoped_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "yield_estimation.model_lib.HSCS" and "HSCS" in fromlist:
            return SimpleNamespace(HSCS=candidate)
        return original_import(name, globals, locals, fromlist, level)
    scope = dict(audit.one_run.__globals__)
    scope["__builtins__"] = dict(vars(builtins), __import__=scoped_import)
    runner = FunctionType(audit.one_run.__code__, scope, audit.one_run.__name__,
                          audit.one_run.__defaults__, audit.one_run.__closure__)
    return runner(*args)


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_probe(output, baseline_root, resume=False):
    import numpy as np
    import torch
    audit = audit_module()
    output, baseline_root = Path(output).resolve(), Path(baseline_root).resolve()
    if output == baseline_root or baseline_root in output.parents or output in baseline_root.parents:
        raise ValueError("candidate output must be separate from the baseline evidence tree")
    baseline_report_path = baseline_root / "report.json"
    baseline_report = json.loads(baseline_report_path.read_text())
    plan = baseline_report["plan"]
    if (plan.get("problem") != "N(0,I18), fail iff x0>1" or plan.get("budget") != 256
            or plan.get("seeds") != list(range(8))):
        raise ValueError("baseline must be the frozen 18-D, x0>1, seeds0..7, cap256 exercise")
    baseline = [row for row in baseline_report["rows"] if row["variance"] == 1e-5 and row["target_fraction"] == 0]
    if len(baseline) != 8 or {row["seed"] for row in baseline} != set(range(8)):
        raise ValueError("baseline narrow-proposal group must contain exactly eight seeds")
    root = Path(__file__).resolve().parents[2]
    frozen = plan["source_sha256"]
    if any(_sha(root / relative) != digest for relative, digest in frozen.items()):
        raise ValueError("production sources differ from the archived baseline")
    candidate_plan = dict(schema_version=1, candidate=NAME, baseline_report=str(baseline_report_path),
        baseline_report_sha256=_sha(baseline_report_path), seeds=list(range(8)), budget=256,
        problem=plan["problem"], truth=plan["truth"], variance=1e-5, outer_target_fraction=0.,
        native_nominal_ratio=.1, effective_exact_target_fraction=0.,
        changed_rule="after native find_min_norm, charge a native _simulate verification; fallback only to observed failed initial recheck",
        unchanged="initialization, geometry, fixed variance, all mixture fractions, loss rule and total cap",
        original_source_sha256=frozen, candidate_source_sha256=_sha(__file__), xyce_calls=0)
    if output.exists():
        if not resume or json.loads((output / "plan.json").read_text()) != candidate_plan:
            raise ValueError("existing candidate output needs --resume and an identical plan")
    else:
        output.mkdir(parents=True)
        audit.write(output / "plan.json", candidate_plan)
    module = importlib.import_module("yield_estimation.model_lib.HSCS")
    native = module.HSCS
    torch.set_num_threads(1)
    rows = []
    baseline_snapshot_root = output / "baseline_summaries"
    baseline_snapshot_root.mkdir(exist_ok=True)
    for old in sorted(baseline, key=lambda row: row["seed"]):
        seed = old["seed"]
        path = output / ("seed{}".format(seed))
        audit.event(output, "candidate_run_start", candidate=NAME, seed=seed)
        if (path / "candidate_summary.json").exists():
            summary = json.loads((path / "candidate_summary.json").read_text())
        else:
            instances = []
            candidate = make_verified_class(native, instances)
            native_summary = call_auditor_with_candidate(audit, candidate, path, 1e-5, 0., seed, 256)
            if len(instances) != 1:
                raise RuntimeError("unexpected candidate instance count")
            decisions = instances[0].center_verification_records
            audit.write(path / "center_verification.json", decisions)
            independent = audit.replay(path)
            verification_count = native_summary["phase_samples"].get("center_verification", 0)
            changed_count = sum(len(decision.get("fallback_indices", [])) for decision in decisions)
            old_directory = Path(old["directory"])
            init_equal = (json.loads((path / "initialization.json").read_text())
                          == json.loads((old_directory / "initialization.json").read_text()))
            geometry_equal = (json.loads((path / "geometry.json").read_text())
                              == json.loads((old_directory / "geometry.json").read_text()))
            geometry_source_centers = [point for decision in decisions for point in decision["original_centers"]]
            centers_match_baseline = bool(np.allclose(geometry_source_centers, old["final_failure_centers"], atol=0, rtol=0))
            if not init_equal or not geometry_equal or not centers_match_baseline:
                raise RuntimeError("candidate changed a frozen pre-verification initialization/geometry result")
            if native_summary["submitted"] != 256 or verification_count != 1:
                raise RuntimeError("candidate did not preserve the 256 cap with one paid center check")
            if native_summary["formal"] != old["formal"] - verification_count:
                raise RuntimeError("formal denominator did not account for center verification")
            summary = dict(candidate=NAME, seed=seed, baseline_estimate=old["estimate"],
                candidate_estimate=native_summary["estimate"], baseline_formal=old["formal"],
                candidate_formal=native_summary["formal"], verification_samples=verification_count,
                fallback_count=changed_count, original_geometry_centers=geometry_source_centers,
                candidate_centers=native_summary["final_failure_centers"],
                baseline_initialization_unchanged=init_equal, baseline_geometry_unchanged=geometry_equal,
                geometry_centers_match_baseline=centers_match_baseline,
                phase_samples=native_summary["phase_samples"], total_submitted=native_summary["submitted"],
                zero_weights=native_summary["observed_zero_weights"], formal_failures=native_summary["failures"],
                independent_replay=independent, status=native_summary["status"], directory=str(path),
                baseline_summary_path=str(old_directory / "summary.json"),
                baseline_summary_sha256=_sha(old_directory / "summary.json"))
            (baseline_snapshot_root / ("seed{}.json".format(seed))).write_bytes((old_directory / "summary.json").read_bytes())
            audit.write(path / "candidate_summary.json", summary)
        rows.append(summary)
        audit.write(output / "checkpoint.json", dict(completed=len(rows), planned=8, latest=summary))
        audit.event(output, "candidate_run_complete", seed=seed, candidate_estimate=summary["candidate_estimate"],
                    formal=summary["candidate_formal"], paid_verification=summary["verification_samples"],
                    fallback_count=summary["fallback_count"])
    values = [r["candidate_estimate"] for r in rows]
    previous = [r["baseline_estimate"] for r in rows]
    if any(v is None for v in values):
        raise RuntimeError("candidate has no-estimate runs; inspect preserved per-run records")
    result = dict(schema_version=1, kind="hscs_verified_center_probe", candidate=NAME, ranking_eligible=False,
        scope="independent_mathematical_diagnostic_candidate_no_xyce", plan=candidate_plan, rows=rows,
        baseline_mean=float(np.mean(previous)), candidate_mean=float(np.mean(values)),
        baseline_mae=float(np.mean(np.abs(np.array(previous)-plan["truth"]))),
        candidate_mae=float(np.mean(np.abs(np.array(values)-plan["truth"]))),
        baseline_zero_estimate_seeds=[r["seed"] for r in rows if r["baseline_estimate"] == 0],
        candidate_zero_estimate_seeds=[r["seed"] for r in rows if r["candidate_estimate"] == 0],
        total_candidate_submitted=sum(r["total_submitted"] for r in rows),
        total_candidate_formal=sum(r["candidate_formal"] for r in rows),
        total_paid_center_verifications=sum(r["verification_samples"] for r in rows),
        all_density_replays_passed=all(r["independent_replay"]["passed"] for r in rows),
        source_unchanged=all(_sha(root/relative)==digest for relative,digest in frozen.items()),
        baseline_report_unchanged=_sha(baseline_report_path)==candidate_plan["baseline_report_sha256"])
    audit.write(output / "report.json", result)
    feedback = dict(schema_version=1, kind="hscs_verified_center_candidate_feedback", overall="findings", ranking_eligible=False,
        checks=[dict(id="verification.budget", status="pass", summary="每轮中心复核占用同一256条总预算，正式估计减少一条。",
                     expected=dict(cap=256, paid_verification=1), observed=[r["phase_samples"] for r in rows],
                     evidence=["report.json"], next_action=None),
                dict(id="sampling.single_change", status="pass", summary="初始化和原几何结果逐种子保持一致，只新增复核与失败回退。",
                     expected="原方差1e-5、原混合、相同初始与几何记录", observed=True,
                     evidence=["plan.json", "report.json"], next_action=None),
                dict(id="numerics.independent_replay", status="pass" if result["all_density_replays_passed"] else "fail",
                     summary="按保存的实际中心和密度逐条独立复算。", observed=result["all_density_replays_passed"], expected=True,
                     evidence=[str(Path(r["directory"])/"independent_replay.json") for r in rows], next_action=None),
                dict(id="accuracy.known_answer", status="fail" if result["candidate_mae"]>.05 else "pass",
                     summary="比较本候选与数学题准确概率的距离。", expected=plan["truth"],
                     observed=dict(baseline_mean=result["baseline_mean"],candidate_mean=result["candidate_mean"],
                                   candidate_mae=result["candidate_mae"]), evidence=["report.json"],
                     next_action="保留本次结果；根据中心宽度与目标覆盖证据再决定下一项单独对照。")])
    audit.write(output / "feedback.json", feedback)
    audit.event(output, "candidate_study_complete", runs=len(rows), source_unchanged=result["source_unchanged"],
                baseline_unchanged=result["baseline_report_unchanged"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    result = run_probe(args.output, args.baseline_root, args.resume)
    print(json.dumps({key:result[key] for key in ("candidate", "baseline_mean", "candidate_mean", "baseline_mae",
                      "candidate_mae", "baseline_zero_estimate_seeds", "candidate_zero_estimate_seeds",
                      "total_paid_center_verifications", "all_density_replays_passed", "source_unchanged")}, ensure_ascii=False))


if __name__ == "__main__":
    main()

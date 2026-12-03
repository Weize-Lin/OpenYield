"""Run a checked analytic experiment through an existing unified backend.

This module owns request validation and feedback only. The algorithm and budget
ledger remain in the selected backend checkout. Python 3.9 compatible.
"""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import signal
from statistics import NormalDist
import subprocess
import sys
import time
import traceback


ALGORITHMS = ("MC", "MNIS", "AIS", "ACS", "HSCS", "EFIAL", "FUSIS", "OPT", "BIBD")
COMMON_PARAMS = {"batch_size", "pilot_fraction", "defensive_ratio", "proposal_scale",
                 "max_components", "is_batch_size", "initial_failed_data_num"}
EXTRA_PARAMS = {"ACS": {"mode"}, "FUSIS": {"surrogate_backend"}, "OPT": {"flow_backend"}}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def read_json(path):
    def invalid_constant(value):
        raise ValueError("JSON contains a nonfinite number: " + value)
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=invalid_constant)


def finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def positive_integer(value, label, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError("{} must be an integer from 1 to {}".format(label, maximum))
    return value


def validate_request(value):
    required = {"schema_version", "backend", "algorithm", "budget", "seed", "model", "algo_params"}
    optional = {"timeout_seconds", "backend_commit"}
    if not isinstance(value, dict) or not required <= set(value) or set(value) - required - optional:
        raise ValueError("Request must contain {} and only optional {}".format(sorted(required), sorted(optional)))
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("schema_version must be integer 1")
    if value["backend"] != "analytic":
        raise ValueError("This command supports backend=analytic; use the existing circuit runner for Xyce")
    if value["algorithm"] not in ALGORITHMS:
        raise ValueError("algorithm must be one of " + ", ".join(ALGORITHMS))
    if value["algorithm"] == "BIBD":
        raise ValueError("BIBD needs a multi-condition request; this unit supports one analytic condition")
    positive_integer(value["budget"], "budget", 100000)
    if type(value["seed"]) is not int or not 0 <= value["seed"] < 2**32:
        raise ValueError("seed must be an integer from 0 to 4294967295")
    model = value["model"]
    if (not isinstance(model, dict) or set(model) != {"kind", "dimension", "threshold", "failure_direction"}
            or model["kind"] != "standard_normal_first_coordinate"):
        raise ValueError("model needs kind=standard_normal_first_coordinate, dimension, threshold and failure_direction")
    positive_integer(model["dimension"], "model.dimension", 576)
    if not finite_number(model["threshold"]):
        raise ValueError("model.threshold must be a finite number in standardized units")
    if model["failure_direction"] not in ("greater", "less"):
        raise ValueError("model.failure_direction must be greater or less")
    params = value["algo_params"]
    if not isinstance(params, dict) or set(params) - COMMON_PARAMS - EXTRA_PARAMS.get(value["algorithm"], set()):
        raise ValueError("Unknown or unsupported algo_params field")
    for key, number in params.items():
        if key in {"batch_size", "max_components", "is_batch_size", "initial_failed_data_num"}:
            positive_integer(number, "algo_params." + key, 100000)
        elif key in {"pilot_fraction", "defensive_ratio"}:
            if not finite_number(number) or not 0 <= number < 1:
                raise ValueError("algo_params.{} must be in [0, 1)".format(key))
        elif key == "proposal_scale":
            if not finite_number(number) or not 0 < number <= 100:
                raise ValueError("algo_params.proposal_scale must be in (0, 100]")
        elif key == "mode" and number not in ("original", "improved"):
            raise ValueError("ACS mode must be original or improved")
        elif key == "surrogate_backend" and number not in ("auto", "numpy_rbf", "rbf_svm", "deep_kernel_svm"):
            raise ValueError("Unknown FUSIS surrogate_backend")
        elif key == "flow_backend" and number not in ("auto", "gaussian", "nflows"):
            raise ValueError("Unknown OPT flow_backend")
    timeout = value.get("timeout_seconds", 120)
    if not finite_number(timeout) or not 0 < timeout <= 3600:
        raise ValueError("timeout_seconds must be in (0, 3600]")
    commit = value.get("backend_commit")
    if commit is not None and (not isinstance(commit, str) or len(commit) != 40
                               or any(c not in "0123456789abcdef" for c in commit)):
        raise ValueError("backend_commit must be a full lowercase Git commit")
    result = dict(value, model=dict(model), algo_params=dict(params), timeout_seconds=timeout)
    return result


def check(ident, status, summary, evidence=None, expected=None, observed=None, next_action=None):
    return dict(id=ident, status=status, summary=summary, evidence=evidence or [], expected=expected,
                observed=observed, next_action=next_action)


def _backend_identity(root):
    root = Path(root).resolve()
    if not (root / "yield_estimation/unified/facade.py").is_file():
        raise ValueError("backend-root has no unified YieldEstimator facade")
    revision = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    dirty = bool(subprocess.check_output(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"], text=True).strip())
    return dict(root=str(root), git_revision=revision, tracked_files_modified=dirty)


def _worker(request_path, backend_root, destination):
    """This branch starts in a fresh process, before importing backend modules."""
    sys.path.insert(0, str(Path(backend_root).resolve()))
    import numpy as np
    from yield_estimation import YieldEstimator
    request = validate_request(read_json(request_path))
    model = request["model"]
    estimator = YieldEstimator(
        model=lambda samples: samples[:, 0], algorithm_choice=request["algorithm"],
        basic_params=dict(mean=np.zeros(model["dimension"]), covariance=np.eye(model["dimension"]),
                          threshold=model["threshold"], seed=request["seed"],
                          failure_direction=model["failure_direction"]),
        algo_params=dict(request["algo_params"]),
        spice_params=dict(run_root=Path(destination), operation="analytic", input_space="physical", quiet=True),
    )
    result = estimator.run(max_num=request["budget"])
    return result.to_dict()


def assess_backend(request, directory, result):
    """Check recorded outcomes; never silently promote backend defaults."""
    directory = Path(directory)
    checks = []
    n = result.get("samples_used")
    charged = result.get("charged_calls")
    checks.append(check("budget.charged", "pass" if type(charged) is int and 0 <= charged <= request["budget"] else "fail",
                        "核对实际计费数量与预算上限。", ["backend/result.json"],
                        dict(maximum=request["budget"]), charged, "检查重试和计费记录。"))
    rows, invalid, files, observed_values = 0, 0, [], []
    for path in sorted(directory.glob("sim/**/samples.csv")):
        files.append(str(path.relative_to(directory.parent)))
        with path.open(newline="", encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                rows += 1
                try:
                    valid = row.get("status") == "ok" and math.isfinite(float(row.get("value", "")))
                except (ValueError, TypeError):
                    valid = False
                invalid += not valid
                if valid:
                    observed_values.append(float(row["value"]))
    checks.append(check("samples.recorded_status", "pass" if rows and not invalid else "fail",
                        "逐条检查样本状态与测量是否有效。", files, "至少一条有效样本且没有求解错误",
                        dict(rows=rows, invalid=invalid), "查看对应批次的 status、error 和 backend.log。"))
    valid_n = type(n) is int and 0 < n <= rows
    if request["algorithm"] == "MC":
        valid_n = valid_n and n == rows - invalid
    checks.append(check("estimate.formal_samples", "pass" if valid_n else "fail",
                        "核对正式估计确实使用了有效样本。", ["backend/result.json"],
                        "0 < samples_used <= 记录行数；MC 应与有效行数一致", n,
                        "没有有效样本时保留无估计状态，检查求解器与参数。"))
    if n == 1:
        checks.append(check("estimate.standard_error", "missing_evidence", "单个有效样本无法估计运行方差。",
                            ["backend/result.json"], "至少两个有效贡献", result.get("standard_error"),
                            "增加独立重复，标准误暂记为未知。"))
    probability = result.get("failure_probability")
    usable = valid_n and invalid == 0 and result.get("status") in ("ok", "ok_zero_failure") and finite_number(probability)
    model = request["model"]
    cdf = NormalDist().cdf(model["threshold"])
    truth = 1 - cdf if model["failure_direction"] == "greater" else cdf
    se = result.get("standard_error")
    tolerance = max(.03, 5 * se) if finite_number(se) and n != 1 else None
    within = usable and tolerance is not None and abs(probability - truth) <= tolerance
    checks.append(check("statistics.known_answer", "pass" if within else "missing_evidence" if usable and n == 1 else "fail",
                        "比较数学小题的精确概率与本次估计。", ["backend/result.json"],
                        dict(exact_probability=truth, single_run_tolerance=tolerance),
                        dict(estimate=probability if usable else None,
                             absolute_error=abs(probability-truth) if usable else None),
                        "核对抽样密度和累计公式，再使用更多预先固定的种子检查。"))
    if request["algorithm"] == "MC":
        failed = sum(v > model["threshold"] if model["failure_direction"] == "greater" else v < model["threshold"] for v in observed_values)
        recomputed = failed / len(observed_values) if observed_values else None
        consistent = usable and recomputed is not None and math.isclose(probability, recomputed, rel_tol=1e-12, abs_tol=1e-14)
        checks.append(check("statistics.mc_replay", "pass" if consistent else "fail",
                            "从逐条保存测量重新判定并复算 MC 比例。", files,
                            dict(estimate=recomputed, valid_rows=len(observed_values), failure_count=failed),
                            probability, "核对标签、分母和汇总计算。"))
    checks.append(check("budget.recorded_cost", "pass" if type(charged) is int and charged >= rows else "fail",
                        "核对已记录样本都有相应预算计费。", files,
                        dict(minimum_charged=rows), charged, "检查计费账本与逐批返回记录。"))
    if request["algorithm"] != "MC":
        checks.append(check("evidence.importance_density", "missing_evidence",
                            "统一层当前样本表没有逐条提议密度，权重尚不能独立重算。", files,
                            "每条正式样本生成时的分布、log_p、log_q 与贡献", None,
                            "补存逐批提议分布及逐条密度，在原始结果之外独立复算。"))
    checks.append(check("evidence.physical", "not_applicable", "本次运行数学函数，没有执行电路或波形验收。",
                        ["request.json"], "analytic backend", request["backend"], None))
    return checks, dict(failure_probability=probability if usable else None,
                        standard_error=se if usable and n != 1 else None,
                        exact_probability=truth, samples_used=n, recorded_rows=rows,
                        invalid_recorded_rows=invalid, charged_calls=charged,
                        assurance="analytic_single_run_only")


def _overall(checks):
    if any(c["status"] == "fail" for c in checks):
        return "fail"
    if any(c["status"] in ("missing_evidence", "unsupported") for c in checks):
        return "evidence_incomplete"
    return "pass"


def _render(report):
    lines = ["# 评测单元反馈", "", "- 总体状态：" + report["overall"],
             "- 检查类型：数学小题，未执行电路仿真。", "- 通用排名：未启用。", ""]
    for item in report["checks"]:
        lines.extend(["## " + item["id"], "", "状态：" + item["status"], "", item["summary"], ""])
        if item.get("observed") is not None:
            lines.extend(["实际记录：`" + json.dumps(item["observed"], ensure_ascii=False, allow_nan=False) + "`", ""])
        if item.get("next_action") and item["status"] != "pass":
            lines.extend(["下一步：" + item["next_action"], ""])
    return "\n".join(lines)


def run_request(request_path, output, backend_root, python_executable=None):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    report = dict(schema_version=1, kind="openyield_core_run_v1", overall="fail", checks=[], ranking_eligible=False,
                  started_at=utc_now(), request_source=str(Path(request_path).resolve()),
                  checker_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    state = dict(schema_version=1, kind="core_run_state", state="validating", runner_pid=os.getpid(),
                 child_pid=None, started_at=report["started_at"], heartbeat_at=utc_now())
    def event(name, **values):
        state.update(values, state=name, heartbeat_at=utc_now())
        write_json(output / "state.json", state)
        with (output / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(state), ensure_ascii=False, allow_nan=False) + "\n")
    event("validating")
    process = None
    try:
        raw = read_json(request_path)
        write_json(output / "request.received.json", raw)
        request = validate_request(raw)
        write_json(output / "request.json", request)
        report["checks"].append(check("request.contract", "pass", "请求字段和数值范围通过检查。", ["request.json"]))
        identity = _backend_identity(backend_root)
        report["backend_source"] = identity
        if request.get("backend_commit") and request["backend_commit"] != identity["git_revision"]:
            raise ValueError("backend commit does not match the pinned request")
        if identity["tracked_files_modified"]:
            raise ValueError("backend tracked source has local changes; use an unchanged checkout")
        report["checks"].append(check("backend.identity", "pass", "已核对后端提交与源码状态。", observed=identity))
        command = [python_executable or sys.executable, "-B", str(Path(__file__).resolve()), "--worker",
                   "--request", str(output / "request.json"), "--backend-root", str(Path(backend_root).resolve()),
                   "--output", str(output / "backend")]
        write_json(output / "command.json", command)
        with (output / "worker.log").open("w", encoding="utf-8") as stream:
            process = subprocess.Popen(command, cwd=str(Path(backend_root).resolve()), stdout=stream,
                                       stderr=subprocess.STDOUT, start_new_session=(os.name == "posix"))
            (output / "run.pid").write_text(str(process.pid) + "\n")
            event("running", child_pid=process.pid)
            deadline = time.monotonic() + request["timeout_seconds"]
            timed_out = False
            while process.poll() is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                    process.wait()
                    break
                try:
                    process.wait(timeout=min(1., remaining))
                except subprocess.TimeoutExpired:
                    state["heartbeat_at"] = utc_now()
                    write_json(output / "state.json", state)
            code = process.returncode
        report["checks"].append(check("backend.execution", "fail" if timed_out or code else "pass",
                                     "后端运行超时。" if timed_out else "已记录后端退出状态。", ["worker.log", "state.json"],
                                     dict(exit_code=0, maximum_seconds=request["timeout_seconds"]),
                                     dict(exit_code=code, timed_out=timed_out), "查看 worker.log 与后端保存的结果。"))
        error_file = output / "worker-error.json"
        if error_file.exists():
            backend_error = read_json(error_file)
            report["checks"].append(check("backend.exception", "fail", "后端报告了具体执行异常。",
                                         ["worker-error.json", "worker.log"], "算法正常返回结果", backend_error,
                                         "按 error_location 和 message 检查对应算法或依赖。"))
        result_file = output / "backend/result.json"
        if result_file.exists():
            result = read_json(result_file)
            write_json(output / "backend-result.snapshot.json", result)
            checks, metrics = assess_backend(request, output / "backend", result)
            report["checks"].extend(checks)
            report["metrics"] = metrics
        else:
            report["checks"].append(check("backend.result", "missing_evidence", "后端没有产生结果文件。", ["worker.log"],
                                         "backend/result.json", None, "先处理日志中的错误，再在新目录复测。"))
    except KeyboardInterrupt:
        report["checks"].append(check("execution.interrupted", "fail", "运行收到人工中断，保留已经产生的证据。",
                                     ["worker.log"] if (output / "worker.log").exists() else [],
                                     "任务正常结束或明确取消", "KeyboardInterrupt",
                                     "核对后端目录已完成的批次，确认中断原因后使用新目录复测。"))
    except Exception as exc:
        report["checks"].append(check("request_or_execution.error", "fail", "请求或执行准备未能完成。",
                                     ["request.received.json"] if (output / "request.received.json").exists() else [],
                                     "符合版本 1 的请求和可运行的统一后端", type(exc).__name__ + ": " + str(exc),
                                     "按实际报错检查字段、后端路径、依赖与源码提交。"))
    finally:
        if process is not None and process.poll() is None:
            if os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            process.wait()
    report["overall"] = _overall(report["checks"])
    report["finished_at"] = utc_now()
    write_json(output / "feedback.json", report)
    (output / "report.md").write_text(_render(report), encoding="utf-8")
    event("finished", assessment=report["overall"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--backend-root", type=Path, required=True)
    parser.add_argument("--python", dest="python_executable")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        try:
            _worker(args.request, args.backend_root, args.output)
            return 0
        except Exception as exc:
            frames = traceback.extract_tb(exc.__traceback__)
            last = frames[-1] if frames else None
            error = dict(schema_version=1, type=type(exc).__name__, message=str(exc),
                         error_location=dict(file=last.filename, line=last.lineno, function=last.name) if last else None)
            write_json(args.output.parent / "worker-error.json", error)
            traceback.print_exc()
            return 1
    try:
        report = run_request(args.request, args.output, args.backend_root, args.python_executable)
    except FileExistsError:
        print(json.dumps(dict(schema_version=1, kind="openyield_core_run_v1", overall="fail",
                              error="Output exists; choose a new output directory", ranking_eligible=False)))
        return 2
    print(json.dumps(dict(overall=report["overall"], feedback=str(args.output / "feedback.json")), ensure_ascii=False))
    return 1 if report["overall"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())

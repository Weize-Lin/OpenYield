"""Use the existing isolated uploaded-sampler runner without a web server.

The source must implement sample_batch(request). This small acceptance entry
limits the unchanged physical configuration to at most four samples.
"""
import argparse
import ast
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import traceback

ROOT = Path(__file__).resolve().parents[2]
MAX_SOURCE = 48 * 1024
MAX_CONFIG = 256 * 1024


def load(path):
    def invalid(value):
        raise ValueError("nonfinite JSON number: " + value)
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=invalid)


def write(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def item(key, status, summary, observed=None, expected=None, evidence=None, next_action=None):
    return dict(id=key, status=status, summary=summary, observed=observed, expected=expected,
                evidence=evidence or [], next_action=next_action)


def check_source(raw):
    if not 0 < len(raw) <= MAX_SOURCE:
        raise ValueError("source must contain 1 to 49152 bytes")
    source = raw.decode("utf-8")
    tree = ast.parse(source, filename="submitted-algorithm.py")
    compile(tree, "submitted-algorithm.py", "exec")
    if not any(isinstance(node, ast.FunctionDef) and node.name == "sample_batch" for node in tree.body):
        raise ValueError("source must define sample_batch(request) at module level")
    return hashlib.sha256(raw).hexdigest()


def bind_source(raw, digest):
    """Change the method identity only; preserve all physical fields verbatim."""
    if not isinstance(raw, dict):
        raise ValueError("config must be a single evaluation JSON object")
    budget, batch = raw.get("budget"), raw.get("batch_size")
    if type(budget) is not int or not 1 <= budget <= 4:
        raise ValueError("this acceptance unit requires an explicit integer budget from 1 to 4")
    if type(batch) is not int or not 1 <= batch <= budget:
        raise ValueError("batch_size must be an integer from 1 to budget")
    old_context = raw.get("research")
    if old_context is not None:
        if (not isinstance(old_context, dict) or old_context.get("budget_unit") != "xyce_samples"
                or type(old_context.get("max_algorithm_draws")) is not int
                or old_context["max_algorithm_draws"] != budget):
            raise ValueError("existing research limits must explicitly use xyce_samples with matching draw and sample caps")
    result = copy.deepcopy(raw)
    result["research"] = dict(budget_unit="xyce_samples", max_algorithm_draws=budget,
                              estimator=dict(id="upload-cli", algorithm="upload", mode="uploaded", plugin_sha256=digest))
    return result


def _worker(config_path, source_path, output):
    # User source is parsed and executed only by the existing Bubblewrap wrapper.
    sys.path.insert(0, str(ROOT))
    from yield_estimation.evaluation.uploaded import register_source
    from yield_estimation.evaluation.run import normalize_config, evaluation_circuit_options, validate_algorithm_case, run_evaluation
    output = Path(output)
    config = load(config_path)
    digest = check_source(Path(source_path).read_bytes())
    if config["research"]["estimator"]["plugin_sha256"] != digest:
        raise ValueError("source fingerprint differs from the frozen request")
    config = normalize_config(config)
    validate_algorithm_case(evaluation_circuit_options(config), "upload", config)
    write(output / "config.normalized.json", config)
    registry = output / "registry"
    registered = register_source(registry, Path(source_path).read_text(encoding="utf-8"))
    if registered != digest:
        raise ValueError("registered source fingerprint mismatch")
    write(output / "registration.json", dict(schema_version=1, plugin_sha256=digest,
                                             isolation="existing Bubblewrap sampler sandbox", registered=True))
    os.environ["OPENYIELD_PLUGIN_DIR"] = str(registry)
    return run_evaluation(config, output / "run")


def _reject_overlap(source, config, output):
    output = output.resolve()
    for original in (source.resolve(), config.resolve()):
        if output == original or output in original.parents:
            raise ValueError("output must not contain either input")
        parent = original.parent
        if output == parent or parent in output.parents:
            raise ValueError("output must be outside the source and config evidence directories")


def run_upload(source, config_path, output, timeout=120):
    source, config_path, output = Path(source), Path(config_path), Path(output).resolve()
    _reject_overlap(source, config_path, output)
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 600:
        raise ValueError("timeout must be in (0, 600]")
    output.mkdir(parents=True, exist_ok=False)
    checks = []
    report = dict(schema_version=1, kind="uploaded_sampler_core_run", overall="fail", checks=checks,
                  ranking_eligible=False, physical_verification="not_performed_by_this_wrapper",
                  checker_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  started_at=datetime.now(timezone.utc).isoformat())
    process = None
    try:
        if source.stat().st_size > MAX_SOURCE or config_path.stat().st_size > MAX_CONFIG:
            raise ValueError("source or config exceeds its size limit")
        raw_source, raw_config = source.read_bytes(), config_path.read_bytes()
        (output / "submitted-algorithm.py").write_bytes(raw_source)
        (output / "config.original.json").write_bytes(raw_config)
        digest = hashlib.sha256(raw_source).hexdigest()
        write(output / "source.json", dict(plugin_sha256=digest, source_file=str(source.resolve()),
                                          config_sha256=hashlib.sha256(raw_config).hexdigest(),
                                          source_bytes=len(raw_source), algorithm="upload"))
        check_source(raw_source)
        original = load(config_path)
        bound = bind_source(original, digest)
        write(output / "config.bound.json", bound)
        write(output / "contract.json", dict(schema_version=1, entrypoint="sample_batch(request)",
             input="ordered model parameters, means, sigma, count, seed, frozen circuit/failure settings and history",
             output=dict(samples="count rows in the supplied parameter order and raw model units", log_q="one finite natural-log proposal density per row"),
             density_assurance="self_declared_not_yet_independently_replayed",
             fixed_fields="all original config fields except research.estimator method identity"))
        checks.append(item("upload.source", "pass", "源码语法和入口检查通过，原文件已保存。", digest,
                           evidence=["submitted-algorithm.py", "source.json"]))
        command = [sys.executable, "-B", str(Path(__file__).resolve()), "--worker", "--source", str(output / "submitted-algorithm.py"),
                   "--config", str(output / "config.bound.json"), "--output", str(output)]
        write(output / "command.json", command)
        env = dict(os.environ)
        env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
        with (output / "worker.log").open("w", encoding="utf-8") as log:
            process = subprocess.Popen(command, cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT,
                                       start_new_session=os.name == "posix")
            (output / "run.pid").write_text(str(process.pid) + "\n")
            write(output / "state.json", dict(state="running", child_pid=process.pid, schema_version=1))
            timed_out = False
            try:
                code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
                code = process.wait()
        checks.append(item("upload.execution", "pass" if code == 0 and not timed_out else "fail",
                           "已记录隔离注册与仿真执行结果。", dict(exit_code=code, timed_out=timed_out),
                           dict(exit_code=0), ["worker.log"]))
        if (output / "worker-error.json").is_file():
            checks.append(item("upload.worker_error", "fail", "注册或运行阶段报告了错误。", load(output / "worker-error.json"),
                               evidence=["worker-error.json", "worker.log"], next_action="按错误位置核对配置、源码接口或依赖。"))
        summary_path = output / "run/run_summary.json"
        if summary_path.is_file():
            summary = load(summary_path)
            complete = (summary.get("status") == "complete" and summary.get("returned_rows") == bound["budget"]
                        and summary.get("unclassified_samples") == 0)
            checks.append(item("upload.samples", "pass" if complete else "fail", "核对返回样本数和未判定数量。",
                               {k: summary.get(k) for k in ("status", "requested_samples", "returned_rows", "unclassified_samples", "failure_count", "error")},
                               dict(returned_rows=bound["budget"], unclassified_samples=0), ["run/run_summary.json", "run/samples.csv"]))
            report["result"] = {k: summary.get(k) for k in ("pfail_estimate", "log10_pfail", "returned_rows", "failure_count", "wall_seconds", "plugin_sha256")}
            if not complete:
                report["result"]["pfail_estimate"] = None
        else:
            checks.append(item("upload.result", "missing_evidence", "尚未产生仿真结果摘要。", evidence=["worker.log"],
                               next_action="先处理源码或配置错误，再用新输出目录重试。"))
        checks.append(item("upload.density", "missing_evidence", "log_q 来自上传程序自报，本包装器尚未独立复算。",
                           evidence=["contract.json"], next_action="读取逐批 log_p、log_q 和参数，按抽样规则独立检查。"))
    except KeyboardInterrupt:
        checks.append(item("upload.interrupted", "fail", "运行收到中断，保留已产生的文件。"))
    except Exception as exc:
        checks.append(item("upload.request_or_execution", "fail", "源码、配置或启动检查失败。",
                           type(exc).__name__ + ": " + str(exc), next_action="核对明确预算、字段、源码入口与日志。"))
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
    report["overall"] = "fail" if any(c["status"] == "fail" for c in checks) else "evidence_incomplete"
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    write(output / "feedback.json", report)
    write(output / "state.json", dict(schema_version=1, state="finished", assessment=report["overall"]))
    lines = ["# 单文件算法命令行验收", "", "总体状态：" + report["overall"], ""]
    for c in checks:
        lines.extend(["## " + c["id"], "", c["summary"], "", "状态：" + c["status"], ""])
        if c["observed"] is not None:
            lines.extend(["实际记录：`" + json.dumps(c["observed"], ensure_ascii=False) + "`", ""])
        if c["next_action"]:
            lines.extend(["下一步：" + c["next_action"], ""])
    (output / "report.md").write_text("\n".join(lines), encoding="utf-8")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--timeout", type=float, default=120)
    p.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.worker:
        try:
            return _worker(args.config, args.source, args.output)
        except Exception as exc:
            frames = traceback.extract_tb(exc.__traceback__)
            last = frames[-1] if frames else None
            write(args.output / "worker-error.json", dict(type=type(exc).__name__, message=str(exc),
                  location=dict(file=last.filename, line=last.lineno, function=last.name) if last else None))
            traceback.print_exc()
            return 2
    try:
        report = run_upload(args.source, args.config, args.output, args.timeout)
    except (OSError, ValueError) as exc:
        print(json.dumps(dict(schema_version=1, kind="uploaded_sampler_core_run", overall="invalid_request", error=str(exc), ranking_eligible=False), ensure_ascii=False))
        return 2
    print(json.dumps(dict(overall=report["overall"], feedback=str(args.output / "feedback.json")), ensure_ascii=False))
    return 1 if report["overall"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())

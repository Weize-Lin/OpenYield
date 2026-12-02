"""Read-only feedback bridge to an existing saved-circuit verifier.

The selected verifier owns all electrical rules. This module validates the
request, launches that offline CLI and preserves its observations verbatim.
It never imports a testbench, invokes Xyce or changes an original label.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


COMPARISON_STATUS = {
    "支持原判断": "pass", "存在冲突": "fail", "定义不同": "definition_difference",
    "证据不足": "missing_evidence", "不支持": "unsupported",
    "边界无法确定": "boundary_unresolved", "材料齐全但边界无法确定": "boundary_unresolved",
    "程序错误": "error",
}
DEPENDENCIES = ("tools/verify_saved_6t_read.py", "tools/sample_audit.py",
                "tools/check_saved_read_control.py", "tools/verify_saved_operation.py",
                "tools/hold_polyline_geometry.py", "workbench/fusion/sample_verification.py")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _read(path):
    def invalid(value):
        raise ValueError("Non-finite JSON number: " + value)
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), parse_constant=invalid)


def _write(path, payload):
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def _sha(path):
    with Path(path).open("rb") as stream:
        result = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
        return result.hexdigest()


def _json_record(value):
    if isinstance(value, dict):
        return {str(key): _json_record(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_record(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return dict(invalid_number=repr(value))
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return dict(invalid_type=type(value).__name__)


def _overlap(first, second):
    return first == second or first in second.parents or second in first.parents


def _check(ident, status, summary, evidence=None, expected=None, observed=None, next_action=None):
    return dict(id=ident, status=status, summary=summary, evidence=evidence or [],
                expected=expected, observed=observed, next_action=next_action)


def _validate(request):
    allowed = {"schema_version", "verifier_root", "verifier_commit", "run_dir", "manifest", "timeout_seconds"}
    if not isinstance(request, dict) or set(request) - allowed:
        raise ValueError("Request must be an object containing only " + ", ".join(sorted(allowed)))
    if type(request.get("schema_version")) is not int or request["schema_version"] != 1:
        raise ValueError("schema_version must be integer 1")
    if not isinstance(request.get("verifier_root"), str) or not request["verifier_root"].strip():
        raise ValueError("verifier_root must be a nonempty path")
    if bool(request.get("run_dir")) == bool(request.get("manifest")):
        raise ValueError("Specify exactly one of run_dir or manifest")
    key = "run_dir" if request.get("run_dir") else "manifest"
    if not isinstance(request[key], str):
        raise ValueError(key + " must be a path string")
    timeout = request.get("timeout_seconds", 600)
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 3600:
        raise ValueError("timeout_seconds must be a finite number greater than 0 and at most 3600")
    commit = request.get("verifier_commit")
    if commit is not None and (not isinstance(commit, str) or not re.fullmatch(r"[0-9a-fA-F]{7,40}", commit)):
        raise ValueError("verifier_commit must contain 7 to 40 hexadecimal digits")
    return Path(request["verifier_root"]).expanduser().resolve(), key, Path(request[key]).expanduser().resolve(), float(timeout)


def _identity(root):
    revision = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True, stderr=subprocess.STDOUT).strip()
    dirty = bool(subprocess.check_output(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
                                         text=True, stderr=subprocess.STDOUT).strip())
    hashes = {}
    for relative in DEPENDENCIES:
        path = (root / relative).resolve()
        if root not in path.parents:
            raise ValueError("Verifier dependency escapes selected repository: " + relative)
        if not path.is_file():
            raise FileNotFoundError("Missing verifier dependency: " + str(path))
        hashes[relative] = _sha(path)
    return dict(root=str(root), git_revision=revision, tracked_files_modified=dirty, dependency_sha256=hashes)


def _manifest_paths(manifest_path):
    """Read explicit references only; do not synthesize a circuit mapping."""
    value = _read(manifest_path)
    if not isinstance(value, dict) or value.get("schema_version") != 1 or not isinstance(value.get("cases"), list) or not value["cases"]:
        raise ValueError("Manifest requires schema_version=1 and a nonempty cases list")
    root = manifest_path.parent
    paths = []
    for case in value["cases"]:
        if not isinstance(case, dict):
            raise ValueError("Manifest cases must be objects")
        files = case.get("files") or {}
        if not isinstance(files, dict):
            raise ValueError("Manifest case files must be an object")
        fields = list(files.values())
        original = case.get("original") or {}
        if isinstance(original, dict) and original.get("file"):
            fields.append(original["file"])
        threshold_sources = case.get("threshold_sources", [])
        if not isinstance(threshold_sources, list):
            raise ValueError("Manifest threshold_sources must be a list")
        fields.extend(item.get("file") for item in threshold_sources if isinstance(item, dict))
        for name in fields:
            if not isinstance(name, str):
                continue
            path = (root / name).resolve()
            if path != root and root not in path.parents:
                raise ValueError("Evidence path escapes manifest directory: " + name)
            paths.append(path)
    return list(dict.fromkeys(paths))


def _invoke(command, cwd, log_path, timeout):
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    start = time.monotonic()
    with Path(log_path).open("wb") as stream:
        proc = subprocess.Popen(command, cwd=str(cwd), env=env, stdout=stream, stderr=subprocess.STDOUT,
                                start_new_session=os.name != "nt")
        try:
            returncode = proc.wait(timeout=timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            timed_out = True
            if os.name != "nt":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            proc.wait()
            returncode = proc.returncode
    return dict(returncode=returncode, timed_out=timed_out, elapsed_seconds=time.monotonic() - start)


def _missing_from_result(result):
    paths = []
    def visit(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "missing_files" and isinstance(item, list):
                    paths.extend(x for x in item if isinstance(x, str))
                elif key == "detail" and isinstance(item, str):
                    paths.extend(re.findall(r"\[Errno 2\][^\n]*?: ['\"]([^'\"]+)['\"]", item))
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
    visit(result)
    return sorted(set(paths))


def _map_results(payload, report):
    results = payload.get("results")
    if not isinstance(results, list) or not results:
        raise ValueError("Verifier evidence.json has no nonempty results list")
    if payload.get("new_solver_calls") != 0 or type(payload.get("new_solver_calls")) is not int:
        report["checks"].append(_check("verifier.offline", "fail", "原核验没有明确记录零新增求解。",
                                       ["verifier-output/evidence.json"], 0, payload.get("new_solver_calls"),
                                       "核对原核验程序与进程记录。"))
    if payload.get("evidence_unchanged") is not True:
        report["checks"].append(_check("evidence.unchanged", "fail", "原核验未确认输入材料保持不变。",
                                       ["verifier-output/evidence.json"], True, payload.get("evidence_unchanged"),
                                       "保留本次输出并检查源文件变化，不覆盖原材料。"))
    for index, result in enumerate(results):
        if not isinstance(result, dict):
            raise ValueError("Every verifier result must be an object")
        comparison = result.get("comparison")
        status = COMPARISON_STATUS.get(comparison, "unknown")
        ident = str(result.get("id", index))
        original = result.get("original")
        missing = _missing_from_result(result)
        report["missing_files"].extend(missing)
        action = None
        if status != "pass":
            action = ("补取原文件：" + "；".join(missing)) if missing else {
                "fail": "按原核验的问题类别核对输入、条件、测量和电路观察，保留原标签。",
                "definition_difference": "先确认原指标与独立指标的定义，再按各自定义解释数值。",
                "boundary_unresolved": "检查原曲线分辨率及门槛附近的敏感性，保留无法确定状态。",
                "unsupported": "按原核验列出的支持范围选择检查规则。",
                "missing_evidence": "按原 issues 中的文件、节点或条件缺口补取证据，不重新生成历史输入。",
                "error": "查看原核验日志和问题详情，修复检查程序后另建输出重试。",
                "unknown": "保留原比较结论，并为这个结论补充明确映射。",
            }[status]
        report["checks"].append(_check("sample." + ident, status,
            "样本 {}：{}。原标签保存在 observed.original 中。".format(ident, comparison or "原核验未提供结论"),
            ["verifier-output/evidence.json#/results/" + str(index)], "独立证据支持或明确解释原判断",
            result, action))
    report["original_comparison_counts"] = dict(Counter(r.get("comparison", "未提供") for r in results))


def _overall(checks):
    if any(c["status"] in ("fail", "error") for c in checks):
        return "fail"
    if not checks or any(c["status"] not in ("pass", "not_applicable") for c in checks):
        return "evidence_incomplete"
    return "pass"


def _render(report):
    lines = ["# 保存电路材料核验反馈", "", "- 总体状态：" + report["overall"],
             "- 检查程序只读取保存材料，原核验的逐点结论与原标签分开保留。",
             "- 此输出不参加算法排名。", ""]
    if report.get("verifier"):
        lines.extend(["核验源码：`" + report["verifier"]["git_revision"] + "`", ""])
    for item in report["checks"]:
        lines.extend(["## " + item["id"], "", "状态：" + item["status"], "", item["summary"], ""])
        if item.get("evidence"):
            lines.extend(["证据：" + "、".join("`" + x + "`" for x in item["evidence"]), ""])
        if item.get("next_action"):
            lines.extend(["下一步：" + item["next_action"], ""])
    if report.get("missing_files"):
        lines.extend(["## 缺少的原文件", ""] + ["- `" + p + "`" for p in report["missing_files"]] + [""])
    return "\n".join(lines)


def run_saved_check(request, output_dir, python_executable=None):
    """Return a feedback object and save it in a new, disjoint output directory.

    Unsafe/existing output destinations raise before any write. With a safe new
    destination, request, material, tool and process failures all produce feedback.
    """
    output = Path(output_dir).expanduser().resolve()
    if isinstance(request, dict):
        for field in ("run_dir", "manifest"):
            source = request.get(field)
            if isinstance(source, str) and source.strip():
                path = Path(source).expanduser().resolve()
                root = path.parent if field == "manifest" else path
                if _overlap(root, output):
                    raise ValueError("Output must be disjoint from original evidence: " + str(root))
        verifier = request.get("verifier_root")
        if isinstance(verifier, str) and verifier.strip():
            root = Path(verifier).expanduser().resolve()
            if _overlap(root, output):
                raise ValueError("Output must be outside the verifier source repository")
    output.mkdir(parents=True, exist_ok=False)
    report = dict(schema_version=1, kind="openyield_saved_checks_v1", overall="fail", checks=[],
                  ranking_eligible=False, started_at=_now(), source_request=_json_record(request),
                  missing_files=[], execution=None, verifier=None)
    _write(output / "request.json", _json_record(request))
    try:
        root, key, source, timeout = _validate(request)
        if key == "run_dir":
            if not source.is_dir():
                report["missing_files"].append(str(source))
                raise FileNotFoundError("Run directory does not exist: " + str(source))
            attached = source / "saved_read_verification.json"
            paths = _manifest_paths(attached) if attached.is_file() else [source / name for name in ("run_config.json", "run_summary.json", "samples.csv")]
        else:
            if not source.is_file():
                report["missing_files"].append(str(source))
                raise FileNotFoundError("Manifest does not exist: " + str(source))
            paths = [source] + _manifest_paths(source)
        report["missing_files"] = [str(path) for path in paths if not path.is_file()]
        if report["missing_files"]:
            report["checks"].append(_check("evidence.files", "missing_evidence", "明确引用的原文件缺失，未启动核验子进程。",
                ["request.json"], "被引用的原文件存在", report["missing_files"],
                "从原实验来源补取清单中的文件，保留已有输入与标签。"))
        else:
            identity = _identity(root)
            report["verifier"] = identity
            expected_commit = request.get("verifier_commit")
            if expected_commit and not identity["git_revision"].lower().startswith(expected_commit.lower()):
                raise ValueError("Verifier revision does not match verifier_commit")
            if identity["tracked_files_modified"]:
                raise ValueError("Verifier has modified tracked files; freeze its source before checking")
            report["checks"].append(_check("verifier.identity", "pass", "已记录实际核验提交和计算文件内容标记。",
                ["command.json"], expected_commit or "clean selected checkout", identity))
            tool_output = output / "verifier-output"
            command = [python_executable or sys.executable, "-B", str(root / "tools/verify_saved_6t_read.py"),
                       "--" + key.replace("_", "-"), str(source), "--output-dir", str(tool_output)]
            _write(output / "command.json", dict(command=command, cwd=str(root), timeout_seconds=timeout,
                                                  verifier=identity, started_at=_now(), mode="saved_evidence_only"))
            execution = _invoke(command, root, output / "verifier.log", timeout)
            report["execution"] = execution
            _write(output / "process.json", execution)
            if execution["timed_out"]:
                report["checks"].append(_check("verifier.process", "error", "离线核验超过时限，保留已产生的日志和输出。",
                    ["verifier.log", "process.json"], "在时限内结束", execution,
                    "查看停止位置；根据原文件大小调整时限后另建输出，原材料不覆盖。"))
            elif execution["returncode"] != 0:
                report["checks"].append(_check("verifier.process", "error", "原核验子进程报错。",
                    ["verifier.log", "process.json"], 0, execution["returncode"],
                    "查看原日志中的缺文件、格式或依赖错误，再补齐对应材料。"))
                log = (output / "verifier.log").read_text(encoding="utf-8", errors="replace") if (output / "verifier.log").exists() else ""
                report["missing_files"].extend(re.findall(r"\[Errno 2\][^\n]*?: ['\"]([^'\"]+)['\"]", log))
            evidence = tool_output / "evidence.json"
            if evidence.is_file():
                _map_results(_read(evidence), report)
                report["raw_evidence"] = dict(path="verifier-output/evidence.json", sha256=_sha(evidence))
            elif not execution["timed_out"]:
                report["checks"].append(_check("verifier.output", "error", "没有找到原核验的 evidence.json。",
                    ["verifier.log"], "verifier-output/evidence.json", None,
                    "检查原程序输出约定与退出日志，不把空输出写成通过。"))
    except FileNotFoundError as exc:
        report["checks"].append(_check("evidence.input", "missing_evidence", str(exc), ["request.json"],
                                       "原输入与核验工具存在", None, "核对原始目录或补取缺少的文件。"))
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        report["checks"].append(_check("verifier.error", "error", "检查未能完成：" + str(exc), ["request.json"],
                                       "合法配置与可用原核验入口", None, "按错误定位输入、来源或依赖，再使用新输出目录。"))
    report["missing_files"] = sorted(set(report["missing_files"]))
    report["overall"] = _overall(report["checks"])
    report["finished_at"] = _now()
    _write(output / "feedback.json", report)
    (output / "report.md").write_text(_render(report), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, help="Saved-check request JSON")
    parser.add_argument("--verifier-root", type=Path)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--run-dir", type=Path)
    source.add_argument("--manifest", type=Path)
    parser.add_argument("--verifier-commit")
    parser.add_argument("--timeout-seconds", type=float, default=600)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.request:
            if args.verifier_root or args.run_dir or args.manifest or args.verifier_commit:
                raise ValueError("Use --request or direct source arguments, not both")
            try:
                request = _read(args.request)
            except (OSError, ValueError) as exc:
                request = dict(schema_version=1, invalid_request_file=str(args.request), input_error=str(exc))
        else:
            request = dict(schema_version=1, verifier_root=str(args.verifier_root) if args.verifier_root else None,
                           timeout_seconds=args.timeout_seconds)
            if args.run_dir:
                request["run_dir"] = str(args.run_dir)
            if args.manifest:
                request["manifest"] = str(args.manifest)
            if args.verifier_commit:
                request["verifier_commit"] = args.verifier_commit
        report = run_saved_check(request, args.output_dir)
    except (ValueError, OSError, TypeError) as exc:
        print(json.dumps(dict(schema_version=1, kind="openyield_saved_checks_v1", overall="fail",
                              ranking_eligible=False, error=str(exc)), ensure_ascii=False))
        return 1
    print(json.dumps(dict(overall=report["overall"], feedback=str(args.output_dir / "feedback.json")), ensure_ascii=False))
    return 1 if report["overall"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())

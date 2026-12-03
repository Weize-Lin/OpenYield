"""Read-only, bounded observations of evaluation jobs for humans and AI clients."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import time


TERMINAL = {"complete", "completed", "failed", "error", "cancelled", "timeout", "budget_stopped", "stopped"}


def read_json(path):
    try:
        if path.stat().st_size > 4 * 1024 * 1024:
            return None, "file_too_large"
        value = json.loads(path.read_text(encoding="utf-8"),
                           parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
        return value, None
    except (OSError, ValueError, UnicodeError, RecursionError) as error:
        return None, str(error)


def process_identity(pid):
    if pid is None:
        return {"state": "not_observed", "pid": None}
    if type(pid) is not int or pid <= 0:
        raise ValueError("pid must be a positive integer")
    try:
        os.kill(pid, 0)
        record = {"state": "alive", "pid": pid}
        stat = Path("/proc") / str(pid) / "stat"
        if stat.is_file():
            fields = stat.read_text().rsplit(")", 1)[1].split()
            record.update(process_state=fields[0], start_ticks=fields[19])
            if fields[0] == "Z":
                record["state"] = "exited"
        return record
    except ProcessLookupError:
        return {"state": "exited", "pid": pid}
    except PermissionError:
        return {"state": "permission_unknown", "pid": pid}


def observe(root, *, pid=None, stale_seconds=120, max_files=2500, now=None):
    """Inspect saved evidence, never modify jobs or decide physical correctness."""
    root = Path(root).resolve()
    if type(max_files) is not int or max_files < 1:
        raise ValueError("max_files must be positive")
    if type(stale_seconds) not in (int, float) or not math.isfinite(stale_seconds) or stale_seconds <= 0:
        raise ValueError("stale_seconds must be positive and finite")
    timestamp = time.time() if now is None else now
    if not root.is_dir():
        raise ValueError("run directory does not exist: " + str(root))
    proc = process_identity(pid)
    files, latest, latest_heartbeat, examined, truncated = [], None, None, 0, False
    control_files = {"state.json", "events.jsonl", "run.pid", "pid.json", "heartbeat.json", "ai_context.json", "observations.jsonl"}
    stack = [root]
    # os.scandir avoids following links and limits traversal of shared result trees.
    while stack and not truncated:
        directory = stack.pop()
        with os.scandir(directory) as iterator:
            entries = list(__import__("itertools").islice(iterator, max_files - examined + 1))
        for entry in entries:
            examined += 1
            if examined > max_files:
                truncated = True
                break
            if entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                stack.append(Path(entry.path))
            elif entry.is_file(follow_symlinks=False):
                stat = entry.stat(follow_symlinks=False)
                if entry.name in control_files:
                    latest_heartbeat = max(latest_heartbeat or stat.st_mtime, stat.st_mtime)
                else:
                    latest = max(latest or stat.st_mtime, stat.st_mtime)
                files.append((Path(entry.path), stat.st_size, stat.st_mtime))
    age = max(0., timestamp - latest) if latest is not None else None
    statuses, errors, estimates, pending = [], [], [], []
    names = {"run_summary.json", "result.json", "feedback.json", "execution.json", "state.json", "experiment_summary.json"}
    for path, size, mtime in files:
        if path.name not in names:
            continue
        obj, err = read_json(path)
        relative = path.relative_to(root).as_posix()
        if err:
            pending.append({"file": relative, "reason": err})
            continue
        if not isinstance(obj, dict):
            pending.append({"file": relative, "reason": "expected JSON object"})
            continue
        state = obj.get("status", obj.get("state", obj.get("overall")))
        if state is not None and not isinstance(state, str):
            pending.append({"file": relative, "reason": "status must be a string"})
            continue
        statuses.append({"file": relative, "state": state})
        for field in ("error", "detail"):
            if obj.get(field):
                errors.append({"file": relative, "field": field, "value": str(obj[field])[:2000]})
        if obj.get("pfail_estimate") is not None:
            estimates.append({"file": relative, "value": obj["pfail_estimate"], "physical_verification": "not_inferred"})
    # Root completion is authoritative; nested completion alone cannot close a suite.
    root_states = [s["state"] for s in statuses if "/" not in s["file"]]
    has_failure = any(s in {"failed", "error", "timeout", "fail", "invalid_request", "execution_error"} for s in root_states)
    completed = any(s in {"complete", "completed", "pass", "budget_stopped", "stopped", "finished"} for s in root_states)
    if has_failure:
        state = "reported_failure"
    elif completed and proc["state"] != "alive":
        state = "reported_finished"
    elif proc["state"] == "exited":
        state = "process_exited_without_root_completion"
    elif age is None:
        state = "waiting_for_evidence"
    elif age > stale_seconds:
        state = "no_recent_output"
    elif proc["state"] == "alive":
        state = "process_alive_recent_output"
    else:
        state = "recent_output_process_unknown"
    suggestions = {
        "reported_failure": "读取错误记录和最后一批日志，定位发生异常的步骤。",
        "reported_finished": "核对结果、实际样本数和独立检查报告。",
        "process_exited_without_root_completion": "进程已经退出，但整场完成记录缺失；核对取消、超时和错误日志。",
        "waiting_for_evidence": "尚未观察到输出；核对任务目录、启动时间和实际进程。",
        "no_recent_output": "在观察窗口内没有新文件变化；结合求解耗时与进程状态检查。",
        "process_alive_recent_output": "进程存活且近期有输出，继续读取逐批记录及检查结果。",
        "recent_output_process_unknown": "近期有文件变化，尚未绑定进程；补充实际进程编号。",
    }
    return dict(schema_version=1, kind="run_observation", observed_at=datetime.fromtimestamp(timestamp, timezone.utc).isoformat(),
                run_root=str(root), overall=state, process=proc, seconds_since_output=age,
                seconds_since_heartbeat=max(0., timestamp - latest_heartbeat) if latest_heartbeat is not None else None,
                inspected_entries=examined, scan_truncated=truncated, statuses=statuses,
                reported_errors=errors, estimates=estimates, incomplete_json=pending,
                physical_verification="not_performed_by_monitor", ranking_eligible=False,
                next_action=suggestions[state])


def atomic_json(path, value):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def watch(root, output, *, pid=None, duration=0, interval=2, stale_seconds=120):
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in (duration, interval)) or duration < 0 or interval <= 0:
        raise ValueError("duration must be nonnegative; interval must be positive and finite")
    root, output = Path(root).resolve(), Path(output).resolve()
    if output == root or root in output.parents or output in root.parents:
        raise ValueError("observer output must be separate from the evidence tree")
    output.mkdir(parents=True, exist_ok=False)
    started, previous, identity = time.monotonic(), None, None
    with (output / "observations.jsonl").open("w", encoding="utf-8") as log:
        while True:
            report = observe(root, pid=pid, stale_seconds=stale_seconds)
            current_id = report["process"].get("start_ticks")
            if identity is None:
                identity = current_id
            elif current_id is not None and current_id != identity:
                report.update(overall="pid_reused", next_action="进程编号已指向另一进程，重新绑定原任务进程。")
            report["transition"] = report["overall"] != previous
            previous = report["overall"]
            log.write(json.dumps(report, ensure_ascii=False, allow_nan=False) + "\n")
            log.flush()
            atomic_json(output / "ai_context.json", report)
            if report["transition"]:
                print(report["overall"], report["next_action"], flush=True)
            if time.monotonic() - started >= duration:
                break
            time.sleep(min(interval, max(0, duration - (time.monotonic() - started))))
    (output / "report.md").write_text("# 运行观察\n\n" + report["next_action"] +
            "\n\n状态：`" + report["overall"] + "`。检查器只读取进程与保存记录，电路判定见对应核验报告。\n", encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--pid", type=int)
    parser.add_argument("--duration", type=float, default=0)
    parser.add_argument("--interval", type=float, default=2)
    parser.add_argument("--stale-seconds", type=float, default=120)
    args = parser.parse_args(argv)
    existed = args.output_dir.exists()
    try:
        watch(args.run_dir, args.output_dir, pid=args.pid, duration=args.duration,
              interval=args.interval, stale_seconds=args.stale_seconds)
    except (OSError, ValueError) as error:
        failure = dict(schema_version=1, kind="run_observation", overall="observation_error",
                       error=str(error), ranking_eligible=False,
                       next_action="核对任务路径、独立输出目录和观察参数。")
        print(json.dumps(failure, ensure_ascii=False, allow_nan=False))
        source, destination = args.run_dir.resolve(), args.output_dir.resolve()
        if not existed and not (source == destination or source in destination.parents or destination in source.parents):
            destination.mkdir(parents=True, exist_ok=True)
            atomic_json(destination / "feedback.json", failure)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Versioned interface for user samplers. Only the host submits Xyce jobs."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

MAX_SOURCE_BYTES = 48 * 1024
MAX_SAMPLES = 128
MAX_BATCH = 16
MAX_DIMENSIONS = 576
MAX_RESPONSE_BYTES = 512 * 1024

# Set limits before any user bytecode runs. Neither repository files nor home directories
# are mapped. Only a read-only system Python and this one source file are visible.
BOOTSTRAP = """
import ast
import contextlib
import json
import resource
import sys
for limit, cap in ((resource.RLIMIT_AS, 256 * 1024**2), (resource.RLIMIT_CPU, 2),
                   (resource.RLIMIT_FSIZE, 512 * 1024), (resource.RLIMIT_NOFILE, 32),
                   (resource.RLIMIT_CORE, 0), (resource.RLIMIT_NPROC, 1)):
    resource.setrlimit(limit, (cap, cap))
source = open('/plugin.py', encoding='utf-8').read()
if sys.argv[1] == 'check':
    tree = ast.parse(source, filename='plugin.py')
    compile(tree, 'plugin.py', 'exec')
    if not any(isinstance(node, ast.FunctionDef) and node.name == 'sample_batch'
               for node in tree.body):
        raise ValueError('Define sample_batch(request) at module level')
    print('{}')
else:
    request = json.load(sys.stdin)
    namespace = {'__name__': 'submitted_sampler', '__file__': '/plugin.py'}
    with contextlib.redirect_stdout(sys.stderr):
        exec(compile(source, 'plugin.py', 'exec'), namespace)
        result = namespace['sample_batch'](request)
    print(json.dumps(result, allow_nan=False))
"""


def checked_source(directory, digest):
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("plugin_sha256 must identify an uploaded algorithm")
    path = Path(directory) / (digest + ".py")
    if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_SOURCE_BYTES:
        raise ValueError("Uploaded algorithm is missing; upload the Python file again")
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("Uploaded algorithm content changed")
    return path.resolve()


def sandbox(path, request=None):
    bwrap = shutil.which("bwrap")
    if not bwrap or not Path("/usr/bin/python3").is_file():
        raise ValueError("Algorithm upload requires Bubblewrap and system Python on Linux/WSL")
    command = [
        bwrap, "--unshare-all", "--unshare-user", "--disable-userns", "--cap-drop", "ALL",
        "--die-with-parent", "--new-session", "--clearenv", "--ro-bind", "/usr", "/usr",
        "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib64", "/lib64", "--ro-bind", str(path), "/plugin.py",
        "--remount-ro", "/", "--chdir", "/", "--", "/usr/bin/python3", "-I", "-B",
        "-c", BOOTSTRAP, "check" if request is None else "sample",
    ]
    payload = json.dumps(request, allow_nan=False).encode("utf-8") if request is not None else b""
    # Disk-backed output with a per-process file size cap avoids buffering unbounded output.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        try:
            result = subprocess.run(command, input=payload, stdout=stdout, stderr=stderr, timeout=6)
        except subprocess.TimeoutExpired as error:
            raise ValueError("Uploaded algorithm exceeded the six-second batch time limit") from error
        if result.returncode:
            stderr.seek(0)
            detail = stderr.read(1200).decode("utf-8", errors="replace").strip()
            raise ValueError(f"Unable to run uploaded algorithm in isolation ({result.returncode}): {detail}")
        stdout.seek(0)
        raw = stdout.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Uploaded algorithm response exceeded the output limit")
    try:
        return json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise ValueError("sample_batch must return a JSON-compatible object") from error


def register_source(directory, source):
    if not isinstance(source, str):
        raise ValueError("Select a UTF-8 Python source file")
    try:
        raw = source.encode("utf-8")
    except UnicodeError as error:
        raise ValueError("Select a UTF-8 Python source file") from error
    if not 0 < len(raw) <= MAX_SOURCE_BYTES:
        raise ValueError("Python source must be between 1 byte and 48 KiB")
    digest = hashlib.sha256(raw).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        pending = Path(temp) / "algorithm.py"
        pending.write_bytes(raw)
        sandbox(pending)
        pending.replace(directory / (digest + ".py"))
    return digest


def validate_response(response, n, dimensions):
    def finite(value):
        return type(value) in (int, float) and abs(value) <= 1e100 and math.isfinite(value)

    if not isinstance(response, dict) or set(response) != {"samples", "log_q"}:
        raise ValueError("sample_batch must return exactly samples and log_q")
    samples, log_q = response["samples"], response["log_q"]
    if not isinstance(samples, list) or len(samples) != n:
        raise ValueError(f"samples must contain exactly {n} rows within the remaining budget")
    for index, row in enumerate(samples, 1):
        if not isinstance(row, list) or len(row) != dimensions or not all(map(finite, row)):
            raise ValueError(f"samples row {index} must have {dimensions} finite numeric parameters")
        if any(value <= 0 for value in row[1::3]):
            raise ValueError(f"samples row {index} has a nonpositive u0")
    if not isinstance(log_q, list) or len(log_q) != n or not all(map(finite, log_q)):
        raise ValueError(f"log_q must contain {n} finite natural-log densities")
    return samples, log_q


def evaluate(config, options, rule, process, recorder, output, summary):
    import numpy as np
    from scipy.special import logsumexp

    digest = config["research"]["estimator"]["plugin_sha256"]
    registry = os.environ.get("OPENYIELD_PLUGIN_DIR")
    if not registry:
        raise ValueError("OPENYIELD_PLUGIN_DIR must point to the frozen uploaded sources")
    path = checked_source(registry, digest)
    archived = output / "uploaded-algorithm.py"
    shutil.copyfile(path, archived)
    summary["plugin_sha256"] = digest
    history, finished_weights = [], []
    labels = summary["bitcell_parameter_order"]
    request = dict(schema_version=1, seed=config["seed"], budget=config["budget"],
                   parameters=dict(order=labels * (process.means.size // len(labels)),
                                   layout="cells in circuit order; each cell uses bitcell_parameter_order",
                                   scale="raw model-card parameters", means=process.means.tolist(),
                                   sigma=process.sigma.tolist(), positive_u0=True),
                   circuit=dict(case=config["case"], operation=options["operation"],
                                array=options["array"], target=options["target"], corner=options["corner"],
                                vdd=options["vdd"], temperature_c=options["temperature_c"],
                                model_sha256=summary["model_sha256"]),
                   failure_rule=dict(metric=rule.metric, operator=rule.operator,
                                     threshold=rule.threshold_value, unit=rule.unit))
    with (output / "plugin-batches.jsonl").open("w", encoding="utf-8") as log:
        while recorder.submitted < config["budget"]:
            remaining = config["budget"] - recorder.submitted
            n = min(config["batch_size"], remaining)
            batch = dict(request, offset=recorder.submitted, remaining=remaining, count=n, history=history)
            samples, log_q = validate_response(sandbox(archived, batch), n, process.means.size)
            log_p = process.log_pdf(samples)
            if not np.isfinite(log_p).all():
                raise ValueError("Parameters fall outside the supported process density")
            summary["plugin_requested_samples"] = recorder.submitted + n
            event = dict(offset=batch["offset"], samples=samples, log_q=log_q, log_p=log_p.tolist())
            log.write(json.dumps(dict(event, status="submitted"), allow_nan=False) + "\n")
            log.flush()
            values = recorder.run_mc_simulation(operation=options["operation"],
                target_row=options["target"][0], target_col=options["target"][1],
                mc_runs=n, vars=np.asarray(samples, dtype=float))[0]
            outcomes = [rule.classify(value) for value in values]
            observed = [float(value) if np.isfinite(value) else None for value in values]
            weights = (log_p - np.asarray(log_q)).tolist()
            history.extend(dict(parameters=x, measurement=y, outcome=o)
                           for x, y, o in zip(samples, observed, outcomes))
            finished_weights.extend(w for w, failed in zip(weights, rule.failures(values)) if failed)
            log.write(json.dumps(dict(offset=batch["offset"], status="classified", measurement=observed,
                                      outcomes=outcomes, log_weight=weights), allow_nan=False) + "\n")
    if not finished_weights:
        return 0., None, ["uploaded_proposal_unverified"]
    log_estimate = float(logsumexp(finished_weights) - math.log(recorder.returned))
    estimate = math.exp(log_estimate) if log_estimate < math.log(sys.float_info.max) else None
    warnings = ["uploaded_proposal_unverified"]
    if estimate in (0., None):
        warnings.append("linear_estimate_out_of_range")
        estimate = None
    return estimate, log_estimate / math.log(10), warnings

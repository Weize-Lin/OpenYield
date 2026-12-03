"""Read-only independent replay of saved ACS/HSCS target-mixture experiments."""
import argparse
import copy
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import tarfile

SUCCESS = {"complete", "budget_stopped", "stopped"}
FAILURE = {"error", "failed", "runner_error", "task_timeout", "experiment_timeout", "launch_error"}
P_TOL = 1e-9
Q_TOL = 1e-5
ESTIMATE_RTOL = 1e-5
WEIGHT_LOG_TOL = 1e-10


def _json(raw):
    def invalid(value):raise ValueError("nonfinite JSON value: " + value)
    return json.loads(raw, parse_constant=invalid)


def integer(value):return type(value) is int and value >= 0


def number(value):return type(value) in (int, float) and math.isfinite(value)


class Reader:
    def __init__(self):self.hashes = {}
    def read(self, path):
        path = Path(path).resolve();raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        previous = self.hashes.setdefault(str(path), digest)
        if previous != digest:raise ValueError("input changed during audit: " + str(path))
        return raw
    def json(self, path):return _json(self.read(path))
    def csv(self, path):return list(csv.DictReader(io.StringIO(self.read(path).decode("utf-8"))))
    def npz(self, path):
        import numpy as np
        with np.load(io.BytesIO(self.read(path)), allow_pickle=False) as data:
            return {key:data[key].copy() for key in data.files}
    def unchanged(self):
        return all(Path(path).is_file() and hashlib.sha256(Path(path).read_bytes()).hexdigest()==digest
                   for path,digest in self.hashes.items())


def check_weight_bound(log_weights, fraction):
    import numpy as np
    if not number(fraction) or fraction not in (0, .5):raise ValueError("supported target fractions are numeric 0 and .5")
    if fraction == 0:return dict(status="not_applicable", theoretical_maximum=None)
    values=np.asarray(log_weights,dtype=float)
    if values.ndim!=1 or not len(values) or not np.isfinite(values).all():raise ValueError("weight bound needs finite formal weights")
    maximum=float(values.max())
    return dict(status="pass" if maximum<=math.log(2)+WEIGHT_LOG_TOL else "fail",
                theoretical_maximum=2., maximum_logweight=maximum,
                maximum_weight=float(math.exp(maximum)) if maximum < 700 else None,
                absolute_log_tolerance=WEIGHT_LOG_TOL)


def validate_snapshot(snapshot, dimension, means, sigma, depth=0):
    import numpy as np
    if depth>4 or not isinstance(snapshot,dict):raise ValueError("unsupported proposal snapshot")
    kind=snapshot.get("kind")
    if kind=="defensive_mixture":
        fraction=snapshot.get("target_fraction")
        target=snapshot.get("target",{})
        if not number(fraction) or not 0<fraction<1:raise ValueError("invalid snapshot mixture fraction")
        if target.get("kind")!="independent_gaussian_positive_u0":raise ValueError("unknown defensive target")
        if (not np.array_equal(np.asarray(target.get("means")),means)
                or not np.allclose(np.asarray(target.get("sigma")),sigma,rtol=1e-12,atol=1e-15)):
            raise ValueError("proposal target differs from frozen physical process")
        validate_snapshot(snapshot.get("proposal"),dimension,means,sigma,depth+1)
    elif kind=="diagonal_gaussian_mixture":
        weights=np.asarray(snapshot.get("weights"),dtype=float)
        centers=np.asarray(snapshot.get("means"),dtype=float)
        variance=np.asarray(snapshot.get("variances"),dtype=float)
        if (weights.ndim!=1 or not len(weights) or centers.shape!=(len(weights),dimension)
                or variance.shape!=centers.shape or not np.isfinite(centers).all()
                or not np.isfinite(variance).all() or (variance<=0).any()
                or not np.isfinite(weights).all() or (weights<0).any()
                or not math.isclose(float(weights.sum()),1.,abs_tol=1e-10)):
            raise ValueError("invalid diagonal-mixture dimensions or parameters")
    elif kind=="gaussian":
        center=np.asarray(snapshot.get("means"),dtype=float);covariance=np.asarray(snapshot.get("covariance"),dtype=float)
        if (center.shape!=(dimension,) or covariance.shape!=(dimension,dimension)
                or not np.isfinite(center).all() or not np.isfinite(covariance).all()):raise ValueError("invalid Gaussian snapshot")
        np.linalg.cholesky(covariance)
    else:raise ValueError("unsupported proposal kind: " + str(kind))


def normalized_pair_config(config):
    result=copy.deepcopy(config)
    profile=result["research"]["estimator"]
    profile.pop("id",None)
    profile["proposal"].pop("target_fraction",None)
    return result


def replay_run(entry, folder, profile, shared, revision, expected_budget, reader):
    import numpy as np
    from scipy.special import logsumexp
    from workbench.fusion.tools.analyze_research_study import target_logpdf,proposal_logpdf
    status=entry.get("status")
    row=dict(estimator=entry.get("estimator_id"),algorithm=entry.get("algorithm"),seed=entry.get("seed"),
             observed_trial_status=status,audit_state="unknown",passed=False,source=str(folder),issues=[])
    if status not in SUCCESS:
        row["audit_state"]="fail" if status in FAILURE else "pending_or_unsupported"
        row["issues"].append("trial_status_does_not_allow_replay")
        return row
    if type(entry.get("exit_code")) is not int or entry["exit_code"] != 0:
        row.update(audit_state="fail",issues=["nonzero_or_missing_exit_code"]);return row
    summary=reader.json(folder/"run_summary.json")
    if not isinstance(summary,dict) or summary.get("status") not in SUCCESS:
        row.update(audit_state="pending_or_unsupported",issues=["summary_status_does_not_allow_replay"]);return row
    if summary["status"]!=status:raise ValueError("trial and summary statuses differ")
    config=reader.json(folder.parent/"config.json")
    initial=reader.json(folder/"initialization.json")
    if (type(config.get("budget")) is not int or config["budget"]!=expected_budget
            or type(summary.get("budget")) is not int or summary["budget"]!=expected_budget):
        raise ValueError("child or summary budget differs from frozen cap")
    if (summary.get("operation")!="hold_snm" or summary.get("failure_operator")!="<"
            or summary.get("threshold_field")!="threshold_mv"):
        raise ValueError("this replay supports explicitly declared hold_snm < threshold_mv only")
    if type(summary.get("seed")) is not int or summary["seed"]!=entry["seed"]:raise ValueError("seed mismatch")
    if summary.get("git_revision")!=revision or summary.get("git_tracked_files_modified") is not False:
        raise ValueError("source revision missing, dirty or different from frozen experiment")
    for field in ("model_sha256","xyce_sha256"):
        digest=summary.get(field)
        if not isinstance(digest,str) or len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("missing or invalid physical source fingerprint: "+field)
    if not isinstance(summary.get("xyce_version"),str) or not summary["xyce_version"]:
        raise ValueError("missing solver version")
    if summary.get("u0_positive") is not True or summary.get("sampling_source")!="numpy_independent_positive_u0":
        raise ValueError("unsupported or unknown physical target sampling contract")
    if summary.get("research",{}).get("estimator")!=profile:raise ValueError("observed estimator profile differs from plan")
    if config.get("research",{}).get("estimator")!=profile or entry.get("algorithm")!=profile.get("algorithm"):
        raise ValueError("child config or trial algorithm differs from plan")
    for key,value in shared.items():
        if summary.get(key)!=value:raise ValueError("shared condition differs: "+key)
        if config.get(key)!=value:raise ValueError("child config shared condition differs: "+key)
    threshold=summary.get("threshold_mv")
    if not number(threshold) or threshold<=0:raise ValueError("invalid SNM threshold")
    means=np.asarray(summary.get("nominal_parameters"),dtype=float)
    relative_std=summary.get("relative_std")
    if means.ndim!=1 or not len(means) or len(means)%3 or not np.isfinite(means).all() or not number(relative_std) or relative_std<=0:
        raise ValueError("invalid target parameters")
    sigma=np.abs(means)*relative_std;dimension=len(means)
    if (sigma<=0).any():raise ValueError("target sigma must be positive")
    if type(summary.get("dimensions")) is not int or summary["dimensions"]!=dimension:
        raise ValueError("declared dimension differs from nominal parameter vector")
    order=summary.get("bitcell_parameter_order")
    if not isinstance(order,list) or len(order)!=dimension or len(set(order))!=dimension:
        raise ValueError("missing or ambiguous parameter order")
    data=reader.csv(folder/"samples.csv")
    request_files=sorted(folder.glob("request_*.npz"))
    formal_files=sorted(folder.glob("estimation_*.npz"))
    if not request_files or not formal_files:raise ValueError("missing raw request or estimation records")
    request_rows=[];formal_requests=[];phase_counts={};request_samples=0;initial_parameters=[];initial_values=[]
    for path in request_files:
        record=reader.npz(path)
        if str(record.get("status"))!="returned":raise ValueError("request status is not returned")
        x=np.asarray(record["samples"],dtype=float);values=np.asarray(record["delays"],dtype=float).reshape(-1)
        if x.ndim!=2 or x.shape[1]!=dimension or len(values)!=len(x) or not np.isfinite(x).all() or not np.isfinite(values).all():
            raise ValueError("invalid request shape or values")
        phase=str(record["phase"]);phase_counts[phase]=phase_counts.get(phase,0)+len(x)
        request_rows.extend(float(y) for y in values);request_samples+=len(x)
        if phase=="estimation":formal_requests.append((x,values))
        if phase=="initialization":
            initial_parameters.extend(x.tolist());initial_values.extend(values.tolist())
    if len(data)!=request_samples or request_samples>expected_budget:raise ValueError("samples.csv row count or budget differs from request records")
    column=summary.get("measurement_column")
    csv_labels=[]
    for index,(saved,value) in enumerate(zip(data,request_rows)):
        if saved.get("sample")!=str(index+1):raise ValueError("sample IDs are not sequential")
        if saved.get("outcome") not in ("pass","margin_failure"):raise ValueError("unclassified or unknown sample outcome")
        measured=float(saved[column])
        if not math.isfinite(measured) or measured<0 or not math.isclose(measured,value,rel_tol=0,abs_tol=1e-12):
            raise ValueError("sample measurement differs from request record")
        failed=measured<threshold*1e-3
        if (saved["outcome"]=="margin_failure")!=failed:raise ValueError("sample label disagrees with declared threshold")
        csv_labels.append(failed)
    if len(formal_requests)!=len(formal_files):raise ValueError("formal request and density batch counts differ")
    formal=0;fail_logs=[];all_weights=[];max_p=max_q=0.;formal_failures=0;batch_results=[]
    fraction=profile["proposal"]["target_fraction"]
    for path,(requested_x,requested_y) in zip(formal_files,formal_requests):
        record=reader.npz(path)
        if str(record.get("status"))!="evaluated":raise ValueError("formal batch is not evaluated")
        x=np.asarray(record["samples"],dtype=float);values=np.asarray(record["delays"],dtype=float).reshape(-1)
        if not np.array_equal(x,requested_x) or not np.array_equal(values,requested_y):raise ValueError("formal sample/request pairing differs")
        if not np.isfinite(values).all() or (values<0).any() or (x[:,1::3]<=0).any():raise ValueError("formal sample outside target support or unresolved")
        snapshot=_json(str(record["proposal_json"]))
        validate_snapshot(snapshot,dimension,means,sigma)
        if fraction==.5 and (snapshot.get("kind")!="defensive_mixture" or snapshot.get("target_fraction")!=.5):
            raise ValueError("half-target profile did not save a half-target proposal")
        if fraction==0 and snapshot.get("kind")=="defensive_mixture":raise ValueError("zero-target profile saved an outer mixture")
        p=np.asarray(target_logpdf(x,means,sigma));q=np.asarray(proposal_logpdf(x,snapshot))
        saved_p=np.asarray(record["log_f"]).reshape(-1);saved_q=np.asarray(record["log_g"]).reshape(-1)
        if not p.shape==q.shape==saved_p.shape==saved_q.shape==(len(x),):raise ValueError("density row count mismatch")
        if not all(np.isfinite(v).all() for v in (p,q,saved_p,saved_q)):raise ValueError("nonfinite supported density")
        p_error=float(np.max(np.abs(p-saved_p)));q_error=float(np.max(np.abs(q-saved_q)))
        max_p=max(max_p,p_error);max_q=max(max_q,q_error)
        labels=values<threshold*1e-3;saved_labels=np.asarray(record["indicator"])
        if saved_labels.dtype!=np.bool_ or not np.array_equal(labels,saved_labels):raise ValueError("formal labels differ")
        weights=p-q;all_weights.extend(weights.tolist());fail_logs.extend(weights[labels].tolist())
        formal+=len(x);formal_failures+=int(labels.sum())
        batch_results.append(dict(file=str(path.relative_to(folder)),samples=len(x),failures=int(labels.sum()),max_log_p_error=p_error,max_log_q_error=q_error))
    claimed_formal=summary.get("diagnostics",{}).get("estimation_draws_evaluated")
    ledger=summary.get("research_cost",{}).get("phases",{})
    if phase_counts!=summary.get("phase_samples"):raise ValueError("request phase totals differ from summary")
    for phase,count in phase_counts.items():
        cost=ledger.get(phase,{})
        if any(cost.get(key)!=count for key in ("algorithm_charged_draws","xyce_submitted","xyce_returned")):
            raise ValueError("phase cost ledger mismatch: "+phase)
    if (formal<=0 or formal!=claimed_formal or formal!=entry.get("estimation_draws")
            or formal!=phase_counts.get("estimation")):raise ValueError("formal denominator mismatch")
    for key in ("xyce_submitted","xyce_returned","charged_draws"):
        if entry.get(key)!=request_samples:raise ValueError("trial actual cost differs: "+key)
    if (summary.get("simulator_submitted_samples")!=request_samples or summary.get("simulator_returned_samples")!=request_samples
            or summary.get("algorithm_requested_samples")!=request_samples or summary.get("unclassified_samples")!=0):
        raise ValueError("summary submitted/returned/unclassified counts differ")
    if sum(csv_labels)!=summary.get("margin_failures"):raise ValueError("all-phase margin failure count differs")
    log_estimate=float(logsumexp(fail_logs)-math.log(formal)) if fail_logs else None
    estimate=float(math.exp(log_estimate)) if log_estimate is not None else 0.
    claimed=summary.get("pfail_estimate")
    if not number(claimed) or claimed<0:raise ValueError("no finite claimed estimate")
    estimate_agrees=math.isclose(estimate,claimed,rel_tol=ESTIMATE_RTOL,abs_tol=1e-300)
    bound=check_weight_bound(all_weights,fraction)
    passed=max_p<P_TOL and max_q<Q_TOL and estimate_agrees and bound["status"]!="fail"
    selected=initial.get("selection",{}).get("selected_ids")
    if not isinstance(selected,list) or not selected:raise ValueError("selected initialization candidate is unavailable")
    candidate_map={c["id"]:c for c in initial.get("candidates",[])}
    if any(x not in candidate_map or candidate_map[x].get("failed") is not True for x in selected):
        raise ValueError("selected candidate has no failed initial observation")
    candidates=initial["candidates"]
    if (len(candidates)!=len(initial_values) or not np.array_equal([c["parameters"] for c in candidates],initial_parameters)
            or not np.allclose([c["measurement"] for c in candidates],initial_values,rtol=0,atol=1e-12)
            or [c["failed"] for c in candidates]!=[x<threshold*1e-3 for x in initial_values]):
        raise ValueError("initialization candidate table differs from actual initial requests")
    row.update(audit_state="pass" if passed else "fail",passed=passed,observed_summary_status=summary["status"],
        actual=request_samples,returned=request_samples,formal=formal,phases=phase_counts,
        estimate=claimed,recomputed=estimate,recomputed_log10=log_estimate/math.log(10) if log_estimate is not None else None,
        formal_failure_contributions=formal_failures,all_phase_margin_failures=sum(csv_labels),
        zero_weights=int((np.exp(np.asarray(all_weights))==0).sum()),max_log_p_error=max_p,max_log_q_error=max_q,
        estimate_agrees=estimate_agrees,weight_bound=bound,batches=batch_results,
        selected_ids=selected,selected_radii=[candidate_map[x].get("standardized_radius") for x in selected],
        initialization=initial,config=config,
        conditions={key:summary.get(key) for key in ("case","corner","vdd","temperature_c","relative_std","threshold_mv","model_sha256","xyce_sha256","xyce_version","git_revision",
                  "dimensions","nominal_parameters_per_cell",
                  "nominal_parameters","bitcell_parameter_order","u0_positive","sampling_source","resolved_circuit","driver_sizes","timing","interconnect","equivalent",
                  "measurement","failure_operator","threshold_field","outcome_rule_version")},
        target_fraction=fraction)
    return row


def pair_rows(rows):
    import numpy as np
    groups={}
    for row in rows:
        if row.get("audit_state")!="pass":continue
        key=(row["algorithm"],row["seed"])
        groups.setdefault(key,{})[row["target_fraction"]]=row
    pairs=[]
    for (algorithm,seed),members in sorted(groups.items()):
        if set(members)!={0,.5}:
            pairs.append(dict(algorithm=algorithm,seed=seed,status="incomplete",passed=False,reason="missing independently replayed pair"));continue
        a,b=members[0],members[.5]
        ca,cb=a["initialization"]["candidates"],b["initialization"]["candidates"]
        same_params=np.array_equal([c["parameters"] for c in ca],[c["parameters"] for c in cb])
        same_values=np.allclose([c["measurement"] for c in ca],[c["measurement"] for c in cb],rtol=0,atol=1e-12)
        same_labels=[c["failed"] for c in ca]==[c["failed"] for c in cb]
        selected_same=a["selected_ids"]==b["selected_ids"]
        only_mix=normalized_pair_config(a["config"])==normalized_pair_config(b["config"])
        conditions_same=a["conditions"]==b["conditions"]
        passed=bool(same_params and same_values and same_labels and selected_same and only_mix and conditions_same)
        pairs.append(dict(algorithm=algorithm,seed=seed,status="pass" if passed else "fail",passed=passed,
            same_initial_parameters=bool(same_params),same_initial_measurements=bool(same_values),same_initial_labels=same_labels,
            same_selected_ids=selected_same,only_target_fraction_and_id_changed=only_mix,common_conditions_same=conditions_same,
            mix0_estimate=a["estimate"],mix50_estimate=b["estimate"],mix0_formal=a["formal"],mix50_formal=b["formal"]))
    return pairs


def reference_context(archive,rows,reader):
    if archive is None:return dict(status="not_supplied",scoring_enabled=False,historical_probability=.1422)
    raw=reader.read(archive);summaries=[]
    with tarfile.open(fileobj=io.BytesIO(raw)) as stream:
        for member in stream:
            if member.isfile() and member.name.endswith("run_summary.json") and member.size<2*1024*1024:
                summaries.append(_json(stream.extractfile(member).read()))
    candidates=[s for s in summaries if s.get("returned_rows")==10000 and s.get("failure_count")==1422]
    if len(candidates)!=1:return dict(status="reference_summary_unresolved",scoring_enabled=False)
    ref=candidates[0];checks=[];derived_fields={}
    if (ref.get("status")!="complete" or ref.get("algorithm")!="repository_MC"
            or ref.get("sampling_source")!="numpy_independent_positive_u0"
            or ref.get("unclassified_samples")!=0 or ref.get("pfail_estimate")!=1422/10000):
        return dict(status="reference_contract_not_validated",scoring_enabled=False)
    per_cell=ref.get("nominal_parameters_per_cell")
    if (ref.get("nominal_parameters") is None and ref.get("rows")==1 and ref.get("cols")==1
            and isinstance(per_cell,list) and type(ref.get("dimensions")) is int
            and len(per_cell)==ref["dimensions"]==len(ref.get("bitcell_parameter_order",[]))
            and all(number(x) for x in per_cell)):
        ref=dict(ref,nominal_parameters=list(per_cell))
        derived_fields["nominal_parameters"]="copied from nominal_parameters_per_cell after checking explicit 1x1 array, dimensions and parameter-order length"
    for row in rows:
        if row.get("audit_state")!="pass":continue
        conditions=row["conditions"]
        fields=("case","corner","vdd","temperature_c","relative_std","threshold_mv","model_sha256","xyce_sha256","xyce_version",
                "dimensions","nominal_parameters_per_cell",
                "nominal_parameters","bitcell_parameter_order","u0_positive","sampling_source","resolved_circuit","driver_sizes","timing","interconnect","equivalent",
                "measurement","failure_operator","threshold_field","outcome_rule_version")
        missing=[key for key in fields if conditions.get(key) is None or ref.get(key) is None]
        differences=[key for key in fields if key not in missing and conditions.get(key)!=ref.get(key)]
        checks.append(dict(estimator=row["estimator"],seed=row["seed"],condition_differences=differences,
                           unverified_missing_fields=missing,
                           declared_conditions_compatible=not differences and not missing,
                           descriptive_absolute_difference=abs(row["estimate"]-ref["pfail_estimate"]),
                           source_revision_same=conditions["git_revision"]==ref.get("git_revision")))
    compatible=bool(checks) and all(c["declared_conditions_compatible"] for c in checks)
    return dict(status="historical_reference_declared_compatible" if compatible else "historical_reference_conditions_unverified",
                declared_conditions_compatible=compatible,compatibility_basis="saved physical/process/model/solver metadata",
                scoring_enabled=False,scoring_disabled_reason="bounded mechanism probe does not award a general ranking",
                probability=1422/10000,failure_count=1422,samples=10000,
                historical_interval=ref.get("pfail_interval"),historical_interval_method="Wilson 95% from the saved MC summary",
                source_revision=ref.get("git_revision"),archive=str(Path(archive).resolve()),comparisons=checks,
                explicitly_derived_reference_fields=derived_fields,
                historical_raw_parameters_reconstructed=False,reference_created_by_this_probe=False,
                interpretation="引用历史独立MC点值及区间，并列出短预算三种子的描述性差值；版本号保留为来源信息，条件兼容按已保存物理元数据核对。")


def label_sensitivity(run_dir, verification_feedback, sample_id, output_file):
    """One saved uncertain label, counterfactually flipped; no data relabeling."""
    import numpy as np
    from workbench.fusion.tools.analyze_research_study import target_logpdf,proposal_logpdf
    run_dir,output_file=Path(run_dir).resolve(),Path(output_file).resolve()
    if run_dir in output_file.parents or output_file==run_dir:raise ValueError("sensitivity output must be separate from original run")
    if type(sample_id) is not int or sample_id<1:raise ValueError("sample_id must be positive integer")
    reader=Reader();summary=reader.json(run_dir/"run_summary.json");rows=reader.csv(run_dir/"samples.csv")
    selected=[r for r in rows if r.get("sample")==str(sample_id)]
    if len(selected)!=1 or selected[0].get("outcome")!="pass":raise ValueError("expected one original pass label")
    saved=selected[0];value=float(saved[summary["measurement_column"]]);batch=run_dir/saved["batch"]
    matrix_path=batch/"samples.npy";matrix=np.load(io.BytesIO(reader.read(matrix_path)),allow_pickle=False)
    matrix_row=int(saved["xyce_run"])
    point=matrix[matrix_row]
    verification=reader.json(verification_feedback)
    checks=[c for c in verification.get("checks",[]) if c.get("id")=="sample."+str(sample_id)]
    if len(checks)!=1 or checks[0].get("status")!="missing_evidence":raise ValueError("sample has no uniquely bound evidence-incomplete check")
    observed=checks[0]["observed"];ev=observed["evidence"]
    if ev["mapping"]["sample_sha256"]!=reader.hashes[str(matrix_path.resolve())]:raise ValueError("verifier parameter-matrix hash mismatch")
    if observed["original"]["source"]["sha256"]!=reader.hashes[str((run_dir/"samples.csv").resolve())]:
        raise ValueError("verifier original-label CSV hash mismatch")
    if observed["original"]["metric_value"]!=value:raise ValueError("verifier scalar does not bind this sample")
    found=[];formal=0
    for path in sorted(run_dir.glob("estimation_*.npz")):
        record=reader.npz(path)
        if str(record["status"])!="evaluated":raise ValueError("unevaluated formal record")
        parameters=np.asarray(record["samples"]);values=np.asarray(record["delays"]).reshape(-1);formal+=len(values)
        for index,y in enumerate(values):
            if float(y)==value and np.array_equal(parameters[index],point):found.append((path,index,record))
    if len(found)!=1:raise ValueError("formal density record is not uniquely bound to sample and value")
    path,index,record=found[0]
    if bool(record["indicator"][index]):raise ValueError("original formal label was not pass")
    if formal!=summary["diagnostics"]["estimation_draws_evaluated"] or formal<=0:raise ValueError("formal denominator mismatch")
    log_weight=float(record["log_f"][index]-record["log_g"][index]);weight=math.exp(log_weight)
    mu=np.asarray(summary["nominal_parameters"]);sigma=np.abs(mu)*summary["relative_std"]
    p=target_logpdf(point.reshape(1,-1),mu,sigma)[0]
    q=proposal_logpdf(point.reshape(1,-1),_json(str(record["proposal_json"])))[0]
    independent_weight=math.exp(float(p-q))
    old=summary["pfail_estimate"];increment=weight/formal
    interval=ev["margin"]["geometry"]["saved_point_sensitivity_interval_v"]
    threshold=summary["threshold_mv"]*1e-3
    result=dict(schema_version=1,kind="single_saved_label_sensitivity",overall="evidence_incomplete",
                scenario="hypothetically change only this original pass label to failure; all parameters/densities/other labels fixed",
                run=str(run_dir),seed=summary["seed"],sample_id=sample_id,batch=saved["batch"],xyce_run=matrix_row,
                original_label="pass",original_scalar_v=value,threshold_v=threshold,
                saved_point_thinning_sensitivity_interval_v=interval,
                interval_interpretation="saved-point thinning sensitivity, not a rigorous physical or continuous-circuit error bound",
                interval_crosses_threshold=interval[0]<threshold<interval[1],
                formal_record=str(path),formal_row=index,matching_formal_records=1,parameter_matrix_sha256=reader.hashes[str(matrix_path.resolve())],
                formal_denominator=formal,log_weight=log_weight,weight=weight,
                independently_recomputed_weight=independent_weight,
                hypothetical_increment=increment,original_estimate=old,hypothetical_estimate=old+increment,
                hypothetical_relative_change=increment/old if old else None,
                original_label_modified=False,original_estimate_modified=False,new_solver_calls=0,
                input_files_unchanged=reader.unchanged(),source_sha256=reader.hashes,ranking_eligible=False)
    if output_file.exists():raise ValueError("use a new sensitivity output file")
    output_file.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    return result


def audit(base,output,reference_archive=None):
    base,output=Path(base).resolve(),Path(output).resolve()
    if output==base or base in output.parents or output in base.parents:raise ValueError("output must be outside the evidence tree")
    reader=Reader();experiment=reader.json(base/"experiment.json");manifest=reader.json(base/"experiment_summary.json")
    if not isinstance(experiment,dict) or type(experiment.get("schema_version")) is not int or experiment["schema_version"]!=1:raise ValueError("unsupported experiment")
    profiles=experiment.get("estimators");seeds=experiment.get("seeds");trials=manifest.get("trials")
    expected_budget=experiment.get("budget_per_algorithm")
    if type(expected_budget) is not int or expected_budget<=0:raise ValueError("missing positive frozen budget")
    if (not isinstance(profiles,list) or not profiles or not isinstance(seeds,list) or not seeds
            or any(type(s) is not int for s in seeds) or len(set(seeds))!=len(seeds)
            or not isinstance(trials,list)):raise ValueError("invalid estimator, seed or trial plan")
    profiles_by_id={p["id"]:p for p in profiles}
    if len(profiles_by_id)!=len(profiles):raise ValueError("duplicate estimator IDs")
    for p in profiles:
        fraction=p.get("proposal",{}).get("target_fraction")
        if p.get("algorithm") not in ("acs","hscs") or not number(fraction) or fraction not in (0,.5):raise ValueError("unsupported estimator or mixture")
    expected={(p["id"],s) for p in profiles for s in seeds};seen=set();rows=[]
    revision=manifest.get("git_revision")
    if not isinstance(revision,str) or len(revision)!=40 or manifest.get("git_tracked_files_modified") is not False:
        raise ValueError("missing or modified experiment source")
    for entry in trials:
        key=(entry.get("estimator_id"),entry.get("seed"))
        if key not in expected or key in seen or type(entry.get("seed")) is not int:raise ValueError("trial list differs from frozen plan")
        seen.add(key)
        folder=(base/entry["run"]).resolve()
        if base not in folder.parents:raise ValueError("run path escapes experiment directory")
        profile=profiles_by_id[key[0]]
        try:row=replay_run(entry,folder,profile,experiment["experiment"],revision,expected_budget,reader)
        except (OSError,ValueError,KeyError,TypeError,IndexError) as error:
            row=dict(estimator=key[0],algorithm=profile["algorithm"],seed=key[1],passed=False,audit_state="fail",
                     observed_trial_status=entry.get("status"),issues=[type(error).__name__+": "+str(error)],source=str(folder))
        rows.append(row)
    for identifier,seed in sorted(expected-seen):rows.append(dict(estimator=identifier,seed=seed,passed=False,audit_state="pending_or_unsupported",issues=["planned_trial_missing"]))
    pairs=pair_rows(rows);expected_pair_count=len({p["algorithm"] for p in profiles})*len(seeds)
    unchanged=reader.unchanged();reference=reference_context(reference_archive,rows,reader)
    unchanged=unchanged and reader.unchanged()
    complete=len(rows)==len(expected) and all(r["audit_state"]=="pass" for r in rows)
    overall=("fail" if not unchanged or any(r["audit_state"]=="fail" for r in rows) or any(p["status"]=="fail" for p in pairs)
             else "pass" if complete and len(pairs)==expected_pair_count and all(p["passed"] for p in pairs) else "incomplete")
    result=dict(schema_version=1,kind="physical_mixture_independent_replay",overall=overall,ranking_eligible=False,
                input=str(base),source_revision=revision,expected_runs=len(expected),rows=rows,pairs=pairs,
                actual=sum(r.get("actual",0) for r in rows),returned=sum(r.get("returned",0) for r in rows),
                formal=sum(r.get("formal",0) for r in rows),passed_runs=sum(r["passed"] for r in rows),
                observed_files_unchanged=unchanged,source_sha256=reader.hashes,reference=reference,
                new_solver_calls=0,physical_verification="not_performed_by_density_auditor",
                tolerances=dict(log_target_absolute=P_TOL,log_proposal_absolute=Q_TOL,
                                estimate_relative=ESTIMATE_RTOL,weight_bound_log=WEIGHT_LOG_TOL))
    output.mkdir(parents=True,exist_ok=False)
    (output/"report.json").write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    with (output/"summary.csv").open("w",newline="",encoding="utf-8") as stream:
        fields=["estimator","seed","audit_state","actual","returned","formal","estimate","recomputed","max_log_p_error","max_log_q_error","passed","issues"]
        writer=csv.DictWriter(stream,fieldnames=fields,extrasaction="ignore");writer.writeheader();writer.writerows(rows)
    (output/"source_manifest.json").write_text(json.dumps(reader.hashes,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input",type=Path,required=True);parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--reference-archive",type=Path)
    args=parser.parse_args();result=audit(args.input,args.output,args.reference_archive)
    print(json.dumps({k:result[k] for k in ("overall","passed_runs","actual","returned","formal","observed_files_unchanged")},ensure_ascii=False))
    return 0 if result["overall"]=="pass" else 1


if __name__=="__main__":raise SystemExit(main())

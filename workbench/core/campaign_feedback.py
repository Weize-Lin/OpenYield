"""Collect completed saved stages into one bounded, read-only campaign receipt."""
import argparse
import hashlib
import json
from pathlib import Path


def build_receipt(campaign, statistics_report, physical_summary, packet_index, output):
    campaign,statistics_report,physical_summary,packet_index,output=(Path(p).resolve() for p in
        (campaign,statistics_report,physical_summary,packet_index,output))
    sources=[campaign/"state.json",campaign/"experiment/experiment.json",campaign/"experiment/experiment_summary.json",
             statistics_report,physical_summary,packet_index]
    for path in sources:
        if output==path or output in path.parents or path.parent in output.parents:
            raise ValueError("receipt output must be separate from every input evidence directory")
    output.mkdir(parents=True,exist_ok=False)
    hashes={};errors={}
    def read(path):
        try:
            raw=path.read_bytes()
            hashes[str(path)]=hashlib.sha256(raw).hexdigest()
            return json.loads(raw,parse_constant=lambda v:(_ for _ in ()).throw(ValueError(v)))
        except (OSError,ValueError,UnicodeError) as error:
            errors[str(path)]=type(error).__name__+": "+str(error)
            return None
    state,plan,experiment,stats,physical,packets=[read(p) for p in sources]
    checks=[]
    def add(key,good,summary,observed,expected,evidence,next_action):
        checks.append(dict(id=key,status="pass" if good else "missing_evidence",summary=summary,
                           observed=observed,expected=expected,evidence=[str(p) for p in evidence],next_action=None if good else next_action))
    expected=None;trials=[];cost=None;formal=None;expected_keys=set()
    try:
        if not isinstance(plan,dict) or not isinstance(experiment,dict):raise ValueError("missing plan or experiment")
        seeds=plan["seeds"];profiles=plan["estimators"]
        if (not isinstance(seeds,list) or not seeds or any(type(s) is not int for s in seeds)
                or len(set(seeds))!=len(seeds) or not isinstance(profiles,list) or not profiles):raise ValueError("invalid plan")
        expected_keys={(p["id"],s) for p in profiles for s in seeds};expected=len(expected_keys)
        trials=experiment["trials"]
        if not isinstance(trials,list) or len(trials)!=expected:raise ValueError("incomplete trial list")
        keys=[(t["estimator_id"],t["seed"]) for t in trials]
        if len(set(keys))!=expected or set(keys)!=expected_keys:raise ValueError("trial identities differ from plan")
        numeric=lambda x:type(x) is int and x>=0
        if not all(numeric(t.get(k)) for t in trials for k in ("xyce_submitted","xyce_returned","estimation_draws")):
            raise ValueError("actual counts unavailable")
        cost=sum(t["xyce_submitted"] for t in trials);returned=sum(t["xyce_returned"] for t in trials)
        formal=sum(t["estimation_draws"] for t in trials)
        ended=(isinstance(state,dict) and state.get("state")=="finished" and type(state.get("exit_code")) is int
               and state["exit_code"]==0 and all(t.get("status") in {"complete","budget_stopped","stopped"}
                   and type(t.get("exit_code")) is int and t["exit_code"]==0 for t in trials) and cost==returned)
    except (KeyError,ValueError,TypeError):
        ended=False
        if not isinstance(trials,list):trials=[]
    add("execution.completed",ended,"核对结束状态、计划轮数和实际返回数量。",
        dict(state=state,expected_trials=expected,observed_trials=len(trials),submitted=cost,formal=formal),
        "明确结束状态与完整计划，逐轮正常退出并保留实际数量",sources[:3],"检查启动日志、结束记录与未完成轮次。")
    statistics_binding=False;statistics_binding_issues=[];statistics_sources=[]
    if ended and isinstance(stats,dict):
        try:
            experiment_root=(campaign/"experiment").resolve()
            if not isinstance(stats.get("input"),str) or Path(stats["input"]).resolve()!=experiment_root:
                raise ValueError("statistics report input directory differs from this experiment")
            if stats.get("source_revision")!=experiment.get("git_revision"):
                raise ValueError("statistics source revision differs from recorded execution revision")
            pinned=stats.get("source_sha256")
            if not isinstance(pinned,dict) or any(pinned.get(str(path))!=hashes.get(str(path)) for path in sources[1:3]):
                raise ValueError("statistics report does not pin this plan and experiment summary")
            replay_rows=stats.get("rows")
            if not isinstance(replay_rows,list) or len(replay_rows)!=expected:
                raise ValueError("statistics row count differs from plan")
            by_key={}
            for row in replay_rows:
                if not isinstance(row,dict) or type(row.get("seed")) is not int:
                    raise ValueError("invalid statistics row identity")
                key=(row.get("estimator"),row["seed"])
                if key in by_key or key not in expected_keys or row.get("passed") is not True:
                    raise ValueError("statistics row identities differ from planned trials")
                by_key[key]=row
            for trial in trials:
                run=(experiment_root/trial["run"]).resolve()
                if experiment_root not in run.parents:
                    raise ValueError("planned trial path escapes experiment")
                row=by_key[(trial["estimator_id"],trial["seed"])]
                if not isinstance(row.get("source"),str) or Path(row["source"]).resolve()!=run:
                    raise ValueError("statistics row points to another run directory")
                summary_path=run/"run_summary.json";observed_summary=read(summary_path)
                statistics_sources.append(summary_path)
                if (not isinstance(observed_summary,dict) or pinned.get(str(summary_path))!=hashes.get(str(summary_path))
                        or observed_summary.get("git_revision")!=experiment.get("git_revision")):
                    raise ValueError("run summary is not bound to the audited execution source")
            statistics_binding=True
        except (OSError,KeyError,ValueError,TypeError) as error:
            statistics_binding_issues.append(str(error))
    statistics_good=(ended and statistics_binding and isinstance(stats,dict) and stats.get("overall")=="pass"
        and stats.get("passed_runs")==expected and stats.get("actual")==cost and stats.get("returned")==cost
        and stats.get("formal")==formal and stats.get("observed_files_unchanged") is True
        and type(stats.get("new_solver_calls")) is int and stats["new_solver_calls"]==0)
    add("statistics.replay",statistics_good,"读取逐批密度、标签和分母的独立复算结果。",
        dict(result={k:stats.get(k) for k in ("overall","passed_runs","actual","formal")},
             source_binding=statistics_binding,binding_issues=statistics_binding_issues) if isinstance(stats,dict) else None,
        dict(overall="pass",runs=expected,actual=cost,formal=formal),[statistics_report]+statistics_sources,"处理复算缺失或不一致，不将无样本填为零。")
    support=uncertain=conflict=0;physical_complete=False;bad_physical=[]
    try:
        if not ended or not isinstance(physical,list) or len(physical)!=expected:raise ValueError("missing physical stage")
        expected_names={str(t["estimator_id"])+"_seed"+str(t["seed"]):t for t in trials}
        names=[row["trial"] for row in physical]
        if len(set(names))!=expected or set(names)!=set(expected_names):raise ValueError("physical identities differ")
        for row in physical:
            counts=row["counts"]
            if not isinstance(counts,dict) or set(counts)-{"支持原判断","证据不足","冲突"}:raise ValueError("unknown physical category")
            if any(type(v) is not int or v<0 for v in counts.values()):raise ValueError("invalid physical counts")
            if sum(counts.values())!=expected_names[row["trial"]]["xyce_returned"]:raise ValueError("physical sample coverage differs")
            if row.get("overall") not in {"pass","evidence_incomplete","fail"} or row.get("evidence_unchanged") is not True:
                raise ValueError("unknown physical status")
            support+=counts.get("支持原判断",0);uncertain+=counts.get("证据不足",0);conflict+=counts.get("冲突",0)
            if row["overall"]!="pass":bad_physical.append(dict(trial=row["trial"],overall=row["overall"],folder=row.get("folder")))
        physical_complete=support==cost and uncertain==conflict==0 and not bad_physical
    except (KeyError,ValueError,TypeError):bad_physical.append(dict(reason="physical stage missing, unknown or not bound to trials"))
    add("physical.validation",physical_complete,"保留独立电路核验的支持、冲突与证据不足数量。",
        dict(supported=support,uncertain=uncertain,conflicts=conflict,unresolved_runs=bad_physical),
        dict(supported=cost,uncertain=0,conflicts=0),[physical_summary],"读取边界样本及原始证据，保留原标签并单独报告敏感性。")
    packet_good=False
    if ended and isinstance(packets,dict):
        packet_good=(packets.get("expected_trials")==expected and packets.get("packed")==expected
            and packets.get("rejected")==0 and packets.get("actual_submitted")==cost
            and packets.get("actual_returned")==cost and packets.get("formal_draws")==formal
            and packets.get("source_experiment_summary_sha256")==hashes.get(str(sources[2]))
            and packets.get("source_plan_sha256")==hashes.get(str(sources[1]))
            and packets.get("expected_revision")==experiment.get("git_revision"))
    add("artifacts.packaged",packet_good,"核对留档索引与实验来源；打包状态仅描述文件留存。",
        {k:packets.get(k) for k in ("expected_trials","packed","rejected","actual_submitted","formal_draws")} if isinstance(packets,dict) else None,
        dict(packed=expected,submitted=cost,formal=formal),[packet_index],"修复缺失包或来源标记，再核对对应阶段结果。")
    sensitivity_path=statistics_report.parent/"label_sensitivity.json"
    sensitivity=None
    if sensitivity_path.is_file():
        saved=read(sensitivity_path);sources.append(sensitivity_path)
        if isinstance(saved,dict):
            sensitivity={key:saved.get(key) for key in ("scenario","sample_id","seed","batch","original_label",
                "original_scalar_v","threshold_v","saved_point_thinning_sensitivity_interval_v",
                "formal_denominator","weight","hypothetical_increment","original_estimate","hypothetical_estimate",
                "original_label_modified","original_estimate_modified","new_solver_calls")}
            sensitivity["source"]=str(sensitivity_path)
    unchanged=all(Path(p).is_file() and hashlib.sha256(Path(p).read_bytes()).hexdigest()==h for p,h in hashes.items())
    add("evidence.read_only",unchanged,"核对回执读取前后的输入内容标记。",unchanged,True,sources,"输入仍在变化时等待阶段结束后重新读取。")
    overall="pass" if all(c["status"]=="pass" for c in checks) else "evidence_incomplete"
    report=dict(schema_version=1,kind="saved_campaign_feedback",overall=overall,ranking_eligible=False,checks=checks,
                source_revision=experiment.get("git_revision") if isinstance(experiment,dict) else None,
                totals=dict(planned_trials=expected,actual=cost,formal=formal,physical_supported=support,
                            physical_uncertain=uncertain,physical_conflicts=conflict),
                statistics_replay_status=stats.get("overall") if isinstance(stats,dict) else "unknown",
                archive_status_is_physical_validation=False,new_solver_calls=0,original_labels_modified=False,
                boundary_label_sensitivity=sensitivity,
                source_sha256=hashes,unavailable_inputs=errors)
    (output/"feedback.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    lines=["# 真实对照合并回执","","总体状态：`"+overall+"`。","",
           "- 已记录实际样本："+str(cost)+"。","- 正式估计样本："+str(formal)+"。",
           "- 独立电路核验支持："+str(support)+"；证据不足："+str(uncertain)+"；冲突："+str(conflict)+"。",""]
    if sensitivity:
        lines.extend(["边界样本："+str(sensitivity.get("sample_id"))+"。假设单独改判失效时，估计由 "+str(sensitivity.get("original_estimate"))+
                      " 变为 "+str(sensitivity.get("hypothetical_estimate"))+"；原标签和原统计保持原样。",""])
    for c in checks:
        lines.extend(["## "+c["id"],"",c["summary"],"","状态：`"+c["status"]+"`。",""])
        if c["next_action"]:lines.extend(["下一步："+c["next_action"],""])
    (output/"report.md").write_text("\n".join(lines),encoding="utf-8")
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("campaign","statistics-report","physical-summary","packet-index","output"):
        parser.add_argument("--"+key,type=Path,required=True)
    args=parser.parse_args()
    report=build_receipt(args.campaign,args.statistics_report,args.physical_summary,args.packet_index,args.output)
    print(json.dumps(dict(overall=report["overall"],totals=report["totals"]),ensure_ascii=False))
    return 0 if report["overall"]=="pass" else 1


if __name__=="__main__":raise SystemExit(main())

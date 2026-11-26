"""A resumable, fixed-budget study through the normal Fusion HTTP API."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import sys
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "workbench/fusion"))
from accuracy import rule_check
from yield_estimation.evaluation.uploaded import checked_source


class Study:
    def __init__(self, base, output):
        self.base = base.rstrip("/")
        self.output = output.resolve()
        self.output.mkdir(parents=True, exist_ok=True)
        self.http = build_opener(ProxyHandler({}))
        self.context = self.get("/api/context")
        self.state_path = self.output / "study.json"
        if self.state_path.exists():
            self.state = json.loads(self.state_path.read_text())
            if self.state["revision"] != self.context["revision"]:
                raise ValueError("Resume requires the frozen source version")
        else:
            self.state = dict(schema_version=1, revision=self.context["revision"], phase="planned",
                              entries={}, checks={}, reference_budget=256,
                              reference_seeds=[261126101,261126102,261126103,261126104],
                              trial_budget=48, trial_seeds=[261126201+i for i in range(6)])
            hold = copy.deepcopy(next(p["config"] for p in self.context["presets"] if p["id"]=="smoke"))
            ten = copy.deepcopy(hold)
            raw = json.loads((ROOT/"yield_estimation/evaluation/cases/hold_snm_10t_configurable.json").read_text())
            ten["experiment"] = {k:v for k,v in raw.items() if k not in ("budget","seed")}
            self.state["configs"] = [hold,ten]
            self.save()

    def save(self):
        path = self.state_path.with_suffix(".tmp")
        path.write_text(json.dumps(self.state, ensure_ascii=False, indent=2, allow_nan=False)+"\n")
        path.replace(self.state_path)

    def get(self, route):
        with self.http.open(self.base+route, timeout=30) as response:
            return json.load(response)

    def post(self, route, obj):
        req = Request(self.base+route, data=json.dumps(obj).encode(),
                      headers={"Content-Type":"application/json","Origin":self.base,
                               "X-OpenYield-Token":self.context["token"]})
        try:
            with self.http.open(req,timeout=60) as response:
                return json.load(response)
        except HTTPError as error:
            raise ValueError(error.read().decode()) from error

    def execute(self, key, config, references=()):
        if key not in self.state["entries"]:
            # Persist intent before POST. A connection loss requires looking up this
            # unique name in the normal job history, never a blind duplicate retry.
            self.state["entries"][key] = dict(name="研究2 "+key, config=config,
                                              references=list(references), job=None)
            self.save()
        entry = self.state["entries"][key]
        if entry["config"] != config or entry["references"] != list(references):
            raise ValueError("Frozen study inputs changed: "+key)
        if not entry["job"]:
            found = [j for j in self.get("/api/jobs")["jobs"] if j["name"]==entry["name"]]
            if len(found)>1:
                raise ValueError("Ambiguous recovery: "+key)
            if found:
                entry["job"] = found[0]["id"]
            else:
                job = self.post("/api/run",dict(name=entry["name"], config=config,
                                                references=list(references), time_limit_seconds=3600))
                entry["job"] = job["id"]
            self.save()
        while True:
            job = self.get("/api/job?id="+entry["job"])
            entry["status"] = job["status"]
            self.save()
            if job["status"] not in ("running","cancelling"):
                break
            time.sleep(2)
        entry["directory"] = job["directory"]
        self.save()
        if not job.get("analysis"):
            raise ValueError("No analysis: "+key)
        return job

    def run(self):
        self.state["phase"] = "rule_checks"
        self.save()
        profiles = [dict(id="mc",algorithm="mc",mode="reference")]
        original = next(p["config"] for p in self.context["presets"] if p["id"]=="comparison")["estimators"][0]
        for name in ("mnis","ais","acs"):
            profile = copy.deepcopy(original)
            profile.update(id=name+"-target50",algorithm=name,initial_batch=8,initial_failures=1,estimation_batch=4)
            profile["initialization"].update(max_simulations=16,min_failed_candidates=1)
            profile["proposal"] = dict(covariance="target_diagonal",std_scale=1.,target_fraction=.5)
            if name!="mnis":
                profile.pop("center_selection",None)
                profile["initial_pool"] = dict(count=1,rule="discovery_order")
            profiles.append(profile)
        for name in ("single_center_is","multiple_center_is"):
            path = ROOT/"workbench/fusion/examples"/(name+".py")
            source = path.read_text()
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            if name not in self.state["checks"]:
                profile = self.post("/api/upload",dict(source=source))["profile"]
                frozen = checked_source(Path(self.context["output_root"])/"_algorithms",profile["plugin_sha256"])
                checks = [rule_check(frozen, dimension=d) for d in (18,30)]
                self.state["checks"][name] = dict(profile=profile, checks=checks, sha256=sha)
                self.save()
            item = self.state["checks"][name]
            if item["sha256"] != sha:
                raise ValueError("Upload source changed")
            if not all(check["passed"] for check in item["checks"]):
                raise ValueError("Known-answer check requires review: "+name)
            profiles.append(dict(item["profile"],id=name))
        self.state["profiles"] = profiles
        self.save()
        for original_config in self.state["configs"]:
            case = original_config["experiment"]["case"]
            self.state["phase"] = "independent_reference "+case
            self.save()
            ref_config = copy.deepcopy(original_config)
            ref_config.update(seeds=self.state["reference_seeds"],budget_per_algorithm=256,
                              max_algorithm_draws=256, estimators=[profiles[0]])
            ref_config["experiment"]["batch_size"] = 32
            reference = self.execute(case+" reference1024",ref_config)
            rows=reference["analysis"]["groups"][0]["runs"]
            if not all(r["linear_usable"] and r["cost"]["xyce_returned"]==256 for r in rows):
                raise ValueError("Incomplete reference: "+case)
            references=[str(Path(r["source"]["summary"]).parent) for r in rows]
            self.state["phase"]="six_methods "+case
            self.save()
            test_config=copy.deepcopy(original_config)
            test_config.update(seeds=self.state["trial_seeds"],budget_per_algorithm=48,
                               max_algorithm_draws=48,estimators=profiles)
            test_config["experiment"]["batch_size"]=8
            job=self.execute(case+" methods6 seeds6",test_config,references)
            self.state.setdefault("results",{})[case] = dict(job=job["id"],directory=job["directory"],
                                                            reference_job=reference["id"])
            self.save()
        self.state["phase"] = "complete"
        self.save()
        print(json.dumps(self.state["results"], indent=2),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--url",default="http://127.0.0.1:8773")
    parser.add_argument("--output",type=Path,default=ROOT/"outputs/research_study_20261126")
    args=parser.parse_args()
    study=Study(args.url,args.output)
    try:
        study.run()
    except Exception as exc:
        study.state["last_error"]=str(exc)
        study.save()
        raise

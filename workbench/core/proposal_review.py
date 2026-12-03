"""Evidence-bound algorithm suggestions; no automatic source changes."""
import argparse
import hashlib
import json
from pathlib import Path,PurePosixPath

FROZEN=('circuit','process','failure_rule','budget','seeds','reference')
def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()
def review(proposal,baseline,checks):
    if not isinstance(proposal,dict) or type(proposal.get('schema_version')) is not int or proposal['schema_version']!=1:
        raise ValueError('proposal schema_version must be integer 1')
    if not isinstance(baseline,dict) or any(k not in baseline for k in FROZEN):
        raise ValueError('baseline must freeze circuit/process/failure_rule/budget/seeds/reference')
    if not isinstance(checks,list) or any(not isinstance(c,dict) for c in checks):
        raise ValueError('checks must contain saved check objects')
    known={c['id'] for c in checks if isinstance(c.get('id'),str)}
    results=[]
    def add(key,ok,summary,observed):
        results.append(dict(id=key,status='pass' if ok else 'fail',summary=summary,observed=observed,evidence='saved checks and frozen baseline',next_action='按共同条件复测独立候选。' if ok else '按失败项修订建议。'))
    cited=proposal.get('check_ids')
    add('evidence_binding',isinstance(cited,list) and bool(cited) and all(isinstance(x,str) and x in known for x in cited),'建议应引用已有检查编号。',cited)
    add('baseline_binding',proposal.get('baseline_sha256')==digest(baseline),'核对原版实验条件标记。',proposal.get('baseline_sha256'))
    evaluated=proposal.get('evaluation')
    add('conditions_unchanged',isinstance(evaluated,dict) and all(k in evaluated for k in FROZEN) and digest({k:evaluated[k] for k in FROZEN})==digest({k:baseline[k] for k in FROZEN}),'电路、工艺、判据、预算、种子与参考保持一致。',evaluated)
    def allowed(text):
        if not isinstance(text,str) or '\\' in text:return False
        p=PurePosixPath(text)
        return not p.is_absolute() and '..' not in p.parts and text.endswith('.py') and (text.startswith('candidate/') or text.startswith('yield_estimation/model_lib/') or text=='yield_estimation/unified/estimators.py')
    paths=proposal.get('changed_paths')
    add('algorithm_only',isinstance(paths,list) and bool(paths) and all(allowed(p) for p in paths),'候选只修改登记的算法代码。',paths)
    tests=proposal.get('required_tests');hypothesis=proposal.get('hypothesis')
    add('testable_hypothesis',isinstance(hypothesis,str) and bool(hypothesis.strip()) and isinstance(tests,list) and bool(tests) and all(isinstance(t,str) and t.strip() for t in tests),'建议应说明机制和验证项目。',dict(hypothesis=hypothesis,tests=tests))
    ok=all(c['status']=='pass' for c in results)
    return dict(schema_version=1,kind='algorithm_proposal_gate',overall='ready_for_retest' if ok else 'rejected',checks=results,baseline_sha256=digest(baseline),ranking_eligible=False,assessment_scope='proposal_metadata_only',requires_actual_diff_review=True,code_applied=False,adopted=False,next_action='运行独立候选并由人工审阅复测结果。' if ok else '按检查失败项补充或修订。')
def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    for key in ['proposal','baseline','checks','output-dir']:p.add_argument('--'+key,type=Path,required=True)
    a=p.parse_args(argv)
    output = a.output_dir.resolve()
    for item in (a.proposal, a.baseline, a.checks):
        source = item.resolve().parent
        if source == output or source in output.parents or output in source.parents:
            print(json.dumps(dict(schema_version=1,kind='algorithm_proposal_gate',overall='invalid_request',error='Output must be separate from input evidence trees',code_applied=False,ranking_eligible=False)))
            return 2
    try:
        def load(path):return json.loads(path.read_text(encoding='utf-8'),parse_constant=lambda x:(_ for _ in ()).throw(ValueError(x)))
        r=review(load(a.proposal),load(a.baseline),load(a.checks))
    except (OSError,ValueError,TypeError) as exc:
        r=dict(schema_version=1,kind='algorithm_proposal_gate',overall='invalid_request',error=str(exc),ranking_eligible=False,code_applied=False)
    a.output_dir.mkdir(parents=True,exist_ok=False)
    (a.output_dir/'feedback.json').write_text(json.dumps(r,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
    (a.output_dir/'report.md').write_text('# 算法建议检查\n\n状态：`'+r['overall']+'`\n\n'+'\n'.join('- '+c['summary']+' '+c['status'] for c in r.get('checks',[]))+'\n'+r.get('error',''),encoding='utf-8')
    print(json.dumps(r,ensure_ascii=False));return 0 if r['overall']=='ready_for_retest' else 2
if __name__=='__main__':raise SystemExit(main())

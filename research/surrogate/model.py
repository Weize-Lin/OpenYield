"""Two predeclared CPU regressors; validation chooses, final test accepts once."""
import argparse,csv,json,time,resource
from pathlib import Path
import joblib
import numpy as np
from scipy.stats import norm
from .common import THRESHOLD_V,file_sha,load_json,write_json,verify_files,wilson
from .region_review import check_region_record, review_regions


def metrics(y,p):
    y=np.asarray(y);p=np.asarray(p)
    if y.shape!=p.shape or not np.isfinite(y).all() or not np.isfinite(p).all():
        raise ValueError('Metrics require finite matched real/predicted SNM')
    truth=y<THRESHOLD_V;pred=p<THRESHOLD_V;error=np.abs(y-p)*1000
    fn=int(np.sum(truth&~pred));fp=int(np.sum(~truth&pred));n=len(y)
    # Paired difference, not two independent binomial proportions.
    d=pred.astype(float)-truth.astype(float);mean=float(d.mean())
    se=float(d.std(ddof=1)/np.sqrt(n)) if n>1 else None
    result=dict(n=n,mae_mv=float(error.mean()),p95_mv=float(np.quantile(error,.95)),p99_mv=float(np.quantile(error,.99)),
        max_error_mv=float(error.max()),false_success=fn,false_failure=fp,
        false_success_rate=fn/int(truth.sum()) if truth.any() else None,
        false_failure_rate=fp/int((~truth).sum()) if (~truth).any() else None,
        false_success_rate_ci=wilson(fn,int(truth.sum())),false_failure_rate_ci=wilson(fp,int((~truth).sum())),
        real_failure_fraction=float(truth.mean()),predicted_failure_fraction=float(pred.mean()),
        prevalence_difference=mean,prevalence_difference_ci_normal=[mean-1.96*se,mean+1.96*se] if se is not None else None,
        discordance_count=fn+fp,discordance_fraction_ci=wilson(fn+fp,n),real_failure_interval=wilson(int(truth.sum()),n),
        worst_rows=np.argsort(error)[-10:][::-1].tolist(),boundary={})
    for width in (1.,5.):
        mask=np.abs(y-THRESHOLD_V)*1000<=width
        result['boundary'][str(width)+'mV']=dict(n=int(mask.sum()),flips=int(np.sum(truth[mask]!=pred[mask])),
            mae_mv=float(error[mask].mean()) if mask.any() else None)
    return result


def dataset(root):
    root=Path(root);d=load_json(root/'dataset.json');verify_files(root,d['files'])
    x=np.load(root/'parameters.npy');y=np.load(root/'snm_v.npy')
    with (root/'splits.csv').open(encoding='utf8') as f:split=list(csv.DictReader(f))
    if len(split)!=len(x) or len(y)!=len(x):raise ValueError('Dataset/split lengths differ')
    from .common import input_sha
    groups={}
    for row,value in zip(split,x):
        h=input_sha(value)
        if h!=row['input_sha256']:raise ValueError('Split identity does not match input')
        if h in groups and groups[h]!=row['split']:raise ValueError('Duplicate input crosses splits')
        groups[h]=row['split']
    return x,y,np.asarray([r['split'] for r in split]),d


def fit_models(data_root,output,policy_path,coverage=None):
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.neural_network import MLPRegressor
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from yield_estimation.evaluation.common import source_revision
    import sklearn,scipy,sys,os
    revision,dirty=source_revision()
    x,y,s,d=dataset(data_root);output=Path(output);output.mkdir(parents=True,exist_ok=False)
    train=s=='train';valid=s=='validation'
    if not np.isfinite(y[train|valid]).all():raise ValueError('Incomplete training/validation rows; resolve missing data first')
    policy=load_json(policy_path);rows=[]
    train_x,train_y=x[train],y[train];query_x=query_y=None;coverage_sha=None
    if coverage is not None:
        coverage=Path(coverage);plan=load_json(coverage/'frozen_development_plan.json')
        verify_files(coverage,plan['files']);extra=np.load(coverage/'development.npz',allow_pickle=False)
        train_x,train_y=extra['train_x'],extra['train_y']
        if not np.array_equal(train_x[:int(train.sum())],x[train]) or not np.array_equal(train_y[:int(train.sum())],y[train]):
            raise ValueError('Coverage profile must retain the original MC training rows')
        if not np.array_equal(extra['mc_validation_x'],x[valid]) or not np.array_equal(extra['mc_validation_y'],y[valid]):
            raise ValueError('MC validation rows changed')
        query_x,query_y=extra['query_validation_x'],extra['query_validation_y']
        from .common import input_sha
        used={input_sha(v) for v in train_x}
        if used & {input_sha(v) for v in np.vstack([x[~train],query_x])}:
            raise ValueError('Coverage training overlaps held-out inputs')
        coverage_sha=file_sha(coverage/'frozen_development_plan.json')
    repeated_training_inputs=coverage is not None and len(used)<len(train_y)
    # Final-test outcomes are not indexed, scored or used by model selection here.
    for name in ('tree','mlp'):
        for seed in policy['training_seeds']:
            estimator=(HistGradientBoostingRegressor(max_iter=200,max_leaf_nodes=31,l2_regularization=1.,
                early_stopping=False,random_state=seed) if name=='tree' else make_pipeline(StandardScaler(),
                MLPRegressor(hidden_layer_sizes=tuple(policy.get('mlp_hidden_layers',[64,32])),batch_size=512,max_iter=policy.get('mlp_max_iter',500 if coverage is not None else 300),early_stopping=not repeated_training_inputs,tol=policy.get('mlp_tol',1e-4),
                    validation_fraction=.1,n_iter_no_change=20,random_state=seed)))
            if name=='mlp' and coverage is not None:
                from sklearn.compose import TransformedTargetRegressor
                estimator=TransformedTargetRegressor(regressor=estimator,transformer=StandardScaler())
            started=time.perf_counter();estimator.fit(train_x,train_y*1000);seconds=time.perf_counter()-started
            started=time.perf_counter();pred=estimator.predict(x[valid])/1000;prediction_seconds=time.perf_counter()-started
            report=metrics(y[valid],pred);regional=None
            if query_x is not None:
                regional=metrics(query_y,estimator.predict(query_x)/1000)
                for key in list(regional):
                    if key.endswith('_ci') or key in ('prevalence_difference_ci_normal','real_failure_interval'):
                        regional[key]=None
            score=report['mae_mv'] if regional is None else (report['mae_mv']+regional['mae_mv'])/2
            path=output/f'{name}_{seed}.joblib';joblib.dump(estimator,path)
            rows.append(dict(family=name,seed=seed,artifact=path.name,artifact_sha256=file_sha(path),
                training_seconds=seconds,peak_process_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                prediction_rows_per_second=len(pred)/max(prediction_seconds,1e-9),validation=report,query_validation=regional,selection_score=score))
            print('MODEL_FIT_DONE',name,seed,'train_seconds',round(seconds,3),'validation_mae_mv',report['mae_mv'],'query_mae_mv',regional['mae_mv'] if regional else None,flush=True)
    # Choose a family using only mean validation MAE; seed is predeclared, never cherry-picked.
    chosen=min(('tree','mlp'),key=lambda name:np.mean([r['selection_score'] for r in rows if r['family']==name]))
    winner=next(r for r in rows if r['family']==chosen and r['seed']==policy['release_training_seed'])
    fractions=[r['validation']['predicted_failure_fraction'] for r in rows if r['family']==chosen]
    stability=max(fractions)-min(fractions)
    write_json(output/'development.json',dict(candidates=rows,selected=winner,policy_sha256=file_sha(policy_path),
        validation_seed_prevalence_range=stability,dataset_sha256=file_sha(Path(data_root)/'dataset.json'),
        split_sha256=file_sha(Path(data_root)/'splits.csv'),units_model_output='mV',units_backend_output='V',
        training_source_revision=revision,training_source_modified=dirty,
        training_source_files={name:file_sha(Path(__file__).with_name(name)) for name in ['model.py','common.py']},
        dependencies=dict(python=sys.version.split()[0],numpy=np.__version__,scipy=scipy.__version__,sklearn=sklearn.__version__,joblib=joblib.__version__),
        thread_limits={name:os.environ.get(name) for name in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS']},
        coverage_plan_sha256=coverage_sha,training_rows=len(train_y),training_unique_inputs=len(used) if coverage is not None else int(train.sum()),training_rows_scope='Loss rows; repeats do not create new physical inputs',mlp_internal_early_stopping=not repeated_training_inputs,final_test_scored=False,peak_memory_scope='process high-water mark; includes prior fits',
        historical_1422_of_10000_is_independent_of_fitting=(d.get("historical_reference", {}).get("used_for_fit") is False and d.get("historical_reference", {}).get("overlap_inputs") == 0)))


def assess_limits(report,policy):
    checks={key:report[key]<=policy[key] for key in ('mae_mv','p95_mv','p99_mv')}
    ci=report['prevalence_difference_ci_normal']
    checks['prevalence_difference']=ci is not None and max(abs(v) for v in ci)<=policy['max_prevalence_bias']
    checks['discordance']=report['discordance_fraction_ci'] is not None and report['discordance_fraction_ci'][1]<=policy['max_discordance_upper95']
    for key in ('false_success_rate','false_failure_rate'):
        checks[key]=report[key+'_ci'] is not None and report[key+'_ci'][1]<=policy['max_'+key+'_upper95']
    return checks


def accept(data_root,development,policy_path,query_audit,output):
    x,y,s,_=dataset(data_root);development=Path(development);policy=load_json(policy_path);dev=load_json(development/'development.json')
    if dev.get('coverage_plan_sha256') is not None:
        raise ValueError('Coverage-model development needs newly frozen acceptance inputs; the v1 test split has already been consumed')
    if file_sha(policy_path)!=dev['policy_sha256'] or file_sha(Path(data_root)/'dataset.json')!=dev['dataset_sha256']:
        raise ValueError('Acceptance policy or dataset changed after model selection')
    winner=dev['selected'];artifact=development/winner['artifact']
    if file_sha(artifact)!=winner['artifact_sha256']:raise ValueError('Model artifact changed')
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    mask=s=='test'
    if not np.isfinite(y[mask]).all():raise ValueError('Final test contains unresolved real solver records')
    model=joblib.load(artifact);pred=model.predict(x[mask])/1000;report=metrics(y[mask],pred)
    checks=assess_limits(report,policy);checks['training_seed_stability']=dev['validation_seed_prevalence_range']<=policy['max_validation_seed_prevalence_range']
    # Query-region audit is a separate true-circuit dataset, not model confidence/OOD scores.
    audit=load_json(query_audit)
    if audit.get('model_sha256')!=file_sha(artifact):raise ValueError('Query-region audit belongs to another model')
    region_issues=review_regions(audit,policy,file_sha(policy_path))
    checks['query_regions']=not region_issues
    write_json(output/'acceptance.json',dict(passed=all(checks.values()),checks=checks,final_test=report,query_region_issues=region_issues,
        model_sha256=file_sha(artifact),policy_sha256=file_sha(policy_path),
        data_manifest_sha256=file_sha(Path(data_root)/'dataset.json'),split_sha256=dev['split_sha256'],
        development_sha256=file_sha(development/'development.json'),query_region_audit_sha256=file_sha(query_audit),
        scope='fixed 1x1 6T TT 1V 27C Hold SNM; finite held-out MC and audited query regions',
        testing_policy='No automatic retuning after this report; a new release needs new independent test data'))
    with (output/'test_predictions.csv').open('w',newline='') as f:
        w=csv.writer(f);w.writerow(['row','real_snm_v','predicted_snm_v','real_failure','predicted_failure'])
        for i,t,p in zip(np.flatnonzero(mask),y[mask],pred):w.writerow([int(i),t,p,bool(t<THRESHOLD_V),bool(p<THRESHOLD_V)])


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['train','accept']);p.add_argument('--data',type=Path,required=True)
    p.add_argument('--policy',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--development',type=Path);p.add_argument('--query-audit',type=Path);p.add_argument('--coverage',type=Path)
    a=p.parse_args()
    if a.action=='train':fit_models(a.data,a.output,a.policy,a.coverage)
    else:accept(a.data,a.development,a.policy,a.query_audit,a.output)

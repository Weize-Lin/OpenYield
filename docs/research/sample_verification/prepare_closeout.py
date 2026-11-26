"""Prepare only the three fixed verifier closeout tasks; never starts Xyce.

The frozen receipt is local generated evidence, separate from public source.
Use --verify-freeze on that receipt immediately before an authorized web run.
"""
import argparse,hashlib,importlib.metadata,json,os,re,shutil,subprocess,sys
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT),str(ROOT/'workbench/fusion')]
import server
from yield_estimation.evaluation import experiment
from yield_estimation.evaluation.run import build_evaluation_case,evaluation_circuit_options

REQUEST=ROOT/'docs/research/sample_verification/closeout_suite.json'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,value):Path(p).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n')

def runtime():
    solver=shutil.which('Xyce',path=str(Path(sys.executable).parent)+os.pathsep+os.environ.get('PATH',''))
    if not solver:raise ValueError('Installed Xyce absent; stop without replacement')
    linked=subprocess.run(['ldd',solver],capture_output=True,text=True,check=True)
    if 'not found' in linked.stdout:raise ValueError('Linked dependency missing')
    dependencies={}
    for token in linked.stdout.split():
        if token.startswith('/') and Path(token).is_file():dependencies[str(Path(token).resolve())]=sha(token)
    return dict(python=str(Path(sys.executable).resolve()),python_sha256=sha(sys.executable),packages={p:importlib.metadata.version(p) for p in ('numpy','scipy','PySpice','matplotlib')},solver_path=solver,solver_sha256=sha(solver),solver_dependencies=dependencies,solver_version_query='not_run_no_Xyce_process_started')

def verify_freeze(receipt):
    data=json.loads(Path(receipt).read_text());source=server.source_snapshot()
    assert not source['git_status'],'Source is no longer clean'
    assert source['git_revision']==data['source']['git_revision'],'Source revision changed'
    assert runtime()==data['runtime'],'Runtime or solver dependencies changed'
    for name,expected in data['file_sha256'].items():assert sha(ROOT/name)==expected,'Frozen input changed: '+name
    print('Frozen source/configuration/model/runtime unchanged; no Xyce started. Execution remains subject to user authorization.')
    return data

class BeforeSolver(RuntimeError):pass

def prepare(output):
    source=server.source_snapshot()
    assert not source['git_status'],'Freeze only committed clean execution source'
    output=Path(output).resolve();output.mkdir(parents=True,exist_ok=False)
    request=json.loads(REQUEST.read_text());assert request['time_limit_seconds']==330
    assert len(request['experiments'])==3 and server.TERMINATION_GRACE_SECONDS==30
    expected=[('SRAM_6T_CELL',[2,4,False],[1,2],'read','custom',2,2026112621,'SS',.9,85),('SRAM_10T_CELL',[2,2,False],[0,1],'write','custom',2,2026112622,'FF',1.,27),('SRAM_6T_CELL',[1,2,False],[0,1],'read','nominal',1,2026112623,'TT',1.,27)]
    receipt=dict(prepared_only=True,new_solver_calls=0,parameter_submissions=0,source=source,runtime=runtime(),file_sha256={str(REQUEST.relative_to(ROOT)):sha(REQUEST)},tasks=[],request_sha256=sha(REQUEST))
    # Inspect prior actual run configs, not seeds appearing in plans or this script.
    scan_roots=[ROOT/'outputs',ROOT.parent/'OpenYield-oct01/outputs',ROOT.parent/'OpenYield/outputs']
    used={str(x[6]):[] for x in expected}
    for path in (p for folder in scan_roots if folder.is_dir() for p in folder.rglob('run_config.json')):
        try:seed=json.loads(path.read_text()).get('seed')
        except (ValueError,OSError):continue
        if str(seed) in used:used[str(seed)].append(str(path))
    receipt['seed_history_check']=dict(roots=[str(x) for x in scan_roots],matches=used)
    save(output/'seed_check.json',receipt['seed_history_check'])
    assert not any(used.values()),'A preset seed was already used; stop, do not choose another'
    processes=[];real_popen=subprocess.Popen
    def guarded(argv,*args,**kwargs):
        name=Path(argv[0] if not isinstance(argv,str) else argv).name
        processes.append(name)
        if name not in ('git','lscpu'):raise AssertionError('No external solve/process permitted: '+str(argv))
        return real_popen(argv,*args,**kwargs)
    for i,(item,spec) in enumerate(zip(request['experiments'],expected)):
        preview=server.preview(item['config']);config=preview['config']
        children=list(experiment.child_configs(config));assert len(children)==1
        profile,seed,child=children[0];options=evaluation_circuit_options(child)
        cell,array,target,op,mode,n,wanted_seed,corner,vdd,temp=spec
        assert (options['cell_type'],options['array'],options['target'],options['operation'],options['variation_mode'],child['budget'],seed,options['corner'],options['vdd'],options['temperature_c'])==spec
        assert profile['algorithm']=='mc' and profile['mode']==('legacy' if mode=='nominal' else 'reference')
        assert child['batch_size']==n and config['max_algorithm_draws']==n and child['threshold_ns']==1
        assert child['relative_std']==.05 and child['u0_positive'] is True
        assert options['real_cell_mode']==0 and options['w_rc'] is True and item['references']==[]
        assert config['execution']==dict(task_timeout_seconds=90,experiment_timeout_seconds=110,task_kill_grace_seconds=10,experiment_kill_grace_seconds=10,order='estimator_major')
        folder=output/f'netlist_only_{i}';folder.mkdir();summary={};blocked=[]
        def stop(deck,command,**kwargs):
            blocked.append(Path(deck));raise BeforeSolver('Intentional stop before solver; this is not a simulation result')
        with patch('subprocess.Popen',side_effect=guarded):
            means,process,bench=build_evaluation_case(child,options,folder,summary)
            samples=process.sample(n) if process is not None else None
            with patch('utils.xyce.execute_xyce',side_effect=stop):
                try:bench.run_mc_simulation(operation=op,target_row=target[0],target_col=target[1],mc_runs=n,temperature=temp,vars=samples,process_param_format='.17g',**{f'retain_{op}_failures':True})
                except BeforeSolver:pass
                else:raise AssertionError('Expected exactly one blocked solve entry')
        assert len(blocked)==1
        text=blocked[0].read_text();upper=text.upper();printed='\n'.join(x for x in upper.splitlines() if x.startswith('.PRINT TRAN'))
        selected=f'XSRAM_{"10T" if "10T" in cell else "6T"}_CORE_{array[0]}X{array[1]}:XSRAM_{"10T" if "10T" in cell else "6T"}_CELL_{target[0]}_{target[1]}'
        needed={selected+':Q',selected+':QB','WL_EN'}
        if op=='read':needed.add('OUT')
        for line in text.splitlines():
            if re.match(r'(?i)^\.meas TRAN V(?:ACCESS|RESTORE|HOLD)_ERROR_',line):needed.update(x.upper() for x in re.findall(r'(?i)V\(([^)]+)\)',line))
        assert all('V('+node+')' in printed for node in needed),'Required observation nodes not printed'
        assert ('.STEP DATA=TABLE' in upper)==(mode=='custom')
        assert not re.search(r'(?im)^\.SAMPLING\b',upper),'No extra sampling/extraction task is allowed'
        if samples is not None:
            import numpy as np
            table=folder/f'mc_{op}_table.data';parts=[line[1:].split() for line in table.read_text().splitlines() if line.startswith('+')]
            assert np.array_equal(np.asarray(parts[1:],float),samples)
            assert samples.shape==(n,array[0]*array[1]*(30 if '10T' in cell else 18))
        receipt['file_sha256'][str(Path(summary['model_path']).relative_to(ROOT))]=sha(summary['model_path'])
        save(folder/'child_config_preview.json',child)
        task=dict(index=i,configuration=config,model_path=summary['model_path'],model_sha256=sha(summary['model_path']),required_nodes=sorted(needed),deck=str(blocked[0]),deck_sha256=sha(blocked[0]),blocked_solver_entries=1,upper_bounds=dict(parameter_rows=n,batches=1,solver_processes=3,solver_attempt_rows=3*n),sampling='deterministic_nominal' if mode=='nominal' else 'custom_positive_u0')
        receipt['tasks'].append(task)
        print(f'Task {i+1}: {cell} {array[:2]} target={target} {op}/{mode}; budget={n}, one blocked solve entry, max attempts={3*n}')
    receipt.update(allowed_external_processes=processes,limits=dict(suite_runtime_seconds=330,suite_termination_grace_seconds=30,task_runtime_seconds=90,task_termination_grace_seconds=10,child_experiment_seconds=110,child_experiment_grace_seconds=10),upper_bounds=dict(parameter_rows=5,batches=3,solver_processes=9,solver_attempt_rows=15))
    assert sum(x['upper_bounds']['parameter_rows'] for x in receipt['tasks'])==5
    save(output/'frozen_preflight.json',receipt)
    print('Frozen source:',source['git_revision'],'request sha256:',receipt['request_sha256'])
    print('No Xyce started; submissions=0. Proposed cap=5 rows, 3 batches, 9 solver processes, 15 row attempts, suite 330s + 30s grace.')
    return receipt

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--output-dir',type=Path);g.add_argument('--verify-freeze',type=Path)
    args=p.parse_args();verify_freeze(args.verify_freeze) if args.verify_freeze else prepare(args.output_dir)

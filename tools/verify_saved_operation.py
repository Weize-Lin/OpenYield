"""Operation-specific observations from a saved experiment; never runs a solver.

Called by the existing verifier after its identity/hash/parameter-table checks.
No production classifier, stimulus generator or margin extractor is imported.
"""
import math
import re
import numpy as np
import sample_audit as io
from check_saved_read_control import instance_pins

RULE='saved_experiment_operation_v1'

def numeric(token):
    m=re.fullmatch(r'([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)(meg|[tgkmunpf])?(?:v|s)?',token.strip(),re.I)
    if not m:raise ValueError('Unrecognized saved numeric literal: '+token)
    return float(m[1])*{'t':1e12,'g':1e9,'meg':1e6,'k':1e3,'m':1e-3,'u':1e-6,'n':1e-9,'p':1e-12,'f':1e-15}.get((m[2] or '').lower(),1.)

def edges(t,y,level,rising):
    ix=np.flatnonzero((y[:-1]<level)&(y[1:]>=level) if rising else (y[:-1]>level)&(y[1:]<=level))
    return [dict(value=float(t[i]+(level-y[i])*(t[i+1]-t[i])/(y[i+1]-y[i])),lo=float(t[i]),hi=float(t[i+1])) for i in ix]

def evaluate(out,case,root,files,text,cache,runs,threshold,issue):
    out['rule']=RULE
    c=case['contract'];op=c['operation'];vdd=float(c['vdd']);row=case['row'];margin=op.endswith('_snm')
    out['evidence']['experiment']=dict(contract=c,config_file=case.get('recorded_provenance',{}).get('config_file'))
    if files['waveform'] not in cache:cache[files['waveform']]=io.parse_prn(files['waveform'],with_locations=True)
    header,blocks,locations=cache[files['waveform']]
    if len(blocks)!=runs or row>=len(blocks):
        issue('evidence_missing','Waveform segment count differs from actual parameter rows');return out
    block=blocks[row];loc=locations[row]
    for name in set(header):
        cols=[i for i,h in enumerate(header) if h==name]
        if any(not np.array_equal(block[:,cols[0]],block[:,i]) for i in cols[1:]):issue('identity_conflict','Duplicate waveform columns disagree: '+name)
    axis='{U}' if margin else 'TIME'
    if axis not in header:issue('evidence_missing','Missing saved axis '+axis);return out
    x=block[:,header.index(axis)]
    if len(x)<2 or np.any(np.diff(x)<=0):issue('evidence_missing','Nonmonotone or insufficient saved axis');return out
    def signal(node):
        name='V('+node.upper()+')'
        if name not in header:raise ValueError('Missing waveform node: '+node)
        return block[:,header.index(name)]
    out['evidence']['waveform']=dict(segments=len(blocks),selected_segment=row,points=len(x),first_data_line=loc[0],last_data_line=loc[-1],axis=axis,nodes={})
    supply=re.search(r'(?im)^V\S*\s+VDD\s+(?:VSS|0)\s+(?:DC\s+)?(\S+)\s*$',text)
    if not supply or not math.isclose(numeric(supply[1]),vdd,rel_tol=1e-8):
        issue('verification_condition_conflict','Saved supply does not match experiment VDD');return out
    config=case.get('experiment_config',{})
    wanted_temp=config.get('temperature_c',config.get('circuit',{}).get('temperature_c'))
    temps=re.findall(r'(?im)^\.TEMP\s+(\S+)\s*$',text)
    temps+=re.findall(r'(?im)^\.options\b[^\n]*\bTEMP\s*=\s*(\S+)',text)
    if wanted_temp is not None:
        if not temps:issue('evidence_missing','Saved temperature card is missing')
        elif any(not math.isclose(numeric(temp),float(wanted_temp),abs_tol=1e-8) for temp in temps):issue('verification_condition_conflict','Saved temperature differs from experiment')
    out['evidence']['temperature']=dict(expected_c=wanted_temp,saved_c=[numeric(temp) for temp in temps])
    analyses=re.findall(r'(?im)^\.(DC|TRAN)\s+([^\n]+)',text)
    wanted='DC' if margin else 'TRAN';analysis=[a for kind,a in analyses if kind.upper()==wanted]
    if len(analysis)!=1:issue('unsupported','Cannot uniquely establish saved '+wanted+' analysis');out['comparison']='不支持';return out
    tokens=analysis[0].split()
    stop=numeric(tokens[2] if margin else tokens[1]);start=numeric(tokens[1]) if margin else 0.
    log=files['solver_log'].read_text(errors='replace')
    wave_end=files['waveform'].read_text().rstrip().endswith('Parameter Sweep') or 'End of Xyce' in files['waveform'].read_text().splitlines()[-1]
    errors=[w for w in ('DC Operating Point Failed','Time step too small','MPI_Abort','Fatal Error','timed out') if w.lower() in log.lower()]
    complete=not errors and 'End of Xyce' in log and wave_end and x[0]<=start+1e-12*max(1.,abs(start)) and x[-1]>=stop-1e-12*max(1.,abs(stop))
    if not margin:complete=complete and abs(x[0])<1e-18 and x[-1]>=stop-1e-15
    rc=None
    if case.get('solver_exit'):
        spec=case['solver_exit'];p=(root/spec['file']).resolve()
        if not p.is_relative_to(root):raise ValueError('Solver record escapes task')
        record=io.load(p)
        if spec.get('sha256') and io.sha(p)!=spec['sha256']:issue('identity_conflict','Solver record fingerprint changed')
        def pointer(path):
            item=record
            for k in path:item=item[k]
            return item
        rc=pointer(spec['pointer'])
        if spec.get('deck_hash_pointer') and pointer(spec['deck_hash_pointer'])!=io.sha(files['deck']):issue('identity_conflict','Solver attempt used a different deck')
        complete=complete and type(rc) is int and rc==0
    out['evidence']['simulation']=dict(state='completed_by_saved_evidence' if complete else 'not_confirmed',solver_exit_code=rc,exit_code_recorded=rc is not None,numerical_messages=errors,log_end_marker='End of Xyce' in log,waveform_end_marker=wave_end)
    if not complete:issue('simulation_not_completed','Saved output/log/exit or analysis coverage does not establish completion')
    if margin:return margin_observation(out,case,text,x,signal,threshold,issue,complete)
    return transient_observation(out,case,text,x,loc,signal,threshold,issue,complete,files)

def write_margin_profile(u,v1,v2,vdd):
    """Independently evaluate the saved write-constriction scalar with NumPy.

    This is a numerical check of OpenYield's declared write-margin definition,
    not a proof that it is interchangeable with hold/read butterfly SNM.
    The 1% physical-band allowance and 0.1% resolved-drop rule are explicit
    parts of this diagnostic; no scan endpoints are added as intersections.
    """
    q=(u+v1)/math.sqrt(2);qb=(-u+v2)/math.sqrt(2)
    inside=(q>=-.01*vdd)&(q<=1.01*vdd)&(qb>=-.01*vdd)&(qb<=1.01*vdd)
    indices=np.flatnonzero(inside)
    base=dict(definition='Write-state constriction in saved physical-band transfer curves',physical_band_v=[-.01*vdd,1.01*vdd],resolved_drop_v=.001*vdd,physical_points=len(indices))
    if len(indices)<3 or np.any(np.diff(indices)!=1):
        return dict(base,status='write_profile_unresolved',reason='Physical scan is too short or disconnected')
    x=u[indices];d=(v1-v2)[indices]
    crossings=list(x[d==0])+[e['value'] for e in edges(x,d,0.,True)+edges(x,d,0.,False)]
    if not crossings:return dict(base,status='write_profile_unresolved',reason='No written-state crossing in the saved physical band')
    start=int(np.argmin(np.abs(d)))
    order=np.arange(start,-1,-1) if start>len(x)-1-start else np.arange(start,len(x))
    profile=np.abs(d[order]);drops=np.flatnonzero(np.maximum.accumulate(profile)-profile>.001*vdd)
    peak=int(np.argmax(profile[:drops[0]+1])) if len(drops) else None
    chosen=len(profile)-1 if peak is None else peak+int(np.argmin(profile[peak:]))
    index=int(indices[order[chosen]])
    resolution=max(vdd/200,float(np.max(np.abs(np.diff(d))))/math.sqrt(2))
    return dict(base,status='geometric_diagnostic',volts=float(profile[chosen]/math.sqrt(2)),resolution_tolerance_v=resolution,crossings=[float(x) for x in sorted(set(crossings))],chosen_saved_index=index,chosen_u_v=float(u[index]),q_v=float(q[index]),qb_v=float(qb[index]),selection='physical_band_boundary' if peak is None else 'constriction_after_resolved_eye_peak',note='Recomputed project write-margin scalar; saved-grid diagnostic, not a rigorous physical accuracy guarantee.')


def margin_observation(out,case,text,u,signal,threshold,issue,complete):
    c=case['contract'];op=c['operation'];vdd=c['vdd'];lines=text.splitlines()
    if (c['rows'],c['cols'],c['target'])!=(1,1,[0,0]):
        issue('verification_condition_conflict','Single-cell DC scan does not match array/target');return out
    biases={}
    for node in ('WL','BL','BLB'):
        cards=re.findall(r'(?im)^V\S+\s+'+node+r'\s+(?:VSS|0)\s+(?:DC\s+)?(\S+)\s*$',text)
        if len(cards)!=1:issue('evidence_missing','Cannot establish DC bias '+node);return out
        biases[node]=numeric(cards[0])
    expected=dict(WL=0 if op=='hold_snm' else vdd,BL=vdd,BLB=0 if op=='write_snm' else vdd)
    if any(not math.isclose(biases[k],v,abs_tol=1e-12) for k,v in expected.items()):
        issue('verification_condition_conflict','DC bias does not match requested '+op);return out
    prefix='SRAM_10T_CELL' if c['cell_type']=='SRAM_10T_CELL' else 'SRAM_6T_CELL'
    ev1=re.search(r"(?im)^EV1\s+V1\s+\S+\s+VOL='U\+sqrt\(2\)\*V\(([^)]+):QBD\)'\s*$",text)
    ev2=re.search(r"(?im)^EV2\s+V2\s+\S+\s+VOL='-U\+sqrt\(2\)\*V\(([^)]+):QD\)'\s*$",text)
    if not ev1 or not ev2 or ev1[1]!=ev2[1] or not ev1[1].upper().startswith('X'+prefix):
        issue('unsupported','Unrecognized disconnected-cell rotated DC construction');out['comparison']='不支持';return out
    binding=instance_pins(lines,ev1[1]);out['evidence']['node_bindings']={'dc_cell':{k:v for k,v in binding.items() if k!='body'}}
    curves={};missing=[]
    for role,node in (('v1','V1'),('v2','V2')):
        try:curves[role]=signal(node)
        except ValueError:
            issue('evidence_missing','缺少必要波形节点：'+node+'；不补造裕量曲线。')
            missing.append(dict(role=role,node=node))
    out['evidence']['waveform']['nodes']={k:k.upper() for k in curves}
    out['evidence']['waveform']['missing_nodes']=missing
    if missing:return out
    v1,v2=curves['v1'],curves['v2']
    if op=='hold_snm':
        from hold_polyline_geometry import geometric_snm
        result=geometric_snm(u,v1,v2,vdd)
        if result['status']!='geometric_diagnostic':
            diagnostic=result
            result=io.geometric_snm(u,v1,v2,vdd)
            result['precision_method']='existing_raster_fallback'
            result['polyline_unavailable']=diagnostic
            out['limitations'].append('Monotone polyline contacts are not applicable; the existing raster diagnostic and its original coarse scale are retained.')
    else:
        result=write_margin_profile(u,v1,v2,vdd) if op=='write_snm' else io.geometric_snm(u,v1,v2,vdd)
    out['evidence']['margin']=dict(operation=op,biases=biases,definition='Independent saved write-constriction numerical check' if op=='write_snm' else 'Independent axis-aligned butterfly-square geometry; no endpoint fallback',geometry=result,threshold_v=threshold.get('effective_v'))
    out['circuit_observation']='dc_margin_only'
    out['limitations'].append('DC margin observations do not certify transient hold/read/write functionality.')
    if result['status']!='geometric_diagnostic':
        issue('evidence_missing',result.get('reason','Two closed butterfly lobes are not established by the saved scan; endpoints are not invented'));return out
    value,tol=result['volts'],result['resolution_tolerance_v'];limit=threshold.get('effective_v')
    original=(out.get('original') or {}).get('metric_value')
    gap_matches=False
    if op!='write_snm':
        roots=result['crossings'];gap=v1-v2
        diagonals=[float(np.max(np.abs(gap[(u>=left)&(u<=right)]))/math.sqrt(2)) for left,right in zip(roots[:-1],roots[1:])]
        gap_value=min(diagonals)
        gap_matches=original is not None and math.isclose(original,gap_value,rel_tol=1e-10,abs_tol=1e-12)
        out['evidence']['margin']['diagonal_gap_diagnostic']=dict(volts=gap_value,formula='min over bounded lobes of max(abs(V1-V2))/sqrt(2)',matches_recorded_scalar=gap_matches,note='Alternative numerical definition check, not an independent proof of physical SNM.')
    definition_difference=op!='write_snm' and gap_matches and abs(value-original)>tol
    out['evidence']['margin']['definition_comparison']=dict(state='different_definitions' if definition_difference else 'no_established_definition_difference',original_value_v=original,original_definition='Bounded-lobe diagonal gap: min(max(abs(V1-V2))/sqrt(2))' if gap_matches else 'Not independently identified from saved data',original_definition_basis='Recorded scalar matches the diagonal-gap calculation on the same saved wave; this numerical match does not reconstruct historical source identity' if gap_matches else 'Original scalar retained without inventing its method',original_source=(out.get('original') or {}).get('source'),independent_value_v=value,independent_definition=out['evidence']['margin']['definition'],label_error_inferred=False if definition_difference else None,note='定义不同，不能据此判断原标签错误。' if definition_difference else '原数值与独立结果均保留。')
    if definition_difference:
        issue('metric_definition_difference','定义不同，不能据此判断原标签错误。原数值、对角间隙复算和独立方形几何均保留。')
    elif original is not None and abs(value-original)>tol:
        detail='Saved scalar agrees with the diagonal-gap formula but differs from independent square geometry; metric-definition discrepancy, not evidence of a mislabeled circuit' if gap_matches else 'Saved margin differs from independent '+('write-profile evaluation' if op=='write_snm' else 'square geometry')+' beyond diagnostic resolution; definition/scan review required'
        issue('measurement_conflict',detail)
    out['timing_observation']='threshold_unavailable' if limit is None else 'pass' if value-tol>=limit else 'failure' if value+tol<limit else 'boundary_unresolved'
    if op=='hold_snm' and result.get('method')=='monotone_polyline_square_contacts':
        low,high=result['comparison_interval_v']
        out['limitations'].append('Hold decisions refer to the saved monotone polylines; scan thinning is not a bound on continuous-circuit error.')
        if not result['numerically_stable'] or not result['thinning_complete']:
            out['timing_observation']='boundary_unresolved'
            issue('evidence_missing','Saved-polyline numerical stability or thinning diagnostics did not complete')
        elif limit is not None:
            out['timing_observation']='pass' if low>=limit else 'failure' if high<limit else 'boundary_unresolved'
            if out['timing_observation']=='boundary_unresolved':
                issue('evidence_missing','Saved-point thinning changes the threshold side; keep boundary unresolved, not a physical error bound')
    if definition_difference:out['timing_observation']='definition_not_comparable'
    if threshold['state']=='conflict':out['timing_observation']='condition_conflict'
    finish(out,complete,issue,'margin_failure')
    return out

def transient_observation(out,case,text,t,loc,signal,threshold,issue,complete,files):
    c=case['contract'];op=c['operation'];vdd=c['vdd'];r,col=c['target'];tag='10T' if c['cell_type']=='SRAM_10T_CELL' else '6T'
    core=f'XSRAM_{tag}_CORE_{c["rows"]}X{c["cols"]}';cell=f'XSRAM_{tag}_CELL_{r}_{col}';q=core+':'+cell+':Q';qb=q+'B';lines=text.splitlines()
    core_binding=instance_pins(lines,core);cell_binding=instance_pins(core_binding['body'],cell,definitions=lines)
    nodes=dict(q=q,qb=qb,wl_en='WL_EN',wordline=core+':'+cell_binding['pins']['WL'],bl=core+':'+cell_binding['pins']['BL'],blb=core+':'+cell_binding['pins']['BLB'])
    # Peripheral probe nodes come from actual error cards/pin bindings, never the old column 1 constants.
    for name,role,pin in ((f'XPRECHARGE_{col}','precharge','ENB'),(f'XWRITEDRIVER_{col}','write_enable','EN')):
        binding=instance_pins(lines,name);nodes[role]=binding['pins'][pin]
    sense_nodes=[];sense_bindings=[];mux_selected={}
    if op!='write':
        latch=instance_pins(lines,'XD_LATCH')
        for name in re.findall(r'(?im)^(XSENSEAMP_\d+)\s',text):
            b=instance_pins(lines,name)
            if b['pins']['Q'] in latch['pins'].values():
                sense_nodes.append(b['pins']['EN']);sense_bindings.append(b['pins'])
        if len(sense_nodes)!=1:issue('evidence_missing','Cannot identify the sense amplifier actually connected to OUT');return out
        nodes['sense']=sense_nodes[0];nodes['out']='OUT'
        if c.get('column_mux'):
            sa=sense_bindings[0];muxes=[]
            for name in re.findall(r'(?im)^(XCOLUMNMUX2_\d+)\s',text):
                binding=instance_pins(lines,name)['pins']
                if binding['SA_IN']==sa['IN'] and binding['SA_INB']==sa['INB']:muxes.append((name,binding))
            if len(muxes)!=1:
                issue('evidence_missing','Cannot bind the selected sense amplifier to its saved column mux');return out
            name,mux=muxes[0];selected=col%2
            if not all(re.match(pin+str(col)+r'(?:_|$)',mux[pin+str(selected)],re.I) for pin in ('BL','BLB')):
                issue('verification_condition_conflict','Column mux input does not correspond to the experiment target column');return out
            for index in range(2):
                role='mux_select'+str(index);nodes[role]=mux['SEL'+str(index)];mux_selected[role]=(index==selected)
            out['evidence']['column_mux']=dict(instance=name,target_column=col,selected_input=selected,
                selector_nodes={role:nodes[role] for role in mux_selected},input_pins=mux)
    signals={};missing=[]
    for role,node in nodes.items():
        try:signals[role]=signal(node)
        except ValueError:
            missing.append(dict(role=role,node=node))
            issue('evidence_missing','缺少必要波形节点：'+node+'（'+role+'）；保留已有证据，不补造信号。')
    out['evidence']['waveform']['nodes']={k:nodes[k] for k in signals}
    out['evidence']['waveform']['missing_nodes']=missing
    if any(k not in signals for k in ('q','qb')+(('out',) if op!='write' else ())):return out
    out['evidence']['node_bindings']={k:{key:value for key,value in b.items() if key!='body'} for k,b in [('core',core_binding),('cell',cell_binding)]}
    def at(role,when):
        hi=int(np.searchsorted(t,when));lo=hi-1
        if lo<0 or hi>=len(t):raise ValueError('Saved points do not bracket observation '+str(when))
        y=signals[role];values=[float(y[lo]),float(y[hi])]
        return dict(value=float(np.interp(when,t,y)),neighbor_values=values,logic='low' if max(values)<=.2*vdd else 'high' if min(values)>=.8*vdd else 'indeterminate',times_s=[float(t[lo]),float(t[hi])],lines=[loc[lo],loc[hi]],node=nodes[role])
    cards=re.findall(r'(?im)^\.meas\s+TRAN\s+VACCESS_ERROR_(\d+)\s+FIND\s+\{([^\n]+)\}\s+AT=(\S+)\s*$',text)
    if not cards:issue('evidence_missing','No explicit saved access observation times');return out
    observations=[];failed=False;uncertain=False
    for cycle,expression,deadline in cards:
        when=numeric(deadline);kind='read' if re.search(r'(?i)V\(OUT\)',expression) else 'write'
        if op!='read&write' and kind!=op:issue('verification_condition_conflict','Saved access kind differs from experiment operation');return out
        expected={}
        for role in ('q','qb')+ (('out',) if kind=='read' else ()):
            m=re.search(r'(?i)ABS\(V\('+re.escape(nodes[role])+r'\)-([0-9.eE+-]+)\)',expression)
            if not m:issue('verification_condition_conflict','Saved expected node differs from selected target: '+role);return out
            expected[role]=float(m[1])
        if not (math.isclose(expected['q']+expected['qb'],vdd,rel_tol=1e-8) and all(any(math.isclose(v,a,abs_tol=1e-10) for a in (0,vdd)) for v in expected.values())):
            issue('verification_condition_conflict','Expected data is not complementary supply rails');return out
        boundary=re.search(r'(?im)^\.meas\s+TRAN\s+VBOUNDARY_ERROR_'+cycle+r'[^\n]*\bAT=(\S+)',text)
        if not boundary:issue('evidence_missing','Missing saved access boundary');return out
        beginning=numeric(boundary[1]);mask=(t>=beginning)&(t<when)
        wl=mask&(signals['wordline']>=.8*vdd) if 'wordline' in signals else np.zeros(len(t),dtype=bool)
        controls=dict(wordline_high_observed=bool(wl.any()) if 'wordline' in signals else None,precharge_off_during_wordline=bool(wl.any() and (signals['precharge'][wl]>=.8*vdd).all()) if 'precharge' in signals else None)
        if mux_selected:
            controls['target_column_selected']=all(bool((signals[role][mask]>=.8*vdd).all()) if selected else bool((signals[role][mask]<=.2*vdd).all()) for role,selected in mux_selected.items()) if all(role in signals for role in mux_selected) else None
            selection=dict(cycle=int(cycle),window_s=[beginning,when],target_column=col,
                expected_high_node=next(nodes[role] for role,selected in mux_selected.items() if selected),
                missing_nodes=[nodes[role] for role in mux_selected if role not in signals],levels={})
            for role in mux_selected:
                if role in signals and mask.any():
                    y=signals[role][mask]
                    selection['levels'][role]=dict(node=nodes[role],minimum_v=float(y.min()),maximum_v=float(y.max()),
                        logic='high' if (y>=.8*vdd).all() else 'low' if (y<=.2*vdd).all() else 'not_stable_logic')
            if selection['missing_nodes']:
                selection['state']='selection_signal_missing'
                issue('evidence_missing','缺少列选择信号：'+', '.join(selection['missing_nodes'])+'；无法确认目标第'+str(col)+'列是否接通，不是已观察到选错列。列号从0开始。')
            elif not mask.any():
                selection['state']='selection_window_missing'
                issue('evidence_missing','列选择观察窗口没有保存点，不能判断选择电平。')
            elif all(selection['levels'][role]['logic']==('low' if selected else 'high') for role,selected in mux_selected.items()):
                selection.update(state='wrong_column_observed',observed_column=col//2*2+1-col%2)
                issue('evidence_missing','已保存的SEL电平明确选择第'+str(selection['observed_column'])+'列，任务目标是第'+str(col)+'列（列号从0开始）；即使OUT值相同，也不能确认目标单元读出。不是缺少选择信号。')
            elif not controls['target_column_selected']:
                selection['state']='selection_levels_mismatch'
                issue('evidence_missing','已保存的SEL电平不满足目标列选择要求，或存在中间电平/切换；这不是缺少信号，也不能直接认定稳定选中了另一列。')
            else:selection['state']='target_column_selected'
            out['evidence']['column_mux'].setdefault('selection_observations',[]).append(selection)
        if kind=='read':
            wr=[e for e in edges(t,signals['wordline'],.5*vdd,True) if beginning<=e['value']<when] if 'wordline' in signals else []
            sr=[e for e in edges(t,signals['sense'],.5*vdd,True) if beginning<=e['value']<when] if 'sense' in signals else []
            controls.update(write_disabled=bool((signals['write_enable'][mask]<=.2*vdd).all()) if 'write_enable' in signals else None,sense_high_observed=bool((signals['sense'][mask]>=.8*vdd).any()) if 'sense' in signals else None,sense_after_wordline=bool(wr and sr and wr[0]['value']<sr[0]['value']) if 'sense' in signals and 'wordline' in signals else None)
        else:
            controls.update(write_enabled_during_wordline=bool(wl.any() and (signals['write_enable'][wl]>=.8*vdd).all()) if 'write_enable' in signals else None)
            pulse=re.search(r'(?im)^VDIN'+str(col)+r'\s+DIN'+str(col)+r'\s+\S+[^\n]*PULSE\(([^)]+)\)',text)
            if not pulse:issue('evidence_missing','No saved write-data stimulus for selected column')
            else:
                values=[numeric(v) for v in pulse[1].split()]
                if len(values)!=7:issue('evidence_missing','Unrecognized saved write pulse')
                else:
                    low,high,delay,rise,fall,width,period=values
                    if period<=0:raise ValueError('Invalid write-data pulse period')
                    phase=(beginning-delay)%period if beginning>=delay else -1
                    expected_din=high if rise<=phase<=rise+width else low if phase<0 or phase>=rise+width+fall else None
                    if expected_din is None:issue('evidence_missing','Data capture lies on a saved pulse transition')
                    elif not math.isclose(expected_din,expected['q'],abs_tol=1e-10):issue('verification_condition_conflict','Declared write result disagrees with saved input pulse at access boundary')
        if not all(controls.values()):issue('evidence_missing','Necessary '+kind+' controls not established for cycle '+cycle)
        state={role:at(role,when) for role in expected}
        for role,v in expected.items():
            logic='high' if v>.5*vdd else 'low'
            failed|=state[role]['logic'] not in (logic,'indeterminate');uncertain|=state[role]['logic']=='indeterminate'
        hold=re.search(r'(?im)^\.meas\s+TRAN\s+VHOLD_ERROR_'+cycle+r'[^\n]*\bFROM=(\S+)\s+TO=(\S+)',text)
        if hold:
            end=numeric(hold[2]);window=(t>=when)&(t<=end)
            if t[-1]<end:issue('evidence_missing','Retention window exceeds saved waveform');return out
            for role,v in expected.items():
                y=signals[role][window];failed|=bool((y<=.2*vdd).any()) if v>.5*vdd else bool((y>=.8*vdd).any())
                uncertain|=bool(((y>.2*vdd)&(y<.8*vdd)).any())
        observations.append(dict(cycle=int(cycle),operation=kind,expected=expected,observation_s=when,boundary_s=beginning,states=state,controls=controls))
    # Read pre-state must be independently observed before the first wordline activation.
    if op=='read':
        first=observations[0];baseline={k:at(k,first['boundary_s']) for k in ('q','qb')};out['evidence']['baseline']=baseline
        if any(baseline[k]['logic']!=('high' if first['expected'][k]>.5*vdd else 'low') for k in baseline):issue('evidence_missing','Stored value before read not established')
    out['limitations'].append('Independent 20/80 logic bands and event intervals do not reproduce every production analog error check; a label disagreement requires criterion/evidence review, not automatic relabeling.')
    rule_source=case.get('outcome_rule_source',{})
    expected_rule={'read':'read_outcomes_v1','write':'write_outcomes_v1','read&write':'read_write_outcomes_v1'}[op]
    known_rule=rule_source.get('value')==expected_rule
    if rule_source.get('value') and not known_rule:issue('verification_condition_conflict','Saved outcome rule identity differs from the operation')
    restoration=[]
    for cycle,expression,when in re.findall(r'(?im)^\.meas\s+TRAN\s+VRESTORE_ERROR_(\d+)\s+FIND\s+\{([^\n]+)\}\s+AT=(\S+)\s*$',text):
        time=numeric(when);hi=int(np.searchsorted(t,time));lo=hi-1
        if lo<0 or hi>=len(t):issue('evidence_missing','Restore observation not bracketed');continue
        samples=[]
        for node,expected in re.findall(r'(?i)ABS\(V\(([^)]+)\)-([0-9.eE+-]+)\)',expression):
            try:y=signal(node)
            except ValueError:
                issue('evidence_missing','Missing saved restore node: '+node);continue
            errors=[abs(float(y[i])-float(expected)) for i in (lo,hi)]
            samples.append(dict(node=node,expected_v=float(expected),neighbor_error_v=errors,lines=[loc[lo],loc[hi]]))
        if not samples:issue('evidence_missing','Restore voltage nodes not explicit');continue
        item=dict(cycle=int(cycle),time_s=time,voltage_samples=samples,requirement_source=rule_source)
        if known_rule:
            limit=.02*vdd;item['limit_v']=limit
            bad=any(min(x['neighbor_error_v'])>limit for x in samples)
            ambiguous=any(min(x['neighbor_error_v'])<=limit<max(x['neighbor_error_v']) for x in samples)
            item['state']='failure' if bad else 'boundary_unresolved' if ambiguous else 'pass'
            if bad:
                failed=True;issue('observed_electrical_failure','Raw restore voltages exceed the original v1 recovery requirement in cycle '+cycle)
            if ambiguous:uncertain=True
        else:item['state']='original_limit_unavailable'
        restoration.append(item)
    out['evidence']['restoration']=restoration
    out['evidence']['accesses']=observations;out['evidence']['observation']=dict(observations[0]['states'],**{k:at(k,observations[0]['observation_s']) for k in ('bl','blb') if k in signals})
    out['evidence']['controls']=observations[0]['controls']
    if not uncertain:out['circuit_observation']='functional_failure' if failed else 'functional_pass'
    elif failed:out['circuit_observation']='functional_failure'
    else:issue('evidence_missing','Saved voltage neighbors enter indeterminate logic band')
    metric={'read':'TREAD_TOTAL','write':'TWRITE_TOTAL','read&write':'TVOUT_PERIOD'}[op]
    event=re.search(r'(?im)^\.meas\s+TRAN\s+'+metric+r'\s+TRIG\s+V\(([^)]+)\)=([^\s]+)\s+(RISE|FALL)=(\d+)\s+TARG\s+V\(([^)]+)\)=([^\s]+)\s+(RISE|FALL)=(\d+)\s*$',text)
    if not event:issue('unsupported','Saved delay definition is not an explicit TRIG/TARG event');out['comparison']='不支持';return out
    a,level,edge,count,b,level2,edge2,count2=event.groups()
    if a.upper()!=('OUT' if op=='read&write' else 'WL_EN') or b.upper()!=('OUT' if op!='write' else q.upper()):
        issue('verification_condition_conflict','Delay nodes do not match the selected operation/target');return out
    triggers=edges(t,signal(a),numeric(level),edge.upper()=='RISE') if a.upper() in {n.upper() for k,n in nodes.items() if k in signals} else []
    targets=edges(t,signal(b),numeric(level2),edge2.upper()=='RISE') if b.upper() in {n.upper() for k,n in nodes.items() if k in signals} else []
    trigger=triggers[int(count)-1] if 0<int(count)<=len(triggers) else None;target=targets[int(count2)-1] if 0<int(count2)<=len(targets) else None
    native=io.measures(files['measurement']).get(metric);prior=(out.get('original') or {}).get('metric_s')
    d=dict(trigger=trigger,target=target,native_s=native,threshold_s=threshold.get('effective_s'),definition=event[0],bracket_meaning='Saved event endpoints, not solver error bounds')
    if prior is not None and native is not None and not math.isclose(prior,native,rel_tol=1e-7,abs_tol=1e-16):issue('measurement_conflict','Original CSV and native delay differ')
    if trigger and target and target['value']>=trigger['value']:
        lo=target['lo']-trigger['hi'];hi=target['hi']-trigger['lo'];d.update(bracket_s=[lo,hi],interpolated_s=target['value']-trigger['value'])
        limit=threshold.get('effective_s');out['timing_observation']='threshold_unavailable' if limit is None else 'pass' if hi<=limit else 'failure' if lo>limit else 'boundary_unresolved'
        if native is None or not lo-1e-15<=native<=hi+1e-15:issue('measurement_conflict','Native event missing or outside saved waveform interval')
    else:
        out['timing_observation']='event_missing'
        if not failed:issue('evidence_missing','Missing delay event alone does not establish physical failure')
    if threshold['state']=='conflict':out['timing_observation']='condition_conflict'
    out['evidence']['delay']=d
    finish(out,complete,issue,'timing_failure',{'read':'read_functional_failure','write':'write_functional_failure','read&write':'read_write_functional_failure'}[op])
    return out

def finish(out,complete,issue,numeric_failure,functional_failure=None):
    if out['conflict_categories']:out['comparison']='存在冲突';return
    if not complete or any(i['kind'] in ('evidence_missing','simulation_not_completed') for i in out['issues']):return
    if out.get('evidence',{}).get('margin',{}).get('definition_comparison',{}).get('state')=='different_definitions':
        out['comparison']='定义不同';return
    label=(out.get('original') or {}).get('label')
    if label in (None,'unclassified'):issue('evidence_missing','No original label to compare');return
    obs=out['circuit_observation'];timing=out['timing_observation']
    if label==functional_failure and obs=='functional_pass':
        issue('evidence_missing','Data success alone does not refute an original functional failure: remaining analog checks must be reconciled');return
    if obs=='functional_failure':desired=functional_failure
    elif obs in ('functional_pass','dc_margin_only') and timing in ('pass','failure'):desired='pass' if timing=='pass' else numeric_failure
    else:issue('evidence_missing','Performance threshold or physical observation remains unresolved');return
    if label==desired:out['comparison']='支持原判断'
    else:issue('circuit_observation_conflict','Independent observation differs from original label '+str(label))


def sampled_input(case,root,files,text):
    """Read Xyce's saved realized model values; never reconstruct a random draw."""
    path=files.get('sampled_parameters')
    if path is None:
        if case.get('experiment_config',{}).get('circuit',{}).get('variation_mode')!='nominal' or not case.get('model_inputs'):return None
        if case.get('recorded_inputs_unchanged') is not True:raise ValueError('Saved nominal inputs are not confirmed unchanged through the attempt')
        included=re.findall(r'(?im)^\.include\s+[\"\x27]?([^\s\"\x27]+)',text)
        models={}
        for spec in case['model_inputs']:
            if spec['include'] not in included:raise ValueError('Model snapshot was not an actual deck include')
            model_text=files[spec['role']].read_text()
            active=None
            for line in model_text.splitlines():
                card=line.strip()
                if not card or card.startswith('*'):continue
                match=re.match(r'(?i)^\.model\s+(\S+)\s+(.+)',card)
                if match:
                    active=match[1].upper()
                    if active in models:raise ValueError('Ambiguous duplicate model in input snapshots: '+active)
                    models[active]=match[2]
                elif card.startswith('+') and active is not None:
                    models[active]+=' '+card[1:]
                else:active=None
        realized={}
        for fields in (line.split() for line in text.splitlines() if line.upper().startswith('M')):
            if len(fields)<6:continue
            model=fields[5].upper()
            if model not in models:raise ValueError('A MOS model is absent from recorded input snapshots')
            for parameter in ('vth0','u0','voff'):
                found=re.search(r'(?i)\b'+parameter+r'\s*=\s*([^\s]+)',models[model])
                if not found:raise ValueError('Nominal model parameter is not explicitly saved')
                value=numeric(found[1].strip("'\""))
                if not math.isfinite(value) or parameter=='u0' and value<=0:raise ValueError('Invalid nominal model parameter')
                realized[model+':'+parameter.upper()]=value
        if not realized:raise ValueError('No nominal MOS parameters bound')
        return dict(state='recorded_nominal_model_parameters',rows=1,zero_based_row=0,parameters=realized,note='Actual pre-solve model snapshots, checked unchanged; not a fabricated Monte Carlo row')
    lines=[l.split() for l in path.read_text().splitlines() if l.strip() and not l.startswith('End of Xyce')]
    if not lines or lines[0][0]!='STEP':raise ValueError('Sampling RES header is not STEP')
    header=lines[0];values=np.asarray(lines[1:],dtype=float)
    if values.ndim!=2 or values.shape[1]!=len(header) or len(values)!=case['batch_rows'] or not np.isfinite(values).all():raise ValueError('Sampling RES row/column/finite-value mismatch')
    if len(set(header))!=len(header) or not (np.array_equal(values[:,0],np.arange(len(values))) or np.array_equal(values[:,0],np.arange(1,len(values)+1))):raise ValueError('Sampling RES STEP identity is not contiguous from 0 or 1')
    columns={}
    for i,name in enumerate(header[1:],1):
        model,parameter=name.rsplit(':',1)
        if parameter.upper() not in ('VTH0','U0','VOFF'):raise ValueError('Unrecognized realized model parameter '+name)
        columns[(model.upper(),parameter.upper())]=i
    row=values[case['row']]
    if any(row[i]<=0 for (m,p),i in columns.items() if p=='U0'):raise ValueError('Nonpositive mobility in actual RES sample')
    audit=files.get('device_audit');bindings=[]
    if audit:
        import csv
        deck_lines=text.splitlines()
        # Only root cards are visible before entering a named instance.
        top=[];depth=0
        for line in deck_lines:
            command=line.strip().split()
            if command and command[0].upper()=='.SUBCKT':depth+=1
            if depth==0:top.append(line)
            if command and command[0].upper()=='.ENDS':depth-=1
        with audit.open(newline='') as stream:devices=list(csv.DictReader(stream))
        for device in devices:
            model=device['model_name'].upper()
            if not all((model,p) in columns for p in ('VTH0','U0','VOFF')):raise ValueError('Device model lacks realized parameters: '+model)
            body=top
            for instance in device['hier_path'].split('/')[1:]:body=instance_pins(body,instance,definitions=deck_lines)['body']
            cards=[l.split() for l in body if l.split() and l.split()[0].upper()==device['mos_name'].upper()]
            if len(cards)!=1 or len(cards[0])<6 or cards[0][5].upper()!=model:raise ValueError('Device audit does not match actual hierarchical MOS binding')
            bindings.append(dict(model=model,hierarchy=device['hier_path'],mos=device['mos_name']))
    else:
        # Shared sampling has no per-device audit. Bind each saved model to MOS cards.
        models={m for m,p in columns}
        for model in models:
            if not re.search(r'(?im)^M\S+\s+\S+\s+\S+\s+\S+\s+\S+\s+'+re.escape(model)+r'(?:\s|$)',text):raise ValueError('Realized shared model is not bound in the saved deck')
        bindings=[dict(model=m,scope='shared_model') for m in sorted(models)]
    return dict(state='realized_model_parameters',source=str(path),sha256=io.sha(path),step=int(values[case['row'],0]),zero_based_row=case['row'],rows=len(values),parameters={name:float(values[case['row'],i]) for i,name in enumerate(header) if i},bindings=bindings,note='Values are read from native RES, not regenerated from seed; equivalent modes describe only devices actually present.')

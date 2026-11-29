"""Small software contracts for operation observations. No circuit solver or private files."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
import numpy as np

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'workbench/fusion')]
import verify_saved_6t_read as common
from verify_saved_operation import transient_observation, margin_observation, write_margin_profile, numeric, edges


class SavedOperationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def result(self):
        out=dict(id='1',comparison='证据不足',conflict_categories=[],issues=[],evidence={'waveform':{}},
                 sources={},limitations=[],circuit_observation='not_established',timing_observation='not_established',original={'label':'pass'})
        def issue(kind,detail):
            out['issues'].append(dict(kind=kind,detail=detail))
            category={'verification_condition_conflict':'verification_condition','measurement_conflict':'measurement','circuit_observation_conflict':'circuit_observation','identity_conflict':'input_identity'}.get(kind)
            if category:
                if category not in out['conflict_categories']:out['conflict_categories'].append(category)
                out['comparison']='存在冲突'
        return out,issue

    def transient(self,op='read',tag='6T',vdd=1.2,missing=None,wrong_data=False,restore=None,mux=None):
        # Minimal schematic only establishes pin names; arrays below are SOFTWARE waves.
        core=f'XSRAM_{tag}_CORE_2X4';cell=f'XSRAM_{tag}_CELL_1_2';q=f'{core}:{cell}:Q';qb=q+'B'
        text=f'''.subckt SRAM_{tag}_CELL_1_2 VDD VSS BL BLB WL
.ends
.subckt SRAM_{tag}_CORE_2X4 VDD VSS
{cell} VDD VSS BL2 BLB2 WL1 SRAM_{tag}_CELL_1_2
.ends
{core} VDD VSS SRAM_{tag}_CORE_2X4
.subckt PRE VDD ENB BL BLB
.ends
XPRECHARGE_2 VDD PRE BL2 BLB2 PRE
.subckt WR VDD VSS EN DIN BL BLB
.ends
XWRITEDRIVER_2 VDD VSS W_EN DIN_buf2 BL2 BLB2 WR
.subckt SA VDD VSS EN ISO IN INB Q QB
.ends
XSENSEAMP_0 VDD VSS S_EN ISO B BB SA_Q0 SA_QB0 SA
.subckt LATCH VDD VSS D Q
.ends
XD_LATCH VDD VSS SA_Q0 OUT LATCH
VDIN2 DIN2 VSS PULSE(0V {vdd}V .3ns .1ns .1ns 4ns 20ns)
.meas TRAN VBOUNDARY_ERROR_0 FIND {{0}} AT=1e-9
'''
        expected=0 if op=='read' else vdd
        error=f'MAX(ABS(V({q})-{expected}),ABS(V({qb})-{vdd-expected}))'
        if op=='read':error=f'MAX({error},ABS(V(OUT)-0))'
        if wrong_data:error=error.replace(f'V({q})-{expected}',f'V({q})-{vdd if expected==0 else 0}')
        text+=f'.meas TRAN VACCESS_ERROR_0 FIND {{{error}}} AT=5e-9\n.meas TRAN VHOLD_ERROR_0 MAX {{{error}}} FROM=5e-9 TO=6e-9\n'
        metric='TREAD_TOTAL' if op=='read' else 'TWRITE_TOTAL'
        target='OUT' if op=='read' else q
        level=.5*vdd if op=='read' else .9*vdd
        text+=f'.meas TRAN {metric} TRIG V(WL_EN)={.5*vdd} RISE=1 TARG V({target})={level} {"FALL" if op=="read" else "RISE"}=1\n'
        t=np.linspace(0,7e-9,701)
        high=lambda start,end:np.where((t>=start)&(t<end),vdd,0.)
        qv=np.zeros(len(t)) if op=='read' else np.where(t>=3e-9,vdd,0.)
        signals={q:qv,qb:vdd-qv,'WL_EN':high(2e-9,4e-9),f'{core}:WL1':high(2e-9,4e-9),
                 f'{core}:BL2':np.full(len(t),vdd),f'{core}:BLB2':np.zeros(len(t)),
                 'PRE':np.full(len(t),vdd),'W_EN':np.zeros(len(t)) if op=='read' else high(1.9e-9,4.1e-9),
                 'S_EN':high(4.2e-9,6e-9),'OUT':np.where(t>=3.5e-9,0.,vdd)}
        a=edges(t,signals['WL_EN'],.5*vdd,True)[0]['value']
        b=edges(t,signals[target],level,op!='read')[0]['value']
        mt=self.root/'deck.sp.mt0';mt.write_text(f'{metric} = {b-a:.17g}\n')
        out,issue=self.result();out['original']['metric_s']=b-a
        case={'contract':dict(cell_type='SRAM_'+tag+'_CELL',rows=2,cols=4,target=[1,2],vdd=vdd,operation=op)}
        if restore is not None:
            text+='\n.meas TRAN VRESTORE_ERROR_0 FIND {ABS(V(RESTORE)-'+str(vdd)+')} AT=6.5e-9\n'
            signals['RESTORE']=np.full(len(t),vdd-restore)
            case['outcome_rule_source']={'value':'read_outcomes_v1'}
            if restore>.02*vdd:out['original']['label']='read_functional_failure'
        if mux:
            text+='\n.subckt MUX VDD VSS SA_IN SA_INB SEL0 SEL1 BL0 BL1 BLB0 BLB1\n.ends\nXCOLUMNMUX2_1 VDD VSS B BB SEL0 SEL1 '+('BL0' if mux=='wrong_pin' else 'BL2')+' BL3 BLB2 BLB3 MUX\n'
            case['contract']['column_mux']=True
            signals['SEL0']=np.full(len(t),0. if mux=='wrong' else vdd)
            signals['SEL1']=vdd-signals['SEL0']
            if mux=='missing':missing='SEL0'
        def signal(n):
            if n==missing:raise ValueError('Missing waveform node: '+n)
            return signals[n]
        return transient_observation(out,case,text,t,list(range(len(t))),signal,{'effective_s':2e-9,'state':'bound'},issue,True,{'measurement':mt})

    def test_read_uses_target_supply_and_saved_observation(self):
        r=self.transient();self.assertEqual(r['comparison'],'支持原判断')
        self.assertEqual(r['evidence']['accesses'][0]['observation_s'],5e-9)
        self.assertIn('2X4',r['evidence']['waveform']['nodes']['q'])

    def test_write_uses_write_value_event_and_input_source(self):
        r=self.transient('write');self.assertEqual(r['comparison'],'支持原判断')
        self.assertEqual(r['evidence']['accesses'][0]['expected']['q'],1.2)
        self.assertIn('TWRITE_TOTAL',r['evidence']['delay']['definition'])

    def test_10t_structure_has_its_own_node_prefix(self):
        r=self.transient('read','10T');self.assertEqual(r['comparison'],'支持原判断')
        self.assertIn('10T_CELL_1_2',r['evidence']['waveform']['nodes']['q'])

    def test_mux_selected_column_uses_actual_selector_nodes(self):
        r=self.transient(mux='correct');self.assertEqual(r['comparison'],'支持原判断')
        self.assertEqual(r['evidence']['column_mux']['target_column'],2)
        self.assertEqual(r['evidence']['waveform']['nodes']['mux_select0'],'SEL0')
        self.assertTrue(r['evidence']['accesses'][0]['controls']['target_column_selected'])
        self.assertEqual(r['evidence']['column_mux']['selection_observations'][0]['state'],'target_column_selected')

    def test_mux_wrong_selection_cannot_support_even_if_data_are_zero(self):
        r=self.transient(mux='wrong');self.assertEqual(r['comparison'],'证据不足')
        self.assertEqual(r['original']['label'],'pass')
        self.assertFalse(r['evidence']['accesses'][0]['controls']['target_column_selected'])
        observed=r['evidence']['column_mux']['selection_observations'][0]
        self.assertEqual(observed['state'],'wrong_column_observed');self.assertEqual(observed['observed_column'],3)
        self.assertTrue(any('明确选择第3列' in issue['detail'] for issue in r['issues']))
        self.assertFalse(any('缺少列选择信号：' in issue['detail'] for issue in r['issues']))

    def test_mux_missing_selection_keeps_partial_wave_and_label(self):
        r=self.transient(mux='missing');self.assertEqual(r['comparison'],'证据不足')
        self.assertEqual(r['original']['label'],'pass');self.assertIn('q',r['evidence']['waveform']['nodes'])
        self.assertIsNone(r['evidence']['accesses'][0]['controls']['target_column_selected'])
        self.assertEqual(r['evidence']['column_mux']['selection_observations'][0]['state'],'selection_signal_missing')
        self.assertTrue(any('缺少列选择信号：' in issue['detail'] for issue in r['issues']))
        self.assertFalse(any('明确选择第3列' in issue['detail'] for issue in r['issues']))

    def test_mux_wrong_column_binding_is_condition_conflict(self):
        r=self.transient(mux='wrong_pin');self.assertEqual(r['comparison'],'存在冲突')
        self.assertIn('verification_condition',r['conflict_categories'])

    def test_data_condition_conflict_is_not_circuit_failure(self):
        r=self.transient('write',wrong_data=True)
        self.assertIn('verification_condition',r['conflict_categories'])
        self.assertNotEqual(r['comparison'],'支持原判断')

    def test_missing_required_signal_does_not_become_success(self):
        r=self.transient(missing='OUT')
        self.assertEqual(r['comparison'],'证据不足')
        self.assertEqual(r['original']['label'],'pass')
        self.assertIn('q',r['evidence']['waveform']['nodes'])
        self.assertNotIn('out',r['evidence']['waveform']['nodes'])
        self.assertTrue(r['evidence']['waveform']['missing_nodes'])

    def test_original_recovery_requirement_is_checked_from_raw_voltage(self):
        r=self.transient(restore=.05)
        self.assertEqual(r['comparison'],'支持原判断')
        self.assertEqual(r['circuit_observation'],'functional_failure')
        self.assertEqual(r['evidence']['restoration'][0]['state'],'failure')
        self.assertAlmostEqual(r['evidence']['restoration'][0]['limit_v'],.024)
        self.assertEqual(r['evidence']['accesses'][0]['states']['q']['logic'],'low')

    def test_missing_recovery_probe_blocks_support_instead_of_hiding_the_gap(self):
        r=self.transient(restore=.05,missing='RESTORE')
        self.assertEqual(r['comparison'],'证据不足')
        self.assertTrue(any('Missing saved restore node' in x['detail'] for x in r['issues']))

    def test_missing_control_retains_data_timing_and_unknown_control(self):
        r=self.transient(missing='PRE')
        self.assertEqual(r['comparison'],'证据不足')
        self.assertEqual(r['original']['label'],'pass')
        self.assertEqual(r['circuit_observation'],'functional_pass')
        self.assertEqual(r['timing_observation'],'pass')
        self.assertIsNone(r['evidence']['controls']['precharge_off_during_wordline'])
        self.assertNotIn('precharge',r['evidence']['waveform']['nodes'])
        self.assertIn('out',r['evidence']['waveform']['nodes'])

    def test_unreadable_wrapper_preserves_prior_evidence_and_standard_shape(self):
        from unittest.mock import patch
        case=dict(id='42',row=1)
        def broken(case,root,cache,out):
            out['original']={'label':'timing_failure'}
            out['evidence']['simulation']={'state':'completed_by_saved_evidence'}
            raise ValueError('fixed malformed saved event')
        with patch.object(common,'_verify',side_effect=broken):r=common.verify(case,self.root,{})
        self.assertEqual(r['original']['label'],'timing_failure')
        self.assertIn('simulation',r['evidence']);self.assertEqual(r['row'],1)
        self.assertEqual(r['timing_observation'],'not_established')
        self.assertEqual(r['comparison'],'证据不足')

    def test_event_occurrence_counts_can_measure_period(self):
        t=np.arange(0.,21.);y=((t>=2)&(t<5)|(t>=12)&(t<15)).astype(float)
        e=edges(t,y,.5,True);self.assertEqual(len(e),2);self.assertEqual(e[1]['value']-e[0]['value'],10.)

    def test_numeric_units_are_from_saved_cards(self):
        self.assertAlmostEqual(numeric('1.2V'),1.2)
        self.assertAlmostEqual(numeric('7.5ns'),7.5e-9)
        with self.assertRaises(ValueError):numeric('{parameter}')

    def test_threshold_units_and_anchor_are_margin_specific(self):
        p=self.root/'run_config.json';p.write_text('{"threshold_mv":300}')
        c=dict(contract={'operation':'hold_snm'},threshold_sources=[dict(file=p.name,field='threshold_mv',unit='mV',recorded_value_s=.3)])
        r=common.resolve_threshold(c,self.root);self.assertEqual(r['state'],'bound');self.assertAlmostEqual(r['effective_v'],.3)
        self.assertNotIn('effective_s',r)
        c['threshold_sources'][0]['recorded_value_s']=.4
        self.assertEqual(common.resolve_threshold(c,self.root)['state'],'conflict')

    def test_margin_biases_are_operation_specific_not_read_timing(self):
        for op,wl,blb in [('hold_snm',0,1),('read_snm',1,1),('write_snm',1,0)]:
            with self.subTest(operation=op):
                text=f'''VWL WL VSS {wl}V
VBL BL VSS 1V
VBLB BLB VSS {blb}V
.subckt SRAM_6T_CELL_DISCONNECT_0_0 VDD VSS BL BLB WL
.ends
XSRAM_6T_CELL_DISCONNECT_0_0 VDD VSS BL BLB WL SRAM_6T_CELL_DISCONNECT_0_0
EV1 V1 VSS VOL='U+sqrt(2)*V(XSRAM_6T_CELL_DISCONNECT_0_0:QBD)'
EV2 V2 VSS VOL='-U+sqrt(2)*V(XSRAM_6T_CELL_DISCONNECT_0_0:QD)'
'''
                u=np.linspace(-.5,.5,201);gap=.3*np.sin(2*np.pi*u);gap[[0,-1]]=0.
                curves={'V1':gap,'V2':-gap}
                if op=='write_snm':
                    u=np.array([0.,.01,.02,.03,.04,.05])
                    gap=np.array([0.,.08,.12,.09,.04,.05])
                    curves={'V1':.5+gap/2,'V2':.5-gap/2}
                out,issue=self.result();out['original']['label']='margin_failure'
                case={'contract':dict(operation=op,vdd=1.,rows=1,cols=1,target=[0,0],cell_type='SRAM_6T_CELL')}
                result=margin_observation(out,case,text,u,lambda n:curves[n],{'state':'bound','effective_v':1.},issue,True)
                self.assertEqual(result['evidence']['margin']['biases']['WL'],wl)
                self.assertEqual(result['circuit_observation'],'dc_margin_only')
                self.assertEqual(result['comparison'],'支持原判断')
                if op!='write_snm':self.assertIn('diagonal_gap_diagnostic',result['evidence']['margin'])
                partial,partial_issue=self.result()
                def available_curve(name):
                    if name=='V2':raise ValueError('Missing saved curve')
                    return curves[name]
                incomplete=margin_observation(partial,case,text,u,available_curve,{'state':'bound','effective_v':1.},partial_issue,True)
                self.assertEqual(incomplete['comparison'],'证据不足')
                self.assertEqual(incomplete['evidence']['waveform']['nodes'],{'v1':'V1'})


    def test_definition_difference_is_not_a_wrong_label_or_condition_conflict(self):
        text="""VWL WL VSS 0V
VBL BL VSS 1V
VBLB BLB VSS 1V
.subckt SRAM_6T_CELL_DISCONNECT_0_0 VDD VSS BL BLB WL
.ends
XSRAM_6T_CELL_DISCONNECT_0_0 VDD VSS BL BLB WL SRAM_6T_CELL_DISCONNECT_0_0
EV1 V1 VSS VOL='U+sqrt(2)*V(XSRAM_6T_CELL_DISCONNECT_0_0:QBD)'
EV2 V2 VSS VOL='-U+sqrt(2)*V(XSRAM_6T_CELL_DISCONNECT_0_0:QD)'
"""
        u=np.linspace(-.5,.5,201);gap=.3*np.sin(2*np.pi*u);gap[[0,-1]]=0.
        original=float(np.max(abs(2*gap))/np.sqrt(2))
        case={'contract':dict(operation='hold_snm',vdd=1.,rows=1,cols=1,target=[0,0],cell_type='SRAM_6T_CELL')}
        def run(delta=0,condition_conflict=False):
            out,issue=self.result();out['original'].update(label='pass',metric_value=original+delta)
            if condition_conflict:issue('verification_condition_conflict','Changed original threshold')
            return margin_observation(out,case,text,u,lambda n:gap if n=='V1' else -gap,{'state':'bound','effective_v':.3},issue,True)
        r=run();self.assertEqual(r['comparison'],'定义不同')
        self.assertEqual(r['timing_observation'],'definition_not_comparable')
        self.assertEqual(r['conflict_categories'],[])
        self.assertEqual(r['original']['metric_value'],original)
        d=r['evidence']['margin']['definition_comparison']
        self.assertEqual(d['original_value_v'],original);self.assertFalse(d['label_error_inferred'])
        self.assertEqual(run(condition_conflict=True)['comparison'],'存在冲突')
        self.assertIn('measurement',run(delta=.1)['conflict_categories'])

    def test_write_margin_uses_one_crossing_constriction_not_closed_lobes(self):
        # Known piecewise-linear gap, one written-state crossing, then eye/narrowing.
        u=np.array([0.,.01,.02,.03,.04,.05]);gap=np.array([0.,.08,.12,.09,.04,.05])
        center=np.full(len(u),.5)
        result=write_margin_profile(u,center+gap/2,center-gap/2,1.)
        self.assertEqual(result['status'],'geometric_diagnostic')
        self.assertEqual(result['selection'],'constriction_after_resolved_eye_peak')
        self.assertEqual(result['chosen_saved_index'],4)
        self.assertAlmostEqual(result['volts'],.04/np.sqrt(2))
        result=write_margin_profile(u,center+.1+u,center-u,1.)
        self.assertEqual(result['status'],'write_profile_unresolved')

    def test_actual_options_temperature_is_bound_and_mismatch_is_separate(self):
        import zipfile
        with zipfile.ZipFile(ROOT/'workbench/fusion/tests/fixtures/historical_read_contracts.zip') as z:z.extractall(self.root)
        case=json.loads((self.root/'manifest.json').read_text())['cases'][2]
        case.update(from_experiment=True,batch_rows=3,experiment_config={'temperature_c':27},metric_column='read_delay_s')
        case['sha256']={}
        original=common.verify(case,self.root,{})
        self.assertEqual(original['evidence']['temperature']['saved_c'],[27.])
        self.assertNotIn('verification_condition',original['conflict_categories'])
        self.assertEqual(original['comparison'],'证据不足')
        self.assertTrue(any('Missing saved restore node' in x['detail'] for x in original['issues']))
        case['experiment_config']['temperature_c']=45
        changed=common.verify(case,self.root,{})
        self.assertEqual(changed['comparison'],'存在冲突')
        self.assertIn('verification_condition',changed['conflict_categories'])


    def test_closeout_three_configs_keep_fixed_scope_and_single_batches(self):
        import server
        from yield_estimation.evaluation.experiment import child_configs
        request=json.loads((ROOT/'docs/research/sample_verification/closeout_suite.json').read_text())
        self.assertEqual(request['time_limit_seconds'],330)
        self.assertEqual(len(request['experiments']),3)
        caps=[];modes=[];seeds=[]
        for item in request['experiments']:
            c=server.preview(item['config'])['config'];children=list(child_configs(c))
            self.assertEqual(len(children),1)
            profile,seed,child=children[0]
            self.assertEqual(profile['algorithm'],'mc')
            self.assertEqual(child['batch_size'],child['budget'])
            self.assertEqual(child['threshold_ns'],1)
            self.assertEqual(item['references'],[])
            self.assertEqual(c['execution']['task_timeout_seconds'],90)
            self.assertEqual(c['execution']['task_kill_grace_seconds'],10)
            caps.append(child['budget']);modes.append((child['circuit']['variation_mode'],profile['mode']));seeds.append(seed)
        self.assertEqual(caps,[2,2,1]);self.assertEqual(sum(caps)*3,15)
        self.assertEqual(seeds,[2026112621,2026112622,2026112623])
        self.assertEqual(modes,[('custom','reference'),('custom','reference'),('nominal','legacy')])

    def test_res_actual_rows_and_model_values_are_not_regenerated(self):
        from verify_saved_operation import sampled_input
        p=self.root/'deck.sp.res'
        deck='MONE D G S B NMOS l=1e-7 w=1e-7\n'
        case={'row':1,'batch_rows':2}
        for start in (0,1):
            p.write_text(f'STEP NMOS:VTH0 NMOS:U0 NMOS:VOFF\n{start} .4 .04 -.1\n{start+1} .5 .05 -.2\nEnd of Xyce(TM) Parameter Sweep\n')
            r=sampled_input(case,self.root,{'sampled_parameters':p},deck)
            self.assertEqual(r['parameters']['NMOS:U0'],.05)
            self.assertEqual(r['zero_based_row'],1)
        p.write_text('STEP NMOS:U0\n0 .04\n0 .05\n')
        with self.assertRaisesRegex(ValueError,'STEP'):sampled_input(case,self.root,{'sampled_parameters':p},deck)

    def test_per_device_audit_is_bound_to_actual_hierarchical_mos(self):
        from verify_saved_operation import sampled_input
        p=self.root/'deck.res';p.write_text('STEP NMOS:VTH0 NMOS:U0 NMOS:VOFF\n0 .4 .04 -.1\n')
        audit=self.root/'audit.csv';audit.write_text('model_name,hier_path,mos_name\nNMOS,__top__,MONE\n')
        case={'row':0,'batch_rows':1};files={'sampled_parameters':p,'device_audit':audit}
        self.assertEqual(len(sampled_input(case,self.root,files,'MONE D G S B NMOS\n')['bindings']),1)
        with self.assertRaisesRegex(ValueError,'MOS binding'):sampled_input(case,self.root,files,'MONE D G S B OTHER\n')

    def test_nominal_uses_recorded_model_snapshot_only(self):
        from verify_saved_operation import sampled_input
        p=self.root/'input.spice';p.write_text('.model NMOS nmos vth0=.4 u0=.04 voff=-.1\n')
        case={'row':0,'batch_rows':1,'experiment_config':{'circuit':{'variation_mode':'nominal'}},'recorded_inputs_unchanged':True,'model_inputs':[dict(role='model',include='/original/models.spice')]}
        deck='.include /original/models.spice\nMONE D G S B NMOS\n'
        r=sampled_input(case,self.root,{'model':p},deck)
        self.assertEqual(r['parameters']['NMOS:VTH0'],.4)
        p.write_text('.model NMOS nmos level=54\n\n* technology\n+ vth0=.4\n* physical parameters\n\n+ u0=.04\n+ voffl=0 voff=-.1\n.model PMOS pmos vth0=-.4 u0=.02 voff=-.12\n')
        r=sampled_input(case,self.root,{'model':p},deck)
        self.assertEqual(r['parameters']['NMOS:VTH0'],.4)
        self.assertEqual(r['parameters']['NMOS:U0'],.04)
        self.assertEqual(r['parameters']['NMOS:VOFF'],-.1)
        p.write_text('.model NMOS nmos level=54\n* missing u0 is not a default\n+ vth0=.4 voff=-.1\n')
        with self.assertRaisesRegex(ValueError,'not explicitly saved'):sampled_input(case,self.root,{'model':p},deck)
        case['recorded_inputs_unchanged']=False
        with self.assertRaisesRegex(ValueError,'unchanged'):sampled_input(case,self.root,{'model':p},deck)


class TargetProbeExportTests(unittest.TestCase):
    def test_real_generated_decks_print_interior_column_and_row_controls(self):
        from contextlib import redirect_stdout
        import io
        from unittest.mock import patch
        sys.path.insert(0,str(ROOT))
        from yield_estimation.evaluation.run import build_evaluation_case,evaluation_circuit_options,normalize_config
        class BeforeSolver(RuntimeError):pass
        for cell,op,row,mux in [('6t','read',1,False),('10t','write',0,False),('6t','read',1,True),('10t','read',1,True)]:
            with self.subTest(cell=cell),tempfile.TemporaryDirectory() as temp,redirect_stdout(io.StringIO()):
                folder=Path(temp)
                config=normalize_config(dict(case='sram_'+cell+'_'+op,corner='TT',vdd=1.,temperature_c=27,relative_std=.05,u0_positive=True,threshold_ns=1,batch_size=1,budget=1,seed=17,circuit=dict(array=[2,4,mux],target=[row,2],cell_type='SRAM_'+cell.upper()+'_CELL',real_cell_mode=0,variation_mode='custom')))
                options=evaluation_circuit_options(config)
                with patch('utils.xyce.execute_xyce',side_effect=BeforeSolver('No circuit solve')) as blocked:
                    means,process,bench=build_evaluation_case(config,options,folder,{})
                    with self.assertRaises(BeforeSolver):bench.run_mc_simulation(operation=op,target_row=row,target_col=2,mc_runs=1,temperature=27,vars=process.sample(1),process_param_format='.17g')
                self.assertEqual(blocked.call_count,1)
                deck=next(folder.glob('*.sp')).read_text().upper()
                printed='\n'.join(line for line in deck.splitlines() if line.startswith('.PRINT TRAN'))
                for node in ('PRE_LINE_TAP2','W_EN_LINE_TAP2','S_EN_LINE_TAP2','SA_ISO_LINE_TAP2','WL_EN_LINE_TAP'+str(row)):
                    self.assertIn('V('+node+')',printed)
                if mux:
                    self.assertIn('V(SEL0_LINE_TAP2)',printed);self.assertIn('V(SEL1_LINE_TAP2)',printed)


if __name__=='__main__':unittest.main()

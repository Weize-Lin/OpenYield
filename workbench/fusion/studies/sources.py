"""Typed, versioned views of the published evidence, with row locators.

CSV row numbers include the header. File digests normalize Git line endings.
No client-supplied path is ever resolved by the web service.
"""
import csv
import hashlib
import io
import json
import math
from datetime import datetime, timezone
from pathlib import Path

from . import DATASET, VERSION
from .statistics_core import EvidenceError, number, require, metrics

ROOT = Path(__file__).resolve().parents[3] / 'docs' / 'research'
EFIAL = 'algorithm_extension/efial_cumulative_20261222/'
THRESHOLD = 'threshold_study/'
SEVEN = 'algorithm_extension/seven_current_summary.csv'
MATH = 'independent_checks_20261217.json'
DIAG = 'independent_diagnostics_20261217.json'
MODEL = '9b358d5af4a969047232d1ff3c14fb490647631486609955d90a6f2fb9ce1ab6'
HISTORY = ('bounded256', 'cumulative')
GROUPS = ('A', 'B', 'C')
SIDES = ('one_side', 'two_sides')
FIVE = ('mc','mnis','ais','acs','hscs')
LABELS = dict(bounded256='最近 256 点', cumulative='累计全部', ais='默认 AIS',
              ais_target60='AIS · 正常抽样 60%', ais_width1='AIS · 核宽 1σ')
REVISIONS = dict(bounded256='9c14207932d2c5747f4b43f3592fcad2a8dab380',
                 cumulative='9095cea6906e2cc58241adaad7c9c413d042455c')


def close(x, y, at):
    require(math.isclose(number(x, at), number(y, at), rel_tol=1e-9, abs_tol=1e-13),
            'inconsistent_value', at, f'原值 {x} 和复算值 {y} 不一致')


def exact_keys(observed, expected, at):
    missing, extra = set(expected)-set(observed), set(observed)-set(expected)
    require(not (missing or extra), 'missing_or_unexpected', at,
            f'缺少 {len(missing)} 项 {sorted(missing)[:3]}，多出 {len(extra)} 项 {sorted(extra)[:3]}')


def add(mapping, key, value, at):
    require(key not in mapping, 'duplicate_key', at, f'编号重复 {key}，无法唯一配对')
    mapping[key] = value


def reject_duplicate_fields(fields):
    row = {}
    for k,v in fields:
        add(row, k, v, 'JSON')
    return row


class Source:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.loaded = {}
        self.digests = {}
        self.manifest = self.json('study_manifest_v1.json')
        require(self.manifest['dataset']==DATASET, 'wrong_version', 'study_manifest_v1.json','资料版本与程序不一致')

    def read(self, path):
        if path not in self.loaded:
            try:
                content = (self.root / path).read_bytes().replace(b'\r\n', b'\n')
            except OSError as exc:
                raise EvidenceError('source_unavailable', path, '缺少或无法读取该文件，请恢复同版本材料') from exc
            self.digests[path] = hashlib.sha256(content).hexdigest()
            self.loaded[path] = content.decode('utf-8-sig')
        return self.loaded[path]

    def json(self, path):
        try:
            return json.loads(self.read(path), object_pairs_hook=reject_duplicate_fields,
                              parse_constant=lambda x:number(x,path))
        except json.JSONDecodeError as e:
            raise EvidenceError('invalid_json',path+':'+str(e.lineno),'JSON 格式错误') from e

    def rows(self,path):
        reader = csv.DictReader(io.StringIO(self.read(path)))
        columns = reader.fieldnames
        require(columns and len(columns)==len(set(columns)), 'invalid_header',path,'缺少或重复表头')
        for row in reader:
            at = path+':'+str(reader.line_num)
            require(None not in row and None not in row.values(), 'invalid_row',at,'列数错误')
            yield row, at

    def finish(self, result):
        for key,digest in self.digests.items():
            if key != 'study_manifest_v1.json':
                require(self.manifest['sources'].get(key)==digest,'source_changed',key,
                        '文件与登记版本不符。请查验来源、版本和计量单位，勿混合批次。')
        result.update(dataset=DATASET, analyzer=VERSION, source_commit=self.manifest['base_commit'],
                      generated_utc=datetime.now(timezone.utc).isoformat(), sources=dict(self.digests),
                      digest_rule='sha256 / CRLF → LF', calls=dict(xyce=0, model=0, training=0))
        return result

    def model_plan(self):
        plan = self.json(THRESHOLD+'plan.json')
        require(plan['model_sha']==MODEL,'wrong_model','plan.json/model_sha','固定 v3 模型标记不匹配')
        seeds = plan['seeds']
        require(seeds and len(seeds)==len(set(seeds)) and all(type(s) is int for s in seeds),
                'invalid_seeds','plan.json','种子列表为空、重复或无效')
        refs = {}
        for i, ref in enumerate(self.json(THRESHOLD+'references.json')):
            g = ref['group']
            at = THRESHOLD+'references.json#/'+str(i)
            add(refs,g,dict(ref,locator=at),at)
            require(g in GROUPS, 'unknown_group',at,'未知门槛组')
            close(ref['threshold_mv'],plan['thresholds_v'][g]*1000,at+'/threshold_mv (mV)')
            for kind in ('model','real'):
                n = number(ref[kind+'_n'],at,1,True)
                fails = number(ref[kind+'_failures'],at,0,True)
                close(ref[kind+'_p'],fails/n,at+'/'+kind+'_p')
                a,b=ref[kind+'_ci']
                require(0<=a<=fails/n<=b<=1, 'invalid_reference',at,'参考值不在区间内')
            refs[g].update(id='v3-million-'+g, source='fixed_model_mc', threshold_unit='mV', operator='<',
                           threshold_origin='原实验要求' if g=='A' else
                           '同批十万条 Xyce 保持裕量的'+('1%' if g=='B' else '0.1%')+'分位点')
        exact_keys(refs,GROUPS,'references.json')
        return plan, refs

    def extension(self, plan):
        ext = self.json('new_estimators/configurations.json')
        require(ext['seeds']==plan['seeds'] and ext['budget_per_algorithm']==plan['budget'] and
                ext['budget_unit']=='algorithm_draws', 'different_plan','configurations.json','种子或预算协议有差异')
        return ext

    def model_condition(self, group, plan, ref):
        e = self.extension(plan)['experiment']
        c = e['circuit']
        return dict(source='model_v3', model_sha=plan['model_sha'], group=group,
                    operation=c['operation'], cell=c['cell_type'], array=c['array'][:2], target=c['target'],
                    corner=e['corner'], vdd=e['vdd'], temperature_c=e['temperature_c'],
                    relative_std=e['relative_std'], w_rc=c['w_rc'], real_cell_mode=c['real_cell_mode'],
                    u0_positive=e['u0_positive'], threshold=ref['threshold_mv'], unit='mV', operator='<',
                    reference=ref['id'], budget=plan['budget'], protocol='algorithm_draws')

    def efial(self, group):
        plan,refs = self.model_plan()
        require(group in GROUPS,'unknown_group','group','门槛组应为 A、B 或 C')
        cap, seeds = plan['budget'], plan['seeds']
        ref = refs[group]
        conditions = self.model_condition(group,plan,ref)
        expected = {(v,s) for v in HISTORY for s in seeds}
        rows, stages, integrity = {}, {}, {}
        for row,at in self.rows(EFIAL+'runs.csv'):
            if row['group']!=group:
                continue
            version, seed = row['history'], number(row['seed'],at,0,True)
            require(version in HISTORY and row['id']==f'cum_{group}_efial_{seed}', 'wrong_identity',at,
                    '版本、门槛组、种子与记录编号不一致')
            require(row['status']=='complete', 'incomplete_run',at,'该轮未完整结束')
            queries = number(row['total_queries'],at,0,True)
            formal = number(row['formal_samples'],at,0,True)
            require(queries==cap and formal==cap*6//10, 'cost_mismatch',at,'查询或正式样本数与历史计划不符')
            item = dict(estimate=number(row['estimate'],at,0), queries=queries, formal=formal,
                        pilot=queries-formal, seconds=number(row['seconds'],at,0),
                        max_share_pct=number(row['max_contribution_percent'],at,0), status=row['status'],
                        pilot_failures=number(row['initial_failures'],at,0,True), record_id=row['id'],
                        variant=version, seed=seed, locator=at)
            add(rows,(version,seed),item,at)
        exact_keys(rows,expected,EFIAL+'runs.csv')
        costs = (40000,50000,cap)
        for row,at in self.rows(EFIAL+'stages.csv'):
            if row['group']==group:
                key = (row['history'],number(row['seed'],at,0,True),number(row['cost'],at,1,True))
                add(stages,key,dict(estimate=number(row['estimate'],at,0),locator=at),at)
        exact_keys(stages,{(*k,c) for k in expected for c in costs},EFIAL+'stages.csv')
        flags = ['retained_all_failures','pilot_parameters_identical','all_target_draws_identical',
                 'first_formal_batch_identical']
        for row,at in self.rows(EFIAL+'paired_integrity.csv'):
            if not row['id'].startswith(f'cum_{group}_'):
                continue
            for field in flags:
                require(row[field]=='True','unverified_pair',at,f'缺少配对依据 {field}')
            add(integrity,row['id'],dict(locator=at,retained=number(row['used_count'],at,1,True),
                                         **{k:True for k in flags}),at)
        exact_keys(integrity,{v['record_id'] for v in rows.values()},EFIAL+'paired_integrity.csv')
        for key,r in rows.items():
            trace = {str(c):stages[(*key,c)] for c in costs}
            close(r['estimate'],trace[str(cap)]['estimate'],r['locator'])
            close(r['pilot_failures']/r['pilot'],trace['40000']['estimate'],r['locator']+'/pilot')
            close(trace['40000']['estimate'],stages['bounded256',key[1],40000]['estimate'],r['locator'])
            r.update(stages=trace, pairing=integrity[r['record_id']])
        summaries = {}
        for row,at in self.rows(EFIAL+'summary.csv'):
            if row['group']!=group:
                continue
            version, cost = row['history'],number(row['cost'],at,1,True)
            require(version in HISTORY and cost in costs,'unknown_stage',at,'未知阶段或历史方案')
            stats = metrics([stages[version,s,cost]['estimate'] for s in seeds],ref['model_p'])
            for k,v in [('available',stats['n']),('planned',len(seeds)),('mean_percent',100*stats['mean']),
                        ('MRE_percent',stats['mre_pct']),('MAE_pp',stats['mae_pp']),('std_pp',stats['sd_pp'])]:
                close(row[k],v,at+'/'+k)
            add(summaries,(version,cost),dict(stats,locator=at),at)
        exact_keys(summaries,{(v,c) for v in HISTORY for c in costs},EFIAL+'summary.csv')
        return dict(seeds=seeds, conditions=conditions, reference=ref,
                    stages=[dict(cost=c,phase='先导' if c==costs[0] else '含正式抽样',
                                 **{v:summaries[v,c] for v in HISTORY}) for c in costs],
                    variants={v:{s:rows[v,s] for s in seeds} for v in HISTORY})

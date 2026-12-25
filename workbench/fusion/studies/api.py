"""Fixed read-only study routes shared with the browser and command line."""
import re

from . import DATASET, VERSION
from .comparison import comparison
from .model_cases import seven, sensitivity, cost_grid
from .math_cases import math_summary
from .report import FORMATS, render, fragments
from .statistics_core import EvidenceError, require
from .sources import ROOT, Source


def params(query, **defaults):
    require(set(query)<=set(defaults) and all(len(v)==1 for v in query.values()),
            'bad_query','query','存在未知参数或重复参数')
    return {k:query[k][0] if k in query else v for k,v in defaults.items()}


def route(handler, path, query, root=ROOT):
    try:
        if path == '/api/studies':
            params(query)
            src=Source(root)
            plan,_=src.model_plan()
            checks=src.json('independent_checks_20261217.json')
            records = src.finish(dict(studies=[
                dict(id='efial', source='fixed_model_v3', groups=list(plan['thresholds_v']),
                     seeds=len(plan['seeds']), budget=plan['budget'], limitations='缺逐点权重与真实电路复测'),
                dict(id='ais', source='analytic', groups=sorted({g['case'] for g in checks['math']['confirm']['groups']}),
                     budget=checks['math']['confirm']['cap'], limitations='候选未获电路验证')],
                formats=list(FORMATS)))
            return handler.send_data(records)
        if path == '/api/studies/model/explain':
            from .model_cases import explain
            q=params(query,group='C',method='ais')
            return handler.send_data(explain(Source(root),**q))
        if path == '/api/studies/model/table':
            params(query)
            return handler.send_data(seven(Source(root)))
        if path == '/api/studies/model/sensitivity':
            q=params(query,group='B',baseline='mc',candidate='acs',point=None)
            return handler.send_data(sensitivity(Source(root),**q))
        if path == '/api/studies/model/cost':
            q=params(query,group='C',target=10,coverage=100,consecutive=1)
            return handler.send_data(cost_grid(Source(root),**q))
        if path == '/api/studies/ais/summary':
            q=params(query,case='one_side',batch='confirm')
            return handler.send_data(math_summary(Source(root),**q))
        match = re.fullmatch(r'/api/studies/(efial|ais)/(comparison|export|evidence/([0-9]{1,16}))',path)
        if not match:
            return handler.send_data(dict(error="未登记的资料或操作。"),404)
        study,action,seed = match.groups()
        q=params(query,group='C' if study=='efial' else 'two_sides', baseline=None, candidate=None,
                 version=VERSION, dataset=DATASET, format='json')
        require(q['version']==VERSION and q['dataset']==DATASET,'wrong_version','version','请重新读取资料和分析版本')
        report=comparison(study,q['group'],q['candidate'],root,q['baseline'])
        if seed:
            item=next((p for p in report['comparison']['pairs'] if str(p['seed'])==seed),None)
            if not item:
                return handler.send_data(dict(error='该组未找到此种子。'),404)
            return handler.send_data(dict(pair=item, **{k:report[k] for k in (
                'dataset','analyzer','generated_utc','conditions','reference','sources','units','variants')}))
        fmt=q['format']
        if action=='comparison':
            require(fmt in ('json','fragment'),'wrong_format','format','请选择 JSON 或网页详情')
            if fmt=='fragment':
                return handler.send_data(dict(html=fragments(report),dataset=DATASET,analyzer=VERSION))
            return handler.send_data(report)
        require(fmt in FORMATS,'wrong_format','format','不支持该格式')
        filename=f'openyield-{study}-{report["group"]}-{report["candidate"]}.{fmt}'
        return handler.send_data(render(report,fmt).encode('utf8'),content_type=FORMATS[fmt]+'; charset=utf-8',
                                 filename=filename)
    except EvidenceError as exc:
        return handler.send_data(dict(error=str(exc),issue=exc.issue,dataset=DATASET,analyzer=VERSION),400)
    except (KeyError, TypeError, IndexError, ValueError, ArithmeticError, OSError) as exc:
        return handler.send_data(dict(error='研究记录格式或字段不完整，请检查对应的资料清单。', reason=type(exc).__name__),400)

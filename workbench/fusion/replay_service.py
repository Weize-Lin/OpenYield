"""Only published analytic tasks under the configured local root can be replayed."""
from importlib.util import find_spec
from pathlib import Path
from threading import Lock
import uuid

from .studies.sources import Source, DIAG, MATH, SIDES
from .studies.statistics_core import require


class SavedMath:
    def __init__(self, root, output, demo=False):
        self.root=Path(root).resolve() if root else None
        self.output=Path(output)
        self.demo=demo
        self.lock=Lock()

    def options(self):
        src=Source()
        diag=src.json(DIAG)
        checks=src.json(MATH)
        options={}
        deps=[m for m in ('numpy','scipy') if find_spec(m) is None]
        for batch in ('base','confirm'):
            item=diag[batch]
            ready=self.root and (self.root/batch/'plan.json').is_file()
            message=('演示模式不创建复算记录。' if self.demo else
                     '缺少 '+batch+'/plan.json 和对应批次原件。请在启动时指定 --replay-root。' if not ready else
                     '缺少依赖 '+', '.join(deps) if deps else '')
            options[batch]=dict(ready=not message,reason=message,
                                methods=list(item['parameters']),seeds=item['plan']['seeds'],
                                cases=item['plan']['cases'],cap=checks['math'][batch]['cap'],
                                plan_sha256=item['plan_sha256'])
        return src.finish(dict(batches=options))

    def check(self, request):
        require(set(request)=={'batch','case','method','seed'},'invalid_request','replay','请选择批次、题型、方法和种子')
        batch,case,method,seed=(request[k] for k in ('batch','case','method','seed'))
        require(batch in ('base','confirm') and case in SIDES and type(seed) is int and isinstance(method,str),
                'invalid_case','replay','仅支持登记的数学记录')
        opts=self.options()['batches'][batch]
        require(opts['ready'],'missing_raw_records',batch,opts['reason'])
        require(method in opts['methods'] and seed in opts['seeds'],'unregistered_profile',batch,
                '方法或种子不在原计划中，无法套用该复算规则。')
        base=(self.root/batch).resolve()
        require(base.parent==self.root,'invalid_root','replay','旧目录映射与登记位置不一致')
        if not self.lock.acquire(blocking=False):
            raise ValueError('正在进行另一项离线核对，请稍后重试。')
        try:
            from workbench.core.five_replay import replay
            from research.surrogate.common import write_json
            result=replay(base,case,method,seed)
            result['receipt']=uuid.uuid4().hex
            dest=self.output/result['receipt']
            dest.mkdir(parents=True,exist_ok=False)
            write_json(dest/'review.json',result)
            return result
        finally:
            self.lock.release()

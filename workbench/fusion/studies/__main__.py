"""Generate reproducible reports from the repository's read-only research tables."""
import argparse
import json
from pathlib import Path
from .comparison import comparison
from .report import render, FORMATS
from .sources import ROOT, GROUPS, SIDES
from .statistics_core import EvidenceError


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,required=True,help='Directory must not exist')
    cli.add_argument('--case', choices=['efial','ais','all'],default='all')
    cli.add_argument('--source',type=Path,default=ROOT)
    args=cli.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    cases=[]
    if args.case in ('all','efial'):
        cases += [('efial',g,'cumulative') for g in GROUPS]
    if args.case in ('all','ais'):
        cases += [('ais',g,v) for g in SIDES for v in ('ais_target60','ais_width1')]
    errors=[]
    for kind,g,candidate in cases:
        key = '-'.join((kind,g,candidate))
        try:
            data=comparison(kind,g,candidate,root=args.source)
            stats=data['comparison']
            for ext in FORMATS:
                (args.output/(key+'.'+ext)).write_bytes(render(data,ext).encode('utf8'))
            print(key,stats['valid'],stats['improved'],stats['tied'],stats['worse'],stats['mean_gain'])
        except EvidenceError as exc:
            errors.append(dict(case=key,**exc.issue))
        except (KeyError,TypeError,ValueError,IndexError,ArithmeticError) as exc:
            errors.append(dict(case=key,code='invalid_input',message=type(exc).__name__))
    if errors:
        (args.output/'errors.json').write_text(json.dumps(errors,ensure_ascii=False,indent=2), encoding='utf8')
        raise SystemExit('One or more studies could not be verified. See errors.json.')


if __name__=='__main__':
    main()

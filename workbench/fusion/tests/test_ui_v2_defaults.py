"""Frontend defaults must mirror the five current production modules."""
import ast
import json
from pathlib import Path
import re
import unittest
ROOT=Path(__file__).resolve().parents[3]
class UIDefaultContract(unittest.TestCase):
    def test_defaults_match_production_modules(self):
        src=(ROOT/'workbench/fusion/public/workbench-ui.js').read_text()
        saved=json.loads(re.search(r'const DEFAULTS = (.*);',src).group(1))
        for name in ('MC','MNIS','AIS','ACS','HSCS'):
            tree=ast.parse((ROOT/f'yield_estimation/model_lib/{name}.py').read_text())
            actual=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='DEFAULT_PARAMETERS' for t in n.targets))
            self.assertEqual(saved[name.lower()],actual,name)
    def test_html_ids_remain_unique(self):
        from html.parser import HTMLParser
        ids=[]
        class Parser(HTMLParser):
            def handle_starttag(self,tag,attrs):
                ids.extend(v for k,v in attrs if k=='id')
        Parser().feed((ROOT/'workbench/fusion/public/index.html').read_text())
        self.assertEqual(len(ids),len(set(ids)))
        app=(ROOT/'workbench/fusion/public/app.js').read_text()
        required=set(re.findall(r'\$\("([\w-]+)"\)',app))
        required={x for x in required if not x.endswith('-') and not x.startswith('alg-')}
        self.assertFalse(required-set(ids),required-set(ids))
if __name__=='__main__':unittest.main()

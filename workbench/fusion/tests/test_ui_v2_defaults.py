"""The browser receives parameters from the production catalog."""
from pathlib import Path
import re
import unittest
from yield_estimation.evaluation.algorithm_registry import catalog, implementation

ROOT=Path(__file__).resolve().parents[3]
class UIDefaultContract(unittest.TestCase):
    def test_defaults_match_production_modules(self):
        saved={entry["id"]:entry for entry in catalog()}
        self.assertTrue({"mc","mnis","ais","acs","hscs","efial","fusis","opt"} <= saved.keys())
        for name, entry in saved.items():
            self.assertEqual(entry["defaults"], implementation(name).DEFAULT_PARAMETERS, name)
            self.assertEqual(set(entry["parameters"]),set(entry["defaults"]),name)
        self.assertEqual(saved["ais"]["defaults"]["gaussian_std_scale"],.5)
        self.assertEqual(saved["acs"]["defaults"]["gaussian_per_round"],512)
        self.assertEqual(saved["acs"]["defaults"]["target_per_round"],128)
        self.assertEqual(len(saved["hscs"]["defaults"]["radii"]),15)
        self.assertEqual(saved["mc"]["defaults"]["batch_size"],64)
        self.assertEqual(saved["efial"]["defaults"]["max_anchor_history"],0)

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

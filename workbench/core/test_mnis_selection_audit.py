"""Known-answer checks for MNIS summary auditing, not new circuit samples."""
import io
import math
from pathlib import Path
import tarfile
import tempfile
import unittest

from workbench.core import mnis_selection_audit as module


class MnisContextAuditTests(unittest.TestCase):
    def test_display_rounding_respects_scientific_precision(self):
        self.assertTrue(module.display_matches("2.87E-05",2.8657960053028087e-05))
        self.assertTrue(module.display_matches("0.01709511",0.017095110212245017))
        self.assertFalse(module.display_matches("0.01709511",0.017096))
        self.assertFalse(module.display_matches("NaN",0.1))

    def test_blank_csv_rows_are_not_trials(self):
        rows=module.parse_csv("group,seed,pfail\nfirst4,1,0.1\n,,\n,,\n")
        self.assertEqual(len(rows),3)
        visible=[r for r in rows if any(str(v or "").strip() for v in r.values())]
        self.assertEqual(len(visible),1)

    def rows(self,probabilities):
        return [dict(seed=i,pfail=p,weight_ess=1.0,low_weight_warning=False) for i,p in enumerate(probabilities)]

    def test_mean_does_not_replace_median_or_error(self):
        values=self.rows([0]*9+[0.1341641903])
        stats=module.group_statistics(values,0.1422)
        self.assertAlmostEqual(stats["mean_percent"],1.341641903)
        self.assertEqual(stats["median_percent"],0)
        self.assertAlmostEqual(stats["mae_percentage_points"],14.22-1.341641903)
        self.assertEqual(module.group_statistics(values[:-1],0.1422)["mean_percent"],0)

    def test_pairing_requires_seed_identity(self):
        a=self.rows([0.01,0.02]);b=self.rows([0.03,0.04])
        result=module.paired_statistics(a,b,0.1)
        self.assertAlmostEqual(result["mean_improvement_percentage_points"],2)
        self.assertEqual(result["improved"],2)
        b[0]["seed"]=99
        with self.assertRaises(ValueError):module.paired_statistics(a,b,0.1)

    def test_warning_absence_does_not_enter_error_metric(self):
        records=self.rows([0.00001,0.13])
        result=module.group_statistics(records,0.1422)
        self.assertEqual(result["low_weight_warning_count"],0)
        self.assertGreater(result["mae_percentage_points"],7)
        self.assertEqual(result["min_weight_ess"],1)

    def test_equal_contribution_different_denominator_changes_estimate(self):
        contribution=0.02
        old=contribution/251;new=contribution/239
        self.assertAlmostEqual(new/old,251/239)
        self.assertAlmostEqual(old*251,new*239)

    def test_ess_bound_is_mathematical_concentration(self):
        weights=[1000,1,1]
        ess=sum(weights)**2/sum(x*x for x in weights)
        maximum_share=max(weights)/sum(weights)
        self.assertGreaterEqual(maximum_share,1/ess)
        self.assertGreater(1/1.0031010672919445,0.9969)

    def archive(self,path,name,link=False):
        with tarfile.open(path,"w:gz") as archive:
            entry=tarfile.TarInfo(name)
            if link:
                entry.type=tarfile.SYMTYPE;entry.linkname="/etc/passwd";archive.addfile(entry)
            else:
                raw=b'{"fixture":true}';entry.size=len(raw);archive.addfile(entry,io.BytesIO(raw))

    def test_tar_paths_never_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"unsafe.tar.gz"
            self.archive(path,"../outside.json")
            with self.assertRaises(ValueError):module.read_archive(path)
            self.assertFalse((Path(directory).parent/"outside.json").exists())

    def test_tar_links_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"unsafe.tar.gz";self.archive(path,"symlink",True)
            with self.assertRaises(ValueError):module.read_archive(path)

    def test_tar_members_are_read_as_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"safe.tar.gz";self.archive(path,"nested/value.json")
            content=module.read_archive(path)
            self.assertEqual(module.parse_json(content["nested/value.json"]),{"fixture":True})
            self.assertFalse((Path(directory)/"nested").exists())


if __name__=="__main__":
    unittest.main()

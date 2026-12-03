"""Evidence-boundary checks: summaries cannot certify unavailable raw densities."""
import io
import json
import math
from pathlib import Path
import tarfile
import tempfile
import unittest

from workbench.core.ais_audit import audit_server_archive


class AISArchiveAuditTests(unittest.TestCase):
    def archive(self, changes=None):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'sample.tar.gz'
        summary = dict(algorithm='repository_AIS_configured_proposal', seed=1,
            pfail_estimate=1e-14, original_estimate=dict(pfail=1e-14, FOM=.01),
            log10_pfail=-14., diagnostics=dict(estimation_draws_evaluated=3, numeric_status='representable'),
            algorithm_requested_samples=8, simulator_returned_samples=8, simulator_submitted_samples=8,
            phase_samples=dict(initialization=4, recheck=1, estimation=3))
        summary.update(changes or {})
        with tarfile.open(path, 'w:gz') as stream:
            data = json.dumps(summary).encode()
            member = tarfile.TarInfo('case/ais/run_summary.json')
            member.size = len(data)
            stream.addfile(member, io.BytesIO(data))
        return path

    def test_absent_raw_evidence_is_not_passed(self):
        result = audit_server_archive(self.archive())
        states = {c['id']: c['status'] for c in result['checks']}
        self.assertEqual(states['raw_density_replay'], 'insufficient_evidence')
        self.assertEqual(result['ais_formal'], 3)
        self.assertEqual(result['ais_requested'], 8)

    def test_sample_accounting_mismatch_is_detected(self):
        result = audit_server_archive(self.archive(dict(simulator_returned_samples=7)))
        self.assertFalse(result['rows'][0]['accounting_agrees'])

    def test_original_and_log_estimate_must_agree(self):
        result = audit_server_archive(self.archive(dict(log10_pfail=-13.)))
        self.assertFalse(result['rows'][0]['summary_arithmetic_agrees'])

    def test_underflow_is_not_reported_representable(self):
        result = audit_server_archive(self.archive(dict(
            pfail_estimate=None, original_estimate=dict(pfail=0.),
            diagnostics=dict(estimation_draws_evaluated=3, numeric_status='underflow'))))
        # A malformed or genuinely underflowed summary must fail rather than silently score zero.
        self.assertFalse(result['rows'][0]['summary_arithmetic_agrees'])

    def test_empty_archive_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'No repository AIS'):
            audit_server_archive(self.archive(dict(algorithm='MC')))


if __name__ == '__main__':
    unittest.main()

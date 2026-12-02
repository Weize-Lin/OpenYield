"""Software fixtures for the saved verifier bridge; no electrical simulations."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from workbench.core import saved_checks as module


class SavedChecksTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.verifier = self.base / "verifier"
        self.verifier.mkdir()
        self.run = self.base / "run"
        self.run.mkdir()
        for name in ("run_config.json", "run_summary.json", "samples.csv"):
            (self.run / name).write_text("{}" if name.endswith("json") else "sample,outcome\n1,pass\n")
        self.request = dict(schema_version=1, verifier_root=str(self.verifier), run_dir=str(self.run), timeout_seconds=10)
        self.identity = dict(root=str(self.verifier), git_revision="a" * 40, tracked_files_modified=False,
                             dependency_sha256={"tools/verify_saved_6t_read.py": "1" * 64})

    def payload(self, comparisons, **kwargs):
        result = dict(new_solver_calls=0, evidence_unchanged=True,
                      results=[dict(id=str(i), comparison=value, original=dict(label="margin_failure"),
                                    issues=[], evidence={}) for i, value in enumerate(comparisons)])
        result.update(kwargs)
        return result

    def invoke(self, payload=None, code=0, timeout=False):
        def call(command, cwd, log_path, seconds):
            self.assertEqual(Path(command[2]), self.verifier / "tools/verify_saved_6t_read.py")
            self.assertNotIn("Xyce", command)
            self.assertEqual(seconds, 10)
            Path(log_path).write_text("original verifier fixture output\n")
            if payload is not None:
                out = Path(command[-1]);out.mkdir()
                (out / "evidence.json").write_text(json.dumps(payload, ensure_ascii=False))
            return dict(returncode=code, timed_out=timeout, elapsed_seconds=0.1)
        return call

    def execute(self, payload=None, request=None, **kwargs):
        destination = self.base / "output"
        with patch.object(module, "_identity", return_value=self.identity), patch.object(module, "_invoke", side_effect=self.invoke(payload, **kwargs)):
            report = module.run_saved_check(request or self.request, destination)
        self.assertEqual(json.loads((destination / "feedback.json").read_text()), report)
        self.assertTrue((destination / "report.md").is_file())
        self.assertIs(report["ranking_eligible"], False)
        return report, destination

    def test_original_failure_can_be_successfully_verified(self):
        payload = self.payload(["支持原判断"])
        report, destination = self.execute(payload)
        self.assertEqual(report["overall"], "pass")
        sample = report["checks"][-1]
        self.assertEqual(sample["observed"], payload["results"][0])
        self.assertEqual(sample["observed"]["original"]["label"], "margin_failure")
        self.assertEqual(sample["status"], "pass")
        command = json.loads((destination / "command.json").read_text())
        self.assertIn("--run-dir", command["command"])
        self.assertEqual(command["verifier"]["git_revision"], "a" * 40)

    def test_incomplete_cannot_be_all_pass(self):
        report, _ = self.execute(self.payload(["支持原判断", "证据不足"]))
        self.assertEqual(report["overall"], "evidence_incomplete")
        self.assertEqual(report["checks"][-1]["status"], "missing_evidence")

    def test_definition_boundary_unknown_and_unsupported_preserved(self):
        comparisons = ["定义不同", "材料齐全但边界无法确定", "边界无法确定", "不支持", "新结论"]
        report, _ = self.execute(self.payload(comparisons))
        self.assertEqual(report["overall"], "evidence_incomplete")
        self.assertEqual([item["status"] for item in report["checks"][1:]],
                         ["definition_difference", "boundary_unresolved", "boundary_unresolved", "unsupported", "unknown"])
        self.assertEqual([item["observed"]["comparison"] for item in report["checks"][1:]], comparisons)

    def test_conflict_and_program_error_are_failures(self):
        report, _ = self.execute(self.payload(["存在冲突", "程序错误"]))
        self.assertEqual(report["overall"], "fail")
        self.assertEqual([x["status"] for x in report["checks"][1:]], ["fail", "error"])

    def test_missing_file_checklist_without_invocation(self):
        (self.run / "samples.csv").unlink()
        with patch.object(module, "_invoke") as invoke:
            report = module.run_saved_check(self.request, self.base / "output")
        invoke.assert_not_called()
        self.assertEqual(report["overall"], "evidence_incomplete")
        self.assertEqual(report["missing_files"], [str(self.run / "samples.csv")])

    def test_timeout_keeps_log_and_partial_results(self):
        report, destination = self.execute(self.payload(["支持原判断"]), timeout=True, code=-9)
        self.assertEqual(report["overall"], "fail")
        self.assertTrue(report["execution"]["timed_out"])
        self.assertTrue((destination / "verifier.log").is_file())
        self.assertEqual(report["checks"][-1]["status"], "pass")

    def test_zero_exit_without_json_is_error(self):
        report, _ = self.execute()
        self.assertEqual(report["overall"], "fail")
        self.assertIn("verifier.output", [c["id"] for c in report["checks"]])

    def test_nonzero_exit_is_error_even_with_support_results(self):
        report, _ = self.execute(self.payload(["支持原判断"]), code=1)
        self.assertEqual(report["overall"], "fail")

    def test_empty_result_list_is_not_pass(self):
        report, _ = self.execute(self.payload([]))
        self.assertEqual(report["overall"], "fail")

    def test_unsafe_output_does_not_modify_evidence(self):
        for destination in (self.run, self.run / "child", self.base):
            with self.assertRaises(ValueError):
                module.run_saved_check(self.request, destination)
        self.assertFalse((self.run / "child").exists())
        self.assertFalse((self.base / "feedback.json").exists())

    def test_existing_destination_not_overwritten(self):
        out = self.base / "output";out.mkdir();(out / "keep").write_text("unchanged")
        with self.assertRaises(FileExistsError):
            module.run_saved_check(self.request, out)
        self.assertEqual((out / "keep").read_text(), "unchanged")

    def test_invalid_request_produces_feedback(self):
        request = dict(self.request, timeout_seconds=0)
        report, _ = self.execute(request=request)
        self.assertEqual(report["overall"], "fail")

    def test_manifest_paths_cannot_escape(self):
        manifest = self.run / "manifest.json"
        manifest.write_text(json.dumps(dict(schema_version=1, cases=[dict(id="a", files=dict(waveform="../outside.prn"))])))
        request = dict(schema_version=1, verifier_root=str(self.verifier), manifest=str(manifest))
        with patch.object(module, "_invoke") as invoke:
            report = module.run_saved_check(request, self.base / "output")
        invoke.assert_not_called()
        self.assertEqual(report["overall"], "fail")
        self.assertIn("escapes", report["checks"][-1]["summary"])

    def test_wrong_revision_never_invokes(self):
        request = dict(self.request, verifier_commit="b" * 40)
        with patch.object(module, "_identity", return_value=self.identity), patch.object(module, "_invoke") as invoke:
            report = module.run_saved_check(request, self.base / "output")
        invoke.assert_not_called()
        self.assertEqual(report["overall"], "fail")

    def test_original_change_or_solver_call_blocks_pass(self):
        report, _ = self.execute(self.payload(["支持原判断"], evidence_unchanged=False, new_solver_calls=1))
        self.assertEqual(report["overall"], "fail")

    def test_error_contains_precise_missing_path(self):
        payload = self.payload(["证据不足"])
        path = str(self.run / "batch_0001" / "trace.prn")
        payload["results"][0]["issues"] = [dict(kind="unreadable_evidence", detail="[Errno 2] No such file or directory: '" + path + "'")]
        report, _ = self.execute(payload)
        self.assertEqual(report["missing_files"], [path])

    def test_nonfinite_request_still_has_feedback(self):
        report, _ = self.execute(request=dict(self.request, timeout_seconds=float("nan")))
        self.assertEqual(report["overall"], "fail")
        self.assertEqual(report["source_request"]["timeout_seconds"], {"invalid_number": "nan"})

    def test_malformed_manifest_fields_return_feedback(self):
        manifest = self.run / "manifest.json"
        manifest.write_text(json.dumps(dict(schema_version=1, cases=[dict(id="a", files=["bad"])])))
        request = dict(schema_version=1, verifier_root=str(self.verifier), manifest=str(manifest))
        report, _ = self.execute(request=request)
        self.assertEqual(report["overall"], "fail")
        self.assertIn("files must be an object", report["checks"][-1]["summary"])


if __name__ == "__main__":
    unittest.main()

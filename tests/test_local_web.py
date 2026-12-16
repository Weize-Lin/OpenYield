"""Retired web command directs users to the maintained workbench."""
import io,unittest
from contextlib import redirect_stdout
from yield_estimation.evaluation.web import main
class RetiredWebTest(unittest.TestCase):
    def test_points_to_fusion(self):
        text=io.StringIO()
        with redirect_stdout(text):main()
        self.assertIn('workbench/fusion/start.sh',text.getvalue())

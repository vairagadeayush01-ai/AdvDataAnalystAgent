import tempfile
import unittest
from pathlib import Path

from app.config import Settings
from app.semantic.metrics import load_metrics
from app.storage import Store


class MetricTests(unittest.TestCase):
    def test_metrics_have_grain_and_caveats(self):
        definitions = load_metrics()
        self.assertGreaterEqual(len(definitions), 3)
        for metric in definitions:
            self.assertTrue(metric.grain)
            self.assertTrue(metric.unit)


class StoreTests(unittest.TestCase):
    def test_analysis_and_audit_are_saved_and_retrievable(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "app.db"
            store = Store(Settings(app_database_url=f"sqlite:///{database}"))
            result = {"rows": [{"month": "2018-01", "value": 10}]}
            analysis_id = store.save_analysis(
                "Show monthly value", "completed", "SELECT 10", result
            )
            saved = store.get_analysis(analysis_id)
            events = store.list_audit(limit=10, offset=0)
            self.assertIsNotNone(saved)
            self.assertEqual(saved["question"], "Show monthly value")
            self.assertEqual(events[0]["analysis_id"], analysis_id)
            self.assertEqual(events[0]["row_count"], 1)
            store.close()


if __name__ == "__main__":
    unittest.main()


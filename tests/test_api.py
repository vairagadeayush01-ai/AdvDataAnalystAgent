import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app.main as main
from app.config import Settings
from app.files import MAX_CSV_BYTES
from app.gateway.executor import QueryResult
from app.storage import Store


class FakeAnalyst:
    def __init__(self, sql="SELECT COUNT(*) AS total_orders FROM analytics.olist_orders",
                 clarification=""):
        self.sql = sql
        self.clarification = clarification
        self.received_question = None
        self.received_schema = None

    def draft(self, question, schema, metrics):
        self.received_question = question
        self.received_schema = schema
        return {"sql": self.sql, "clarification": self.clarification}


class FakeGateway:
    def __init__(self):
        self.sql = None

    def run(self, sql):
        self.sql = sql
        return QueryResult(
            columns=["total_orders"],
            rows=[{"total_orders": 99_441}],
            truncated=False,
            duration_ms=3,
            estimated_cost=10,
        )


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.store = Store(
            Settings(app_database_url=f"sqlite:///{Path(self.tempdir.name) / 'test.db'}")
        )
        self.store_patch = patch.object(main, "store", self.store)
        self.settings_patch = patch(
            "app.security.get_settings", return_value=Settings(api_key="test-api-key")
        )
        self.store_patch.start()
        self.settings_patch.start()
        self.client = TestClient(main.app)
        self.headers = {"X-API-Key": "test-api-key"}

    def tearDown(self):
        self.client.close()
        self.store.close()
        self.settings_patch.stop()
        self.store_patch.stop()
        self.tempdir.cleanup()

    def test_home_page_is_served(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Ask your data", response.text)

    def test_metrics_are_authenticated(self):
        denied = self.client.get("/v1/metrics")
        allowed = self.client.get("/v1/metrics", headers=self.headers)
        self.assertEqual(denied.status_code, 401)
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(len(allowed.json()["metrics"]), 3)

    def test_ask_runs_model_sql_through_gateway(self):
        gateway = FakeGateway()
        analyst = FakeAnalyst()
        with patch.object(main, "gateway", gateway), patch.object(main, "analyst", analyst), patch.object(
            main, "schema", return_value={"tables": []}
        ):
            response = self.client.post(
                "/v1/ask",
                headers=self.headers,
                json={"question": "How many orders are in the dataset?"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "completed")
        self.assertEqual(response.json()["result"]["rows"][0]["total_orders"], 99_441)
        self.assertEqual(gateway.sql, analyst.sql)
        self.assertEqual(analyst.received_question, "How many orders are in the dataset?")

    def test_ask_returns_clarification_without_running_sql(self):
        gateway = FakeGateway()
        analyst = FakeAnalyst(sql="", clarification="Which date range do you mean?")
        with patch.object(main, "gateway", gateway), patch.object(main, "analyst", analyst), patch.object(
            main, "schema", return_value={"tables": []}
        ):
            response = self.client.post(
                "/v1/ask",
                headers=self.headers,
                json={"question": "Show sales"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "needs_clarification")
        self.assertEqual(response.json()["clarification"], "Which date range do you mean?")
        self.assertIsNone(gateway.sql)

    def test_analysis_is_saved_and_can_be_retrieved(self):
        with patch.object(main, "gateway", FakeGateway()), patch.object(
            main, "analyst", FakeAnalyst()
        ), patch.object(main, "schema", return_value={"tables": []}):
            created = self.client.post(
                "/v1/analyses",
                headers=self.headers,
                json={"question": "How many orders are in the dataset?"},
            )
            self.assertEqual(created.status_code, 200)
            analysis_id = created.json()["id"]
            retrieved = self.client.get(
                f"/v1/analyses/{analysis_id}", headers=self.headers
            )

        self.assertEqual(retrieved.status_code, 200)
        self.assertEqual(retrieved.json()["status"], "completed")
        self.assertEqual(retrieved.json()["question"], "How many orders are in the dataset?")

    def test_analysis_reports_missing_source_database(self):
        with patch.object(main, "gateway", None), patch.object(main, "analyst", None):
            response = self.client.post(
                "/v1/analyses",
                headers=self.headers,
                json={"question": "Show payment value by month"},
            )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "No source database is configured")

    def test_csv_profile_requires_authentication(self):
        response = self.client.post(
            "/v1/files/profile",
            files={"file": ("orders.csv", b"region\nSouth\n", "text/csv")},
        )
        self.assertEqual(response.status_code, 401)

    def test_csv_profile_endpoint_returns_statistics_without_values(self):
        response = self.client.post(
            "/v1/files/profile",
            headers=self.headers,
            files={
                "file": (
                    "orders.csv",
                    b"region,amount\nprivate-region,12.5\nSouth,\n",
                    "text/csv",
                )
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["rows_profiled"], 2)
        self.assertNotIn("private-region", response.text)

    def test_csv_profile_rejects_oversized_request_body(self):
        response = self.client.post(
            "/v1/files/profile",
            headers=self.headers,
            files={"file": ("large.csv", b"x" * (MAX_CSV_BYTES + 1), "text/csv")},
        )
        self.assertEqual(response.status_code, 413)

    def test_uploaded_csv_can_be_queried_in_an_ephemeral_workspace(self):
        analyst = FakeAnalyst(
            sql=(
                "SELECT region, SUM(amount) AS total_amount FROM uploaded_data "
                "GROUP BY region ORDER BY region"
            )
        )
        with patch.object(main, "analyst", analyst):
            response = self.client.post(
                "/v1/files/ask",
                headers=self.headers,
                data={"question": "What is the total amount for each region?"},
                files={
                    "file": (
                        "orders.csv",
                        b"region,amount\nNorth,10\nSouth,20\nNorth,5\n",
                        "text/csv",
                    )
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["result"]["rows"][0]["total_amount"], 15)
        self.assertEqual(payload["result"]["rows"][1]["total_amount"], 20)
        self.assertEqual(analyst.received_question, "What is the total amount for each region?")
        self.assertIn("region", [column["column_name"] for column in analyst.received_schema])
        self.assertNotIn("North", str(analyst.received_schema))

    def test_uploaded_csv_query_rejects_unapproved_tables(self):
        analyst = FakeAnalyst(sql="SELECT customer_id FROM public.olist_customers")
        with patch.object(main, "analyst", analyst):
            response = self.client.post(
                "/v1/files/ask",
                headers=self.headers,
                data={"question": "Show customer IDs"},
                files={"file": ("orders.csv", b"amount\n10\n", "text/csv")},
            )

        self.assertEqual(response.status_code, 400)

    def test_saved_analysis_can_be_exported_as_csv(self):
        analysis_id = self.store.save_analysis(
            "Test export",
            "completed",
            "SELECT label, amount FROM analytics.example",
            {
                "status": "completed",
                "result": {
                    "columns": ["label", "amount"],
                    "rows": [{"label": "=2+2", "amount": 4}],
                },
            },
        )
        response = self.client.get(
            f"/v1/analyses/{analysis_id}/export.csv", headers=self.headers
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response.headers["content-type"])
        self.assertIn("'=2+2,4", response.content.decode("utf-8-sig"))


if __name__ == "__main__":
    unittest.main()

import unittest

from app.gateway.validator import QueryRejected, validate_select


ALLOWLIST = {("analytics", "olist_orders"), ("analytics", "olist_order_payments")}


class QueryValidatorTests(unittest.TestCase):
    def test_accepts_aggregate_over_approved_tables(self):
        query = """SELECT DATE_TRUNC('month', o.order_purchase_timestamp) AS month,
                   SUM(p.payment_value) AS total
                   FROM analytics.olist_orders o
                   JOIN analytics.olist_order_payments p USING (order_id)
                   GROUP BY month"""
        result = validate_select(query, ALLOWLIST)
        self.assertIn("analytics.olist_orders", result.sql)

    def test_rejects_multiple_statements(self):
        with self.assertRaises(QueryRejected):
            validate_select(
                "SELECT order_id FROM analytics.olist_orders; DROP TABLE analytics.olist_orders",
                ALLOWLIST,
            )

    def test_rejects_write_statement(self):
        with self.assertRaises(QueryRejected):
            validate_select("DELETE FROM analytics.olist_orders", ALLOWLIST)

    def test_rejects_data_modifying_ctes(self):
        queries = [
            "WITH removed AS (DELETE FROM analytics.olist_orders "
            "WHERE order_status = 'canceled' RETURNING order_id) "
            "SELECT COUNT(*) FROM removed",
            "WITH changed AS (UPDATE analytics.olist_orders SET order_status = 'x' "
            "RETURNING order_id) SELECT COUNT(*) FROM changed",
        ]
        for query in queries:
            with self.subTest(query=query), self.assertRaises(QueryRejected):
                validate_select(query, ALLOWLIST)

    def test_rejects_unapproved_table(self):
        with self.assertRaises(QueryRejected):
            validate_select("SELECT customer_id FROM public.olist_customers", ALLOWLIST)

    def test_rejects_session_mutating_function(self):
        with self.assertRaises(QueryRejected):
            validate_select(
                "SELECT set_config('statement_timeout', '0', true) "
                "FROM analytics.olist_orders LIMIT 1",
                ALLOWLIST,
            )

    def test_accepts_boolean_operators_in_filters(self):
        query = (
            "SELECT order_id FROM analytics.olist_orders "
            "WHERE order_status = 'delivered' AND "
            "order_purchase_timestamp >= TIMESTAMP '2018-01-01'"
        )
        result = validate_select(query, ALLOWLIST)
        self.assertIn(" AND ", result.sql)


if __name__ == "__main__":
    unittest.main()


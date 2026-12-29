import unittest

from app.files import (
    CSVProfileError,
    MAX_CSV_BYTES,
    MAX_PROFILE_ROWS,
    profile_csv,
    result_csv,
)
from app.csv_analysis import validate_csv_sql


class CSVProfileTests(unittest.TestCase):
    def test_profiles_columns_without_returning_cell_values(self):
        content = b"region,amount,placed_at\nSouth,12.5,2018-01-01\nNorth,,2018-01-02\n"
        profile = profile_csv("orders.csv", content)

        self.assertEqual(profile["rows_profiled"], 2)
        self.assertFalse(profile["sampled"])
        self.assertEqual(profile["column_count"], 3)
        columns = {item["name"]: item for item in profile["columns"]}
        self.assertEqual(columns["amount"]["inferred_type"], "number")
        self.assertEqual(columns["amount"]["missing_count"], 1)
        self.assertEqual(columns["placed_at"]["inferred_type"], "datetime")
        self.assertNotIn("South", str(profile))

    def test_rejects_duplicate_column_names(self):
        with self.assertRaisesRegex(CSVProfileError, "unique"):
            profile_csv("duplicate.csv", b"name,name\na,b\n")

    def test_rejects_non_csv_extension(self):
        with self.assertRaisesRegex(CSVProfileError, r"\.csv"):
            profile_csv("orders.xlsx", b"a\n1\n")

    def test_rejects_oversized_upload(self):
        with self.assertRaisesRegex(CSVProfileError, "10 MB"):
            profile_csv("large.csv", b"x" * (MAX_CSV_BYTES + 1))

    def test_profiles_only_the_configured_row_sample(self):
        content = b"amount\n" + b"1\n" * (MAX_PROFILE_ROWS + 1)
        profile = profile_csv("large.csv", content)
        self.assertEqual(profile["rows_profiled"], MAX_PROFILE_ROWS)
        self.assertTrue(profile["sampled"])

    def test_csv_export_escapes_spreadsheet_formulas(self):
        content = result_csv(
            ["label", "text_value", "number_value"],
            [{"label": "=1+1", "text_value": "  @SUM(A1:A2)", "number_value": -12}],
        ).decode("utf-8-sig")
        self.assertIn("'=1+1", content)
        self.assertIn("'  @SUM(A1:A2)", content)
        self.assertIn(",-12\r\n", content)

    def test_csv_query_validator_accepts_only_the_uploaded_table(self):
        validated = validate_csv_sql("SELECT SUM(amount) FROM uploaded_data")
        self.assertIn("uploaded_data", validated)
        qualified = validate_csv_sql("SELECT SUM(amount) FROM public.uploaded_data")
        self.assertIn("public.uploaded_data", qualified)
        for sql in (
            "SELECT * FROM public.olist_orders",
            "SELECT * FROM uploaded_data JOIN uploaded_data AS other USING (id)",
            "WITH data AS (SELECT * FROM uploaded_data) SELECT * FROM data",
            "SELECT * FROM read_csv('/etc/passwd')",
        ):
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                validate_csv_sql(sql)


if __name__ == "__main__":
    unittest.main()

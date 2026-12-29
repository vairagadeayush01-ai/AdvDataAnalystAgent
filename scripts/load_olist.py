"""Load the locally downloaded Olist CSV files into the Docker demo database."""

import os
from pathlib import Path

import psycopg

DATA_DIR = Path(os.getenv("OLIST_DATA_DIR", "/data/raw"))
DATABASE_URL = os.getenv(
    "DEMO_DATABASE_URL",
    "postgresql://demo_admin:demo_admin_local_only@source-db:5432/analyst_demo",
)
VIEWS_SQL = Path(__file__).resolve().parents[1] / "infra" / "demo" / "create_approved_views.sql"
FILES = {
    "olist_customers": "olist_customers_dataset.csv",
    "olist_geolocation": "olist_geolocation_dataset.csv",
    "olist_order_items": "olist_order_items_dataset.csv",
    "olist_order_payments": "olist_order_payments_dataset.csv",
    "olist_order_reviews": "olist_order_reviews_dataset.csv",
    "olist_orders": "olist_orders_dataset.csv",
    "olist_products": "olist_products_dataset.csv",
    "olist_sellers": "olist_sellers_dataset.csv",
    "olist_product_category_translation": "product_category_name_translation.csv",
}


def main() -> None:
    missing = [filename for filename in FILES.values() if not (DATA_DIR / filename).is_file()]
    if missing:
        raise SystemExit(
            f"Missing Olist CSV files in {DATA_DIR}: {', '.join(missing)}. "
            "Download and extract the dataset first; see data/raw/README.md."
        )

    with psycopg.connect(DATABASE_URL) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM public.olist_orders")
            already_loaded = cursor.fetchone()[0] > 0
            if already_loaded:
                print("Olist source tables are already loaded; leaving them unchanged.")
            else:
                for table, filename in FILES.items():
                    path = DATA_DIR / filename
                    print(f"Loading {filename} ...", flush=True)
                    with path.open("rb") as source:
                        with cursor.copy(
                            f'COPY public."{table}" FROM STDIN WITH (FORMAT CSV, HEADER TRUE, NULL \'\')'
                        ) as copy:
                            while chunk := source.read(1024 * 1024):
                                copy.write(chunk)
            for statement in VIEWS_SQL.read_text(encoding="utf-8").split(";"):
                if statement.strip():
                    cursor.execute(statement)
        connection.commit()
    print("Olist load complete.")


if __name__ == "__main__":
    main()


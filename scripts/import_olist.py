
import pandas as pd
from sqlalchemy import create_engine, URL
from pathlib import Path

# Paths
DATA_DIR = Path(r"D:\backend_projects\DataAnalystAgent\data\olist")

# PostgreSQL connection
connection_url = URL.create(
    drivername="postgresql+psycopg2",
    username="olist_admin",
    password="NewSecurePass_2026",
    host="127.0.0.1",
    port=5432,
    database="olist",
)

engine = create_engine(connection_url)

# Olist CSV files to import
csv_files = {
    "customers": "olist_customers_dataset.csv",
    "geolocation": "olist_geolocation_dataset.csv",
    "orders": "olist_orders_dataset.csv",
    "order_items": "olist_order_items_dataset.csv",
    "order_payments": "olist_order_payments_dataset.csv",
    "order_reviews": "olist_order_reviews_dataset.csv",
    "products": "olist_products_dataset.csv",
    "sellers": "olist_sellers_dataset.csv",
    "product_category_name_translation": "product_category_name_translation.csv",
}

try:
    # Test database connection
    with engine.connect() as connection:
        print("Successfully connected to PostgreSQL!")

    # Import CSV files
    for table_name, file_name in csv_files.items():
        file_path = DATA_DIR / file_name

        print(f"\nImporting {table_name}...")

        df = pd.read_csv(file_path)

        df.to_sql(
            name=table_name,
            con=engine,
            if_exists="replace",
            index=False,
            chunksize=5000,
            method="multi",
        )

        print(f"Imported {len(df)} rows into {table_name}")

    print("\nAll Olist CSV files imported successfully!")

except Exception as error:
    print(f"\nImport failed: {error}")

finally:
    engine.dispose()

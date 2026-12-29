CREATE TABLE public.olist_customers (
    customer_id text, customer_unique_id text, customer_zip_code_prefix integer,
    customer_city text, customer_state text
);
CREATE TABLE public.olist_geolocation (
    geolocation_zip_code_prefix integer, geolocation_lat double precision,
    geolocation_lng double precision, geolocation_city text, geolocation_state text
);
CREATE TABLE public.olist_order_items (
    order_id text, order_item_id integer, product_id text, seller_id text,
    shipping_limit_date timestamp, price numeric(12,2), freight_value numeric(12,2)
);
CREATE TABLE public.olist_order_payments (
    order_id text, payment_sequential integer, payment_type text,
    payment_installments integer, payment_value numeric(12,2)
);
CREATE TABLE public.olist_order_reviews (
    review_id text, order_id text, review_score integer, review_comment_title text,
    review_comment_message text, review_creation_date timestamp, review_answer_timestamp timestamp
);
CREATE TABLE public.olist_orders (
    order_id text, customer_id text, order_status text,
    order_purchase_timestamp timestamp, order_approved_at timestamp,
    order_delivered_carrier_date timestamp, order_delivered_customer_date timestamp,
    order_estimated_delivery_date timestamp
);
CREATE TABLE public.olist_products (
    product_id text, product_category_name text, product_name_lenght integer,
    product_description_lenght integer, product_photos_qty integer,
    product_weight_g integer, product_length_cm integer, product_height_cm integer,
    product_width_cm integer
);
CREATE TABLE public.olist_sellers (
    seller_id text, seller_zip_code_prefix integer, seller_city text, seller_state text
);
CREATE TABLE public.olist_product_category_translation (
    product_category_name text, product_category_name_english text
);

CREATE INDEX ON public.olist_orders (order_id);
CREATE INDEX ON public.olist_orders (customer_id);
CREATE INDEX ON public.olist_order_items (order_id);
CREATE INDEX ON public.olist_order_items (product_id);
CREATE INDEX ON public.olist_order_items (seller_id);
CREATE INDEX ON public.olist_order_payments (order_id);
CREATE INDEX ON public.olist_order_reviews (order_id);
CREATE INDEX ON public.olist_products (product_id);
CREATE INDEX ON public.olist_products (product_category_name);
CREATE INDEX ON public.olist_geolocation (geolocation_zip_code_prefix);

CREATE ROLE agent_ro LOGIN PASSWORD 'demo_read_only' NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOBYPASSRLS CONNECTION LIMIT 5;
GRANT CONNECT ON DATABASE analyst_demo TO agent_ro;
GRANT USAGE ON SCHEMA public TO agent_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO agent_ro;
ALTER ROLE agent_ro SET default_transaction_read_only = on;
ALTER ROLE agent_ro SET statement_timeout = '15s';

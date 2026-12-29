CREATE SCHEMA IF NOT EXISTS analytics;

CREATE OR REPLACE VIEW analytics.olist_orders WITH (security_barrier = true) AS
SELECT order_id, order_status, order_purchase_timestamp, order_approved_at,
       order_delivered_carrier_date, order_delivered_customer_date,
       order_estimated_delivery_date
FROM public.olist_orders;

CREATE OR REPLACE VIEW analytics.olist_order_items WITH (security_barrier = true) AS
SELECT order_id, order_item_id, product_id, seller_id, shipping_limit_date, price, freight_value
FROM public.olist_order_items;

CREATE OR REPLACE VIEW analytics.olist_order_payments WITH (security_barrier = true) AS
SELECT order_id, payment_sequential, payment_type, payment_installments, payment_value
FROM public.olist_order_payments;

CREATE OR REPLACE VIEW analytics.olist_order_reviews WITH (security_barrier = true) AS
SELECT order_id, review_score, review_creation_date, review_answer_timestamp
FROM public.olist_order_reviews;

CREATE OR REPLACE VIEW analytics.olist_products WITH (security_barrier = true) AS
SELECT product_id, product_category_name, product_weight_g,
       product_length_cm, product_height_cm, product_width_cm
FROM public.olist_products;

CREATE OR REPLACE VIEW analytics.olist_sellers WITH (security_barrier = true) AS
SELECT seller_id, seller_state
FROM public.olist_sellers;

CREATE OR REPLACE VIEW analytics.olist_product_category_translation WITH (security_barrier = true) AS
SELECT product_category_name, product_category_name_english
FROM public.olist_product_category_translation;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM agent_ro;
GRANT USAGE ON SCHEMA analytics TO agent_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA analytics TO agent_ro;

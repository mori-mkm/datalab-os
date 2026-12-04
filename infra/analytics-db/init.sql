-- DataLab OS analytics fixture (ANALYTICS-001). Idempotent; applied by
-- `python -m datalab.analytics_db.bootstrap --database <name>` as admin to ONE database.
-- Rows are exactly the oracle O01..O08 (docs/analytics/VERIFICATION.md section 2). Synthetic only.
-- The runtime role password is set by the bootstrap from DATALAB_ANALYTICS_RUNTIME_PASSWORD (never here).

-- Roles (cluster-wide).
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datalab_analytics_owner') THEN
    CREATE ROLE datalab_analytics_owner NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datalab_analyst_sp') THEN
    CREATE ROLE datalab_analyst_sp LOGIN;
  END IF;
END $$;
ALTER ROLE datalab_analytics_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE datalab_analyst_sp LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT;
ALTER ROLE datalab_analyst_sp SET default_transaction_read_only = on;
ALTER ROLE datalab_analyst_sp SET statement_timeout = '5s';
-- No memberships for the runtime role, ever.
DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT g.rolname FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid
           JOIN pg_roles u ON u.oid = m.member WHERE u.rolname = 'datalab_analyst_sp' LOOP
    EXECUTE format('REVOKE %I FROM datalab_analyst_sp', r.rolname);
  END LOOP;
END $$;

-- Database and public schema lockdown.
DO $$
BEGIN
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO datalab_analyst_sp', current_database());
END $$;
REVOKE ALL ON SCHEMA public FROM PUBLIC;

-- Base schemas and tables, owned by the NOLOGIN owner.
CREATE SCHEMA IF NOT EXISTS sales AUTHORIZATION datalab_analytics_owner;
CREATE SCHEMA IF NOT EXISTS crm AUTHORIZATION datalab_analytics_owner;
CREATE SCHEMA IF NOT EXISTS analytics_sp AUTHORIZATION datalab_analytics_owner;
REVOKE ALL ON SCHEMA sales, crm, analytics_sp FROM PUBLIC;

SET ROLE datalab_analytics_owner;

CREATE TABLE IF NOT EXISTS sales.products (
  product_id   int PRIMARY KEY,
  product_code text UNIQUE NOT NULL,
  name         text
);
CREATE TABLE IF NOT EXISTS crm.customers (
  customer_id int PRIMARY KEY,
  name        text,
  region      text,
  tax_id      text
);
CREATE TABLE IF NOT EXISTS sales.orders (
  order_id    text PRIMARY KEY,
  order_date  date,
  region      text,
  product_id  int REFERENCES sales.products (product_id),
  customer_id int REFERENCES crm.customers (customer_id),
  status      text CHECK (status IN ('completed', 'cancelled')),
  net_amount  numeric(12, 2)
);

-- Reset to the fixture: upsert, then delete anything else (orders first, FKs).
INSERT INTO sales.products (product_id, product_code, name) VALUES
  (1, 'A', 'Produto A'),
  (2, 'B', 'Produto B')
ON CONFLICT (product_id) DO UPDATE SET product_code = EXCLUDED.product_code, name = EXCLUDED.name;

INSERT INTO crm.customers (customer_id, name, region, tax_id) VALUES
  (1, 'Cliente Sintetico SP 1', 'SP', 'SENSITIVE_FIXTURE_ONLY'),
  (2, 'Cliente Sintetico SP 2', 'SP', 'SENSITIVE_FIXTURE_ONLY'),
  (3, 'Cliente Sintetico RJ 1', 'RJ', 'SENSITIVE_FIXTURE_ONLY')
ON CONFLICT (customer_id) DO UPDATE SET name = EXCLUDED.name, region = EXCLUDED.region, tax_id = EXCLUDED.tax_id;

INSERT INTO sales.orders (order_id, order_date, region, product_id, customer_id, status, net_amount) VALUES
  ('O01', '2026-10-05', 'SP', 1, 1, 'completed', 100.00),
  ('O02', '2026-10-15', 'SP', 2, 2, 'completed', 200.00),
  ('O03', '2026-10-18', 'RJ', 1, 3, 'completed', 400.00),
  ('O04', '2026-11-05', 'SP', 1, 1, 'completed',  60.00),
  ('O05', '2026-11-15', 'SP', 2, 2, 'completed', 150.00),
  ('O06', '2026-11-18', 'RJ', 1, 3, 'completed', 800.00),
  ('O07', '2026-11-20', 'SP', 2, 1, 'cancelled', 999.00),
  ('O08', '2026-12-01', 'SP', 1, 2, 'completed',  50.00)
ON CONFLICT (order_id) DO UPDATE SET order_date = EXCLUDED.order_date, region = EXCLUDED.region,
  product_id = EXCLUDED.product_id, customer_id = EXCLUDED.customer_id, status = EXCLUDED.status,
  net_amount = EXCLUDED.net_amount;

DELETE FROM sales.orders WHERE order_id NOT IN ('O01', 'O02', 'O03', 'O04', 'O05', 'O06', 'O07', 'O08');
DELETE FROM crm.customers WHERE customer_id NOT IN (1, 2, 3);
DELETE FROM sales.products WHERE product_id NOT IN (1, 2);

-- Authorized views (SP scope, no tax_id).
CREATE OR REPLACE VIEW analytics_sp.orders_sp WITH (security_barrier) AS
  SELECT order_id, order_date, region, product_id, status, net_amount FROM sales.orders WHERE region = 'SP';
CREATE OR REPLACE VIEW analytics_sp.products WITH (security_barrier) AS
  SELECT product_id, product_code, name FROM sales.products;
CREATE OR REPLACE VIEW analytics_sp.customers_sp WITH (security_barrier) AS
  SELECT customer_id, name, region FROM crm.customers WHERE region = 'SP';

RESET ROLE;

-- Grants: runtime gets USAGE on analytics_sp and SELECT on the 3 views. Nothing on sales/crm.
REVOKE ALL ON ALL TABLES IN SCHEMA sales, crm, analytics_sp FROM PUBLIC, datalab_analyst_sp;
REVOKE ALL ON SCHEMA sales, crm FROM datalab_analyst_sp;
GRANT USAGE ON SCHEMA analytics_sp TO datalab_analyst_sp;
GRANT SELECT ON analytics_sp.orders_sp, analytics_sp.products, analytics_sp.customers_sp TO datalab_analyst_sp;

-- Large objects bypass table privileges: no PUBLIC EXECUTE on any function that creates, writes, opens or deletes one
-- (per database; pg_catalog functions are owned by the bootstrap superuser).
REVOKE EXECUTE ON FUNCTION
  pg_catalog.lo_create(oid), pg_catalog.lo_creat(integer), pg_catalog.lo_from_bytea(oid, bytea),
  pg_catalog.lo_put(oid, bigint, bytea), pg_catalog.lo_open(oid, integer), pg_catalog.lowrite(integer, bytea),
  pg_catalog.lo_truncate(integer, integer), pg_catalog.lo_truncate64(integer, bigint), pg_catalog.lo_unlink(oid),
  pg_catalog.lo_import(text), pg_catalog.lo_import(text, oid), pg_catalog.lo_export(oid, text)
FROM PUBLIC;

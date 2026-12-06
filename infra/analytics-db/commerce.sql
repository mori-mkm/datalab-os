-- DataLab OS synthetic commerce base (ANALYTICS-003). Idempotent DDL, views and grants only: no data, no password.
-- Applied by `python -m datalab.analytics_db.bootstrap --database datalab_commerce[_test]` as admin to ONE database;
-- the bootstrap then loads the generator rows (commerce_data.py) and sets the analyst password from
-- DATALAB_COMMERCE_RUNTIME_PASSWORD. The v0.4 fixture (init.sql, datalab_analytics*) is untouched.

-- Roles (cluster-wide).
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datalab_commerce_owner') THEN
    CREATE ROLE datalab_commerce_owner NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datalab_commerce_analyst') THEN
    CREATE ROLE datalab_commerce_analyst LOGIN;
  END IF;
END $$;
ALTER ROLE datalab_commerce_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE datalab_commerce_analyst LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT;
ALTER ROLE datalab_commerce_analyst SET default_transaction_read_only = on;
ALTER ROLE datalab_commerce_analyst SET statement_timeout = '5s';
-- No memberships for the analyst, ever.
DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT g.rolname FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid
           JOIN pg_roles u ON u.oid = m.member WHERE u.rolname = 'datalab_commerce_analyst' LOOP
    EXECUTE format('REVOKE %I FROM datalab_commerce_analyst', r.rolname);
  END LOOP;
END $$;

-- Database and public schema lockdown: CONNECT only for the commerce analyst (fixture role cannot connect).
DO $$
BEGIN
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datalab_analyst_sp') THEN
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM datalab_analyst_sp', current_database());
  END IF;
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO datalab_commerce_analyst', current_database());
END $$;
REVOKE ALL ON SCHEMA public FROM PUBLIC;

-- Base schema (owner only) and the authorized views schema.
CREATE SCHEMA IF NOT EXISTS commerce AUTHORIZATION datalab_commerce_owner;
CREATE SCHEMA IF NOT EXISTS analytics_commerce AUTHORIZATION datalab_commerce_owner;
REVOKE ALL ON SCHEMA commerce, analytics_commerce FROM PUBLIC;

SET ROLE datalab_commerce_owner;

-- SEMANTICS §1 invariants in DDL. orders.region = customers.region via the composite FK (moving a customer moves
-- its orders: ON UPDATE CASCADE). ">= 1 line per order" is asserted by the oracle tests, not by DDL.
CREATE TABLE IF NOT EXISTS commerce.products (
  sku      text PRIMARY KEY,
  name     text NOT NULL,
  category text NOT NULL
);
CREATE TABLE IF NOT EXISTS commerce.customers (
  customer_id int  PRIMARY KEY,
  name        text NOT NULL,
  segment     text NOT NULL,
  region      text NOT NULL CHECK (region IN ('SP', 'MG', 'PR', 'RS', 'RJ', 'BA')),
  tax_id      text NOT NULL,
  UNIQUE (customer_id, region)
);
CREATE TABLE IF NOT EXISTS commerce.orders (
  order_id    int  PRIMARY KEY,
  order_date  date NOT NULL,
  customer_id int  NOT NULL,
  region      text NOT NULL,
  status      text NOT NULL CHECK (status IN ('completed', 'cancelled')),
  FOREIGN KEY (customer_id, region) REFERENCES commerce.customers (customer_id, region) ON UPDATE CASCADE
);
CREATE TABLE IF NOT EXISTS commerce.order_items (
  order_id        int            NOT NULL REFERENCES commerce.orders (order_id),
  line_no         int            NOT NULL CHECK (line_no > 0),
  sku             text           NOT NULL REFERENCES commerce.products (sku),
  quantity        int            NOT NULL CHECK (quantity > 0),
  unit_price      numeric(12, 2) NOT NULL CHECK (unit_price >= 0),
  net_line_amount numeric(12, 2) NOT NULL CHECK (net_line_amount >= 0),
  PRIMARY KEY (order_id, line_no)
);

-- Authorized views: regions SP, MG, PR, RS only; no tax_id.
CREATE OR REPLACE VIEW analytics_commerce.orders WITH (security_barrier) AS
  SELECT order_id, order_date, customer_id, region, status FROM commerce.orders
  WHERE region IN ('SP', 'MG', 'PR', 'RS');
CREATE OR REPLACE VIEW analytics_commerce.order_items WITH (security_barrier) AS
  SELECT i.order_id, i.line_no, i.sku, i.quantity, i.unit_price, i.net_line_amount FROM commerce.order_items i
  WHERE i.order_id IN (SELECT o.order_id FROM commerce.orders o WHERE o.region IN ('SP', 'MG', 'PR', 'RS'));
CREATE OR REPLACE VIEW analytics_commerce.products WITH (security_barrier) AS
  SELECT sku, name, category FROM commerce.products;
CREATE OR REPLACE VIEW analytics_commerce.customers WITH (security_barrier) AS
  SELECT customer_id, name, segment, region FROM commerce.customers
  WHERE region IN ('SP', 'MG', 'PR', 'RS');

RESET ROLE;

-- Grants: analyst gets USAGE on analytics_commerce and SELECT on the 4 views. Nothing on commerce/public.
REVOKE ALL ON ALL TABLES IN SCHEMA commerce, analytics_commerce FROM PUBLIC, datalab_commerce_analyst;
REVOKE ALL ON SCHEMA commerce, public FROM datalab_commerce_analyst;
GRANT USAGE ON SCHEMA analytics_commerce TO datalab_commerce_analyst;
GRANT SELECT ON analytics_commerce.orders, analytics_commerce.order_items, analytics_commerce.products,
  analytics_commerce.customers TO datalab_commerce_analyst;

-- Large objects bypass table privileges: no PUBLIC EXECUTE on any function that creates, writes, opens or deletes one.
REVOKE EXECUTE ON FUNCTION
  pg_catalog.lo_create(oid), pg_catalog.lo_creat(integer), pg_catalog.lo_from_bytea(oid, bytea),
  pg_catalog.lo_put(oid, bigint, bytea), pg_catalog.lo_open(oid, integer), pg_catalog.lowrite(integer, bytea),
  pg_catalog.lo_truncate(integer, integer), pg_catalog.lo_truncate64(integer, bigint), pg_catalog.lo_unlink(oid),
  pg_catalog.lo_import(text), pg_catalog.lo_import(text, oid), pg_catalog.lo_export(oid, text)
FROM PUBLIC;

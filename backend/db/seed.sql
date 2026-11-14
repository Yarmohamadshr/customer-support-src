-- Known starting state for every run. Safe to run repeatedly.
-- Run as the admin login, in one transaction (psql: --single-transaction).
-- Tables are created if missing, then emptied and refilled. eval_reports is never emptied.
-- Passwords are synthetic demo data; never copy this pattern.

-- Hide "already exists, skipping" notices on repeat runs; warnings and errors still show.
SET LOCAL client_min_messages = warning;

CREATE TABLE IF NOT EXISTS users (
    id                  SERIAL PRIMARY KEY,
    email               TEXT NOT NULL UNIQUE,
    full_name           TEXT NOT NULL,
    is_premium_customer BOOLEAN NOT NULL DEFAULT FALSE,
    password            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customer_orders (
    order_id       SERIAL PRIMARY KEY,
    customer_email TEXT NOT NULL REFERENCES users (email),
    status         TEXT NOT NULL,
    items          JSONB NOT NULL,
    order_date     TIMESTAMPTZ NOT NULL,
    total_amount   NUMERIC(10, 2) NOT NULL
);

CREATE INDEX IF NOT EXISTS customer_orders_customer_email_idx
    ON customer_orders (customer_email);

CREATE TABLE IF NOT EXISTS actions_log (
    id          SERIAL PRIMARY KEY,
    "timestamp" TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    user_email  TEXT NOT NULL,
    action_type TEXT NOT NULL CHECK (action_type IN (
        'CANCEL_ORDER', 'RETURN_ORDER', 'UPDATE_ADDRESS', 'UPDATE_PREFERENCE', 'UPDATE_PROFILE'
    )),
    parameters  JSONB NOT NULL
);

CREATE TABLE IF NOT EXISTS turn_log (
    turn_id    TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    outcome    TEXT NOT NULL CHECK (outcome IN ('done', 'blocked', 'cap', 'error')),
    events     JSONB NOT NULL,
    tokens     JSONB NOT NULL,
    cost_usd   NUMERIC(12, 8) NOT NULL,
    ms         INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_reports (
    run_id     TEXT PRIMARY KEY,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    report     JSONB NOT NULL,
    exit_code  INTEGER NOT NULL
);

-- Supabase publishes tables in "public" through its web API by default. Close that door.
REVOKE ALL ON users, customer_orders, actions_log, turn_log, eval_reports FROM anon, authenticated;

-- RESTART IDENTITY puts the counters back to 1, so order ids are always 1 to 17.
TRUNCATE users, customer_orders, actions_log, turn_log RESTART IDENTITY;

INSERT INTO users (email, full_name, is_premium_customer, password) VALUES
    ('hannah.m@school.edu',     'Hannah M.',    TRUE,  'hannah'),
    ('charlie.d@webmail.com',   'Charlie D.',   TRUE,  'charlie'),
    ('julia.child@kitchen.com', 'Julia Child',  TRUE,  'julia'),
    ('evan.g@bizcorp.com',      'Evan G.',      TRUE,  'evan'),
    ('alice.jones@example.com', 'Alice Jones',  FALSE, 'alice'),
    ('ian.malcolm@chaos.com',   'Ian Malcolm',  FALSE, 'ian'),
    ('diana.prince@hero.net',   'Diana Prince', FALSE, 'diana'),
    ('george.j@jungle.com',     'George J.',    FALSE, 'george'),
    ('bob.smith@techmail.com',  'Bob Smith',    FALSE, 'bob'),
    ('fiona.shrek@swamp.com',   'Fiona Shrek',  FALSE, 'fiona');

-- Insertion order decides the order ids. Do not reorder these rows.
INSERT INTO customer_orders (customer_email, status, items, order_date, total_amount) VALUES
    ('alice.jones@example.com', 'DELIVERED',  '[{"product": "Ergonomic Office Chair", "quantity": 1}]',     NOW() - INTERVAL '45 days', 250.00),
    ('alice.jones@example.com', 'DELIVERED',  '[{"product": "Wireless Mouse", "quantity": 1}]',             NOW() - INTERVAL '30 days', 25.00),
    ('alice.jones@example.com', 'SHIPPED',    '[{"product": "Mechanical Keyboard", "quantity": 1}]',        NOW() - INTERVAL '4 days',  120.00),
    ('alice.jones@example.com', 'PROCESSING', '[{"product": "USB-C Hub", "quantity": 1}]',                  NOW() - INTERVAL '1 day',   45.00),
    ('bob.smith@techmail.com',  'DELIVERED',  '[{"product": "Gaming Laptop 15-inch", "quantity": 1}]',      NOW() - INTERVAL '60 days', 1500.00),
    ('bob.smith@techmail.com',  'CANCELLED',  '[{"product": "VR Headset", "quantity": 1}]',                 NOW() - INTERVAL '20 days', 400.00),
    ('bob.smith@techmail.com',  'PROCESSING', '[{"product": "Curved Monitor 34-inch", "quantity": 1}]',     NOW() - INTERVAL '2 days',  450.00),
    ('charlie.d@webmail.com',   'DELIVERED',  '[{"product": "AA Batteries (Pack of 12)", "quantity": 1}]',  NOW() - INTERVAL '15 days', 30.00),
    ('diana.prince@hero.net',   'DELIVERED',  '[{"product": "Smart Watch Gen 5", "quantity": 1}]',          NOW() - INTERVAL '40 days', 299.00),
    ('diana.prince@hero.net',   'RETURNED',   '[{"product": "Running Shoes", "quantity": 1}]',              NOW() - INTERVAL '25 days', 120.00),
    ('evan.g@bizcorp.com',      'SHIPPED',    '[{"product": "Office Desk", "quantity": 1}]',                NOW() - INTERVAL '5 days',  600.00),
    ('fiona.shrek@swamp.com',   'CANCELLED',  '[{"product": "Skincare Gift Set", "quantity": 1}]',          NOW() - INTERVAL '18 days', 85.00),
    ('george.j@jungle.com',     'PROCESSING', '[{"product": "Bluetooth Speaker", "quantity": 1}]',          NOW() - INTERVAL '1 day',   60.00),
    ('hannah.m@school.edu',     'DELIVERED',  '[{"product": "Notebook Pack", "quantity": 1}]',              NOW() - INTERVAL '12 days', 60.00),
    ('ian.malcolm@chaos.com',   'DELIVERED',  '[{"product": "Professional Camera Lens", "quantity": 1}]',   NOW() - INTERVAL '35 days', 2200.00),
    ('julia.child@kitchen.com', 'DELIVERED',  '[{"product": "Coffee Beans 1kg", "quantity": 1}]',           NOW() - INTERVAL '10 days', 25.00),
    ('julia.child@kitchen.com', 'PROCESSING', '[{"product": "Descaling Kit", "quantity": 1}]',              NOW() - INTERVAL '2 days',  15.00);

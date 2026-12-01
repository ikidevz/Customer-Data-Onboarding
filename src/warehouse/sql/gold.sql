-- Gold: certified marts and the scorecard. {schema} = gold_<tenant>
CREATE SCHEMA IF NOT EXISTS {schema};

CREATE TABLE IF NOT EXISTS {schema}.dim_date (
    date_key integer PRIMARY KEY, date date NOT NULL, year integer, quarter integer, month integer,
    month_name text, day_of_week text, is_weekend boolean, week_start_date date
);
CREATE TABLE IF NOT EXISTS {schema}.dim_supplier (
    supplier_key bigint PRIMARY KEY, canonical_name text NOT NULL, first_seen_on date, alias_count integer
);
CREATE TABLE IF NOT EXISTS {schema}.dim_item (
    item_key bigint PRIMARY KEY, sku text NOT NULL, name text, category text, canonical_unit text
);
CREATE TABLE IF NOT EXISTS {schema}.fct_po_line (
    po_number text NOT NULL, line_no integer NOT NULL, supplier_key bigint, item_key bigint, date_key integer,
    quantity numeric(14,3), unit text, unit_price numeric(14,4), line_amount numeric(14,2), po_status text,
    PRIMARY KEY (po_number, line_no)
);
CREATE TABLE IF NOT EXISTS {schema}.fct_invoice (
    invoice_number text PRIMARY KEY, po_number text, supplier_key bigint, date_key integer, due_date_key integer,
    net_amount numeric(14,2), tax_amount numeric(14,2), gross_amount numeric(14,2),
    is_paid boolean, paid_on date, days_to_pay integer, po_variance_amount numeric(14,2)
);
CREATE TABLE IF NOT EXISTS {schema}.agg_spend_supplier_month (
    month_start_date date NOT NULL, supplier_key bigint NOT NULL, po_amount numeric(14,2),
    invoice_amount numeric(14,2), share_of_month_spend numeric(6,4),
    PRIMARY KEY (month_start_date, supplier_key)
);
CREATE TABLE IF NOT EXISTS {schema}.agg_po_invoice_variance (
    po_number text PRIMARY KEY, po_total numeric(14,2), invoiced_total numeric(14,2),
    variance_amount numeric(14,2), variance_pct numeric(8,4),
    match_status text CHECK (match_status IN ('matched','over','under','uninvoiced'))
);
CREATE TABLE IF NOT EXISTS {schema}.agg_price_variance_item (
    month_start_date date NOT NULL, item_key bigint NOT NULL, avg_price numeric(14,4),
    trailing_median_price numeric(14,4), variance_pct numeric(8,4),
    PRIMARY KEY (month_start_date, item_key)
);
CREATE TABLE IF NOT EXISTS {schema}.agg_payment_aging (
    as_of_date date NOT NULL,
    age_bucket text NOT NULL CHECK (age_bucket IN ('current','1-30','31-60','61-90','over_90')),
    invoice_count integer, open_amount numeric(14,2),
    PRIMARY KEY (as_of_date, age_bucket)
);
CREATE TABLE IF NOT EXISTS {schema}.data_quality_scorecard (
    tenant_code text NOT NULL, batch_id text NOT NULL, check_family text NOT NULL, metric text NOT NULL,
    value numeric, target numeric, status text NOT NULL CHECK (status IN ('ok','warn','fail')), detail text
);

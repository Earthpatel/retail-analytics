"""
build_database.py
SOM Food Mart — SQLite Database Builder
========================================
Reads all cleaned CSVs from data/processed/ and loads them into
a single SQLite database at data/som_food_mart.db

Run this script once after 01_data_cleaning.ipynb completes:
    python src/build_database.py

Re-run any time you add new quarter data and re-run the cleaning notebook.
The script fully replaces all tables on each run (if_exists='replace').

Tables created:
    daily_sales         — one row per day, store-level totals
    dept_sales          — one row per day per department
    item_sales          — one row per day per item/UPC
    baskets             — transaction line items, all quarters
    pricebook           — product catalog with prices and costs
    inventory           — current stock on hand
    periodic_hourly     — aggregated sales by hour of day
    periodic_by_day     — aggregated sales by day of week
    compare_month       — month-over-month item growth
    compare_quarter     — quarter-over-quarter item growth
    compare_year        — year-over-year item growth
"""

import sqlite3
import pandas as pd
import numpy as np
import os
import sys
import time

# ── Configuration ─────────────────────────────────────────────────────────────
PROCESSED  = os.path.join(os.path.dirname(__file__), '..', 'data', 'processed')
DB_PATH    = os.path.join(os.path.dirname(__file__), '..', 'data', 'som_food_mart.db')

# ── Helpers ───────────────────────────────────────────────────────────────────
def log(msg):
    print(f'  {msg}')

def load_table(conn, csv_name, table_name, dtypes=None):
    """
    Load a single processed CSV into a SQLite table.
    Prints row count and timing. Returns the dataframe.
    """
    path = os.path.join(PROCESSED, csv_name)

    if not os.path.exists(path):
        print(f'  ⚠  SKIPPED — file not found: {path}')
        return None

    t0 = time.time()
    df = pd.read_csv(path, dtype=dtypes, low_memory=False)
    df.to_sql(table_name, conn, if_exists='replace', index=False)
    elapsed = time.time() - t0

    print(f'  ✓  {table_name:<22} {len(df):>8,} rows   ({elapsed:.1f}s)')
    return df


def create_indexes(conn):
    """
    Add indexes on the columns most commonly used in WHERE and JOIN clauses.
    This makes queries run in milliseconds instead of seconds on large tables.
    """
    indexes = [
        # baskets — your largest and most-queried table
        ('idx_baskets_date',       'CREATE INDEX IF NOT EXISTS idx_baskets_date       ON baskets(date)'),
        ('idx_baskets_dept',       'CREATE INDEX IF NOT EXISTS idx_baskets_dept       ON baskets(dept)'),
        ('idx_baskets_upc',        'CREATE INDEX IF NOT EXISTS idx_baskets_upc        ON baskets(upc)'),
        ('idx_baskets_basket_id',  'CREATE INDEX IF NOT EXISTS idx_baskets_basket_id  ON baskets(basket_id)'),
        ('idx_baskets_is_lottery', 'CREATE INDEX IF NOT EXISTS idx_baskets_is_lottery ON baskets(is_lottery)'),
        ('idx_baskets_month',      'CREATE INDEX IF NOT EXISTS idx_baskets_month      ON baskets(month)'),

        # daily_sales
        ('idx_daily_date',         'CREATE INDEX IF NOT EXISTS idx_daily_date         ON daily_sales(date)'),

        # dept_sales
        ('idx_dept_date',          'CREATE INDEX IF NOT EXISTS idx_dept_date          ON dept_sales(date)'),
        ('idx_dept_dept',          'CREATE INDEX IF NOT EXISTS idx_dept_dept          ON dept_sales(dept)'),

        # item_sales
        ('idx_item_date',          'CREATE INDEX IF NOT EXISTS idx_item_date          ON item_sales(date)'),
        ('idx_item_upc',           'CREATE INDEX IF NOT EXISTS idx_item_upc           ON item_sales(upc)'),
        ('idx_item_dept',          'CREATE INDEX IF NOT EXISTS idx_item_dept          ON item_sales(dept)'),

        # pricebook — joined to baskets/item_sales on upc
        ('idx_pb_upc',             'CREATE INDEX IF NOT EXISTS idx_pb_upc             ON pricebook(upc)'),
        ('idx_pb_dept',            'CREATE INDEX IF NOT EXISTS idx_pb_dept            ON pricebook(dept)'),

        # inventory
        ('idx_inv_upc',            'CREATE INDEX IF NOT EXISTS idx_inv_upc            ON inventory(upc)'),
    ]

    for name, sql in indexes:
        conn.execute(sql)
    conn.commit()
    print(f'  ✓  {len(indexes)} indexes created')


def verify_database(conn):
    """
    Run a quick sanity check on every table after loading.
    Prints row counts and flags anything suspicious.
    """
    tables = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()

    print(f'\n  {"Table":<25} {"Rows":>10}  {"Columns":>8}')
    print(f'  {"-"*25} {"-"*10}  {"-"*8}')

    for (tname,) in tables:
        count = conn.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()[0]
        cols  = len(conn.execute(f'PRAGMA table_info("{tname}")').fetchall())
        flag  = '  ⚠ empty' if count == 0 else ''
        print(f'  {tname:<25} {count:>10,}  {cols:>8}{flag}')


def print_example_queries():
    """Print useful example queries for the analysis notebooks."""
    print("""
╔══════════════════════════════════════════════════════════════════╗
║  Example queries for your Jupyter notebooks                      ║
╚══════════════════════════════════════════════════════════════════╝

Connect in any notebook:
    import sqlite3, pandas as pd
    conn = sqlite3.connect('../data/som_food_mart.db')

── Top 20 items by revenue (excluding lottery) ──────────────────
    pd.read_sql(\"\"\"
        SELECT item, dept,
               SUM(amt)   AS total_revenue,
               COUNT(*)   AS times_sold
        FROM   baskets
        WHERE  is_lottery = 0
          AND  item       != ''
        GROUP  BY upc, item
        ORDER  BY total_revenue DESC
        LIMIT  20
    \"\"\", conn)

── Monthly revenue trend (retail only) ──────────────────────────
    pd.read_sql(\"\"\"
        SELECT month,
               SUM(amt)                                 AS total_revenue,
               SUM(CASE WHEN is_lottery=0 THEN amt END) AS retail_revenue,
               SUM(CASE WHEN is_lottery=1 THEN amt END) AS lottery_revenue
        FROM   baskets
        GROUP  BY month
        ORDER  BY month
    \"\"\", conn)

── Department revenue share this year ───────────────────────────
    pd.read_sql(\"\"\"
        SELECT dept,
               ROUND(SUM(sales), 2)                        AS revenue,
               ROUND(SUM(sales) * 100.0 / SUM(SUM(sales))
                     OVER (), 1)                            AS pct_of_total
        FROM   dept_sales
        WHERE  year = 2026
          AND  is_lottery = 0
        GROUP  BY dept
        ORDER  BY revenue DESC
    \"\"\", conn)

── Items bought together (market basket) ────────────────────────
    pd.read_sql(\"\"\"
        SELECT a.item  AS item_a,
               b.item  AS item_b,
               COUNT(*) AS times_together
        FROM   baskets a
        JOIN   baskets b
               ON  a.basket_id = b.basket_id
               AND a.upc < b.upc
        WHERE  a.is_lottery = 0
          AND  b.is_lottery = 0
        GROUP  BY a.upc, b.upc
        ORDER  BY times_together DESC
        LIMIT  20
    \"\"\", conn)

── Scan rate by month (track the problem over time) ─────────────
    pd.read_sql(\"\"\"
        SELECT month,
               ROUND(AVG(scan_rate), 1) AS avg_scan_rate,
               COUNT(*)                 AS days
        FROM   daily_sales
        GROUP  BY month
        ORDER  BY month
    \"\"\", conn)

── Items with negative inventory (stock problem) ────────────────
    pd.read_sql(\"\"\"
        SELECT i.item, i.dept, i.qty_on_hand,
               ROUND(SUM(b.amt), 2) AS revenue_last_90_days
        FROM   inventory i
        LEFT JOIN baskets b
               ON  i.upc = b.upc
               AND b.date >= date('now', '-90 days')
        WHERE  i.qty_on_hand < 0
        GROUP  BY i.upc
        ORDER  BY i.qty_on_hand ASC
    \"\"\", conn)

── Product margin (where cost is entered) ───────────────────────
    pd.read_sql(\"\"\"
        SELECT p.name, p.dept,
               p.price, p.cost,
               ROUND(p.margin_pct * 100, 1) AS margin_pct,
               ROUND(SUM(b.amt), 2)         AS total_revenue
        FROM   pricebook p
        JOIN   baskets b ON p.upc = b.upc
        WHERE  p.has_cost = 1
          AND  b.is_lottery = 0
        GROUP  BY p.upc
        ORDER  BY total_revenue DESC
        LIMIT  20
    \"\"\", conn)
""")


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    print('='*60)
    print('  SOM Food Mart — Database Builder')
    print('='*60)
    print(f'  Source : {os.path.abspath(PROCESSED)}')
    print(f'  Target : {os.path.abspath(DB_PATH)}')
    print()

    # Check processed folder exists
    if not os.path.isdir(PROCESSED):
        print(f'ERROR: processed folder not found at {PROCESSED}')
        print('Run 01_data_cleaning.ipynb first.')
        sys.exit(1)

    # Connect — creates the .db file if it doesn't exist
    conn = sqlite3.connect(DB_PATH)

    # ── Load tables ───────────────────────────────────────────────────────────
    print('Loading tables...')

    # Core transaction data
    load_table(conn, 'baskets.csv',         'baskets')
    load_table(conn, 'daily_sales.csv',     'daily_sales')
    load_table(conn, 'dept_sales.csv',      'dept_sales')
    load_table(conn, 'item_sales.csv',      'item_sales')

    # Product catalog and inventory
    load_table(conn, 'pricebook.csv',       'pricebook')
    load_table(conn, 'inventory.csv',       'inventory')

    # Aggregated / summary tables
    load_table(conn, 'periodic_hourly.csv', 'periodic_hourly')
    load_table(conn, 'periodic_by_day.csv', 'periodic_by_day')
    load_table(conn, 'compare_month.csv',   'compare_month')
    load_table(conn, 'compare_quarter.csv', 'compare_quarter')
    load_table(conn, 'compare_year.csv',    'compare_year')

    # ── Indexes ───────────────────────────────────────────────────────────────
    print('\nCreating indexes...')
    create_indexes(conn)

    # ── Verify ────────────────────────────────────────────────────────────────
    print('\nVerifying database...')
    verify_database(conn)

    # ── Done ──────────────────────────────────────────────────────────────────
    conn.close()

    db_size = os.path.getsize(DB_PATH) / (1024 * 1024)
    print(f'\n  Database size: {db_size:.1f} MB')
    print(f'  Location: {os.path.abspath(DB_PATH)}')
    print('\n  ✓ Database ready')
    print('='*60)

    print_example_queries()


if __name__ == '__main__':
    main()
    
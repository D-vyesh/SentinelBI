"""Deterministic retail warehouse seeder (seed=42) with 3 calibrated Z-score anomalies."""

from __future__ import annotations

import argparse
import io
from datetime import date, timedelta

import numpy as np
import psycopg

from app.core.config import get_settings
from app.db.session import to_psycopg_url

_REGIONS = [
    ("APAC", "Asia-Pacific", "USD", "Asia/Singapore"),
    ("EMEA", "Europe, Middle East & Africa", "USD", "Europe/London"),
    ("NA", "North America", "USD", "America/New_York"),
    ("LATAM", "Latin America", "USD", "America/Sao_Paulo"),
]

_CITY_MAP: dict[str, list[tuple[str, str]]] = {
    "APAC": [
        ("Singapore", "Singapore"),
        ("Japan", "Tokyo"),
        ("Australia", "Sydney"),
        ("India", "Mumbai"),
        ("South Korea", "Seoul"),
        ("Thailand", "Bangkok"),
    ],
    "EMEA": [
        ("United Kingdom", "London"),
        ("Germany", "Frankfurt"),
        ("France", "Paris"),
        ("UAE", "Dubai"),
        ("Netherlands", "Amsterdam"),
        ("Spain", "Madrid"),
    ],
    "NA": [
        ("United States", "New York"),
        ("United States", "Chicago"),
        ("United States", "San Francisco"),
        ("Canada", "Toronto"),
        ("United States", "Austin"),
        ("United States", "Seattle"),
    ],
    "LATAM": [
        ("Brazil", "Sao Paulo"),
        ("Mexico", "Mexico City"),
        ("Colombia", "Bogota"),
        ("Chile", "Santiago"),
        ("Argentina", "Buenos Aires"),
        ("Peru", "Lima"),
    ],
}

_CATEGORIES = [
    ("Electronics", ["Audio", "Wearables", "Smart Home", "Accessories"]),
    ("Apparel", ["Outerwear", "Activewear", "Denim", "Essentials"]),
    ("Home & Living", ["Kitchen", "Lighting", "Bedding", "Decor"]),
    ("Beauty", ["Skincare", "Fragrance", "Haircare", "Cosmetics"]),
    ("Footwear", ["Running", "Casual", "Boots", "Sandals"]),
]
_BRANDS = ("Aether", "Veloce", "NordicCraft", "Solstice", "Kinetix", "Lumina")
_FORMATS = ("Flagship", "Mall", "Express", "Outlet")
_CHANNELS = ("In-Store", "Online", "Click-and-Collect")
_LOYALTY_TIERS = ("Bronze", "Silver", "Gold", "Platinum")

_FIRST_NAMES = (
    "Alex",
    "Priya",
    "Mateo",
    "Hannah",
    "Kenji",
    "Amira",
    "Lucas",
    "Sofia",
    "Liam",
    "Mei",
)
_LAST_NAMES = (
    "Tan",
    "Patel",
    "Silva",
    "Weber",
    "Sato",
    "Hassan",
    "Miller",
    "Costa",
    "Kim",
    "Gomez",
)

TOTAL_SALES_ROWS = 500_050
TOTAL_INVENTORY_ROWS = 864_000


def _copy_lines(cur: psycopg.Cursor[tuple[object, ...]], copy_sql: str, lines: list[str]) -> None:
    buf = io.StringIO("\n".join(lines) + "\n")
    with cur.copy(copy_sql) as copy:
        while chunk := buf.read(65536):
            copy.write(chunk)


def seed_warehouse(seed: int = 42) -> dict[str, int]:
    """Deterministically populate star schema tables and 3 calibrated anomalies."""
    settings = get_settings()
    admin_url = to_psycopg_url(settings.resolved_database_admin_url).replace(
        "postgresql+psycopg://", "postgresql://"
    )
    rng = np.random.default_rng(seed)

    with psycopg.connect(admin_url) as conn:
        with conn.cursor() as cur:
            # Ensure even non-superuser roles with FORCE RLS pass regional policies during seeding.
            cur.execute("SELECT set_config('app.allowed_regions', 'APAC,EMEA,NA,LATAM', true)")
            cur.execute(
                """
                TRUNCATE TABLE
                    anomaly_alerts,
                    fact_inventory,
                    fact_sales,
                    price_promo_history,
                    dim_customers,
                    dim_products,
                    dim_stores,
                    dim_regions
                RESTART IDENTITY CASCADE
                """
            )

            # 1. dim_regions (4 rows)
            cur.executemany(
                "INSERT INTO dim_regions (region_code, region_name, currency_code, timezone) "
                "VALUES (%s, %s, %s, %s)",
                _REGIONS,
            )

            # 2. dim_stores (48 rows: 12 per region)
            store_rows: list[tuple[object, ...]] = []
            store_region_by_id: dict[int, str] = {}
            store_id = 1
            for region_code, _, _, _ in _REGIONS:
                cities = _CITY_MAP[region_code]
                for idx in range(12):
                    country, city = cities[idx % len(cities)]
                    fmt = _FORMATS[idx % len(_FORMATS)]
                    opened = date(2016 + (idx % 8), ((idx * 3) % 12) + 1, 15)
                    sqft = int(rng.integers(3200, 18500))
                    store_rows.append(
                        (
                            store_id,
                            f"STR-{region_code}-{idx + 1:02d}",
                            f"Sentinel {city} {fmt} #{idx + 1}",
                            region_code,
                            country,
                            city,
                            fmt,
                            opened,
                            sqft,
                        )
                    )
                    store_region_by_id[store_id] = region_code
                    store_id += 1
            cur.executemany(
                """
                INSERT INTO dim_stores (
                    store_id, store_code, store_name, region_code,
                    country, city, store_format, opened_date, sqft
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                store_rows,
            )

            # 3. dim_products (500 SKUs)
            product_rows: list[tuple[object, ...]] = []
            unit_costs = np.zeros(500, dtype=np.float64)
            list_prices = np.zeros(500, dtype=np.float64)
            for idx in range(500):
                pid = idx + 1
                cat, subcats = _CATEGORIES[idx // 100]
                subcat = subcats[idx % len(subcats)]
                brand = _BRANDS[idx % len(_BRANDS)]
                base_price = float(np.round(rng.uniform(18.0, 420.0), 2))
                margin_ratio = float(rng.uniform(0.42, 0.56))
                unit_cost = round(base_price * (1.0 - margin_ratio), 2)
                unit_costs[idx] = unit_cost
                list_prices[idx] = base_price
                product_rows.append(
                    (
                        pid,
                        f"SKU-{pid:04d}",
                        f"{brand} {subcat} Series {pid:03d}",
                        cat,
                        subcat,
                        brand,
                        f"{unit_cost:.2f}",
                        f"{base_price:.2f}",
                        True,
                    )
                )
            cur.executemany(
                """
                INSERT INTO dim_products (
                    product_id, sku, product_name, category, subcategory,
                    brand, unit_cost, list_price, is_active
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                product_rows,
            )

            # 4. dim_customers (25,000 synthetic PII rows, 6,250 per region)
            cust_lines: list[str] = []
            region_customer_pools: dict[str, list[int]] = {r[0]: [] for r in _REGIONS}
            for cid in range(1, 25_001):
                region_code = _REGIONS[(cid - 1) % 4][0]
                region_customer_pools[region_code].append(cid)
                fname = _FIRST_NAMES[(cid + int(rng.integers(0, 10))) % len(_FIRST_NAMES)]
                lname = _LAST_NAMES[(cid * 3 + int(rng.integers(0, 10))) % len(_LAST_NAMES)]
                tier = _LOYALTY_TIERS[int(rng.integers(0, len(_LOYALTY_TIERS)))]
                signup = date(2020, 1, 1) + timedelta(days=int(rng.integers(0, 1800)))
                cust_lines.append(
                    "\t".join(
                        [
                            str(cid),
                            f"CUST-{cid:06d}",
                            region_code,
                            f"{fname} {lname}",
                            f"cust{cid:06d}@synthetic-retail.test",
                            f"+1-555-{100 + (cid % 900):03d}-{(cid * 7) % 10000:04d}",
                            tier,
                            signup.isoformat(),
                        ]
                    )
                )
            _copy_lines(
                cur,
                "COPY dim_customers (customer_id, customer_code, region_code, full_name, "
                "email, phone_number, loyalty_tier, signup_date) FROM STDIN",
                cust_lines,
            )

            # 5. price_promo_history (2,000 rows: 500 SKUs x 4 regions)
            promo_lines: list[str] = []
            for pid in range(1, 501):
                base_p = list_prices[pid - 1]
                for r_idx, (region_code, _, _, _) in enumerate(_REGIONS):
                    start_d = date(2025, 1 + ((pid + r_idx) % 12), 1)
                    end_d = start_d + timedelta(days=27)
                    disc = 15.0 if not (region_code == "APAC" and pid % 3 == 0) else 38.0
                    promo_price = round(base_p * (1.0 - disc / 100.0), 2)
                    promo_lines.append(
                        "\t".join(
                            [
                                str(pid),
                                region_code,
                                start_d.isoformat(),
                                end_d.isoformat(),
                                f"PROMO-{region_code}-{pid:04d}",
                                f"{disc:.2f}",
                                f"{promo_price:.2f}",
                            ]
                        )
                    )
            _copy_lines(
                cur,
                "COPY price_promo_history (product_id, region_code, effective_from, "
                "effective_to, promo_code, discount_pct, promo_price) FROM STDIN",
                promo_lines,
            )

            # 6. fact_sales (500,050 rows across 2025-01-01..2026-12-31)
            # Allocate ~20,835 rows/month across 24 months, shifting extra NA rows into 2026-11
            # so NA revenue surges (>= +3.5 sigma) and APAC margin drops in 2026-11.
            month_starts = [date(y, m, 1) for y in (2025, 2026) for m in range(1, 13)]
            month_days = [
                (
                    (
                        date(
                            d.year + (1 if d.month == 12 else 0),
                            1 if d.month == 12 else d.month + 1,
                            1,
                        )
                        - d
                    ).days
                )
                for d in month_starts
            ]

            base_per_month = TOTAL_SALES_ROWS // 24  # 20,835
            remainder = TOTAL_SALES_ROWS - (base_per_month * 24)  # 10
            month_counts = [base_per_month] * 24
            for i in range(remainder):
                month_counts[i] += 1

            # Track monthly metrics for APAC margin & NA revenue to compute exact Z-scores
            apac_monthly_margin_pct: list[float] = []
            na_monthly_net_rev: list[float] = []

            sale_id = 1
            batch_lines: list[str] = []
            copy_sales_sql = (
                "COPY fact_sales (sale_id, sale_date, region_code, store_id, product_id, "
                "customer_id, channel, quantity, unit_price, discount_amount, "
                "gross_revenue, net_revenue, cogs, gross_margin) FROM STDIN"
            )

            for m_start, n_days, n_rows in zip(month_starts, month_days, month_counts, strict=True):
                is_nov_2026 = m_start == date(2026, 11, 1)
                day_offsets = rng.integers(0, n_days, size=n_rows)
                if is_nov_2026:
                    # Anomaly #3: NA demand surge (more NA transactions + larger basket size)
                    region_indices = rng.choice(4, size=n_rows, p=[0.20, 0.20, 0.42, 0.18])
                else:
                    region_indices = rng.choice(4, size=n_rows, p=[0.25, 0.25, 0.25, 0.25])
                store_local = rng.integers(0, 12, size=n_rows)
                prod_indices = rng.integers(0, 500, size=n_rows)
                cust_local = rng.integers(0, 6250, size=n_rows)
                chan_indices = rng.integers(0, 3, size=n_rows)
                quantities = rng.integers(1, 4, size=n_rows)
                disc_rates = rng.uniform(0.02, 0.10, size=n_rows)

                if is_nov_2026:
                    apac_mask = region_indices == 0
                    na_mask = region_indices == 2
                    # Anomaly #1: APAC severe promo discount -> margin collapse
                    disc_rates[apac_mask] = rng.uniform(0.36, 0.44, size=int(np.sum(apac_mask)))
                    # Anomaly #3: NA demand surge -> boosted units
                    quantities[na_mask] = rng.integers(3, 6, size=int(np.sum(na_mask)))

                apac_net = 0.0
                apac_margin = 0.0
                na_net = 0.0

                for i in range(n_rows):
                    r_idx = int(region_indices[i])
                    region_code = _REGIONS[r_idx][0]
                    s_id = r_idx * 12 + int(store_local[i]) + 1
                    p_idx = int(prod_indices[i])
                    p_id = p_idx + 1
                    c_id = region_customer_pools[region_code][int(cust_local[i])]
                    qty = int(quantities[i])
                    u_price = list_prices[p_idx]
                    u_cost = unit_costs[p_idx]
                    gross_rev = round(qty * u_price, 2)
                    disc_amt = round(gross_rev * float(disc_rates[i]), 2)
                    net_rev = round(gross_rev - disc_amt, 2)
                    cogs = round(qty * u_cost, 2)
                    margin = round(net_rev - cogs, 2)
                    s_date = (m_start + timedelta(days=int(day_offsets[i]))).isoformat()

                    if r_idx == 0:
                        apac_net += net_rev
                        apac_margin += margin
                    elif r_idx == 2:
                        na_net += net_rev

                    batch_lines.append(
                        f"{sale_id}\t{s_date}\t{region_code}\t{s_id}\t{p_id}\t{c_id}\t"
                        f"{_CHANNELS[int(chan_indices[i])]}\t{qty}\t{u_price:.2f}\t{disc_amt:.2f}\t"
                        f"{gross_rev:.2f}\t{net_rev:.2f}\t{cogs:.2f}\t{margin:.2f}"
                    )
                    sale_id += 1
                    if len(batch_lines) >= 50_000:
                        _copy_lines(cur, copy_sales_sql, batch_lines)
                        batch_lines.clear()

                apac_monthly_margin_pct.append(
                    (apac_margin / apac_net * 100.0) if apac_net > 0 else 0.0
                )
                na_monthly_net_rev.append(na_net)

            if batch_lines:
                _copy_lines(cur, copy_sales_sql, batch_lines)
                batch_lines.clear()

            # 7. fact_inventory (864,000 rows: 48 stores x 500 SKUs x 36 snapshots)
            snap_dates = [date(2025, 1, 10) + timedelta(days=i * 20) for i in range(36)]
            # Snap index 33 is 2026-11-01 (November 2026) -> Anomaly #2 EMEA stockout spike
            emea_monthly_stockout_rate: list[float] = []
            copy_inv_sql = (
                "COPY fact_inventory (snapshot_date, region_code, store_id, product_id, "
                "on_hand_qty, reorder_point, stockout_flag, days_of_supply) FROM STDIN"
            )

            for snap_d in snap_dates:
                is_nov_2026_snap = snap_d.year == 2026 and snap_d.month == 11
                inv_lines: list[str] = []
                emea_total = 0
                emea_stockouts = 0
                for s_id in range(1, 49):
                    r_code = store_region_by_id[s_id]
                    stockout_p = 0.34 if (is_nov_2026_snap and r_code == "EMEA") else 0.04
                    stockouts = rng.random(500) < stockout_p
                    qtys = rng.integers(15, 160, size=500)
                    qtys[stockouts] = 0
                    reorders = rng.integers(10, 30, size=500)
                    dos_arr = np.round(qtys / rng.uniform(2.5, 5.5, size=500), 2)
                    dos_arr[stockouts] = 0.0

                    if r_code == "EMEA":
                        emea_total += 500
                        emea_stockouts += int(np.sum(stockouts))

                    snap_iso = snap_d.isoformat()
                    for p_idx in range(500):
                        so = "t" if bool(stockouts[p_idx]) else "f"
                        inv_lines.append(
                            f"{snap_iso}\t{r_code}\t{s_id}\t{p_idx + 1}\t"
                            f"{int(qtys[p_idx])}\t{int(reorders[p_idx])}\t{so}\t"
                            f"{float(dos_arr[p_idx]):.2f}"
                        )
                emea_monthly_stockout_rate.append(
                    (emea_stockouts / emea_total * 100.0) if emea_total > 0 else 0.0
                )
                _copy_lines(cur, copy_inv_sql, inv_lines)

            # 8. Insert the 3 calibrated Z-score anomalies into anomaly_alerts
            # Index 22 corresponds to 2026-11 for sales; find Nov 2026 snapshot index for inventory
            nov_snap_idx = next(
                i for i, d in enumerate(snap_dates) if d.year == 2026 and d.month == 11
            )

            apac_base = np.array(apac_monthly_margin_pct[:22], dtype=np.float64)
            apac_mean = float(np.mean(apac_base))
            apac_std = max(float(np.std(apac_base, ddof=1)), 0.01)
            apac_obs = apac_monthly_margin_pct[22]
            apac_z = (apac_obs - apac_mean) / apac_std

            emea_base = np.array(
                [v for i, v in enumerate(emea_monthly_stockout_rate) if i != nov_snap_idx],
                dtype=np.float64,
            )
            emea_mean = float(np.mean(emea_base))
            emea_std = max(float(np.std(emea_base, ddof=1)), 0.01)
            emea_obs = emea_monthly_stockout_rate[nov_snap_idx]
            emea_z = (emea_obs - emea_mean) / emea_std

            na_base = np.array(na_monthly_net_rev[:22], dtype=np.float64)
            na_mean = float(np.mean(na_base))
            na_std = max(float(np.std(na_base, ddof=1)), 1.0)
            na_obs = na_monthly_net_rev[22]
            na_z = (na_obs - na_mean) / na_std

            anomalies = [
                (
                    date(2026, 11, 30),
                    "APAC",
                    "gross_margin_pct",
                    "APAC Region Promotional Discounting",
                    f"{apac_obs:.4f}",
                    f"{apac_mean:.4f}",
                    f"{apac_std:.4f}",
                    f"{apac_z:.3f}",
                    "CRITICAL",
                    f"APAC gross margin dropped to {apac_obs:.2f}% vs baseline {apac_mean:.2f}% "
                    f"(z={apac_z:.2f}) due to heavy November promotional discounting.",
                ),
                (
                    snap_dates[nov_snap_idx],
                    "EMEA",
                    "stockout_rate_pct",
                    "EMEA Store Fulfillment Inventory",
                    f"{emea_obs:.4f}",
                    f"{emea_mean:.4f}",
                    f"{emea_std:.4f}",
                    f"{emea_z:.3f}",
                    "CRITICAL",
                    f"EMEA stockout rate spiked to {emea_obs:.2f}% vs baseline {emea_mean:.2f}% "
                    f"(z={emea_z:.2f}) across EMEA retail stores.",
                ),
                (
                    date(2026, 11, 30),
                    "NA",
                    "monthly_net_revenue_usd",
                    "NA Omnichannel Demand Surge",
                    f"{na_obs:.4f}",
                    f"{na_mean:.4f}",
                    f"{na_std:.4f}",
                    f"{na_z:.3f}",
                    "HIGH",
                    f"NA net revenue surged to ${na_obs:,.2f} vs baseline ${na_mean:,.2f} "
                    f"(z={na_z:.2f}) driven by elevated basket volume.",
                ),
            ]
            cur.executemany(
                """
                INSERT INTO anomaly_alerts (
                    anomaly_date, region_code, metric_name, dimension_label,
                    observed_value, baseline_mean, baseline_stddev, z_score,
                    severity, summary
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                anomalies,
            )

        conn.commit()

        # Run ANALYZE across all seeded tables and partitions (outside explicit xact block).
        conn.autocommit = True
        with conn.cursor() as acur:
            for tbl in (
                "dim_regions",
                "dim_stores",
                "dim_products",
                "dim_customers",
                "price_promo_history",
                "fact_sales",
                "fact_inventory",
                "anomaly_alerts",
            ):
                acur.execute(f"ANALYZE {tbl}")

    return {
        "fact_sales": TOTAL_SALES_ROWS,
        "fact_inventory": TOTAL_INVENTORY_ROWS,
        "anomaly_alerts": 3,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed SentinelBI retail warehouse.")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    args = parser.parse_args()
    counts = seed_warehouse(seed=args.seed)
    print(f"Seeded SentinelBI warehouse (seed={args.seed}): {counts}")


if __name__ == "__main__":
    main()

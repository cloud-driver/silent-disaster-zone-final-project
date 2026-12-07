"""M4-1：village_hour（村里 × 小時）。

在 IDW 雨量上加 rolling 3h／6h／24h 累積雨量與颱風事件旗標。
逐月處理：每月多讀前 23 小時，讓月初的 rolling 視窗是完整的。
rolling 用 RANGE（時間區間）而不是 ROWS，缺測小時不會讓視窗變長。
"""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb

from src.bigdata.features.common import lake_rel, typhoon_windows_sql


def village_hour_sql(lake_dir: Path, year: int, month: int) -> str:
    month_start = datetime(year, month, 1)
    next_month = datetime(year + (month == 12), month % 12 + 1, 1)
    # obs_time 為小時結束時刻：本月資料是 (month_start, next_month]
    lo = month_start - timedelta(hours=23)
    prev = month_start - timedelta(days=1)
    rain = lake_rel(lake_dir, "village_rain_hourly", hive=True)
    return f"""
        WITH src AS (
            SELECT village_id, obs_time, rain_mm, n_stations_used, nearest_station_km
            FROM {rain}
            WHERE ((year = {year} AND month = {month}) OR (year = {prev.year} AND month = {prev.month}))
              AND obs_time > TIMESTAMP '{lo}' AND obs_time <= TIMESTAMP '{next_month}'
        ),
        rolled AS (
            SELECT *,
                SUM(rain_mm) OVER w3 AS rain_3h,
                SUM(rain_mm) OVER w6 AS rain_6h,
                SUM(rain_mm) OVER w24 AS rain_24h
            FROM src
            WINDOW
                w3 AS (PARTITION BY village_id ORDER BY obs_time
                       RANGE BETWEEN INTERVAL 2 HOUR PRECEDING AND CURRENT ROW),
                w6 AS (PARTITION BY village_id ORDER BY obs_time
                       RANGE BETWEEN INTERVAL 5 HOUR PRECEDING AND CURRENT ROW),
                w24 AS (PARTITION BY village_id ORDER BY obs_time
                        RANGE BETWEEN INTERVAL 23 HOUR PRECEDING AND CURRENT ROW)
        )
        SELECT r.village_id, r.obs_time, r.rain_mm,
               CAST(round(r.rain_3h, 2) AS FLOAT) AS rain_3h,
               CAST(round(r.rain_6h, 2) AS FLOAT) AS rain_6h,
               CAST(round(r.rain_24h, 2) AS FLOAT) AS rain_24h,
               r.n_stations_used, r.nearest_station_km,
               e.event_id
        FROM rolled r
        LEFT JOIN {typhoon_windows_sql(lake_dir)} e
          ON r.obs_time > e.win_start AND r.obs_time <= e.win_end
        WHERE r.obs_time > TIMESTAMP '{month_start}'
    """


def build_village_hour(
    con: duckdb.DuckDBPyConnection,
    lake_dir: Path,
    months: list[tuple[int, int]],
    overwrite: bool = False,
    log=print,
) -> list[dict]:
    results = []
    for year, month in months:
        out = lake_dir / "village_hour" / f"year={year}" / f"month={month}" / "data.parquet"
        if out.exists() and not overwrite:
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        started = time.perf_counter()
        tmp = out.with_suffix(".parquet.tmp")
        con.execute(
            f"""COPY ({village_hour_sql(lake_dir, year, month)} ORDER BY village_id, obs_time)
                TO '{tmp.as_posix()}' (FORMAT parquet, COMPRESSION zstd)"""
        ).fetchall()
        tmp.rename(out)
        n_rows = con.execute(f"SELECT COUNT(*) FROM '{out.as_posix()}'").fetchall()[0][0]
        elapsed = time.perf_counter() - started
        results.append({"year": year, "month": month, "rows": n_rows, "seconds": round(elapsed, 1)})
        log(f"  village_hour {year}-{month:02d}：{n_rows:,} 列，{elapsed:.1f} 秒")
    return results


def study_months(start: date, end: date) -> list[tuple[int, int]]:
    months = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        months.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months

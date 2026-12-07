"""M3-2：雨量 IDW 內插到村里 × 小時（DuckDB，逐月處理）。

做法
1. 候選測站表（只算一次）：每個村里代表點，取 ``radius_km`` 內最近的 ``max_candidates`` 個雨量站。
   7,975 村里 × 770 站的距離只有 600 萬組，直接算。
2. 逐月：雨量表（只取有效值：precip_mm 非 NULL，且不是「累積於後」的承接值）
   join 候選表 → 每個（村里, 小時）在「當下有資料」的候選站中取最近 k 站 → 加權平均。
   權重 w = 1 / max(d, min_dist_km)^power。
3. 每月寫一個 Parquet：village_rain_hourly/year=YYYY/month=M/data.parquet，可中斷續跑。
   月內再按天切塊計算（整月一次 join 約 8,600 萬列，會超過 16 GB 記憶體）。

輸出欄位
- rain_mm：IDW 內插雨量（mm/h）
- n_stations_used：實際用到的測站數（≤ k）；颱風期間測站失效會讓它變小
- nearest_station_km：當下最近「有資料」測站的距離 → 動態的觀測缺口特徵
30 km 內完全沒有有效測站的（村里, 小時）不輸出列，特徵計算時視為缺測。
"""

from __future__ import annotations

import time
from datetime import date, timedelta
from pathlib import Path

import duckdb

DEFAULT_K = 5
DEFAULT_POWER = 2.0
DEFAULT_RADIUS_KM = 30.0
DEFAULT_MAX_CANDIDATES = 15
MIN_DIST_KM = 0.1  # 測站幾乎就在代表點上時，避免權重無限大


def candidates_sql(villages_rel: str, stations_rel: str, radius_km: float, max_candidates: int) -> str:
    """villages_rel 需有 village_id, x, y；stations_rel 需有 station_id, x, y（公尺）。"""
    return f"""
    SELECT village_id, station_id, dist_km, rank
    FROM (
        SELECT
            v.village_id,
            s.station_id,
            sqrt(power(v.x - s.x, 2) + power(v.y - s.y, 2)) / 1000.0 AS dist_km,
            row_number() OVER (
                PARTITION BY v.village_id
                ORDER BY sqrt(power(v.x - s.x, 2) + power(v.y - s.y, 2)), s.station_id
            ) AS rank
        FROM {villages_rel} v CROSS JOIN {stations_rel} s
    )
    WHERE dist_km <= {radius_km} AND rank <= {max_candidates}
    """


def idw_sql(
    candidates_rel: str,
    rainfall_rel: str,
    k: int = DEFAULT_K,
    power: float = DEFAULT_POWER,
    min_dist_km: float = MIN_DIST_KM,
) -> str:
    """rainfall_rel 需有 station_id, obs_time, precip_mm（只放有效值）。

    用 min_by(struct, dist, k) 聚合取最近 k 站，避免對整張 join 結果做 window 排序
    （一個月約 8,600 萬列，window 會超過 16 GB 記憶體）。
    """
    weight = f"power(greatest(s.d, {min_dist_km}), {power})"
    return f"""
    WITH joined AS (
        SELECT c.village_id, r.obs_time, c.dist_km, r.precip_mm
        FROM {candidates_rel} c
        JOIN {rainfall_rel} r USING (station_id)
    ),
    nearest AS (
        SELECT
            village_id,
            obs_time,
            min_by({{'d': dist_km, 'p': precip_mm}}, dist_km, {k}) AS near
        FROM joined
        GROUP BY village_id, obs_time
    )
    SELECT
        village_id,
        obs_time,
        CAST(round(
            list_sum(list_transform(near, lambda s: s.p / {weight}))
            / list_sum(list_transform(near, lambda s: 1.0 / {weight})),
            2) AS FLOAT) AS rain_mm,
        CAST(len(near) AS UTINYINT) AS n_stations_used,
        CAST(round(list_min(list_transform(near, lambda s: s.d)), 2) AS FLOAT) AS nearest_station_km
    FROM nearest
    """


def build_candidates(
    con: duckdb.DuckDBPyConnection,
    lake_dir: Path,
    radius_km: float = DEFAULT_RADIUS_KM,
    max_candidates: int = DEFAULT_MAX_CANDIDATES,
) -> dict:
    out = lake_dir / "idw_candidates" / "idw_candidates.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    villages_rel = f"read_parquet('{(lake_dir / 'village_points' / 'village_points.parquet').as_posix()}')"
    # 只用雨量資料湖裡真的有資料的測站
    stations_rel = """(
        SELECT s.station_id, s.x_twd97 AS x, s.y_twd97 AS y
        FROM stations s
        WHERE s.station_id IN (SELECT DISTINCT station_id FROM rainfall_hourly WHERE precip_mm IS NOT NULL)
          AND s.x_twd97 IS NOT NULL
    )"""
    con.execute(
        f"""
        COPY ({candidates_sql(villages_rel, stations_rel, radius_km, max_candidates)}
              ORDER BY village_id, rank)
        TO '{out.as_posix()}' (FORMAT parquet, COMPRESSION zstd)
        """
    ).fetchall()
    stats = con.execute(
        f"""
        WITH per_village AS (
            SELECT v.village_id, COUNT(c.station_id) AS n, MIN(c.dist_km) AS nearest
            FROM {villages_rel} v LEFT JOIN read_parquet('{out.as_posix()}') c USING (village_id)
            GROUP BY 1
        )
        SELECT COUNT(*) AS villages,
               COUNT(*) FILTER (WHERE n = 0) AS villages_without_candidates,
               AVG(n) AS mean_candidates,
               MEDIAN(nearest) AS median_nearest_km,
               MAX(nearest) AS max_nearest_km
        FROM per_village
        """
    ).fetchdf()
    return stats.iloc[0].to_dict()


def build_village_rain_hourly(
    con: duckdb.DuckDBPyConnection,
    lake_dir: Path,
    months: list[tuple[int, int]],
    k: int = DEFAULT_K,
    power: float = DEFAULT_POWER,
    chunk_days: int = 2,
    overwrite: bool = False,
    log=print,
) -> list[dict]:
    """逐月輸出；每月內再按 ``chunk_days`` 天切塊計算，控制記憶體（整月一次算會超過 16 GB）。"""
    candidates_rel = (
        f"read_parquet('{(lake_dir / 'idw_candidates' / 'idw_candidates.parquet').as_posix()}')"
    )
    results = []
    for year, month in months:
        out = lake_dir / "village_rain_hourly" / f"year={year}" / f"month={month}" / "data.parquet"
        if out.exists() and not overwrite:
            log(f"  {year}-{month:02d} 已存在，略過")
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        started = time.perf_counter()

        month_start = date(year, month, 1)
        next_month = date(year + (month == 12), month % 12 + 1, 1)
        con.execute("DROP TABLE IF EXISTS _idw_month").fetchall()
        con.execute(
            """CREATE TEMP TABLE _idw_month (
                village_id VARCHAR, obs_time TIMESTAMP, rain_mm FLOAT,
                n_stations_used UTINYINT, nearest_station_km FLOAT)"""
        ).fetchall()
        chunk_start = month_start
        while chunk_start < next_month:
            chunk_end = min(chunk_start + timedelta(days=chunk_days), next_month)
            # 以小時開始時刻切塊，與資料湖分區一致
            rainfall_rel = f"""(
                SELECT station_id, obs_time, precip_mm
                FROM rainfall_hourly
                WHERE year = {year} AND month = {month}
                  AND hour_start >= TIMESTAMP '{chunk_start}' AND hour_start < TIMESTAMP '{chunk_end}'
                  AND precip_mm IS NOT NULL AND NOT is_accumulated
            )"""
            con.execute(
                f"INSERT INTO _idw_month {idw_sql(candidates_rel, rainfall_rel, k, power)}"
            ).fetchall()
            chunk_start = chunk_end

        tmp = out.with_suffix(".parquet.tmp")
        con.execute(
            f"""COPY (SELECT * FROM _idw_month ORDER BY village_id, obs_time)
                TO '{tmp.as_posix()}' (FORMAT parquet, COMPRESSION zstd)"""
        ).fetchall()
        tmp.rename(out)
        n_rows = con.execute("SELECT COUNT(*) FROM _idw_month").fetchall()[0][0]
        con.execute("DROP TABLE _idw_month").fetchall()
        elapsed = time.perf_counter() - started
        results.append({"year": year, "month": month, "rows": n_rows, "seconds": round(elapsed, 1)})
        log(f"  {year}-{month:02d}：{n_rows:,} 列，{elapsed:.1f} 秒")
    return results

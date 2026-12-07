"""M4-2：township_event（鄉鎮 × 颱風事件），NB 預期通報模型的資料。

步驟
1. village_event：每個村里在每場颱風雨量窗內的累積雨量、最大時雨量、最大 24h、強降雨時數。
2. station_town：雨量站點落面到鄉鎮；事件期間「有回傳有效值」的測站才算運作中。
3. 鄉鎮 × 事件：雨量用村里面積加權平均與最大值；暴露、脆弱度來自 village_static；
   應變數 n_reports 為應變中心災情案件數（全部、以及積淹水＋土石兩類）。
所有鄉鎮 × 所有颱風都有一列（沒有案件就是 0），地震不納入。
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from src.bigdata import config
from src.bigdata.features.common import lake_rel, typhoon_windows_sql

WATER_CATEGORIES = ("積淹水災情", "土石災情")


def build_village_event(con: duckdb.DuckDBPyConnection, lake_dir: Path) -> int:
    out = lake_dir / "village_event"
    out.mkdir(parents=True, exist_ok=True)
    con.execute(
        f"""
        COPY (
            SELECT village_id, event_id,
                   CAST(round(SUM(rain_mm), 1) AS FLOAT) AS event_rain_mm,
                   MAX(rain_mm) AS event_max_1h,
                   MAX(rain_3h) AS event_max_3h,
                   MAX(rain_24h) AS event_max_24h,
                   CAST(SUM((rain_mm >= {config.HEAVY_RAIN_1H_MM})::INT) AS SMALLINT) AS event_hours_ge40,
                   CAST(SUM((rain_mm >= {config.EXTREME_RAIN_1H_MM})::INT) AS SMALLINT) AS event_hours_ge50,
                   CAST(AVG(nearest_station_km) AS FLOAT) AS event_mean_nearest_km,
                   CAST(MAX(nearest_station_km) AS FLOAT) AS event_max_nearest_km,
                   COUNT(*) AS event_hours_observed
            FROM {lake_rel(lake_dir, 'village_hour', hive=True)}
            WHERE event_id IS NOT NULL
            GROUP BY ALL
            ORDER BY village_id, event_id
        ) TO '{(out / 'village_event.parquet').as_posix()}' (FORMAT parquet, COMPRESSION zstd)
        """
    ).fetchall()
    return con.execute(f"SELECT COUNT(*) FROM {lake_rel(lake_dir, 'village_event')}").fetchall()[0][0]


def build_township_event(con: duckdb.DuckDBPyConnection, lake_dir: Path) -> int:
    out = lake_dir / "township_event"
    out.mkdir(parents=True, exist_ok=True)
    water = ", ".join(f"'{c}'" for c in WATER_CATEGORIES)
    con.execute(
        f"""
        COPY (
            WITH ev AS {typhoon_windows_sql(lake_dir)},
            vs AS (SELECT * FROM {lake_rel(lake_dir, 'village_static')}),
            town_static AS (
                SELECT town_code, any_value(county_name) AS county_name, any_value(town_name) AS town_name,
                       COUNT(*) AS n_villages,
                       SUM(area_km2) AS area_km2,
                       SUM(COALESCE(population_total, 0)) AS population_total,
                       SUM(COALESCE(household_count, 0)) AS household_count,
                       SUM(COALESCE(elderly_population, 0)) / NULLIF(SUM(COALESCE(population_total, 0)), 0)
                           AS elderly_ratio,
                       SUM(flood_area_km2) / SUM(area_km2) AS flood_area_ratio,
                       SUM(flood_weighted_ratio * area_km2) / SUM(area_km2) AS flood_weighted_ratio,
                       SUM(debris_area_km2) / SUM(area_km2) AS debris_area_ratio,
                       SUM(debris_count) AS debris_count
                FROM vs GROUP BY town_code
            ),
            town_rain AS (
                SELECT vs.town_code, ve.event_id,
                       SUM(ve.event_rain_mm * vs.area_km2) / SUM(vs.area_km2) AS rain_mean_mm,
                       MAX(ve.event_rain_mm) AS rain_max_mm,
                       MAX(ve.event_max_1h) AS max_1h_mm,
                       SUM(ve.event_max_1h * vs.area_km2) / SUM(vs.area_km2) AS mean_max_1h_mm,
                       MAX(ve.event_max_24h) AS max_24h_mm,
                       MAX(ve.event_hours_ge50) AS hours_ge50,
                       MAX(ve.event_hours_ge40) AS hours_ge40,
                       SUM(ve.event_mean_nearest_km * vs.area_km2) / SUM(vs.area_km2) AS mean_nearest_km
                FROM {lake_rel(lake_dir, 'village_event')} ve JOIN vs USING (village_id)
                GROUP BY ALL
            ),
            station_town AS (
                SELECT s.station_id, v.town_code
                FROM {lake_rel(lake_dir, 'stations')} s
                JOIN {lake_rel(lake_dir, 'villages')} v
                  ON ST_Contains(v.geometry, ST_Point(s.x_twd97, s.y_twd97))
            ),
            active AS (
                SELECT st.town_code, ev.event_id, COUNT(DISTINCT r.station_id) AS n_active_stations
                FROM {lake_rel(lake_dir, 'rainfall_hourly', hive=True)} r
                JOIN ev ON r.obs_time > ev.win_start AND r.obs_time <= ev.win_end
                JOIN station_town st USING (station_id)
                WHERE r.precip_mm IS NOT NULL
                GROUP BY ALL
            ),
            reports AS (
                SELECT c.town_code, ev.event_id,
                       COUNT(*) AS n_reports,
                       SUM((c.category_major IN ({water}))::INT) AS n_reports_water,
                       SUM((c.category_major = '積淹水災情')::INT) AS n_reports_flood
                FROM {lake_rel(lake_dir, 'disaster_cases_town')} c
                JOIN ev USING (event_name)
                GROUP BY ALL
            )
            SELECT ev.event_id, ev.event_name, ev.year,
                   ts.*,
                   ts.population_total / NULLIF(ts.area_km2, 0) AS population_density,
                   COALESCE(a.n_active_stations, 0) AS n_active_stations,
                   COALESCE(a.n_active_stations, 0) / ts.area_km2 * 100 AS stations_per_100km2,
                   tr.* EXCLUDE (town_code, event_id),
                   COALESCE(rp.n_reports, 0) AS n_reports,
                   COALESCE(rp.n_reports_water, 0) AS n_reports_water,
                   COALESCE(rp.n_reports_flood, 0) AS n_reports_flood
            FROM ev CROSS JOIN town_static ts
            LEFT JOIN town_rain tr ON tr.town_code = ts.town_code AND tr.event_id = ev.event_id
            LEFT JOIN active a ON a.town_code = ts.town_code AND a.event_id = ev.event_id
            LEFT JOIN reports rp ON rp.town_code = ts.town_code AND rp.event_id = ev.event_id
            ORDER BY ev.event_id, ts.town_code
        ) TO '{(out / 'township_event.parquet').as_posix()}' (FORMAT parquet, COMPRESSION zstd)
        """
    ).fetchall()
    return con.execute(f"SELECT COUNT(*) FROM {lake_rel(lake_dir, 'township_event')}").fetchall()[0][0]

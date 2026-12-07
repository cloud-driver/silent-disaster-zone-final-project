"""M4-3：village_year（村里 × 年），災情預測模型（M6）的資料。

- 特徵只用「當年」的雨量與靜態資料（M4-5 洩漏檢查見 tests/bigdata/test_features.py）。
- 所屬鄉鎮當年颱風通報數 town_reports_typhoon 只拿來算規則公式與定義沉默，**不當 LightGBM 特徵**。
- 標籤：flooded_all（全部可用災點）、flooded_indep（非 EMIC 可用災點，主標籤）。
- 規則公式分數：每場颱風算一次（village_event_score），年度取最大值。
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

from src.bigdata import config
from src.bigdata.features import rule_score
from src.bigdata.features.common import lake_rel, typhoon_windows_sql

YEARS = (2022, 2023, 2024)

# 給模型用的特徵欄位（其餘欄位是 id、標籤、規則分數或洩漏欄位）
RAIN_FEATURES = [
    "annual_rain_mm",
    "max_1h_mm",
    "max_3h_mm",
    "max_24h_mm",
    "hours_ge40",
    "hours_ge50",
    "hours_24h_ge200",
    "typhoon_rain_mm",
    "typhoon_max_1h_mm",
    "typhoon_max_24h_mm",
    "n_typhoon_events_ge200",
]
GAP_FEATURES = ["mean_nearest_km", "max_nearest_km", "share_hours_lt5_stations"]
STATIC_FEATURES = [
    "area_km2",
    "population_total",
    "population_density",
    "elderly_ratio",
    "flood_area_ratio",
    "flood_weighted_ratio",
    "flood_max_class",
    "debris_area_ratio",
    "debris_count",
    "debris_residents_exposed",
]
MODEL_FEATURES = RAIN_FEATURES + GAP_FEATURES + STATIC_FEATURES
FEATURE_LABELS = {
    "annual_rain_mm": "年雨量",
    "max_1h_mm": "年最大時雨量",
    "max_3h_mm": "年最大 3 小時雨量",
    "max_24h_mm": "年最大 24 小時雨量",
    "hours_ge40": "時雨量 ≥ 40 mm 時數",
    "hours_ge50": "時雨量 ≥ 50 mm 時數",
    "hours_24h_ge200": "24h 雨量 ≥ 200 mm 時數",
    "typhoon_rain_mm": "颱風期間累積雨量",
    "typhoon_max_1h_mm": "颱風期間最大時雨量",
    "typhoon_max_24h_mm": "颱風期間最大 24h 雨量",
    "n_typhoon_events_ge200": "24h ≥ 200 mm 的颱風場數",
    "mean_nearest_km": "平均最近測站距離",
    "max_nearest_km": "最大最近測站距離",
    "share_hours_lt5_stations": "不足 5 站的小時比例",
    "area_km2": "村里面積",
    "population_total": "人口",
    "population_density": "人口密度",
    "elderly_ratio": "65 歲以上比例",
    "flood_area_ratio": "淹水潛勢面積比",
    "flood_weighted_ratio": "淹水潛勢加權比",
    "flood_max_class": "淹水潛勢最高等級",
    "debris_area_ratio": "土石流潛勢面積比",
    "debris_count": "土石流潛勢溪流數",
    "debris_residents_exposed": "土石流影響人數",
}
LEAKY_COLUMNS = ["town_reports_typhoon", "town_reports_water"]
LABELS = ["flooded_all", "flooded_indep"]


def village_event_frame(con: duckdb.DuckDBPyConnection, lake_dir: Path) -> pd.DataFrame:
    """village × typhoon event，含所屬鄉鎮的案件數（換算成每村里）。"""
    return con.execute(
        f"""
        SELECT ve.*, ev.year, vs.town_code,
               te.n_reports / te.n_villages AS reports_per_village,
               te.n_reports AS town_reports
        FROM {lake_rel(lake_dir, 'village_event')} ve
        JOIN {typhoon_windows_sql(lake_dir)} ev USING (event_id)
        JOIN {lake_rel(lake_dir, 'village_static')} vs USING (village_id)
        JOIN {lake_rel(lake_dir, 'township_event')} te
          ON te.town_code = vs.town_code AND te.event_id = ve.event_id
        WHERE vs.is_assigned
        """
    ).df()


def build_village_event_score(con: duckdb.DuckDBPyConnection, lake_dir: Path) -> pd.DataFrame:
    static = con.execute(
        f"SELECT * FROM {lake_rel(lake_dir, 'village_static')} WHERE is_assigned"
    ).df()
    events = village_event_frame(con, lake_dir)
    scored = rule_score.score_rule(rule_score.rule_inputs(events, rule_score.static_risk(static)))
    out = lake_dir / "village_event_score"
    out.mkdir(parents=True, exist_ok=True)
    scored.to_parquet(out / "village_event_score.parquet", index=False)
    return scored


def build_village_year(con: duckdb.DuckDBPyConnection, lake_dir: Path) -> pd.DataFrame:
    event_scores = build_village_event_score(con, lake_dir)
    rule_year = (
        event_scores.groupby(["village_id", "year"], as_index=False)
        .agg(
            silent_risk_score=("silent_risk_score", "max"),
            risk_evidence_score=("risk_evidence_score", "max"),
            static_risk_score=("static_risk_score", "first"),
        )
    )
    years = ", ".join(str(y) for y in YEARS)
    frame = con.execute(
        f"""
        WITH rain AS (
            SELECT village_id, year,
                   SUM(rain_mm) AS annual_rain_mm,
                   MAX(rain_mm) AS max_1h_mm,
                   MAX(rain_3h) AS max_3h_mm,
                   MAX(rain_24h) AS max_24h_mm,
                   SUM((rain_mm >= {config.HEAVY_RAIN_1H_MM})::INT) AS hours_ge40,
                   SUM((rain_mm >= {config.EXTREME_RAIN_1H_MM})::INT) AS hours_ge50,
                   SUM((rain_24h >= {config.TORRENTIAL_RAIN_24H_MM})::INT) AS hours_24h_ge200,
                   SUM(CASE WHEN event_id IS NOT NULL THEN rain_mm ELSE 0 END) AS typhoon_rain_mm,
                   MAX(CASE WHEN event_id IS NOT NULL THEN rain_mm END) AS typhoon_max_1h_mm,
                   MAX(CASE WHEN event_id IS NOT NULL THEN rain_24h END) AS typhoon_max_24h_mm,
                   AVG(nearest_station_km) AS mean_nearest_km,
                   MAX(nearest_station_km) AS max_nearest_km,
                   AVG((n_stations_used < 5)::INT) AS share_hours_lt5_stations,
                   COUNT(*) AS observed_hours
            FROM {lake_rel(lake_dir, 'village_hour', hive=True)}
            WHERE year IN ({years})
            GROUP BY ALL
        ),
        ev_big AS (
            SELECT ve.village_id, ev.year,
                   SUM((ve.event_max_24h >= {config.TORRENTIAL_RAIN_24H_MM})::INT) AS n_typhoon_events_ge200
            FROM {lake_rel(lake_dir, 'village_event')} ve
            JOIN {typhoon_windows_sql(lake_dir)} ev USING (event_id)
            GROUP BY ALL
        ),
        town_year AS (
            SELECT town_code, year,
                   SUM(n_reports) AS town_reports_typhoon,
                   SUM(n_reports_water) AS town_reports_water
            FROM {lake_rel(lake_dir, 'township_event')}
            GROUP BY ALL
        )
        SELECT vs.village_id, vs.town_code, vs.county_name, vs.town_name, vs.village_name,
               rain.*  EXCLUDE (village_id),
               COALESCE(ev_big.n_typhoon_events_ge200, 0) AS n_typhoon_events_ge200,
               vs.area_km2, vs.population_total, vs.population_density, vs.elderly_ratio,
               vs.flood_area_ratio, vs.flood_weighted_ratio, vs.flood_max_class,
               vs.debris_area_ratio, vs.debris_count, vs.debris_residents_exposed,
               vs.x, vs.y,
               COALESCE(ty.town_reports_typhoon, 0) AS town_reports_typhoon,
               COALESCE(ty.town_reports_water, 0) AS town_reports_water,
               COALESCE(f.n_points_all, 0) AS n_points_all,
               COALESCE(f.n_points_indep, 0) AS n_points_indep,
               COALESCE(f.n_points_emic, 0) AS n_points_emic,
               COALESCE(f.n_points_all, 0) > 0 AS flooded_all,
               COALESCE(f.n_points_indep, 0) > 0 AS flooded_indep
        FROM {lake_rel(lake_dir, 'village_static')} vs
        JOIN rain USING (village_id)
        LEFT JOIN ev_big ON ev_big.village_id = vs.village_id AND ev_big.year = rain.year
        LEFT JOIN town_year ty ON ty.town_code = vs.town_code AND ty.year = rain.year
        LEFT JOIN {lake_rel(lake_dir, 'village_flood_year')} f
          ON f.village_id = vs.village_id AND f.year = rain.year
        WHERE vs.is_assigned
        ORDER BY rain.year, vs.village_id
        """
    ).df()
    frame = frame.merge(rule_year, on=["village_id", "year"], how="left")
    frame["silent_risk_score"] = frame["silent_risk_score"].fillna(0.0)
    out = lake_dir / "village_year"
    out.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(out / "village_year.parquet", index=False)
    return frame

"""M3-1：村里代表點、村里靜態屬性、鄉鎮表。

輸出（皆在資料湖，EPSG:3826，距離與面積單位為公尺）：
- village_points/village_points.parquet：每村里一個代表點（ST_PointOnSurface，保證落在村里內）
- village_static/village_static.parquet：人口、高齡比、淹水潛勢與土石流面積比
- townships/townships.parquet：鄉鎮層級彙總（給「鄉鎮 × 事件」模型用）

「未編定村里」（206 塊、87 km²，多為無人島礁或河川地）保留但標 is_assigned = FALSE。
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

from src.bigdata import config

POPULATION_CSV = config.RAW_DIR / "population" / "opendata11504M030.csv"


def load_population() -> pd.DataFrame:
    """內政部村里人口（115 年 4 月）：總人口、戶數、65 歲以上人口。"""
    frame = pd.read_csv(POPULATION_CSV, encoding="utf-8-sig", dtype=str)
    frame = frame[frame["區域別代碼"].str.match(r"^\d{11}$", na=False)].copy()
    elderly_columns = [f"{age}歲-{sex}" for age in range(65, 100) for sex in ("男", "女")]
    elderly_columns += ["100歲以上-男", "100歲以上-女"]
    missing = [c for c in ["戶數", "人口數", *elderly_columns] if c not in frame.columns]
    if missing:
        raise ValueError(f"人口資料缺欄位：{missing[:5]}")
    numeric = frame[["戶數", "人口數", *elderly_columns]].apply(pd.to_numeric, errors="coerce").fillna(0)
    return pd.DataFrame(
        {
            "village_id": frame["區域別代碼"].str.strip(),
            "household_count": numeric["戶數"].astype(int),
            "population_total": numeric["人口數"].astype(int),
            "elderly_population": numeric[elderly_columns].sum(axis=1).astype(int),
        }
    )


def build_village_points(con: duckdb.DuckDBPyConnection, lake_dir: Path) -> int:
    out = lake_dir / "village_points"
    out.mkdir(parents=True, exist_ok=True)
    con.execute(
        f"""
        COPY (
            SELECT
                village_id,
                town_code,
                county_name,
                town_name,
                village_name,
                COALESCE(note, '') <> '未編定村里' AS is_assigned,
                area_km2,
                ST_X(ST_PointOnSurface(geometry)) AS x,
                ST_Y(ST_PointOnSurface(geometry)) AS y
            FROM villages
            ORDER BY village_id
        ) TO '{(out / "village_points.parquet").as_posix()}' (FORMAT parquet, COMPRESSION zstd)
        """
    ).fetchall()
    return con.execute(f"SELECT COUNT(*) FROM '{(out / 'village_points.parquet').as_posix()}'").fetchall()[0][0]


def build_village_static(con: duckdb.DuckDBPyConnection, lake_dir: Path) -> int:
    con.register("population_df", load_population())
    out = lake_dir / "village_static"
    out.mkdir(parents=True, exist_ok=True)
    con.execute(
        f"""
        COPY (
            WITH flood AS (
                -- 淹水潛勢（24 小時 350 mm）與村里相交面積；class 越大淹水越深
                SELECT v.village_id,
                       SUM(ST_Area(ST_Intersection(v.geometry, f.geometry))) / 1e6 AS flood_area_km2,
                       -- 比賽版 flood_risk：面積 × (class / 5) 的加權比例
                       SUM(ST_Area(ST_Intersection(v.geometry, f.geometry)) * LEAST(f.flood_class / 5.0, 1)) / 1e6
                           AS flood_weighted_km2,
                       MAX(f.flood_class) AS flood_max_class
                FROM villages v JOIN flood_potential f ON ST_Intersects(v.geometry, f.geometry)
                GROUP BY 1
            ),
            debris AS (
                SELECT v.village_id,
                       SUM(ST_Area(ST_Intersection(v.geometry, d.geometry))) / 1e6 AS debris_area_km2,
                       COUNT(*) AS debris_count,
                       SUM(TRY_CAST(d.total_residents_exposed AS DOUBLE)) AS debris_residents_exposed
                FROM villages v JOIN debris_area d ON ST_Intersects(v.geometry, d.geometry)
                GROUP BY 1
            )
            SELECT
                p.village_id, p.town_code, p.county_name, p.town_name, p.village_name,
                p.is_assigned, p.area_km2, p.x, p.y,
                pop.household_count, pop.population_total, pop.elderly_population,
                CASE WHEN pop.population_total > 0
                     THEN pop.elderly_population / pop.population_total END AS elderly_ratio,
                pop.population_total / NULLIF(p.area_km2, 0) AS population_density,
                COALESCE(flood.flood_area_km2, 0) AS flood_area_km2,
                LEAST(COALESCE(flood.flood_area_km2, 0) / NULLIF(p.area_km2, 0), 1) AS flood_area_ratio,
                COALESCE(flood.flood_max_class, 0) AS flood_max_class,
                LEAST(COALESCE(flood.flood_weighted_km2, 0) / NULLIF(p.area_km2, 0), 1) AS flood_weighted_ratio,
                COALESCE(debris.debris_area_km2, 0) AS debris_area_km2,
                LEAST(COALESCE(debris.debris_area_km2, 0) / NULLIF(p.area_km2, 0), 1) AS debris_area_ratio,
                COALESCE(debris.debris_count, 0) AS debris_count,
                COALESCE(debris.debris_residents_exposed, 0) AS debris_residents_exposed
            FROM read_parquet('{(lake_dir / "village_points" / "village_points.parquet").as_posix()}') p
            LEFT JOIN population_df pop USING (village_id)
            LEFT JOIN flood USING (village_id)
            LEFT JOIN debris USING (village_id)
            ORDER BY p.village_id
        ) TO '{(out / "village_static.parquet").as_posix()}' (FORMAT parquet, COMPRESSION zstd)
        """
    ).fetchall()
    con.unregister("population_df")
    return con.execute(f"SELECT COUNT(*) FROM '{(out / 'village_static.parquet').as_posix()}'").fetchall()[0][0]


def build_townships(con: duckdb.DuckDBPyConnection, lake_dir: Path) -> int:
    out = lake_dir / "townships"
    out.mkdir(parents=True, exist_ok=True)
    con.execute(
        f"""
        COPY (
            WITH geom AS (
                SELECT town_code, ST_Union_Agg(geometry) AS geometry FROM villages GROUP BY 1
            )
            SELECT
                s.town_code,
                ANY_VALUE(s.county_name) AS county_name,
                ANY_VALUE(s.town_name) AS town_name,
                COUNT(*) FILTER (WHERE s.is_assigned) AS n_villages,
                SUM(s.area_km2) AS area_km2,
                SUM(s.population_total) AS population_total,
                SUM(s.household_count) AS household_count,
                SUM(s.elderly_population) / NULLIF(SUM(s.population_total), 0) AS elderly_ratio,
                SUM(s.flood_area_km2) / NULLIF(SUM(s.area_km2), 0) AS flood_area_ratio,
                SUM(s.debris_area_km2) / NULLIF(SUM(s.area_km2), 0) AS debris_area_ratio,
                SUM(s.debris_count) AS debris_count,
                ANY_VALUE(ST_X(ST_PointOnSurface(g.geometry))) AS x,
                ANY_VALUE(ST_Y(ST_PointOnSurface(g.geometry))) AS y
            FROM read_parquet('{(lake_dir / "village_static" / "village_static.parquet").as_posix()}') s
            JOIN geom g USING (town_code)
            GROUP BY s.town_code
            ORDER BY s.town_code
        ) TO '{(out / "townships.parquet").as_posix()}' (FORMAT parquet, COMPRESSION zstd)
        """
    ).fetchall()
    return con.execute(f"SELECT COUNT(*) FROM '{(out / 'townships.parquet').as_posix()}'").fetchall()[0][0]

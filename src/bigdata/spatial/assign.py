"""M3-3／M3-4：災情案件 → 鄉鎮代碼；淹水災點 → 村里（點落面）。

輸出：
- disaster_cases_town/disaster_cases_town.parquet：每筆案件加上 town_code
- flood_points_village/flood_points_village.parquet：每個災點加上 village_id（落在哪個村里）
- village_flood_year/village_flood_year.parquet：村里 × 年的災點數（全部、非 EMIC、EMIC）
"""

from __future__ import annotations

from pathlib import Path

import duckdb


def _lake(lake_dir: Path, name: str) -> str:
    return (lake_dir / name / f"{name}.parquet").as_posix()


def point_in_village_sql(points: str, villages: str, point_key: str) -> str:
    """點落面：每個點最多對到一個村里。

    只用 ST_Contains 的話，剛好落在兩村共同邊界（或頂點）上的點兩邊都不算「包含」，會被丟掉。
    這裡改用 ST_Intersects（含邊界），再挑一個：優先嚴格落在內部的村里，其次 village_id 最小者，
    結果可重現。points 需有 geom 欄；落在所有村里外的點 village_id 為 NULL。
    """
    return f"""
            SELECT p.* EXCLUDE (geom), v.village_id, v.town_code
            FROM {points} p
            LEFT JOIN {villages} v ON ST_Intersects(v.geometry, p.geom)
            QUALIFY ROW_NUMBER() OVER (
                PARTITION BY p.{point_key}
                ORDER BY ST_Contains(v.geometry, p.geom) DESC NULLS LAST, v.village_id NULLS LAST
            ) = 1
    """


def assign_cases_to_towns(con: duckdb.DuckDBPyConnection, lake_dir: Path) -> dict:
    out = lake_dir / "disaster_cases_town"
    out.mkdir(parents=True, exist_ok=True)
    con.execute(
        f"""
        COPY (
            SELECT c.*, t.town_code
            FROM disaster_cases c
            LEFT JOIN read_parquet('{_lake(lake_dir, "townships")}') t
                USING (county_name, town_name)
            ORDER BY c.occurred_at
        ) TO '{_lake(lake_dir, "disaster_cases_town")}' (FORMAT parquet, COMPRESSION zstd)
        """
    ).fetchall()
    n, unmatched = con.execute(
        f"""
        SELECT COUNT(*), COUNT(*) FILTER (WHERE town_code IS NULL)
        FROM read_parquet('{_lake(lake_dir, "disaster_cases_town")}')
        """
    ).fetchall()[0]
    return {"cases": n, "unmatched": unmatched}


def assign_flood_points_to_villages(con: duckdb.DuckDBPyConnection, lake_dir: Path) -> dict:
    for name in ("flood_points_village", "village_flood_year"):
        (lake_dir / name).mkdir(parents=True, exist_ok=True)

    # 座標無效（X == Y、0）的點不做空間對應；外島點照常對應，建模時再依 coord_usable 篩選。
    con.execute(
        f"""
        COPY (
            WITH pts AS (
                SELECT *, ST_Point(x_twd97, y_twd97) AS geom
                FROM flood_points
                WHERE NOT starts_with(coord_status, 'invalid')
            )
            {point_in_village_sql("pts", "villages", "source_fid")}
            ORDER BY source_fid
        ) TO '{_lake(lake_dir, "flood_points_village")}' (FORMAT parquet, COMPRESSION zstd)
        """
    ).fetchall()

    con.execute(
        f"""
        COPY (
            SELECT
                village_id,
                year,
                COUNT(*) AS n_points_all,
                COUNT(*) FILTER (WHERE independent_of_emic) AS n_points_indep,
                COUNT(*) FILTER (WHERE NOT independent_of_emic) AS n_points_emic,
                COUNT(*) FILTER (WHERE source = '淹水感測') AS n_points_sensor
            FROM read_parquet('{_lake(lake_dir, "flood_points_village")}')
            WHERE coord_usable AND village_id IS NOT NULL
            GROUP BY 1, 2
            ORDER BY 1, 2
        ) TO '{_lake(lake_dir, "village_flood_year")}' (FORMAT parquet, COMPRESSION zstd)
        """
    ).fetchall()

    stats = con.execute(
        f"""
        SELECT
            COUNT(*) AS points_joined,
            COUNT(*) FILTER (WHERE village_id IS NULL) AS outside_villages,
            COUNT(*) FILTER (WHERE village_id IS NULL AND coord_usable) AS usable_outside,
            COUNT(DISTINCT village_id) AS villages_with_points
        FROM read_parquet('{_lake(lake_dir, "flood_points_village")}')
        """
    ).fetchdf()
    return stats.iloc[0].to_dict()

"""M2-4：DuckDB 倉儲。資料本體留在 Parquet 資料湖，warehouse.duckdb 只放 VIEW。

用法：
    from src.bigdata.warehouse import connect
    con = connect()
    con.sql("SELECT COUNT(*) FROM rainfall_hourly").show()
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from src.bigdata import config

# (view 名稱, 相對 lake 的路徑樣式, 是否有 hive 分區)
LAKE_VIEWS = [
    ("rainfall_hourly", "rainfall_hourly/**/*.parquet", True),
    ("disaster_cases", "disaster_cases/**/*.parquet", True),
    ("flood_points", "flood_points/*.parquet", False),
    ("events", "events/*.parquet", False),
    ("stations", "stations/*.parquet", False),
    ("villages", "villages/*.parquet", False),
    ("flood_potential", "flood_potential/*.parquet", False),
    ("debris_area", "debris_area/*.parquet", False),
    # M3 空間整合產物
    ("village_points", "village_points/*.parquet", False),
    ("village_static", "village_static/*.parquet", False),
    ("townships", "townships/*.parquet", False),
    ("disaster_cases_town", "disaster_cases_town/*.parquet", False),
    ("flood_points_village", "flood_points_village/*.parquet", False),
    ("village_flood_year", "village_flood_year/*.parquet", False),
    ("idw_candidates", "idw_candidates/*.parquet", False),
    ("village_rain_hourly", "village_rain_hourly/**/*.parquet", True),
    # M4 特徵表
    ("village_hour", "village_hour/**/*.parquet", True),
    ("village_event", "village_event/*.parquet", False),
    ("township_event", "township_event/*.parquet", False),
    ("village_event_score", "village_event_score/*.parquet", False),
    ("village_year", "village_year/*.parquet", False),
    # M5／M6 模型輸出
    ("township_event_scored", "township_event_scored/*.parquet", False),
    ("village_year_v2", "village_year_v2/*.parquet", False),
    ("village_year_scored", "village_year_scored/*.parquet", False),
]


def _configure(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("INSTALL spatial")
    con.execute("LOAD spatial")
    temp_dir = config.DATA_DIR / "duckdb_tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    con.execute(f"SET temp_directory = '{temp_dir.as_posix()}'")
    con.execute("SET memory_limit = '16GB'")
    con.execute("SET preserve_insertion_order = false")
    con.execute("SET enable_progress_bar = false")


def create_views(
    con: duckdb.DuckDBPyConnection,
    lake_dir: Path = config.LAKE_DIR,
) -> list[str]:
    created = []
    for name, pattern, hive in LAKE_VIEWS:
        target = lake_dir / pattern.split("/")[0]
        if not target.exists():
            continue
        con.execute(
            f"""
            CREATE OR REPLACE VIEW {name} AS
            SELECT * FROM read_parquet('{(lake_dir / pattern).as_posix()}',
                                       hive_partitioning = {str(hive).lower()})
            """
        )
        created.append(name)
    return created


def connect(
    path: Path = config.WAREHOUSE_PATH,
    read_only: bool = False,
) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(path.as_posix(), read_only=read_only)
    _configure(con)
    return con

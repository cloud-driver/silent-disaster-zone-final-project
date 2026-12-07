"""M2-3：災情案件、淹水災點、事件、測站、靜態圖層 → Parquet。

- 表格型資料用 pyarrow 寫 Parquet（災情案件依年份分區）。
- 圖層（村里界、淹水潛勢、土石流）寫成 GeoParquet，統一 EPSG:3826（TWD97 TM2），
  M3 的 DuckDB spatial 直接讀，面積與距離單位都是公尺。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from shapely.validation import make_valid

from src.bigdata import config
from src.bigdata.ingest import disaster_records


def _write_table(frame: pd.DataFrame, path: Path, partition_cols: list[str] | None = None) -> int:
    if path.exists():
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    table = pa.Table.from_pandas(frame, preserve_index=False)
    if partition_cols:
        pq.write_to_dataset(table, root_path=path, partition_cols=partition_cols, compression="zstd")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(table, path, compression="zstd")
    return len(frame)


def build_disaster_cases(lake_dir: Path) -> int:
    cases = disaster_records.load_disaster_cases(config.DISASTER_CASES_RAW_DIR)
    cases["source_seq"] = pd.to_numeric(cases["source_seq"], errors="coerce").astype("Int64")
    return _write_table(cases, lake_dir / "disaster_cases", partition_cols=["year"])


def build_flood_points(lake_dir: Path) -> int:
    points = disaster_records.load_flood_points(config.FLOOD_POINTS_RAW_DIR / "flood_points_5y.csv")
    return _write_table(points, lake_dir / "flood_points" / "flood_points.parquet")


def build_events(lake_dir: Path) -> int:
    events = pd.read_csv(config.TYPHOON_EVENTS_CSV, parse_dates=["start", "end"])
    return _write_table(events, lake_dir / "events" / "events.parquet")


def build_stations(lake_dir: Path) -> int:
    stations = pd.read_csv(config.STATIONS_CSV, dtype={"station_id": str}, keep_default_na=False)
    for column in ("longitude", "latitude", "altitude_m"):
        stations[column] = pd.to_numeric(stations[column], errors="coerce")
    points = gpd.GeoDataFrame(
        stations,
        geometry=gpd.points_from_xy(stations["longitude"], stations["latitude"]),
        crs=config.CRS_WGS84,
    ).to_crs(config.CRS_TWD97)
    stations["x_twd97"] = points.geometry.x.round(1)
    stations["y_twd97"] = points.geometry.y.round(1)
    for column in ("station_start_date", "station_end_date"):
        stations[column] = pd.to_datetime(stations[column].replace("", None), errors="coerce").dt.date
    return _write_table(stations, lake_dir / "stations" / "stations.parquet")


def _repair(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    invalid = ~gdf.geometry.is_valid
    if invalid.any():
        gdf.loc[invalid, "geometry"] = gdf.loc[invalid, "geometry"].apply(make_valid)
    return gdf


def build_villages(lake_dir: Path) -> int:
    villages = gpd.read_file(config.RAW_DIR / "village_boundary" / "VILLAGE_NLSC_1150407.shp")
    villages = _repair(villages.to_crs(config.CRS_TWD97))
    villages = villages.rename(
        columns={
            "VILLCODE": "village_id",
            "COUNTYNAME": "county_name",
            "TOWNNAME": "town_name",
            "VILLNAME": "village_name",
            "VILLENG": "village_name_en",
            "COUNTYID": "county_id",
            "COUNTYCODE": "county_code",
            "TOWNID": "town_id",
            "TOWNCODE": "town_code",
            "NOTE": "note",
        }
    )
    for column in ("county_name", "town_name", "village_name"):
        villages[column] = villages[column].map(disaster_records.normalize_place_name)
    villages["area_km2"] = (villages.geometry.area / 1e6).round(4)
    path = lake_dir / "villages" / "villages.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    villages.to_parquet(path, compression="zstd")
    return len(villages)


def build_flood_potential(lake_dir: Path) -> int:
    flood = gpd.read_file(config.RAW_DIR / "flood_potential" / "Flood_350mm_24HR.shp")
    flood = _repair(flood.to_crs(config.CRS_TWD97))
    flood = flood.rename(
        columns={"flood_dept": "flood_depth", "Class": "flood_class", "CityName": "county_name", "TownName": "town_name"}
    )[["county_name", "town_name", "flood_depth", "flood_class", "geometry"]]
    for column in ("county_name", "town_name"):
        flood[column] = flood[column].map(disaster_records.normalize_place_name)
    path = lake_dir / "flood_potential" / "flood_350mm_24hr.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    flood.to_parquet(path, compression="zstd")
    return len(flood)


def build_debris_area(lake_dir: Path) -> int:
    # .cpg 寫 UTF-8，但 DBF 文字欄寬度把部分中文字截在半個字（例如 Address），
    # 直接用 UTF-8 讀會失敗。先用 latin-1 拿到原始位元組，再用 UTF-8 解碼並略過殘字。
    debris = gpd.read_file(
        config.RAW_DIR / "debris_flow" / "area" / "debris1745_20250114_twd97_UTF8.shp",
        encoding="ISO-8859-1",
    )
    for column in debris.columns.drop("geometry"):
        if debris[column].dtype == object:
            debris[column] = debris[column].map(
                lambda value: value.encode("latin-1").decode("utf-8", "ignore")
                if isinstance(value, str)
                else value
            )
    debris = _repair(debris.to_crs(config.CRS_TWD97))
    keep = {
        "ID": "debris_id",
        "Debrisno": "debris_no",
        "County": "county_name",
        "Town": "town_name",
        "Vill": "village_name",
        "Total_Res": "total_residents_exposed",
        "Res_Class": "resident_class",
        "Risk": "source_risk",
    }
    debris = debris.rename(columns=keep)[[*keep.values(), "geometry"]]
    for column in ("county_name", "town_name", "village_name"):
        debris[column] = debris[column].map(disaster_records.normalize_place_name)
    path = lake_dir / "debris_area" / "debris_area.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    debris.to_parquet(path, compression="zstd")
    return len(debris)


TABLE_BUILDERS = {
    "disaster_cases": build_disaster_cases,
    "flood_points": build_flood_points,
    "events": build_events,
    "stations": build_stations,
    "villages": build_villages,
    "flood_potential": build_flood_potential,
    "debris_area": build_debris_area,
}

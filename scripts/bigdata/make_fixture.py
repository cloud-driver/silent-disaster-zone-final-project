"""M9-3：從全量原始資料切出小型 fixture（花蓮縣 × 4 個颱風月份）。

輸出到 tests/fixtures/bigdata/raw/，結構與 data/raw/ 相同，可直接當 BIGDATA_RAW_DIR 用：

    .venv/bin/python scripts/bigdata/make_fixture.py        # 需要全量 data/raw 與 data/lake
    .venv/bin/python scripts/bigdata/run_all.py --fixture   # 用 fixture 跑完整流程

為什麼不是「1 個月」：留一年交叉驗證至少要三個年份、NB 事件固定效果至少要幾場颱風，
所以取每年一個颱風月份，再加上山陀兒所在的 2024-09（儀表板的示範事件）：
2022-09（軒嵐諾、梅花）、2023-07（杜蘇芮）、2024-09／10（山陀兒、康芮）。
雨量 CSV 以 gzip 壓縮；DuckDB read_csv 會自動解壓。
"""

from __future__ import annotations

import gzip
import shutil
import sys
from pathlib import Path

import duckdb
import geopandas as gpd
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.bigdata import config  # noqa: E402

COUNTY = "花蓮縣"
MONTHS = ["2022-09", "2023-07", "2024-09", "2024-10"]
EVENTS = ["TY202211", "TY202212", "TY202305", "TY202418", "TY202421"]
FIXTURE_RAW = config.PROJECT_ROOT / "tests" / "fixtures" / "bigdata" / "raw"
SOURCE_RAW = config.PROJECT_ROOT / "data" / "raw"
SOURCE_LAKE = config.PROJECT_ROOT / "data" / "lake"


def write_csv(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path, index=False, encoding="utf-8-sig")


def copy_shapefile(source: Path, target: Path, keep, encoding: str | None = None) -> int:
    frame = gpd.read_file(source, encoding=encoding) if encoding else gpd.read_file(source)
    frame = frame[keep(frame)]
    target.parent.mkdir(parents=True, exist_ok=True)
    # 原樣編碼寫回（土石流檔的 DBF 有截斷的半個中文字，要保留原始位元組給 lake 的修復邏輯處理）
    frame.to_file(target, encoding=encoding or "UTF-8")
    return len(frame)


def main() -> None:
    if FIXTURE_RAW.exists():
        shutil.rmtree(FIXTURE_RAW)
    counts: dict[str, int] = {}

    # 測站與雨量
    stations = pd.read_csv(SOURCE_RAW / "rainfall" / "stations.csv", dtype=str, keep_default_na=False)
    stations = stations[stations["county_name"] == COUNTY]
    write_csv(stations, FIXTURE_RAW / "rainfall" / "stations.csv")
    counts["stations"] = len(stations)
    ids = set(stations["station_id"])
    n_files = 0
    for month in MONTHS:
        for path in sorted((SOURCE_RAW / "rainfall" / "hourly" / month).glob("*.csv")):
            if path.stem not in ids:
                continue
            target = FIXTURE_RAW / "rainfall" / "hourly" / month / f"{path.name}.gz"
            target.parent.mkdir(parents=True, exist_ok=True)
            # mtime=0：重跑時輸出位元組相同，git 不會出現無意義的差異
            with open(path, "rb") as src, open(target, "wb") as raw, gzip.GzipFile(
                filename="", mode="wb", fileobj=raw, compresslevel=9, mtime=0
            ) as dst:
                shutil.copyfileobj(src, dst)
            n_files += 1
    counts["rainfall_files"] = n_files

    # 颱風事件
    events = pd.read_csv(SOURCE_RAW / "typhoon_tracks" / "events.csv", dtype=str, keep_default_na=False)
    write_csv(events[events["event_id"].isin(EVENTS)], FIXTURE_RAW / "typhoon_tracks" / "events.csv")
    counts["events"] = len(EVENTS)

    # 災情案件
    for path in sorted((SOURCE_RAW / "disaster_cases").glob("disaster_cases_*.csv")):
        cases = pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
        cases = cases[cases["縣市"].isin([COUNTY, "花蓮縣"])]
        write_csv(cases, FIXTURE_RAW / "disaster_cases" / path.name)
        counts[path.stem] = len(cases)

    # 淹水災點（原檔沒有縣市欄，用 lake 中已對應好的村里篩選）
    fids = duckdb.sql(
        f"""
        SELECT p.source_fid
        FROM '{(SOURCE_LAKE / "flood_points_village" / "flood_points_village.parquet").as_posix()}' p
        JOIN '{(SOURCE_LAKE / "villages" / "villages.parquet").as_posix()}' v USING (village_id)
        WHERE v.county_name = '{COUNTY}'
        """
    ).df()["source_fid"]
    points = pd.read_csv(SOURCE_RAW / "flood_points" / "flood_points_5y.csv", encoding="utf-8-sig")
    points = points[points["FID"].isin(set(fids))]
    write_csv(points, FIXTURE_RAW / "flood_points" / "flood_points_5y.csv")
    counts["flood_points"] = len(points)

    # 人口
    population = pd.read_csv(
        SOURCE_RAW / "population" / "opendata11504M030.csv", encoding="utf-8-sig", dtype=str, keep_default_na=False
    )
    population = population[population["區域別"].str.startswith(COUNTY)]
    write_csv(population, FIXTURE_RAW / "population" / "opendata11504M030.csv")
    counts["population"] = len(population)

    # 圖資
    counts["villages"] = copy_shapefile(
        SOURCE_RAW / "village_boundary" / "VILLAGE_NLSC_1150407.shp",
        FIXTURE_RAW / "village_boundary" / "VILLAGE_NLSC_1150407.shp",
        lambda f: f["COUNTYNAME"] == COUNTY,
    )
    counts["flood_potential"] = copy_shapefile(
        SOURCE_RAW / "flood_potential" / "Flood_350mm_24HR.shp",
        FIXTURE_RAW / "flood_potential" / "Flood_350mm_24HR.shp",
        lambda f: f["CityName"].isin([COUNTY, "花蓮縣"]),
    )
    counts["debris_area"] = copy_shapefile(
        SOURCE_RAW / "debris_flow" / "area" / "debris1745_20250114_twd97_UTF8.shp",
        FIXTURE_RAW / "debris_flow" / "area" / "debris1745_20250114_twd97_UTF8.shp",
        lambda f: f["County"].map(lambda v: v.encode("latin-1").decode("utf-8", "ignore")).str.startswith("花蓮"),
        encoding="ISO-8859-1",
    )

    size_mb = sum(p.stat().st_size for p in FIXTURE_RAW.rglob("*") if p.is_file()) / 1e6
    for name, n in counts.items():
        print(f"  {name:22s} {n:>7,}")
    print(f"fixture → {FIXTURE_RAW.relative_to(config.PROJECT_ROOT)}（{size_mb:.1f} MB）")


if __name__ == "__main__":
    main()

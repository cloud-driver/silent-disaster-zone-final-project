"""M3：空間整合（村里點、靜態屬性、災點對位、IDW 村里逐時雨量）。

需先完成 M2（build_lake.py）。用法：
    .venv/bin/python scripts/bigdata/build_spatial.py                 # 全部
    .venv/bin/python scripts/bigdata/build_spatial.py villages assign # 只做村里與對位
    .venv/bin/python scripts/bigdata/build_spatial.py idw --overwrite # 重算 IDW
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.bigdata import config, warehouse  # noqa: E402
from src.bigdata.spatial import assign, idw, villages  # noqa: E402

STEPS = ["villages", "assign", "idw", "views"]


def study_months() -> list[tuple[int, int]]:
    months = []
    year, month = config.STUDY_START.year, config.STUDY_START.month
    while (year, month) <= (config.STUDY_END.year, config.STUDY_END.month):
        months.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("steps", nargs="*", choices=STEPS)
    parser.add_argument("--overwrite", action="store_true", help="IDW 已存在的月份也重算")
    parser.add_argument("--chunk-days", type=int, default=2)
    args = parser.parse_args()
    args.steps = args.steps or STEPS

    lake = config.LAKE_DIR
    con = warehouse.connect()
    started = time.time()

    if "villages" in args.steps:
        print(f"[villages] 村里代表點 {villages.build_village_points(con, lake):,}")
        print(f"[villages] 村里靜態屬性 {villages.build_village_static(con, lake):,}")
        print(f"[villages] 鄉鎮 {villages.build_townships(con, lake):,}")

    if "assign" in args.steps:
        print(f"[assign] 災情案件→鄉鎮 {assign.assign_cases_to_towns(con, lake)}")
        print(f"[assign] 淹水災點→村里 {assign.assign_flood_points_to_villages(con, lake)}")

    if "idw" in args.steps:
        print(f"[idw] 候選測站 {idw.build_candidates(con, lake)}")
        results = idw.build_village_rain_hourly(
            con, lake, study_months(), chunk_days=args.chunk_days, overwrite=args.overwrite
        )
        print(f"[idw] 本次新算 {len(results)} 個月（已存在者略過，--overwrite 可重算）")

    if "views" in args.steps:
        print(f"[views] {warehouse.create_views(con)}")

    con.close()
    print(f"總耗時 {time.time() - started:,.1f}s")


if __name__ == "__main__":
    main()

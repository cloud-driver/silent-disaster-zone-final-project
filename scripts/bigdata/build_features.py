"""M4：建立三張特徵表（需先完成 M3 build_spatial.py）。

用法：
    .venv/bin/python scripts/bigdata/build_features.py                     # 全部
    .venv/bin/python scripts/bigdata/build_features.py township village_year
    .venv/bin/python scripts/bigdata/build_features.py village_hour --overwrite
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.bigdata import config, warehouse  # noqa: E402
from src.bigdata.features import township_event, village_hour, village_year  # noqa: E402

STEPS = ["village_hour", "township", "village_year", "views"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("steps", nargs="*", choices=STEPS)
    parser.add_argument("--overwrite", action="store_true", help="village_hour 已存在的月份也重算")
    args = parser.parse_args()
    args.steps = args.steps or STEPS

    lake = config.LAKE_DIR
    con = warehouse.connect()
    started = time.time()
    if "village_hour" in args.steps:
        months = village_hour.study_months(config.STUDY_START, config.STUDY_END)
        done = village_hour.build_village_hour(con, lake, months, overwrite=args.overwrite)
        print(f"[village_hour] 本次新算 {len(done)} 個月")
    if "township" in args.steps:
        print(f"[village_event] {township_event.build_village_event(con, lake):,} 列")
        print(f"[township_event] {township_event.build_township_event(con, lake):,} 列")
    if "village_year" in args.steps:
        frame = village_year.build_village_year(con, lake)
        print(f"[village_year] {len(frame):,} 列；陽性率 "
              f"{frame.groupby('year')[village_year.LABELS].mean().round(4).to_dict()}")
    if "views" in args.steps:
        print(f"[views] {warehouse.create_views(con)}")
    con.close()
    print(f"總耗時 {time.time() - started:,.1f}s")


if __name__ == "__main__":
    main()

"""M2：建立 Parquet 資料湖與 DuckDB 倉儲。

用法：
    .venv/bin/python scripts/bigdata/build_lake.py              # 全部
    .venv/bin/python scripts/bigdata/build_lake.py rainfall     # 只做雨量
    .venv/bin/python scripts/bigdata/build_lake.py tables views # 其他表＋重建 VIEW
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.bigdata import config, warehouse  # noqa: E402
from src.bigdata.lake import rainfall, tables  # noqa: E402

STEPS = ["rainfall", "tables", "views"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("steps", nargs="*", choices=STEPS)
    args = parser.parse_args()
    args.steps = args.steps or STEPS

    con = warehouse.connect()

    if "rainfall" in args.steps:
        started = time.perf_counter()
        target = config.LAKE_DIR / "rainfall_hourly"
        if target.exists():
            import shutil

            shutil.rmtree(target)
        summary = rainfall.build_rainfall_lake(con, config.RAINFALL_HOURLY_RAW_DIR, target)
        print(f"[rainfall] {summary}（{time.perf_counter() - started:.1f} 秒）")

    if "tables" in args.steps:
        for name, builder in tables.TABLE_BUILDERS.items():
            started = time.perf_counter()
            count = builder(config.LAKE_DIR)
            print(f"[{name}] {count:,} 列（{time.perf_counter() - started:.1f} 秒）")

    if "views" in args.steps:
        created = warehouse.create_views(con)
        print(f"[views] {created} → {config.WAREHOUSE_PATH}")
        for name in created:
            n = con.execute(f"SELECT COUNT(*) FROM {name}").fetchall()[0][0]
            print(f"   {name:16s} {n:>12,}")

    con.close()


if __name__ == "__main__":
    main()

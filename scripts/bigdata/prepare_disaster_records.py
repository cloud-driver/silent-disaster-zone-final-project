"""M1-3／M1-4：整理災情案件與淹水災點，輸出到 data/interim/，並印出檢查報表。

用法：
    python3 scripts/bigdata/prepare_disaster_records.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.bigdata import config  # noqa: E402
from src.bigdata.ingest import disaster_records as records  # noqa: E402

INTERIM_DIR = config.DATA_DIR / "interim" / "bigdata"


def main() -> None:
    INTERIM_DIR.mkdir(parents=True, exist_ok=True)
    pd.set_option("display.width", 200)

    cases = records.load_disaster_cases(config.DISASTER_CASES_RAW_DIR)
    print(f"災情案件：{len(cases):,} 筆（刪除跨檔重複 {cases.attrs['dropped_cross_file_duplicates']} 筆）")
    events = records.summarize_events(cases)
    print(events.to_string(index=False))
    cases.to_csv(INTERIM_DIR / "disaster_cases.csv", index=False, encoding="utf-8")
    events.to_csv(INTERIM_DIR / "disaster_events_summary.csv", index=False, encoding="utf-8")

    print("\n災情大類 × 年：")
    print(pd.crosstab(cases["category_major"], cases["year"]).to_string())

    points = records.load_flood_points(config.FLOOD_POINTS_RAW_DIR / "flood_points_5y.csv")
    print(f"\n淹水災點：{len(points):,} 點")
    print(pd.crosstab(points["coord_status"], points["year"]).to_string())
    print("\n來源 × 年（EMIC 與災情案件同一系統）：")
    print(pd.crosstab(points["source"], points["year"], margins=True).to_string())
    points.to_csv(INTERIM_DIR / "flood_points.csv", index=False, encoding="utf-8")
    print(f"\n輸出 → {INTERIM_DIR}")


if __name__ == "__main__":
    main()

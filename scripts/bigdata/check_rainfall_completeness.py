"""檢查 CODiS 逐時雨量的完整性（每站每月的小時數、缺值、特殊值）。

用法：
    python3 scripts/bigdata/check_rainfall_completeness.py            # 產生報表
    python3 scripts/bigdata/check_rainfall_completeness.py --refetch  # 刪掉小時數不足的檔案，
                                                                      # 再跑 fetch_rainfall.py 會重抓

報表：data/raw/rainfall/completeness.csv（每站每月一列）
"""

from __future__ import annotations

import argparse
import calendar
import csv
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.bigdata import config  # noqa: E402

REPORT_PATH = config.RAINFALL_RAW_DIR / "completeness.csv"


def scan() -> list[dict]:
    stations = {
        row["station_id"]: row
        for row in csv.DictReader(config.STATIONS_CSV.open(encoding="utf-8"))
    }
    report = []
    for path in sorted(config.RAINFALL_HOURLY_RAW_DIR.glob("*/*.csv")):
        year, month = map(int, path.parent.name.split("-"))
        expected = calendar.monthrange(year, month)[1] * 24
        values = Counter()
        n_rows = n_null = n_negative = 0
        with path.open(encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                n_rows += 1
                value = row["precip_mm"]
                if value in ("", "None"):
                    n_null += 1
                    continue
                number = float(value)
                if number < 0:
                    n_negative += 1
                    values[number] += 1
        station = stations.get(path.stem, {})
        report.append(
            {
                "month": path.parent.name,
                "station_id": path.stem,
                "county_name": station.get("county_name", ""),
                "station_start_date": station.get("station_start_date", ""),
                "station_end_date": station.get("station_end_date", ""),
                "rows": n_rows,
                "expected_hours": expected,
                "missing_hours": expected - n_rows,
                "null_values": n_null,
                "negative_values": n_negative,
                "negative_codes": ";".join(f"{k:g}x{v}" for k, v in sorted(values.items())),
            }
        )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refetch", action="store_true", help="刪除小時數不足的檔案以便重抓")
    args = parser.parse_args()

    report = scan()
    with REPORT_PATH.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(report[0]))
        writer.writeheader()
        writer.writerows(report)

    short = [row for row in report if row["missing_hours"] > 0]
    total_rows = sum(row["rows"] for row in report)
    total_expected = sum(row["expected_hours"] for row in report)
    negative = Counter()
    for row in report:
        for item in filter(None, row["negative_codes"].split(";")):
            code, count = item.split("x")
            negative[code] += int(count)

    print(f"檔案（站×月）：{len(report):,}，測站：{len({r['station_id'] for r in report})}")
    print(f"列數：{total_rows:,} / 應有 {total_expected:,}（{total_rows / total_expected:.2%}）")
    print(f"小時數不足的檔案：{len(short)}，其中完全空白：{sum(r['rows'] == 0 for r in short)}")
    print(f"空值：{sum(r['null_values'] for r in report):,}；負值代碼：{dict(negative)}")
    print(f"報表 → {REPORT_PATH}")

    if args.refetch:
        for row in short:
            (config.RAINFALL_HOURLY_RAW_DIR / row["month"] / f"{row['station_id']}.csv").unlink()
        print(f"已刪除 {len(short)} 個檔案，請再執行 scripts/bigdata/fetch_rainfall.py 重抓。")


if __name__ == "__main__":
    main()

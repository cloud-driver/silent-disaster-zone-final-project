"""M1-1／M1-2：下載 CODiS 測站清單與 2022–2024 逐時雨量。

用法：
    python3 scripts/bigdata/fetch_rainfall.py                 # 全部（可中斷，重跑會續傳）
    python3 scripts/bigdata/fetch_rainfall.py --counties 花蓮縣  # 只抓特定縣市
    python3 scripts/bigdata/fetch_rainfall.py --stations-only   # 只更新測站清單
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.bigdata import config  # noqa: E402
from src.bigdata.ingest import codis_rainfall as codis  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, default=config.STUDY_START)
    parser.add_argument("--end", type=date.fromisoformat, default=config.STUDY_END)
    parser.add_argument("--counties", nargs="*", help="只下載這些縣市（例如 花蓮縣）")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--min-interval", type=float, default=0.15, help="請求最小間隔（秒，全執行緒共用）")
    parser.add_argument("--limit", type=int, help="只跑前 N 個任務（測試用）")
    parser.add_argument("--stations-only", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    session = requests.Session()
    session.headers["User-Agent"] = codis.USER_AGENT
    payload = codis.fetch_station_list(session)
    codis.save_json(payload, config.STATION_LIST_JSON)
    stations = codis.flatten_station_list(payload)
    codis.write_station_csv(stations, config.STATIONS_CSV)
    logging.info("測站清單：%d 站 → %s", len(stations), config.STATIONS_CSV)

    active = [s for s in stations if codis.active_between(s, args.start, args.end)]
    if args.counties:
        active = [s for s in active if s["county_name"] in set(args.counties)]
    logging.info("%s ~ %s 有運作的測站：%d 站", args.start, args.end, len(active))
    if args.stations_only:
        return

    def priority(station: dict) -> int:
        county = station["county_name"]
        return config.PRIORITY_COUNTIES.index(county) if county in config.PRIORITY_COUNTIES else 99

    active.sort(key=lambda s: (priority(s), s["station_id"]))

    tasks = []
    for station in active:
        for year, month in codis.months_between(args.start, args.end):
            month_start = date(year, month, 1)
            month_end = codis.MonthTask("", "", year, month).next_month_start.date()
            # 跳過設站前或撤站後的月份
            if not codis.active_between(station, month_start, month_end):
                continue
            tasks.append(codis.MonthTask(station["station_id"], station["stn_type"], year, month))
    if args.limit:
        tasks = tasks[: args.limit]
    logging.info("任務數（站 × 月）：%d", len(tasks))

    result = codis.run_download(
        tasks,
        config.RAINFALL_HOURLY_RAW_DIR,
        workers=args.workers,
        min_interval_s=args.min_interval,
        failure_log=config.RAINFALL_RAW_DIR / "failures.csv",
    )
    logging.info("完成：%s", result)


if __name__ == "__main__":
    main()

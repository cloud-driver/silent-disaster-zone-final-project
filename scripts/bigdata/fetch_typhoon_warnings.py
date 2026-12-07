"""M1-5：下載氣象署颱風資料庫的「發布警報颱風列表」，建立事件時間窗 events.csv。

來源：https://rdc28.cwa.gov.tw/TDB/public/warning_typhoon_list/
- 原始 JSON：data/raw/typhoon_tracks/cwa_warning_typhoon_<year>.json
- 事件表：  data/raw/typhoon_tracks/events.csv

事件時間窗：
- 颱風：海上警報發布 ～ 解除（sea_start_datetime ～ sea_end_datetime）。
- 地震：沒有警報，用災情案件的第一筆 ～ 最後一筆時間。
NB 模型只用颱風；地震保留在表裡，方便和災情案件對照。

用法：
    python3 scripts/bigdata/fetch_typhoon_warnings.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.bigdata import config  # noqa: E402
from src.bigdata.ingest import disaster_records  # noqa: E402

PAGE_URL = "https://rdc28.cwa.gov.tw/TDB/public/warning_typhoon_list/"
DATA_URL = PAGE_URL + "get_warning_typhoon"
YEARS = range(config.STUDY_START.year, config.STUDY_END.year + 1)


def fetch_warnings() -> list[dict]:
    session = requests.Session()
    session.headers["User-Agent"] = "silent-disaster-zone-research/1.0 (academic course project)"
    # 沒有先開頁面拿 session cookie 的話，API 會回空白。
    session.get(PAGE_URL, timeout=60).raise_for_status()

    out_dir = config.TYPHOON_EVENTS_CSV.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for year in YEARS:
        response = session.post(
            DATA_URL,
            data={"year": year},
            headers={"X-Requested-With": "XMLHttpRequest", "Referer": PAGE_URL},
            timeout=60,
        )
        response.raise_for_status()
        year_rows = json.loads(response.content.decode("utf-8-sig"))
        (out_dir / f"cwa_warning_typhoon_{year}.json").write_text(
            json.dumps(year_rows, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        print(f"{year}: {len(year_rows)} 個發布警報的颱風")
        rows.extend(year_rows)
    return rows


def build_events(warnings: list[dict], cases: pd.DataFrame) -> pd.DataFrame:
    typhoons = pd.DataFrame(
        {
            "event_id": [f"TY{row['id']}" for row in warnings],
            "event_name": [f"{row['cht_name']}颱風" for row in warnings],
            "event_name_en": [row["eng_name"].title() for row in warnings],
            "event_type": "typhoon",
            "start": pd.to_datetime([row["sea_start_datetime"] for row in warnings]),
            "end": pd.to_datetime([row["sea_end_datetime"] for row in warnings]),
            "window_source": "cwa_sea_warning",
            "max_intensity": [row.get("max_intensity") for row in warnings],
            "min_pressure_hpa": [row.get("min_pressure") for row in warnings],
            "warning_count": [row.get("warning_count") for row in warnings],
        }
    )

    summary = disaster_records.summarize_events(cases)
    quakes = summary[summary["event_type"] == "earthquake"]
    earthquakes = pd.DataFrame(
        {
            "event_id": [
                f"EQ{first:%Y%m%d}" for first in quakes["first_case"]
            ],
            "event_name": quakes["event_name"].to_numpy(),
            "event_name_en": "",
            "event_type": "earthquake",
            "start": quakes["first_case"].to_numpy(),
            "end": quakes["last_case"].to_numpy(),
            "window_source": "disaster_case_span",
        }
    )

    events = pd.concat([typhoons, earthquakes], ignore_index=True)
    events = events.merge(
        summary[["event_name", "n_cases", "n_hualien_cases"]], on="event_name", how="left"
    )
    events["n_cases"] = events["n_cases"].fillna(0).astype(int)
    events["n_hualien_cases"] = events["n_hualien_cases"].fillna(0).astype(int)
    events["has_disaster_cases"] = events["n_cases"] > 0
    return events.sort_values("start").reset_index(drop=True)


def main() -> None:
    warnings = fetch_warnings()
    cases = disaster_records.load_disaster_cases(config.DISASTER_CASES_RAW_DIR)
    events = build_events(warnings, cases)
    events.to_csv(config.TYPHOON_EVENTS_CSV, index=False, encoding="utf-8")

    pd.set_option("display.width", 200)
    print(events[["event_id", "event_name", "event_name_en", "start", "end", "n_cases", "n_hualien_cases"]].to_string(index=False))

    unmatched = sorted(set(cases["event_name"]) - set(events["event_name"]))
    if unmatched:
        print(f"\n⚠ 災情案件有、但事件表沒有的事件：{unmatched}")
    print(f"\n→ {config.TYPHOON_EVENTS_CSV}")


if __name__ == "__main__":
    main()

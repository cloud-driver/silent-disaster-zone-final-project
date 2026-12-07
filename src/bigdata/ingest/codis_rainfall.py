"""從氣象署 CODiS 下載測站逐時雨量。

CODiS 網頁（https://codis.cwa.gov.tw/StationData）背後有兩支 API：

- ``GET  api/station_list``：全部測站中繼資料（局屬 cwb、自動站 auto、農業站 agr）。
- ``POST api/station``：單一測站在一段時間內的觀測。``type=report_date`` 回傳逐時資料，
  單次最多約 30 天（720 小時），超過會回 500。

時間慣例：``DataTime`` 是「該小時結束時刻」（hour-ending，UTC+8）。
例如 ``2024-10-01T01:00:00`` 是 00:00–01:00 的累積雨量。查詢區間為 (start, end]。

下載結果：每站每月一個 CSV（``station_id, obs_time, precip_mm, precip_flag``），
只保留雨量欄位，原始 JSON 不落地（全欄位約 15 GB）。
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable

import requests

BASE_URL = "https://codis.cwa.gov.tw/"
STATION_LIST_URL = BASE_URL + "api/station_list"
STATION_DATA_URL = BASE_URL + "api/station"

USER_AGENT = "silent-disaster-zone-research/1.0 (academic course project)"

log = logging.getLogger(__name__)

CSV_FIELDS = ["station_id", "obs_time", "precip_mm", "precip_flag"]


# ---------------------------------------------------------------------------
# 測站清單
# ---------------------------------------------------------------------------

STATION_COLUMNS = [
    "station_id",
    "station_name",
    "station_group",  # cwb / agr / auto
    "stn_type",  # API 用：cwb / agr / auto_C0 / auto_C1
    "county_name",
    "address",
    "altitude_m",
    "longitude",
    "latitude",
    "station_start_date",
    "station_end_date",
]


def stn_type_for(group: str, station_id: str) -> str:
    if group == "auto":
        return "auto_C1" if station_id.startswith("C1") else "auto_C0"
    return group


def fetch_station_list(session: requests.Session) -> dict:
    response = session.get(STATION_LIST_URL, timeout=120)
    response.raise_for_status()
    payload = response.json()
    if payload.get("code") != 200:
        raise RuntimeError(f"station_list 回傳錯誤：{payload.get('message')}")
    return payload


def flatten_station_list(payload: dict) -> list[dict]:
    rows = []
    for group in payload["data"]:
        group_name = group["stationAttribute"]
        for item in group["item"]:
            rows.append(
                {
                    "station_id": item["stationID"],
                    "station_name": item.get("stationName", ""),
                    "station_group": group_name,
                    "stn_type": stn_type_for(group_name, item["stationID"]),
                    "county_name": item.get("countryName", ""),
                    "address": item.get("address", ""),
                    "altitude_m": item.get("altitude"),
                    "longitude": item.get("longitude"),
                    "latitude": item.get("latitude"),
                    "station_start_date": item.get("stationStartDate") or "",
                    "station_end_date": item.get("stationEndDate") or "",
                }
            )
    return rows


def active_between(station: dict, start: date, end: date) -> bool:
    """測站設站期間是否與 [start, end] 重疊。撤站日期空白代表仍在運作。"""
    station_start = station["station_start_date"] or "0000-00-00"
    station_end = station["station_end_date"] or "9999-12-31"
    return station_start <= end.isoformat() and station_end >= start.isoformat()


def write_station_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=STATION_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


# ---------------------------------------------------------------------------
# 逐時雨量
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MonthTask:
    station_id: str
    stn_type: str
    year: int
    month: int

    @property
    def month_start(self) -> datetime:
        return datetime(self.year, self.month, 1)

    @property
    def next_month_start(self) -> datetime:
        if self.month == 12:
            return datetime(self.year + 1, 1, 1)
        return datetime(self.year, self.month + 1, 1)

    @property
    def expected_hours(self) -> int:
        return int((self.next_month_start - self.month_start).total_seconds() // 3600)

    def windows(self) -> list[tuple[datetime, datetime]]:
        """切成兩段，每段 ≤ 16 天，避開 API 約 30 天的上限。"""
        mid = self.month_start + timedelta(days=15)
        return [(self.month_start, mid), (mid, self.next_month_start)]

    def output_path(self, root: Path) -> Path:
        return root / f"{self.year:04d}-{self.month:02d}" / f"{self.station_id}.csv"


def months_between(start: date, end: date) -> Iterable[tuple[int, int]]:
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        yield year, month
        month += 1
        if month == 13:
            year, month = year + 1, 1


def _fmt(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S")


class CodisClient:
    def __init__(
        self,
        min_interval_s: float = 0.15,
        max_retries: int = 5,
        timeout_s: float = 120,
    ) -> None:
        self._local = threading.local()
        self._lock = threading.Lock()
        self._last_request = 0.0
        self.min_interval_s = min_interval_s
        self.max_retries = max_retries
        self.timeout_s = timeout_s

    def _session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers["User-Agent"] = USER_AGENT
            self._local.session = session
        return session

    def _throttle(self) -> None:
        # 全部執行緒共用的最小請求間隔，避免對公部門主機造成壓力。
        with self._lock:
            wait = self._last_request + self.min_interval_s - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()

    def hourly(
        self,
        station_id: str,
        stn_type: str,
        start: datetime,
        end: datetime,
    ) -> list[dict]:
        form = {
            "date": start.strftime("%Y-%m-%dT%H:%M:%S.000+08:00"),
            "type": "report_date",
            "stn_ID": station_id,
            "stn_type": stn_type,
            "more": "",
            "start": _fmt(start),
            "end": _fmt(end),
            "item": "",
        }
        last_error: Exception | None = None
        for attempt in range(self.max_retries):
            self._throttle()
            try:
                response = self._session().post(
                    STATION_DATA_URL, data=form, timeout=self.timeout_s
                )
                response.raise_for_status()
                payload = response.json()
                if payload.get("code") != 200:
                    raise RuntimeError(f"code={payload.get('code')} {payload.get('message')}")
                data = payload.get("data") or []
                return data[0].get("dts", []) if data else []
            except Exception as error:  # noqa: BLE001 - 任何錯誤都重試
                last_error = error
                time.sleep(min(60, 2**attempt) + random.random())
        raise RuntimeError(f"{station_id} {_fmt(start)}~{_fmt(end)} 失敗：{last_error}")


def extract_precip_rows(station_id: str, dts: list[dict]) -> list[dict]:
    rows = []
    for record in dts:
        precip = record.get("Precipitation") or {}
        rows.append(
            {
                "station_id": station_id,
                "obs_time": record.get("DataTime"),
                "precip_mm": precip.get("Accumulation"),
                "precip_flag": precip.get("Accumulationf"),
            }
        )
    return rows


def fetch_month(client: CodisClient, task: MonthTask, root: Path) -> dict:
    out_path = task.output_path(root)
    if out_path.exists():
        return {"status": "skipped", "task": task}

    by_time: dict[str, dict] = {}
    for start, end in task.windows():
        for row in extract_precip_rows(
            task.station_id, client.hourly(task.station_id, task.stn_type, start, end)
        ):
            moment = row["obs_time"]
            if not moment:
                continue
            # 只保留 (月初, 下月初] 的 hour-ending 時間。
            parsed = datetime.fromisoformat(moment[:19])
            if task.month_start < parsed <= task.next_month_start:
                by_time[moment[:19]] = row

    rows = [by_time[key] for key in sorted(by_time)]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(".csv.tmp")
    with tmp_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp_path, out_path)
    return {"status": "ok", "task": task, "rows": len(rows)}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_download(
    tasks: list[MonthTask],
    root: Path,
    workers: int = 4,
    min_interval_s: float = 0.15,
    failure_log: Path | None = None,
) -> dict:
    client = CodisClient(min_interval_s=min_interval_s)
    counts = {"ok": 0, "skipped": 0, "failed": 0, "rows": 0}
    failures = []
    started = time.monotonic()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_month, client, task, root): task for task in tasks}
        for done, future in enumerate(as_completed(futures), start=1):
            task = futures[future]
            try:
                result = future.result()
                counts[result["status"]] += 1
                counts["rows"] += result.get("rows", 0)
            except Exception as error:  # noqa: BLE001
                counts["failed"] += 1
                failures.append(
                    {
                        "station_id": task.station_id,
                        "stn_type": task.stn_type,
                        "year": task.year,
                        "month": task.month,
                        "error": str(error)[:300],
                    }
                )
                log.warning("失敗 %s %04d-%02d：%s", task.station_id, task.year, task.month, error)
            if done % 200 == 0 or done == len(tasks):
                elapsed = time.monotonic() - started
                rate = done / elapsed if elapsed else 0
                eta_min = (len(tasks) - done) / rate / 60 if rate else float("nan")
                log.info(
                    "進度 %d/%d（ok=%d skip=%d fail=%d）%.1f 件/秒，預估剩 %.0f 分鐘",
                    done, len(tasks), counts["ok"], counts["skipped"], counts["failed"], rate, eta_min,
                )

    if failure_log is not None:
        failure_log.parent.mkdir(parents=True, exist_ok=True)
        with failure_log.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(
                handle, fieldnames=["station_id", "stn_type", "year", "month", "error"]
            )
            writer.writeheader()
            writer.writerows(failures)

    counts["elapsed_s"] = round(time.monotonic() - started, 1)
    return counts


def save_json(payload: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

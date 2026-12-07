"""M2 雨量清理規則：特殊值代碼、累積於後、可疑值、分區月份。"""

import csv
from pathlib import Path

import duckdb
import pytest

from src.bigdata.lake.rainfall import build_rainfall_lake, cleaned_rainfall_sql


def write_month(root: Path, month: str, station: str, rows: list[tuple[str, str]]) -> None:
    folder = root / month
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{station}.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["station_id", "obs_time", "precip_mm", "precip_flag"])
        for obs_time, value in rows:
            writer.writerow([station, obs_time, value, ""])


@pytest.fixture()
def raw_dir(tmp_path: Path) -> Path:
    root = tmp_path / "hourly"
    write_month(
        root,
        "2024-01",
        "C0TEST",
        [
            ("2024-01-31T19:00:00", "1.5"),     # ok
            ("2024-01-31T20:00:00", "-9.8"),    # 雨跡
            ("2024-01-31T21:00:00", "-999.6"),  # 累積於後
            ("2024-01-31T22:00:00", "-999.6"),  # 累積於後
            ("2024-01-31T23:00:00", "212.0"),   # 承接前兩小時 → 涵蓋 3 小時（>200 但不算可疑）
            ("2024-01-31T23:59:00", "-999.1"),  # 故障；CODiS 把 1 月最後一小時記成 23:59
        ],
    )
    write_month(
        root,
        "2024-02",
        "C0TEST",
        [
            ("2024-02-01T01:00:00", "-999.7"),  # 不明
            ("2024-02-01T02:00:00", "-9.5"),    # 故障
            ("2024-02-01T03:00:00", ""),        # 空白
            ("2024-02-01T04:00:00", "250.0"),   # 可疑
        ],
    )
    return root


def fetch(con, raw_dir: Path) -> dict:
    sql = cleaned_rainfall_sql((raw_dir / "*" / "*.csv").as_posix())
    rows = con.execute(f"SELECT * FROM ({sql}) ORDER BY obs_time").fetchdf()
    return {str(r.obs_time)[:19].replace(" ", "T"): r for r in rows.itertuples()}


def test_special_codes(raw_dir: Path) -> None:
    rows = fetch(duckdb.connect(), raw_dir)
    assert rows["2024-01-31T19:00:00"].qc_code == "ok"
    assert rows["2024-01-31T19:00:00"].precip_mm == 1.5
    assert rows["2024-01-31T20:00:00"].qc_code == "trace"
    assert rows["2024-01-31T20:00:00"].precip_mm == 0.0
    assert rows["2024-01-31T21:00:00"].qc_code == "accum_later"
    assert rows["2024-02-01T00:00:00"].qc_code == "fault"  # 23:59 → 隔天 00:00
    assert rows["2024-02-01T01:00:00"].qc_code == "unknown"
    assert rows["2024-02-01T02:00:00"].qc_code == "fault"
    assert rows["2024-02-01T03:00:00"].qc_code == "missing"
    for key in ("2024-01-31T21:00:00", "2024-02-01T00:00:00", "2024-02-01T03:00:00"):
        assert rows[key].precip_mm != rows[key].precip_mm  # NaN


def test_accumulated_value_marks_span(raw_dir: Path) -> None:
    rows = fetch(duckdb.connect(), raw_dir)
    receiving = rows["2024-01-31T23:00:00"]
    assert bool(receiving.is_accumulated)
    assert receiving.accum_hours == 3
    assert not bool(rows["2024-01-31T19:00:00"].is_accumulated)
    assert rows["2024-01-31T19:00:00"].accum_hours == 1


def test_suspicious_flag(raw_dir: Path) -> None:
    rows = fetch(duckdb.connect(), raw_dir)
    assert bool(rows["2024-02-01T04:00:00"].is_suspicious)
    assert not bool(rows["2024-01-31T23:00:00"].is_suspicious)


def test_partition_uses_hour_start(raw_dir: Path, tmp_path: Path) -> None:
    con = duckdb.connect()
    lake = tmp_path / "lake"
    summary = build_rainfall_lake(con, raw_dir, lake)
    assert summary["n_rows"] == 10
    jan = con.execute(
        f"SELECT COUNT(*) FROM read_parquet('{lake.as_posix()}/year=2024/month=1/*.parquet')"
    ).fetchone()[0]
    feb = con.execute(
        f"SELECT COUNT(*) FROM read_parquet('{lake.as_posix()}/year=2024/month=2/*.parquet')"
    ).fetchone()[0]
    # 2024-02-01 00:00（hour-ending）是 1 月最後一小時
    assert (jan, feb) == (6, 4)


def test_hour_start_column(raw_dir: Path) -> None:
    rows = fetch(duckdb.connect(), raw_dir)
    assert str(rows["2024-02-01T00:00:00"].hour_start)[:19] == "2024-01-31 23:00:00"
    assert not any(key.endswith("23:59:00") for key in rows)

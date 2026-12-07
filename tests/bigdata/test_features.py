"""M4：特徵表的 rolling、事件旗標、洩漏檢查。"""

from __future__ import annotations

from datetime import datetime, timedelta

import duckdb
import pandas as pd
import pytest

from src.bigdata.features import rule_score, village_hour, village_year


def _write(df: pd.DataFrame, path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)


@pytest.fixture()
def tiny_lake(tmp_path):
    lake = tmp_path / "lake"
    # 兩個村里，2024-09-30 20:00 到 2024-10-01 06:00 每小時 1 mm（跨月）；V2 缺 2024-10-01 02:00
    rows = []
    start = datetime(2024, 9, 30, 20)
    for v in ("V1", "V2"):
        for h in range(11):
            t = start + timedelta(hours=h)
            if v == "V2" and t == datetime(2024, 10, 1, 2):
                continue
            rows.append({"village_id": v, "obs_time": t, "rain_mm": 1.0,
                         "n_stations_used": 5, "nearest_station_km": 2.0})
    frame = pd.DataFrame(rows)
    hour_start = frame["obs_time"] - pd.Timedelta(hours=1)
    for (y, m), part in frame.groupby([hour_start.dt.year, hour_start.dt.month]):
        _write(part, lake / "village_rain_hourly" / f"year={y}" / f"month={m}" / "data.parquet")
    _write(pd.DataFrame([{
        "event_id": "TY1", "event_name": "測試颱風", "event_type": "typhoon",
        "start": datetime(2024, 10, 1, 0, 30), "end": datetime(2024, 10, 1, 1, 30),
    }, {
        "event_id": "EQ1", "event_name": "測試地震", "event_type": "earthquake",
        "start": datetime(2024, 9, 1), "end": datetime(2024, 12, 1),
    }]), lake / "events" / "events.parquet")
    return lake


def test_village_hour_rolling_crosses_month_boundary(tiny_lake):
    con = duckdb.connect()
    village_hour.build_village_hour(con, tiny_lake, [(2024, 10)], log=lambda s: None)
    out = con.execute(
        f"SELECT * FROM read_parquet('{tiny_lake.as_posix()}/village_hour/**/*.parquet') "
        "ORDER BY village_id, obs_time"
    ).df()
    # 10 月分區只有 obs_time > 10/01 00:00 的列
    assert out["obs_time"].min() > datetime(2024, 10, 1)
    v1 = out[out.village_id == "V1"].set_index("obs_time")
    # 10/01 01:00 的 6h 視窗包含 9/30 20:00–10/01 01:00 共 6 小時（前一個月的資料也要算進來）
    assert v1.loc[datetime(2024, 10, 1, 1), "rain_6h"] == pytest.approx(6.0)
    assert v1.loc[datetime(2024, 10, 1, 1), "rain_24h"] == pytest.approx(6.0)
    # V2 缺 02:00：RANGE 視窗以時間計，04:00 的 3h 視窗只有 03:00、04:00 兩筆
    v2 = out[out.village_id == "V2"].set_index("obs_time")
    assert v2.loc[datetime(2024, 10, 1, 4), "rain_3h"] == pytest.approx(2.0)


def test_village_hour_event_flag_typhoon_only_with_tail(tiny_lake):
    con = duckdb.connect()
    village_hour.build_village_hour(con, tiny_lake, [(2024, 10)], log=lambda s: None)
    flags = con.execute(
        f"SELECT obs_time, event_id FROM read_parquet('{tiny_lake.as_posix()}/village_hour/**/*.parquet') "
        "WHERE village_id = 'V1' ORDER BY obs_time"
    ).df().set_index("obs_time")["event_id"]
    # 警報 00:30–01:30，加 24 小時尾巴 → 01:00 之後都屬 TY1；地震不標
    assert flags.loc[datetime(2024, 10, 1, 1)] == "TY1"
    assert flags.loc[datetime(2024, 10, 1, 6)] == "TY1"
    assert set(flags.dropna()) == {"TY1"}


def test_model_features_exclude_labels_and_same_year_reports():
    features = set(village_year.MODEL_FEATURES)
    assert not features & set(village_year.LABELS)
    assert not features & set(village_year.LEAKY_COLUMNS)
    assert not any("report" in f or "points" in f or "silent" in f for f in features)


def test_rule_score_reuses_competition_formula():
    static = pd.DataFrame({
        "village_id": ["A", "B"],
        "flood_weighted_ratio": [0.5, 0.0],
        "debris_area_ratio": [0.0, 0.1],
        "elderly_ratio": [0.3, 0.1],
    })
    events = pd.DataFrame({
        "village_id": ["A", "B"],
        "event_max_1h": [80.0, 0.0],
        "event_max_24h": [400.0, 0.0],
        "event_mean_nearest_km": [20.0, 0.0],
        "reports_per_village": [0.0, 5.0],
    })
    scored = rule_score.score_rule(rule_score.rule_inputs(events, rule_score.static_risk(static)))
    a, b = scored.set_index("village_id").loc["A"], scored.set_index("village_id").loc["B"]
    # A：靜態 0.75×0.6 + 0.25×1 = 0.70；證據 0.55×0.70 + 0.20 + 0.25 = 0.835；缺口 1；無通報 → 沉默 1
    assert a["silent_risk_score"] == pytest.approx(0.835)
    # B：通報 5 件 → 沉默因子 0.3
    assert b["silence_factor"] == pytest.approx(0.3)

"""M3-2 IDW：用手算的座標與權重驗證。"""

import duckdb
import pytest

from src.bigdata.spatial.idw import candidates_sql, idw_sql


@pytest.fixture()
def con():
    con = duckdb.connect()
    # 村里 V1 在原點；V2 在 100 km 外（30 km 內沒有測站）
    con.execute("CREATE TABLE villages AS SELECT * FROM (VALUES ('V1', 0.0, 0.0), ('V2', 100000.0, 0.0)) t(village_id, x, y)")
    # 測站距 V1：A 1 km、B 2 km、C 4 km、D 40 km（超出半徑）
    con.execute(
        """CREATE TABLE stations AS SELECT * FROM (VALUES
            ('A', 1000.0, 0.0), ('B', 0.0, 2000.0), ('C', -4000.0, 0.0), ('D', 40000.0, 0.0)
        ) t(station_id, x, y)"""
    )
    con.execute(f"CREATE TABLE candidates AS {candidates_sql('villages', 'stations', 30.0, 15)}")
    return con


def run_idw(con, rows, k=5):
    con.execute("DROP TABLE IF EXISTS rain")
    con.execute("CREATE TABLE rain (station_id VARCHAR, obs_time TIMESTAMP, precip_mm DOUBLE)")
    con.executemany("INSERT INTO rain VALUES (?, ?, ?)", rows)
    return {
        (r[0], str(r[1])): r[2:]
        for r in con.execute(f"SELECT * FROM ({idw_sql('candidates', 'rain', k=k)})").fetchall()
    }


def test_candidates_respect_radius(con):
    rows = con.execute("SELECT village_id, station_id, dist_km FROM candidates ORDER BY village_id, rank").fetchall()
    assert [(v, s) for v, s, _ in rows] == [("V1", "A"), ("V1", "B"), ("V1", "C")]
    assert [d for *_, d in rows] == [1.0, 2.0, 4.0]


def test_idw_weights_by_inverse_square_distance(con):
    t = "2024-10-01 01:00:00"
    out = run_idw(con, [("A", t, 10.0), ("B", t, 20.0), ("C", t, 40.0), ("D", t, 999.0)])
    # w = 1, 1/4, 1/16 → (10 + 5 + 2.5) / (1.3125) = 13.333…
    rain, n, nearest = out[("V1", t)]
    assert rain == pytest.approx(13.33, abs=0.01)
    assert n == 3
    assert nearest == pytest.approx(1.0)
    assert ("V2", t) not in out  # 30 km 內沒有測站 → 不輸出


def test_only_stations_with_data_that_hour(con):
    t = "2024-10-01 02:00:00"
    # A 這小時故障（沒有列）→ 最近有資料的是 B（2 km）
    out = run_idw(con, [("B", t, 8.0), ("C", t, 0.0)])
    rain, n, nearest = out[("V1", t)]
    # w = 1/4, 1/16 → (2 + 0) / 0.3125 = 6.4
    assert rain == pytest.approx(6.4, abs=0.01)
    assert n == 2
    assert nearest == pytest.approx(2.0)


def test_k_limits_station_count(con):
    t = "2024-10-01 03:00:00"
    out = run_idw(con, [("A", t, 10.0), ("B", t, 20.0), ("C", t, 40.0)], k=2)
    rain, n, _ = out[("V1", t)]
    # 只用 A、B：(10 + 5) / 1.25 = 12
    assert n == 2
    assert rain == pytest.approx(12.0, abs=0.01)

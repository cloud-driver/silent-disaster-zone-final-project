"""M9-2：點落面的邊界案例（src/bigdata/spatial/assign.point_in_village_sql）。

兩個相鄰的正方形村里 A=[0,10]×[0,10]、B=[10,20]×[0,10]，共用 x=10 的邊。
"""

import duckdb
import pytest

from src.bigdata.spatial.assign import point_in_village_sql


@pytest.fixture()
def con():
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")
    con.execute(
        """
        CREATE TABLE villages AS
        SELECT * FROM (VALUES
            ('V_A', 'T1', ST_GeomFromText('POLYGON((0 0, 10 0, 10 10, 0 10, 0 0))')),
            ('V_B', 'T1', ST_GeomFromText('POLYGON((10 0, 20 0, 20 10, 10 10, 10 0))'))
        ) t(village_id, town_code, geometry)
        """
    )
    return con


def assign(con, points):
    values = ", ".join(f"({i}, ST_Point({x}, {y}))" for i, (x, y) in enumerate(points))
    con.execute(f"CREATE OR REPLACE TABLE pts AS SELECT * FROM (VALUES {values}) t(fid, geom)")
    rows = con.execute(f"{point_in_village_sql('pts', 'villages', 'fid')} ORDER BY fid").fetchall()
    return [village for _, village, _ in rows]


def test_interior_points(con):
    assert assign(con, [(5, 5), (15, 5)]) == ["V_A", "V_B"]


def test_point_on_shared_edge_is_kept_once(con):
    # ST_Contains 對兩邊都是 false；改寫後仍保留，且只對到一個村里（id 較小者）
    assert assign(con, [(10, 5)]) == ["V_A"]


def test_shared_vertex_and_outer_edge(con):
    assert assign(con, [(10, 10), (0, 5), (20, 0)]) == ["V_A", "V_A", "V_B"]


def test_point_outside_all_villages_is_null(con):
    assert assign(con, [(30, 5), (5, -0.001)]) == [None, None]


def test_each_point_returned_exactly_once(con):
    points = [(10, y) for y in range(0, 11)] + [(x, 5) for x in range(0, 21)]
    result = assign(con, points)
    assert len(result) == len(points)
    assert all(v in {"V_A", "V_B"} for v in result)

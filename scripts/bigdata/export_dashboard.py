"""M8-3：由 DuckDB 預先輸出儀表板資料與 API 用的模型分數。

輸出
- dashboard/data.js：花蓮重播資料（window.DASHBOARD_DATA = {...}），可直接用 file:// 開 index.html
- sample_outputs/bigdata_model_scores.json：2024 年各村里的 LightGBM 與 silent_risk_v2 分數，給 API 的 scoring_mode 用

用法：.venv/bin/python scripts/bigdata/export_dashboard.py
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.bigdata import config, plotting, warehouse  # noqa: E402
from src.bigdata.evaluation import metrics  # noqa: E402

COUNTY = "花蓮縣"
YEAR = 2024
EVENTS = ["TY202418", "TY202421"]
SCALE = 100.0  # TWD97 公尺 → SVG 單位（100 m）
SIMPLIFY_M = 40.0
DASHBOARD_JS = config.DASHBOARD_DIR / "data.js"
MODEL_SCORES_JSON = config.SAMPLE_OUTPUTS_DIR / "bigdata_model_scores.json"
TABLES = config.TABLES_DIR
MODEL_VERSION = {"lgbm_v1": "lgbm_v1-2026.12", "silent_v2": "silent_v2-2026.12"}


class Projector:
    def __init__(self, bounds):
        self.minx, self.miny, self.maxx, self.maxy = bounds

    def xy(self, x: float, y: float) -> tuple[float, float]:
        return round((x - self.minx) / SCALE, 1), round((self.maxy - y) / SCALE, 1)

    def path(self, geom) -> str:
        polys = getattr(geom, "geoms", [geom])
        parts = []
        for poly in polys:
            for ring in [poly.exterior, *poly.interiors]:
                coords = [self.xy(x, y) for x, y in ring.coords]
                if len(coords) < 4:
                    continue
                parts.append("M" + "L".join(f"{x:g} {y:g}" for x, y in coords) + "Z")
        return "".join(parts)


def rank_list(frame: pd.DataFrame, col: str, n: int = 20) -> list[str]:
    order = metrics.rank_order(frame[col].to_numpy(), frame["village_id"].to_numpy())
    return frame["village_id"].iloc[order[:n]].tolist()


def main() -> None:
    for folder in (TABLES, MODEL_SCORES_JSON.parent):
        folder.mkdir(parents=True, exist_ok=True)
    con = warehouse.connect(read_only=True)
    villages = plotting.village_geoms(con, config.LAKE_DIR, county=COUNTY)
    towns = plotting.town_geoms(con, config.LAKE_DIR, county=COUNTY)
    proj = Projector(villages.total_bounds)
    width = round((proj.maxx - proj.minx) / SCALE, 1)
    height = round((proj.maxy - proj.miny) / SCALE, 1)

    scored = con.execute(
        f"SELECT * FROM village_year_scored WHERE year = {YEAR} AND county_name = '{COUNTY}'"
    ).df()
    static = con.execute(f"SELECT * FROM village_static WHERE county_name = '{COUNTY}'").df().set_index("village_id")
    village_rows = []
    for _, v in villages.iterrows():
        s = scored[scored["village_id"] == v["village_id"]]
        cx, cy = proj.xy(*v.geometry.representative_point().coords[0])
        village_rows.append({
            "id": v["village_id"], "town": v["town_name"], "name": v["village_name"] if isinstance(v["village_name"], str) and v["village_name"] else "（未編定）",
            "town_code": v["town_code"],
            "path": proj.path(v.geometry.simplify(SIMPLIFY_M, preserve_topology=True)),
            "cx": cx, "cy": cy,
            "pop": int(static.loc[v["village_id"], "population_total"]) if v["village_id"] in static.index
            and pd.notna(static.loc[v["village_id"], "population_total"]) else None,
            "flood_indep": bool(s["flooded_indep"].iloc[0]) if len(s) else False,
            "flood_all": bool(s["flooded_all"].iloc[0]) if len(s) else False,
            "lgbm_indep": round(float(s["lgbm_flooded_indep"].iloc[0]), 4) if len(s) else None,
            "lgbm_all": round(float(s["lgbm_flooded_all"].iloc[0]), 4) if len(s) else None,
            "rule_year": round(float(s["score_rule"].iloc[0]), 4) if len(s) else None,
            "v2_year": round(float(s["score_v2"].iloc[0]), 4) if len(s) else None,
        })
    town_rows = [{"code": t["town_code"], "name": t["town_name"],
                  "path": proj.path(t.geometry.simplify(SIMPLIFY_M, preserve_topology=True)),
                  "cx": proj.xy(*t.geometry.representative_point().coords[0])[0],
                  "cy": proj.xy(*t.geometry.representative_point().coords[0])[1]}
                 for _, t in towns.iterrows()]

    stations = con.execute(
        f"""SELECT station_id, station_name, x_twd97, y_twd97 FROM stations
            WHERE county_name = '{COUNTY}'"""
    ).df()
    events_meta = con.execute(
        f"SELECT * FROM events WHERE event_id IN ({', '.join(repr(e) for e in EVENTS)}) ORDER BY start"
    ).df()
    ids = [v["id"] for v in village_rows]
    events_out = []
    for _, ev in events_meta.iterrows():
        hours = con.execute(
            f"""SELECT village_id, obs_time, rain_mm FROM village_hour
                WHERE event_id = '{ev['event_id']}' AND village_id IN ({', '.join(repr(i) for i in ids)})"""
        ).df()
        times = sorted(hours["obs_time"].unique())
        grid = hours.pivot_table(index="village_id", columns="obs_time", values="rain_mm").reindex(index=ids,
                                                                                                    columns=times)
        rain = {vid: [None if pd.isna(x) else round(float(x), 1) for x in row] for vid, row in
                zip(grid.index, grid.to_numpy())}
        avail = con.execute(
            f"""SELECT station_id, obs_time FROM rainfall_hourly
                WHERE obs_time IN (SELECT DISTINCT obs_time FROM village_hour WHERE event_id = '{ev['event_id']}')
                  AND precip_mm IS NOT NULL
                  AND station_id IN ({', '.join(repr(s) for s in stations['station_id'])})"""
        ).df()
        time_index = {pd.Timestamp(t): i for i, t in enumerate(times)}
        station_avail = {}
        for sid, part in avail.groupby("station_id"):
            bits = ["0"] * len(times)
            for t in part["obs_time"]:
                i = time_index.get(pd.Timestamp(t))
                if i is not None:
                    bits[i] = "1"
            station_avail[sid] = "".join(bits)
        towns_ev = con.execute(
            f"""SELECT town_code, n_reports, expected_reports, silence_p, is_silent
                FROM township_event_scored WHERE event_id = '{ev['event_id']}' AND county_name = '{COUNTY}'"""
        ).df()
        rule_ev = con.execute(
            f"""SELECT village_id, silent_risk_score, silent_risk_v2 FROM village_event_score
                WHERE event_id = '{ev['event_id']}' AND village_id LIKE '10015%'"""
        ).df()
        events_out.append({
            "id": ev["event_id"], "name": ev["event_name"], "name_en": ev["event_name_en"],
            "start": str(ev["start"]), "end": str(ev["end"]),
            "times": [pd.Timestamp(t).strftime("%m/%d %H:%M") for t in times],
            "rain": rain,
            "station_avail": station_avail,
            "towns": {r.town_code: {"n_reports": int(r.n_reports), "expected": round(float(r.expected_reports), 1),
                                    "silence_p": round(float(r.silence_p), 3), "is_silent": bool(r.is_silent)}
                      for r in towns_ev.itertuples()},
            "rule_scores": {r.village_id: round(float(r.silent_risk_score), 4) for r in rule_ev.itertuples()},
            "v2_scores": {r.village_id: round(float(r.silent_risk_v2), 4) for r in rule_ev.itertuples()},
            "rule_top20": rank_list(rule_ev, "silent_risk_score"),
            "v2_top20": rank_list(rule_ev, "silent_risk_v2"),
        })

    points = con.execute(
        f"""SELECT f.x_twd97, f.y_twd97, f.source, f.independent_of_emic, f.village_id
            FROM flood_points_village f JOIN village_static v USING (village_id)
            WHERE v.county_name = '{COUNTY}' AND f.coord_usable AND f.year = {YEAR}"""
    ).df()
    point_rows = [{"x": proj.xy(r.x_twd97, r.y_twd97)[0], "y": proj.xy(r.x_twd97, r.y_twd97)[1],
                   "source": r.source, "indep": bool(r.independent_of_emic), "village": r.village_id}
                  for r in points.itertuples()]
    station_rows = [{"id": r.station_id, "name": r.station_name, "x": proj.xy(r.x_twd97, r.y_twd97)[0],
                     "y": proj.xy(r.x_twd97, r.y_twd97)[1]} for r in stations.itertuples()]

    summary = pd.read_csv(TABLES / "m6_results_summary.csv")
    # M3-5 基準測試不在 run_all 管線內（要另跑 benchmarks/），沒有就留空表
    bench_path = TABLES / "m3_geojoin_benchmark.csv"
    bench = []
    if bench_path.exists():
        benchmark = pd.read_csv(bench_path)
        bench = (benchmark.groupby(["method", "n_points"], as_index=False)[["join_s", "total_s", "peak_mb"]]
                 .median().round(3).to_dict(orient="records"))
    lgbm_frame = scored.dropna(subset=["lgbm_flooded_indep"])
    data = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "county": COUNTY, "year": YEAR, "width": width, "height": height,
        "villages": village_rows, "towns": town_rows, "stations": station_rows,
        "flood_points": point_rows, "events": events_out,
        "annual_top20": {
            "lgbm_indep": rank_list(lgbm_frame, "lgbm_flooded_indep"),
            "lgbm_all": rank_list(lgbm_frame, "lgbm_flooded_all"),
            "rule": rank_list(lgbm_frame, "score_rule"),
            "v2": rank_list(lgbm_frame, "score_v2"),
        },
        "national_summary": summary.round(4).to_dict(orient="records"),
        "benchmark": bench,
    }
    DASHBOARD_JS.parent.mkdir(parents=True, exist_ok=True)
    DASHBOARD_JS.write_text(
        "// 由 scripts/bigdata/export_dashboard.py 產生，請勿手動修改\nwindow.DASHBOARD_DATA = "
        + json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + ";\n",
        encoding="utf-8",
    )
    print(f"→ {DASHBOARD_JS}（{DASHBOARD_JS.stat().st_size / 1e6:.2f} MB）")

    # ---- API 用的模型分數（全臺 2024）
    all_scored = con.execute(f"SELECT * FROM village_year_scored WHERE year = {YEAR}").df()
    all_scored["lgbm_v1_percentile"] = all_scored["lgbm_flooded_indep"].rank(pct=True)
    indep = summary[(summary["label"] == "flooded_indep") & (summary["scope"] == "全臺")].set_index("method")
    validation = {
        mode: {k: round(float(indep.loc[name, k]), 4) for k in ["pr_auc", "recall@1%", "recall@5%", "precision@50",
                                                                "base_rate"]}
        for mode, name in [("rule_based_mvp", "規則公式（比賽版）"), ("lgbm_v1", "LightGBM"),
                           ("silent_v2", "silent_risk_v2（規則＋NB 沉默）")]
    }
    model_scores = {
        "generated_at": data["generated_at"],
        "year": YEAR,
        "model_versions": MODEL_VERSION,
        "validation": {
            "scheme": "leave-one-year-out 2022–2024, label = flooded_indep（非 EMIC 淹水災點）",
            "metrics": validation,
        },
        "notes": {
            "lgbm_v1": "LightGBM 以村里×年雨量、觀測缺口、靜態暴露預測當年是否有非 EMIC 淹水災點；"
                       "分數為留一年樣本外預測，只能排序、不能當機率（未校準）。",
            "silent_v2": "比賽版規則公式，但沉默因子改為 NB 預期通報模型的樣本外沉默機率；年度取各場颱風最大值。",
        },
        "scores": {
            r.village_id: {"lgbm_v1": round(float(r.lgbm_flooded_indep), 5),
                           "lgbm_v1_percentile": round(float(r.lgbm_v1_percentile), 4),
                           "silent_v2": round(float(r.score_v2), 5)}
            for r in all_scored.itertuples()
        },
    }
    MODEL_SCORES_JSON.write_text(json.dumps(model_scores, ensure_ascii=False, separators=(",", ":")),
                                 encoding="utf-8")
    print(f"→ {MODEL_SCORES_JSON}（{MODEL_SCORES_JSON.stat().st_size / 1e6:.2f} MB，{len(all_scored):,} 村里）")
    con.close()


if __name__ == "__main__":
    main()

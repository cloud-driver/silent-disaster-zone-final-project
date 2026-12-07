"""M3-5：同一個點落面（淹水災點 × 村里），比較 geopandas 與 DuckDB spatial 的時間與記憶體。

任務：讀 Parquet → 每個點找出所在村里（point-in-polygon）→ 每村里點數。
資料量：原始 8,646 點（1×），以及複製並加 500 m 高斯抖動的 10×、100×、1000×。
每次量測在獨立子行程中執行，用 ru_maxrss 量峰值記憶體，避免互相干擾。

用法：
    .venv/bin/python benchmarks/geojoin_pandas_vs_duckdb.py                 # 預設 1 10 100 1000，各 3 次
    .venv/bin/python benchmarks/geojoin_pandas_vs_duckdb.py --scales 1 10 --repeats 1

輸出：reports/tables/m3_geojoin_benchmark.csv、reports/figures/m3_geojoin_benchmark.png
"""

from __future__ import annotations

import argparse
import json
import resource
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.bigdata import config  # noqa: E402

BENCH_DIR = config.DATA_DIR / "benchmark"
VILLAGES = config.LAKE_DIR / "villages" / "villages.parquet"
POINTS_SOURCE = config.LAKE_DIR / "flood_points_village" / "flood_points_village.parquet"
TABLE_PATH = PROJECT_ROOT / "reports" / "tables" / "m3_geojoin_benchmark.csv"
FIG_PATH = PROJECT_ROOT / "reports" / "figures" / "m3_geojoin_benchmark.png"

METHODS = ["geopandas", "duckdb"]


def points_path(scale: int) -> Path:
    return BENCH_DIR / f"flood_points_x{scale}.parquet"


def prepare_points(scale: int) -> int:
    import numpy as np
    import pandas as pd

    path = points_path(scale)
    if path.exists():
        return len(pd.read_parquet(path, columns=["x"]))
    base = pd.read_parquet(POINTS_SOURCE, columns=["x_twd97", "y_twd97", "coord_usable"])
    base = base[base["coord_usable"]].rename(columns={"x_twd97": "x", "y_twd97": "y"})[["x", "y"]]
    rng = np.random.default_rng(scale)
    frames = [base]
    for _ in range(scale - 1):
        jitter = rng.normal(0, 500, size=(len(base), 2))
        frames.append(base + jitter)
    points = pd.concat(frames, ignore_index=True)
    BENCH_DIR.mkdir(parents=True, exist_ok=True)
    points.to_parquet(path, index=False)
    return len(points)


# --------------------------------------------------------------------------- workers


def run_geopandas(path: Path) -> dict:
    import geopandas as gpd
    import pandas as pd

    t0 = time.perf_counter()
    villages = gpd.read_parquet(VILLAGES, columns=["village_id", "geometry"])
    frame = pd.read_parquet(path)
    points = gpd.GeoDataFrame(frame, geometry=gpd.points_from_xy(frame["x"], frame["y"]), crs=villages.crs)
    t1 = time.perf_counter()
    joined = gpd.sjoin(points, villages, how="inner", predicate="within")
    counts = joined.groupby("village_id").size()
    t2 = time.perf_counter()
    return {"load_s": t1 - t0, "join_s": t2 - t1, "matched": int(counts.sum()), "villages": int(len(counts))}


def run_duckdb(path: Path) -> dict:
    import duckdb

    t0 = time.perf_counter()
    con = duckdb.connect()
    con.execute("LOAD spatial").fetchall()
    con.execute(
        f"CREATE TABLE villages AS SELECT village_id, geometry FROM read_parquet('{VILLAGES.as_posix()}')"
    ).fetchall()
    con.execute(
        f"CREATE TABLE points AS SELECT ST_Point(x, y) AS geom FROM read_parquet('{path.as_posix()}')"
    ).fetchall()
    t1 = time.perf_counter()
    matched, villages = con.execute(
        """
        SELECT SUM(n), COUNT(*) FROM (
            SELECT v.village_id, COUNT(*) AS n
            FROM points p JOIN villages v ON ST_Contains(v.geometry, p.geom)
            GROUP BY v.village_id
        )
        """
    ).fetchall()[0]
    t2 = time.perf_counter()
    return {"load_s": t1 - t0, "join_s": t2 - t1, "matched": int(matched), "villages": int(villages)}


def worker(method: str, scale: int) -> None:
    started = time.perf_counter()
    result = (run_geopandas if method == "geopandas" else run_duckdb)(points_path(scale))
    result["total_s"] = time.perf_counter() - started
    # macOS 的 ru_maxrss 單位是 bytes，Linux 是 KB
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result["peak_mb"] = rss / 1e6 if sys.platform == "darwin" else rss / 1e3
    print(json.dumps(result))


# --------------------------------------------------------------------------- driver


def plot(frame) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    for name in ("PingFang TC", "Heiti TC", "Noto Sans CJK TC"):
        if any(font.name == name for font in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = name
            break
    colors = {"geopandas": "#257de0", "duckdb": "#f47230"}  # 參考色盤第 1、2 色
    labels = {"geopandas": "geopandas sjoin", "duckdb": "DuckDB spatial"}
    summary = frame.groupby(["method", "n_points"], as_index=False)[["join_s", "total_s", "peak_mb"]].median()

    fig, axes = plt.subplots(1, 3, figsize=(13, 3.8), dpi=150)
    for ax, column, title in [
        (axes[0], "join_s", "只算空間 join（秒）"),
        (axes[1], "total_s", "端到端：讀檔＋join（秒）"),
        (axes[2], "peak_mb", "峰值記憶體（MB）"),
    ]:
        for method in METHODS:
            part = summary[summary["method"] == method]
            ax.plot(part["n_points"], part[column], color=colors[method], lw=2, marker="o", ms=6,
                    markeredgecolor="white", markeredgewidth=1.5, label=labels[method])
            last = part.iloc[-1]
            ax.annotate(f"{last[column]:,.0f}" if column == "peak_mb" else f"{last[column]:,.2f}",
                        (last["n_points"], last[column]), xytext=(6, 5 if method == "geopandas" else -5),
                        textcoords="offset points",
                        va="center", fontsize=8, color="#191919")
        ax.set_xscale("log")
        if column != "peak_mb":
            ax.set_yscale("log")
        ax.set_title(title, loc="left", fontsize=10, color="#191919")
        ax.set_xlabel("點數（log）", fontsize=8, color="#666666")
        ax.grid(color="#e6e6e6", lw=0.8)
        ax.tick_params(colors="#666666", labelsize=8, length=0)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color("#e6e6e6")
    axes[0].legend(frameon=False, fontsize=8, loc="upper left")
    fig.suptitle("淹水災點 × 7,975 村里 點落面：geopandas vs DuckDB（各 3 次取中位數）", x=0.01, ha="left", fontsize=12)
    fig.tight_layout()
    FIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIG_PATH, facecolor="white")
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scales", type=int, nargs="*", default=[1, 10, 100, 1000])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--plot-only", action="store_true", help="只用既有結果重畫圖")
    parser.add_argument("--worker", nargs=2, metavar=("METHOD", "SCALE"), help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.worker:
        worker(args.worker[0], int(args.worker[1]))
        return
    if args.plot_only:
        import pandas as pd

        plot(pd.read_csv(TABLE_PATH))
        print(f"→ {FIG_PATH}")
        return

    import pandas as pd

    rows = []
    for scale in args.scales:
        n_points = prepare_points(scale)
        for repeat in range(args.repeats):
            for method in METHODS:
                proc = subprocess.run(
                    [sys.executable, __file__, "--worker", method, str(scale)],
                    capture_output=True, text=True, check=True,
                )
                result = json.loads(proc.stdout.strip().splitlines()[-1])
                rows.append({"method": method, "scale": scale, "n_points": n_points, "repeat": repeat, **result})
                print(f"x{scale:<5} {method:9s} join {result['join_s']:7.3f}s  total {result['total_s']:7.3f}s  "
                      f"peak {result['peak_mb']:7.0f} MB  matched {result['matched']:,}")

    frame = pd.DataFrame(rows)
    # 兩種方法的對應結果必須一致
    check = frame.groupby(["scale", "method"])["matched"].first().unstack()
    if not (check["geopandas"] == check["duckdb"]).all():
        raise RuntimeError(f"兩種方法結果不一致：\n{check}")
    TABLE_PATH.parent.mkdir(parents=True, exist_ok=True)
    frame.round(4).to_csv(TABLE_PATH, index=False)
    plot(frame)
    print(f"→ {TABLE_PATH}\n→ {FIG_PATH}")


if __name__ == "__main__":
    main()

"""報告圖共用樣式（dataviz 參考色盤）與地圖幾何。"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e7e7e7"
BASELINE = "#c2c2c2"
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
BLUE_RAMP = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
SEQ_BLUE = LinearSegmentedColormap.from_list("seq_blue", BLUE_RAMP)
ORANGE_RAMP = ["#fde3d3", "#f9b48d", "#f47230", "#c85414", "#8f3a0b"]
SEQ_ORANGE = LinearSegmentedColormap.from_list("seq_orange", ORANGE_RAMP)
DIVERGING = LinearSegmentedColormap.from_list(
    "div_blue_red", ["#1757ac", "#84b9f3", "#efefef", "#f39a9a", "#c42f30"]
)


def use_style() -> None:
    for name in ("PingFang TC", "Heiti TC", "Noto Sans CJK TC"):
        if any(font.name == name for font in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = name
            break
    plt.rcParams.update({
        "axes.edgecolor": GRID,
        "axes.labelcolor": TEXT_2,
        "axes.titlecolor": TEXT,
        "axes.titlesize": 10,
        "axes.titlelocation": "left",
        "axes.labelsize": 8,
        "xtick.color": TEXT_2,
        "ytick.color": TEXT_2,
        "xtick.labelsize": 8,
        "ytick.labelsize": 8,
        "xtick.major.size": 0,
        "ytick.major.size": 0,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "grid.color": GRID,
        "grid.linewidth": 0.8,
        "legend.frameon": False,
        "legend.fontsize": 8,
        "figure.facecolor": "white",
        "savefig.facecolor": "white",
        "figure.dpi": 150,
    })


def save(fig, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return path


def town_geoms(con, lake_dir: Path, county: str | None = None):
    """鄉鎮界（由村里 union），回傳 EPSG:3826 GeoDataFrame。"""
    import geopandas as gpd
    from shapely import wkb

    where = f"WHERE county_name = '{county}'" if county else ""
    frame = con.execute(
        f"""
        SELECT town_code, any_value(county_name) AS county_name, any_value(town_name) AS town_name,
               ST_AsWKB(ST_Union_Agg(geometry)) AS wkb
        FROM read_parquet('{(lake_dir / 'villages').as_posix()}/*.parquet')
        {where}
        GROUP BY town_code
        """
    ).df()
    geometry = [wkb.loads(bytes(b)) for b in frame.pop("wkb")]
    return gpd.GeoDataFrame(frame, geometry=geometry, crs="EPSG:3826")


def village_geoms(con, lake_dir: Path, county: str | None = None):
    import geopandas as gpd
    from shapely import wkb

    where = f"WHERE county_name = '{county}'" if county else ""
    frame = con.execute(
        f"""
        SELECT village_id, town_code, county_name, town_name, village_name, note,
               ST_AsWKB(geometry) AS wkb
        FROM read_parquet('{(lake_dir / 'villages').as_posix()}/*.parquet') {where}
        """
    ).df()
    geometry = [wkb.loads(bytes(b)) for b in frame.pop("wkb")]
    return gpd.GeoDataFrame(frame, geometry=geometry, crs="EPSG:3826")

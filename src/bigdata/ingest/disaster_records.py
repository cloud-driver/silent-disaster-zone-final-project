"""整理消防署災情案件（111–113 年）與國科會近 5 年淹水災點。

這裡只做「讀進來、統一欄位、清掉明顯錯誤」，不做空間對應（那是 M3）。
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

# ---------------------------------------------------------------------------
# 災情案件
# ---------------------------------------------------------------------------

DISASTER_CASE_COLUMNS = {
    "序號": "source_seq",
    "災害名稱": "event_name",
    "發生時間": "occurred_at",
    "縣市": "county_name",
    "鄉鎮市區": "town_name",
    "災情類別": "category",
}


def normalize_place_name(name: str) -> str:
    """統一「台／臺」，去掉空白。"""
    if not isinstance(name, str):
        return name
    return name.strip().replace("台", "臺")


def load_disaster_cases(raw_dir: Path) -> pd.DataFrame:
    frames = []
    for path in sorted(raw_dir.glob("disaster_cases_*.csv")):
        roc_year = int(path.stem.rsplit("_", 1)[-1])
        frame = pd.read_csv(path, encoding="utf-8-sig", dtype=str)
        missing = set(DISASTER_CASE_COLUMNS) - set(frame.columns)
        if missing:
            raise ValueError(f"{path.name} 缺欄位：{missing}")
        frame = frame.rename(columns=DISASTER_CASE_COLUMNS)[list(DISASTER_CASE_COLUMNS.values())]
        frame["source_file_roc_year"] = roc_year
        frames.append(frame)

    cases = pd.concat(frames, ignore_index=True)
    cases["occurred_at"] = pd.to_datetime(cases["occurred_at"], format="%Y/%m/%d %H:%M")
    for column in ("county_name", "town_name", "event_name"):
        cases[column] = cases[column].map(normalize_place_name)

    # 類別拆成大類與細類，例如「積淹水災情-道路積淹水」
    split = cases["category"].str.split("-", n=1, expand=True)
    cases["category_major"] = split[0]
    cases["category_minor"] = split[1] if split.shape[1] > 1 else None

    cases["event_type"] = cases["event_name"].map(
        lambda name: "earthquake" if "地震" in name else ("typhoon" if "颱風" in name else "other")
    )
    cases["year"] = cases["occurred_at"].dt.year

    # 同一筆案件可能同時出現在兩年的檔案（例如 111 年檔案裡有一筆 2023 年的瑪娃颱風）。
    # 同一檔案內「時間、地點、類別」完全相同的列是不同案件（例如地震時同區多棟建物），不能去重；
    # 只刪除「檔案年份≠發生年份」且在正確年份檔案裡已有相同內容的列。
    key = ["event_name", "occurred_at", "county_name", "town_name", "category"]
    file_matches = cases["source_file_roc_year"] + 1911 == cases["year"]
    in_matching_file = cases.loc[file_matches, key].drop_duplicates()
    stray = cases.loc[~file_matches].merge(in_matching_file, on=key, how="left", indicator=True)
    stray_index = cases.index[~file_matches][stray["_merge"].to_numpy() == "both"]
    cases = (
        cases.drop(index=stray_index)
        .sort_values(["occurred_at", "county_name", "town_name"])
        .reset_index(drop=True)
    )
    cases.attrs["dropped_cross_file_duplicates"] = int(len(stray_index))
    return cases


def summarize_events(cases: pd.DataFrame) -> pd.DataFrame:
    return (
        cases.groupby(["event_name", "event_type"])
        .agg(
            n_cases=("occurred_at", "size"),
            first_case=("occurred_at", "min"),
            last_case=("occurred_at", "max"),
            n_towns=("town_name", lambda s: s.nunique()),
            n_hualien_cases=("county_name", lambda s: int((s == "花蓮縣").sum())),
        )
        .reset_index()
        .sort_values("first_case")
    )


# ---------------------------------------------------------------------------
# 淹水災點
# ---------------------------------------------------------------------------

# TWD97 TM2（121 分帶）臺灣本島＋澎湖的合理範圍（公尺）。金門、馬祖用 119 分帶，
# 在 121 分帶下 X 會是負值或很小，先標記不刪。
MAIN_ISLAND_X = (140_000, 360_000)
MAIN_ISLAND_Y = (2_420_000, 2_800_000)
PENGHU_X = (60_000, 140_000)
PENGHU_Y = (2_560_000, 2_640_000)


def load_flood_points(path: Path) -> pd.DataFrame:
    points = pd.read_csv(path, encoding="utf-8-sig")
    points = points.rename(columns={"FID": "source_fid", "X_97": "x_twd97", "Y_97": "y_twd97"})
    points["source"] = points["source"].fillna("未知")

    # 座標品質
    x, y = points["x_twd97"], points["y_twd97"]
    swapped = (x > 1_000_000) & (y < 1_000_000) & (y > 0)
    points.loc[swapped, ["x_twd97", "y_twd97"]] = points.loc[swapped, ["y_twd97", "x_twd97"]].to_numpy()
    x, y = points["x_twd97"], points["y_twd97"]

    in_main = x.between(*MAIN_ISLAND_X) & y.between(*MAIN_ISLAND_Y)
    in_penghu = x.between(*PENGHU_X) & y.between(*PENGHU_Y)
    points["coord_status"] = "out_of_range"
    points.loc[in_main, "coord_status"] = "main_island"
    points.loc[in_penghu, "coord_status"] = "penghu"
    # 外島在 121 分帶下的大略位置，只標記
    in_matsu = x.between(100_000, 200_000) & y.between(2_850_000, 2_950_000)
    in_kinmen = x.between(-60_000, 20_000) & y.between(2_670_000, 2_730_000)
    points.loc[in_matsu, "coord_status"] = "matsu"
    points.loc[in_kinmen, "coord_status"] = "kinmen"
    points.loc[swapped & (in_main | in_penghu), "coord_status"] += "_xy_swapped_fixed"
    # 2023 年有一批 X 被 Y 值蓋掉（X == Y），原始座標遺失，無法修復
    points.loc[(x - y).abs() < 1, "coord_status"] = "invalid_x_equals_y"
    points.loc[((x <= 0) & ~in_kinmen) | (y <= 0), "coord_status"] = "invalid_zero_or_negative"
    points["coord_usable"] = points["coord_status"].str.startswith(("main_island", "penghu"))

    # 與災情案件是否同源：EMIC 是消防署「應變管理資訊雲端服務」，和災情案件同一個系統。
    points["independent_of_emic"] = points["source"] != "EMIC"
    return points

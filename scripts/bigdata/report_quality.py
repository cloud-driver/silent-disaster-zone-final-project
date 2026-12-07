"""M2-5：資料品質報告。全部查詢都直接打 DuckDB 倉儲（Parquet 資料湖）。

輸出：
- docs/data_quality.md                       報告（自動產生，勿手改）
- reports/figures/m2_rainfall_monthly.png    每月有效值比例與回報站數
- reports/tables/m2_*.csv                    報告中各表的原始數字

用法：
    .venv/bin/python scripts/bigdata/report_quality.py
"""

from __future__ import annotations

import numbers
import sys
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib import font_manager  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.bigdata import config, warehouse  # noqa: E402

DOC_PATH = config.DOCS_DIR / "data_quality.md"
FIG_DIR = config.FIGURES_DIR
TABLE_DIR = config.TABLES_DIR

SERIES = "#257de0"  # 參考色盤第 1 色（單一系列）
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"
EVENT_BAND = "#f2f2f2"
NO_SEPARATOR_COLUMNS = {"年"}


def use_cjk_font() -> None:
    for name in ("PingFang TC", "Heiti TC", "Noto Sans CJK TC", "Arial Unicode MS"):
        if any(font.name == name for font in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = name
            return


def md_table(frame: pd.DataFrame) -> str:
    def fmt(column, value):
        if column in NO_SEPARATOR_COLUMNS:
            return str(int(value)) if isinstance(value, numbers.Number) else str(value)
        if isinstance(value, numbers.Integral):
            return f"{int(value):,}"
        if isinstance(value, numbers.Real):
            return f"{int(value):,}" if float(value).is_integer() else f"{float(value):,.2f}"
        return str(value)

    header = "| " + " | ".join(map(str, frame.columns)) + " |"
    rule = "|" + "|".join("---" for _ in frame.columns) + "|"
    body = [
        "| " + " | ".join(fmt(c, v) for c, v in zip(frame.columns, row)) + " |"
        for row in frame.itertuples(index=False)
    ]
    return "\n".join([header, rule, *body])


def folder_size_mb(path: Path) -> float:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) / 1e6


def main() -> None:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    TABLE_DIR.mkdir(parents=True, exist_ok=True)
    con = warehouse.connect(read_only=True)
    q = lambda sql: con.execute(sql).fetchdf()  # noqa: E731
    sections: list[str] = []

    # 1. 資料湖清單 ---------------------------------------------------------
    inventory = []
    for name, pattern, _ in warehouse.LAKE_VIEWS:
        folder = config.LAKE_DIR / pattern.split("/")[0]
        if not folder.exists():  # 後面階段的表（M3 之後）還沒建，就不列
            continue
        inventory.append(
            {
                "表": name,
                "列數": int(con.execute(f"SELECT COUNT(*) FROM {name}").fetchall()[0][0]),
                "Parquet 大小 (MB)": round(folder_size_mb(folder), 2),
            }
        )
    inventory = pd.DataFrame(inventory)
    raw_mb = folder_size_mb(config.RAINFALL_HOURLY_RAW_DIR)
    sections.append(
        "## 1. 資料湖清單\n\n"
        + md_table(inventory)
        + f"\n\n雨量原始 CSV {raw_mb:,.0f} MB → Parquet（zstd）"
        f" {inventory.loc[inventory['表'] == 'rainfall_hourly', 'Parquet 大小 (MB)'].iloc[0]:.1f} MB。"
        "雨量大多是 0，欄位又依站、時排序，dictionary／RLE 編碼壓得很小。"
    )

    # 2. 雨量品質代碼 -------------------------------------------------------
    qc = q(
        """
        SELECT year AS 年, qc_code, COUNT(*) AS n
        FROM rainfall_hourly GROUP BY ALL
        """
    )
    qc_wide = qc.pivot(index="年", columns="qc_code", values="n").fillna(0).astype(int)
    qc_wide["有效比例 %"] = (
        100 * (qc_wide.get("ok", 0) + qc_wide.get("trace", 0)) / qc_wide.sum(axis=1)
    ).round(2)
    qc_wide = qc_wide.reset_index()
    qc_wide.to_csv(TABLE_DIR / "m2_rainfall_qc_by_year.csv", index=False)
    accum = q(
        """
        SELECT COUNT(*) AS n, MEDIAN(accum_hours) AS median_h, MAX(accum_hours) AS max_h
        FROM rainfall_hourly WHERE is_accumulated
        """
    ).iloc[0]
    sections.append(
        "## 2. 雨量品質代碼（依年）\n\n"
        + md_table(qc_wide)
        + "\n\n- `ok`：正常；`trace`：雨跡（記為 0 mm）；`accum_later`：累積於後；`fault`：故障；`missing`：空白。\n"
        f"- 承接累積雨量的列：{int(accum.n):,} 列，中位數涵蓋 {accum.median_h:.0f} 小時，最長 {int(accum.max_h):,} 小時。"
        "這些列的值不是單一小時的雨量，算最大時雨量時排除，算累積雨量時保留。"
    )

    # 3. 每月有效比例與回報站數（圖）--------------------------------------
    monthly = q(
        """
        SELECT make_date(year, month, 1) AS month,
               100.0 * COUNT(precip_mm) / COUNT(*) AS valid_pct,
               COUNT(DISTINCT CASE WHEN precip_mm IS NOT NULL THEN station_id END) AS n_stations
        FROM rainfall_hourly GROUP BY ALL ORDER BY month
        """
    )
    monthly.to_csv(TABLE_DIR / "m2_rainfall_monthly.csv", index=False)
    events = q("SELECT event_name, event_name_en, start, \"end\" FROM events WHERE event_type = 'typhoon'")

    use_cjk_font()
    fig, axes = plt.subplots(2, 1, figsize=(10, 5.6), sharex=True, dpi=150)
    panels = [
        (axes[0], "valid_pct", "有效值比例（%）"),
        (axes[1], "n_stations", "有有效資料的測站數"),
    ]
    for ax, column, title in panels:
        for _, event in events.iterrows():
            ax.axvspan(event.start, event.end, color=EVENT_BAND, zorder=0, lw=0)
        # 月彙總值畫在月中，才和颱風期間的實際日期對齊
        ax.plot(monthly["month"] + pd.Timedelta(days=14), monthly[column], color=SERIES, lw=2, zorder=3,
                marker="o", ms=3.5, markeredgecolor="white", markeredgewidth=1)
        ax.set_title(title, loc="left", fontsize=10, color=TEXT)
        ax.grid(axis="y", color=GRID, lw=0.8)
        ax.tick_params(colors=TEXT_2, labelsize=8, length=0)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(GRID)
    low = monthly.nsmallest(1, "valid_pct").iloc[0]
    axes[0].annotate(
        f"{low.month:%Y-%m}：{low.valid_pct:.1f}%",
        (low.month + pd.Timedelta(days=14), low.valid_pct), xytext=(-10, 0), textcoords="offset points",
        ha="right", va="center", fontsize=8, color=TEXT_2,
    )
    axes[0].text(
        0.995, 1.02, "灰底＝颱風海上警報期間", transform=axes[0].transAxes,
        ha="right", va="bottom", fontsize=8, color=TEXT_2,
    )
    fig.suptitle("2022–2024 CODiS 逐時雨量：每月資料品質", x=0.01, ha="left", fontsize=12, color=TEXT)
    fig.tight_layout()
    fig_path = FIG_DIR / "m2_rainfall_monthly.png"
    fig.savefig(fig_path, facecolor="white")
    plt.close(fig)
    worst = monthly.nsmallest(5, "valid_pct").assign(
        month=lambda d: d["month"].dt.strftime("%Y-%m"),
        valid_pct=lambda d: d["valid_pct"].round(2),
    )
    worst.columns = ["月份", "有效值比例 %", "有效測站數"]
    sections.append(
        "## 3. 每月有效比例與回報站數\n\n"
        f"![每月資料品質](../reports/figures/{fig_path.name})\n\n"
        "有效比例最低的 5 個月：\n\n" + md_table(worst)
    )

    # 4. 颱風期間 vs 平時 ---------------------------------------------------
    storm = q(
        """
        WITH tagged AS (
            SELECT r.*, e.event_name IS NOT NULL AS in_typhoon
            FROM rainfall_hourly r
            LEFT JOIN events e
              ON e.event_type = 'typhoon' AND r.hour_start >= e.start AND r.hour_start < e."end"
        )
        SELECT CASE WHEN in_typhoon THEN '颱風警報期間' ELSE '其他時間' END AS 期間,
               COUNT(*) AS 列數,
               ROUND(100.0 * AVG(CASE WHEN qc_code = 'fault' THEN 1 ELSE 0 END), 3) AS "故障 %",
               ROUND(100.0 * AVG(CASE WHEN qc_code = 'accum_later' THEN 1 ELSE 0 END), 3) AS "累積於後 %",
               ROUND(100.0 * AVG(CASE WHEN qc_code = 'missing' THEN 1 ELSE 0 END), 3) AS "空白 %",
               ROUND(100.0 * AVG(CASE WHEN precip_mm IS NULL THEN 1 ELSE 0 END), 3) AS "無效合計 %"
        FROM tagged GROUP BY ALL ORDER BY 1 DESC
        """
    )
    storm.to_csv(TABLE_DIR / "m2_rainfall_typhoon_vs_other.csv", index=False)
    sections.append(
        "## 4. 颱風期間的觀測缺口\n\n"
        + md_table(storm)
        + "\n\n颱風期間測站是否比較容易失效，是「觀測缺口」特徵的依據之一（M3 的 `n_stations_used`）。"
    )

    # 5. 各縣市測站密度 -----------------------------------------------------
    density = q(
        """
        WITH reporting AS (
            SELECT DISTINCT station_id FROM rainfall_hourly WHERE precip_mm IS NOT NULL
        ),
        county_area AS (
            SELECT county_name, SUM(area_km2) AS area_km2 FROM villages GROUP BY 1
        ),
        county_stations AS (
            SELECT replace(s.county_name, '台', '臺') AS county_name, COUNT(*) AS n_stations
            FROM stations s JOIN reporting r USING (station_id) GROUP BY 1
        )
        SELECT a.county_name AS 縣市,
               COALESCE(c.n_stations, 0) AS 測站數,
               ROUND(a.area_km2) AS "面積 km²",
               ROUND(100.0 * COALESCE(c.n_stations, 0) / a.area_km2, 2) AS "每百 km² 測站"
        FROM county_area a LEFT JOIN county_stations c USING (county_name)
        ORDER BY 4
        """
    )
    density.to_csv(TABLE_DIR / "m2_station_density_by_county.csv", index=False)
    sections.append(
        "## 5. 各縣市雨量測站密度（2022–2024 有有效資料的站）\n\n" + md_table(density)
    )

    # 6. 災情案件與災點 -----------------------------------------------------
    cases = q(
        """
        SELECT e.event_name AS 事件, e.event_type AS 類型,
               strftime(e.start, '%Y-%m-%d') AS 開始, strftime(e."end", '%Y-%m-%d') AS 結束,
               COUNT(c.event_name) AS 案件數,
               COUNT(DISTINCT c.county_name || c.town_name) AS 有案件的鄉鎮,
               SUM(CASE WHEN c.county_name = '花蓮縣' THEN 1 ELSE 0 END) AS 花蓮案件,
               SUM(CASE WHEN c.category_major = '積淹水災情' THEN 1 ELSE 0 END) AS 積淹水案件
        FROM events e LEFT JOIN disaster_cases c USING (event_name)
        GROUP BY e.event_name, e.event_type, e.start, e."end" ORDER BY e.start
        """
    )
    cases.to_csv(TABLE_DIR / "m2_disaster_cases_by_event.csv", index=False)
    labels = q(
        """
        SELECT year AS 年,
               SUM(CASE WHEN coord_usable THEN 1 ELSE 0 END) AS 可用災點,
               SUM(CASE WHEN coord_usable AND independent_of_emic THEN 1 ELSE 0 END) AS "可用非 EMIC",
               SUM(CASE WHEN NOT coord_usable THEN 1 ELSE 0 END) AS 不可用
        FROM flood_points GROUP BY 1 ORDER BY 1
        """
    )
    labels.to_csv(TABLE_DIR / "m2_flood_point_labels.csv", index=False)
    sections.append(
        "## 6. 災情案件與淹水災點\n\n### 各事件災情案件\n\n"
        + md_table(cases)
        + "\n\n### 淹水災點（標籤來源）\n\n"
        + md_table(labels)
        + "\n\n研究期間 2022–2024 的 `flooded_indep` 標籤只有約 1,100 點，2023 年僅 196 點，M6 的指標需附信賴區間。"
    )

    header = (
        "# 資料品質報告（M2）\n\n"
        f"> 自動產生：`scripts/bigdata/report_quality.py`，{date.today():%Y-%m-%d}。勿手動修改。\n"
        "> 資料來源與下載方式見 [data_sources.md](data_sources.md)。\n"
    )
    DOC_PATH.parent.mkdir(parents=True, exist_ok=True)
    DOC_PATH.write_text(header + "\n" + "\n\n".join(sections) + "\n", encoding="utf-8")
    print(f"→ {DOC_PATH}\n→ {fig_path}")


if __name__ == "__main__":
    main()

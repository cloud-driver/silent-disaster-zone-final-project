"""M5：預期通報模型（NB），輸出沉默分數、係數表、留一事件驗證與花蓮地圖。

用法：.venv/bin/python scripts/bigdata/run_expected_reports.py
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.bigdata import config, plotting, warehouse  # noqa: E402
from src.bigdata.features import rule_score  # noqa: E402
from src.bigdata.models import expected_reports as er  # noqa: E402

TABLES = config.TABLES_DIR
FIGURES = config.FIGURES_DIR
MAP_EVENTS = [("TY202418", "山陀兒颱風（2024/9/29–10/4）"), ("TY202421", "康芮颱風（2024/10/29–11/1）")]


def plot_coef_stability(full: pd.DataFrame, loeo: pd.DataFrame, path: Path) -> None:
    terms = [t for t in er.COVARIATES]
    fig, axes = plt.subplots(1, len(terms), figsize=(13, 3.4), sharey=True)
    for ax, term in zip(axes, terms):
        row = full.set_index("term").loc[term]
        values = np.exp(loeo[term].to_numpy())
        ax.axvspan(row["irr_ci_low"], row["irr_ci_high"], color=plotting.BLUE_RAMP[0], lw=0)
        ax.axvline(row["irr"], color=plotting.SERIES[0], lw=2)
        ax.axvline(1, color=plotting.BASELINE, lw=1, ls="--")
        ax.scatter(values, np.arange(len(values)), s=22, color=plotting.SERIES[1], zorder=3,
                   edgecolor="white", linewidth=1)
        ax.set_title(er.LABELS[term].replace("（", "\n（"), fontsize=8)
        ax.set_xlabel("IRR", fontsize=8)
        ax.grid(axis="y", visible=False)
    axes[0].set_yticks(np.arange(len(loeo)))
    axes[0].set_yticklabels([f"拿掉 {n}" for n in loeo["held_name"]], fontsize=7)
    fig.suptitle("留一事件的係數穩定度：藍線＝全資料 IRR（淺藍為 95% CI），橘點＝拿掉某場颱風後重估",
                 x=0.01, ha="left", fontsize=11)
    fig.tight_layout()
    plotting.save(fig, path)


def callout_labels(ax, frame, text_of, color_of=None) -> None:
    """把每個多邊形的標籤排在地圖右側一欄，用細線連回代表點，避免小鄉鎮的字疊在一起。"""
    minx, miny, maxx, maxy = frame.total_bounds
    points = [(geom.representative_point(), i) for i, geom in zip(frame.index, frame.geometry)]
    points.sort(key=lambda item: -item[0].y)
    ys = np.linspace(maxy, miny, len(points))
    x_text = maxx + (maxx - minx) * 0.12
    for (pt, idx), y in zip(points, ys):
        ax.plot([pt.x, x_text - (maxx - minx) * 0.02], [pt.y, y], color=plotting.BASELINE, lw=0.6)
        ax.scatter([pt.x], [pt.y], s=6, color=plotting.TEXT_2, zorder=4)
        ax.annotate(text_of(frame.loc[idx]), (x_text, y), ha="left", va="center", fontsize=7,
                    color=(color_of(frame.loc[idx]) if color_of else plotting.TEXT))
    ax.set_xlim(minx - (maxx - minx) * 0.05, maxx + (maxx - minx) * 1.0)


def plot_hualien(scored: pd.DataFrame, towns, path: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12, 5.6))
    for ax, (event_id, title) in zip(axes, MAP_EVENTS):
        part = towns.merge(scored[scored["event_id"] == event_id].drop(columns=["town_name"]),
                           on="town_code", how="left")
        part.plot(column="silence_factor_nb", ax=ax, cmap=plotting.SEQ_BLUE, vmin=0, vmax=1,
                  edgecolor="white", linewidth=0.8, missing_kwds={"color": plotting.GRID})
        silent = part[part["is_silent"] == True]  # noqa: E712
        silent.boundary.plot(ax=ax, color=plotting.SERIES[1], linewidth=2.2)
        callout_labels(
            ax, part,
            lambda r: f"{r['town_name']}  實際 {int(r['n_reports'])}／預期 {r['expected_reports']:.0f}"
                      f"{'（沉默）' if r['is_silent'] else ''}",
        )
        ax.set_title(title, fontsize=10)
        ax.set_axis_off()
    sm = plt.cm.ScalarMappable(cmap=plotting.SEQ_BLUE, norm=plt.Normalize(0, 1))
    cbar = fig.colorbar(sm, ax=axes, orientation="horizontal", fraction=0.035, pad=0.02, shrink=0.6)
    cbar.set_label("沉默程度 1 − P(Y ≤ 實際通報數)；橘框＝沉默鄉鎮（P < 0.1）", fontsize=8)
    cbar.outline.set_visible(False)
    fig.suptitle("花蓮縣鄉鎮：實際通報比 NB 模型預期少多少", x=0.01, ha="left", fontsize=12)
    plotting.save(fig, path)


def build_silent_risk_v2(con, scored: pd.DataFrame) -> None:
    """M5-6：規則公式的 silence_factor 換成 NB 沉默因子（留一年樣本外版本），年度取各場颱風最大值。"""
    events = con.execute("SELECT * FROM village_event_score").df()
    events = events.merge(
        scored[["event_id", "town_code", "silence_factor_nb_loyo", "silence_factor_nb"]],
        on=["event_id", "town_code"], how="left",
    )
    # 烏坵沒有 NB 分數：沿用原本的沉默因子
    silence = events["silence_factor_nb_loyo"].fillna(events["silence_factor"])
    events["silent_risk_v2"] = rule_score.score_with_silence(events, silence)
    events.to_parquet(config.LAKE_DIR / "village_event_score" / "village_event_score.parquet", index=False)
    annual = events.groupby(["village_id", "year"], as_index=False)["silent_risk_v2"].max()
    out = config.LAKE_DIR / "village_year_v2"
    out.mkdir(parents=True, exist_ok=True)
    annual.to_parquet(out / "village_year_v2.parquet", index=False)
    rho = events[["silent_risk_score", "silent_risk_v2"]].corr(method="spearman").iloc[0, 1]
    print(f"silent_risk_v2：{len(annual):,} 村里×年；與規則公式（逐事件）的 Spearman ρ = {rho:.3f}")


def main() -> None:
    for folder in (TABLES, FIGURES):
        folder.mkdir(parents=True, exist_ok=True)
    warnings.simplefilter("ignore")
    plotting.use_style()
    con = warehouse.connect()
    raw = con.execute("SELECT * FROM township_event").df()
    data = er.prepare(raw)
    print(f"鄉鎮×事件 {len(data):,} 列（排除 {len(raw) - len(data)} 列沒有雨量的烏坵）")

    comparison = er.compare_specs(data)
    print(comparison.round(3).to_string())
    comparison.to_csv(TABLES / "m5_model_comparison.csv", index=False)

    main_fit = er.fit(data, er.MAIN)
    coefs = er.coefficient_table(main_fit)
    coefs.to_csv(TABLES / "m5_coefficients.csv", index=False)
    offset_fit = er.fit(data, er.SPECS[-1])
    er.coefficient_table(offset_fit).to_csv(TABLES / "m5_coefficients_offset.csv", index=False)
    print(coefs[["label", "irr", "irr_ci_low", "irr_ci_high", "p_value"]].round(3).to_string())

    scored = er.score(data, main_fit)
    loeo_pred, loeo_coef = er.out_of_sample(data, "event_id")
    loyo_pred, loyo_coef = er.out_of_sample(data, "year")
    names = data.drop_duplicates("event_id").set_index("event_id")["event_name"]
    loeo_coef["held_name"] = loeo_coef["held_out"].map(names)
    loeo_coef.to_csv(TABLES / "m5_loeo_coefficients.csv", index=False)
    loyo_coef.to_csv(TABLES / "m5_loyo_coefficients.csv", index=False)
    metrics = er.held_out_metrics(data, loeo_pred)
    metrics.to_csv(TABLES / "m5_loeo_metrics.csv", index=False)
    print(metrics.round(3).to_string())

    scored = scored.merge(
        loeo_pred.rename(columns={"expected_oos": "expected_loeo", "silence_p_oos": "silence_p_loeo",
                                  "silence_factor_nb_oos": "silence_factor_nb_loeo"}),
        on=["event_id", "town_code"], how="left",
    ).merge(
        loyo_pred.rename(columns={"expected_oos": "expected_loyo", "silence_p_oos": "silence_p_loyo",
                                  "silence_factor_nb_oos": "silence_factor_nb_loyo"}),
        on=["event_id", "town_code"], how="left",
    )
    out = config.LAKE_DIR / "township_event_scored"
    out.mkdir(parents=True, exist_ok=True)
    keep = ["event_id", "event_name", "year", "town_code", "county_name", "town_name", "n_reports",
            "rain_mean_mm", "max_1h_mm", "population_total", "expected_reports", "silence_p", "silence_z",
            "is_silent", "silence_factor_nb", "expected_loeo", "silence_p_loeo", "silence_factor_nb_loeo",
            "expected_loyo", "silence_p_loyo", "silence_factor_nb_loyo"]
    scored[keep].to_parquet(out / "township_event_scored.parquet", index=False)

    silent = scored[scored["is_silent"]].sort_values(["event_id", "silence_p"])
    silent[["event_name", "county_name", "town_name", "n_reports", "expected_reports", "silence_p",
            "rain_mean_mm", "max_1h_mm", "silence_p_loyo"]].round(4).to_csv(
        TABLES / "m5_silent_towns.csv", index=False)
    print(f"沉默鄉鎮×事件：{len(silent)}（全資料）、{int((scored['silence_p_loyo'] < 0.1).sum())}（留一年）")
    print(silent.groupby("event_name").size().to_string())

    build_silent_risk_v2(con, scored)

    plot_coef_stability(coefs, loeo_coef, FIGURES / "m5_coef_stability.png")
    towns = plotting.town_geoms(con, config.LAKE_DIR, county="花蓮縣")
    plot_hualien(scored, towns, FIGURES / "m5_hualien_silence_map.png")
    warehouse.create_views(con)
    con.close()


if __name__ == "__main__":
    main()

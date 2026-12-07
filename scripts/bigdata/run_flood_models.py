"""M6：村里 × 年災情預測——LightGBM 與規則公式、雨量基準、silent_risk_v2 的跨年比較。

用法：.venv/bin/python scripts/bigdata/run_flood_models.py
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
from src.bigdata.evaluation import metrics  # noqa: E402
from src.bigdata.features import village_year as vy  # noqa: E402
from src.bigdata.models import flood_lgbm  # noqa: E402

TABLES = config.TABLES_DIR
FIGURES = config.FIGURES_DIR
LABEL_NAMES = {"flooded_indep": "非 EMIC 災點（主標籤）", "flooded_all": "全部災點"}
METHODS = {
    "規則公式（比賽版）": "score_rule",
    "只看雨量（年最大時雨量）": "score_rain",
    "silent_risk_v2（規則＋NB 沉默）": "score_v2",
    "LightGBM": "score_lgbm",
}


def load(con) -> pd.DataFrame:
    frame = con.execute(
        """
        SELECT vy.*, v2.silent_risk_v2,
               ts.town_min_silence_p, ts.town_n_silent_events
        FROM village_year vy
        LEFT JOIN village_year_v2 v2 USING (village_id, year)
        LEFT JOIN (
            SELECT town_code, year,
                   MIN(silence_p_loyo) AS town_min_silence_p,
                   SUM((silence_p_loyo < 0.1)::INT) AS town_n_silent_events
            FROM township_event_scored GROUP BY ALL
        ) ts USING (town_code, year)
        ORDER BY year, village_id
        """
    ).df()
    frame["score_rule"] = frame["silent_risk_score"]
    frame["score_rain"] = frame["max_1h_mm"]
    frame["score_v2"] = frame["silent_risk_v2"].fillna(frame["silent_risk_score"])
    frame["town_silent"] = frame["town_min_silence_p"] < 0.1
    return frame.reset_index(drop=True)


def evaluate_all(frame: pd.DataFrame) -> pd.DataFrame:
    tables = []
    for label in LABEL_NAMES:
        scored = frame.assign(score_lgbm=frame[f"lgbm_{label}"])
        for scope, part in [("全臺", scored), ("花蓮縣", scored[scored["county_name"] == "花蓮縣"])]:
            table = metrics.evaluate_frame(part, label, METHODS, ["year"])
            table.insert(0, "scope", scope)
            lows, highs = [], []
            for _, row in table.iterrows():
                sub = part[part["year"] == row["year"]]
                lo, hi = metrics.bootstrap_pr_auc(sub[label].to_numpy(), sub[METHODS[row["method"]]].to_numpy(),
                                                  n_boot=300)
                lows.append(lo)
                highs.append(hi)
            table["pr_auc_ci_low"], table["pr_auc_ci_high"] = lows, highs
            tables.append(table)
    return pd.concat(tables, ignore_index=True)


def silent_sample_summary(sample: pd.DataFrame, n_per_year: pd.Series) -> pd.DataFrame:
    rows = []
    for method, col in METHODS.items():
        rank = sample[f"rank_{col}"]
        share = rank / sample["year"].map(n_per_year)
        rows.append({"method": method, "n_samples": len(sample), "median_rank": float(rank.median()),
                     "in_top_1%": float((share <= 0.01).mean()), "in_top_5%": float((share <= 0.05).mean()),
                     "in_top_10%": float((share <= 0.10).mean())})
    return pd.DataFrame(rows)


def plot_comparison(results: pd.DataFrame, path: Path) -> None:
    panels = [("flooded_indep", "全臺", "recall@1%"), ("flooded_indep", "花蓮縣", "recall@20"),
              ("flooded_all", "全臺", "recall@1%"), ("flooded_all", "花蓮縣", "recall@20")]
    year_colors = dict(zip([2022, 2023, 2024], plotting.SERIES[:3]))
    fig, axes = plt.subplots(2, 4, figsize=(14, 6), sharey=True)
    methods = list(METHODS)
    for col, (label, scope, metric) in enumerate(panels):
        for row, (name, title) in enumerate([(metric, metric.replace("recall@", "Recall@")), ("pr_auc", "PR-AUC")]):
            ax = axes[row, col]
            part = results[(results["label"] == label) & (results["scope"] == scope)]
            means = part.groupby("method")[name].mean().reindex(methods)
            ax.barh(np.arange(len(methods)), means.to_numpy(), color=plotting.BLUE_RAMP[1], height=0.6)
            for year, color in year_colors.items():
                vals = part[part["year"] == year].set_index("method")[name].reindex(methods)
                ax.scatter(vals.to_numpy(), np.arange(len(methods)), s=26, color=color, zorder=3,
                           edgecolor="white", linewidth=1, label=str(year))
            for i, v in enumerate(means.to_numpy()):
                ax.annotate(f"{v:.2f}", (v, i), xytext=(4, -9), textcoords="offset points", fontsize=7,
                            color=plotting.TEXT)
            ax.set_yticks(np.arange(len(methods)))
            ax.set_yticklabels(methods, fontsize=8)
            ax.invert_yaxis()
            ax.set_xlim(0, max(0.05, float(part[name].max()) * 1.2))
            ax.set_title(f"{LABEL_NAMES[label].split('（')[0]}・{scope}・{title}", fontsize=9)
            ax.grid(axis="y", visible=False)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, [f"測試年 {t}" for t in labels], loc="lower center", ncol=3, fontsize=8)
    fig.suptitle("留一年驗證：長條＝三年平均，點＝各測試年", x=0.01, ha="left", fontsize=12)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    plotting.save(fig, path)


def silent_samples(frame: pd.DataFrame) -> pd.DataFrame:
    """M6-5：當年有非 EMIC 災點、所屬鄉鎮當年至少一場颱風被 NB 判為沉默（留一年樣本外）。"""
    ranked = frame.assign(score_lgbm=frame["lgbm_flooded_indep"])
    for col in METHODS.values():
        ranked[f"rank_{col}"] = 0
        for _, part in ranked.groupby("year"):
            ranked.loc[part.index, f"rank_{col}"] = metrics.ranks(part[col].to_numpy(), part["village_id"].to_numpy())
    sample = ranked[ranked["flooded_indep"] & ranked["town_silent"]]
    cols = ["year", "county_name", "town_name", "village_name", "n_points_indep", "n_points_emic",
            "town_reports_typhoon", "town_min_silence_p", "max_1h_mm", "mean_nearest_km"]
    cols += [f"rank_{c}" for c in METHODS.values()]
    return sample[cols].sort_values(["year", "rank_score_lgbm"])


def plot_importance(importance: pd.DataFrame, path: Path) -> None:
    summary = importance.groupby("feature")["mean_abs_shap"].mean().sort_values()
    groups = {f: "雨量" for f in vy.RAIN_FEATURES} | {f: "觀測缺口" for f in vy.GAP_FEATURES} | \
             {f: "靜態暴露／脆弱度" for f in vy.STATIC_FEATURES}
    colors = {"雨量": plotting.SERIES[0], "觀測缺口": plotting.SERIES[1], "靜態暴露／脆弱度": plotting.SERIES[2]}
    from matplotlib.patches import Patch

    fig, ax = plt.subplots(figsize=(7, 6.5))
    ax.barh([vy.FEATURE_LABELS[f] for f in summary.index], summary.to_numpy(),
            color=[colors[groups[f]] for f in summary.index], height=0.65)
    ax.legend(handles=[Patch(color=c, label=g) for g, c in colors.items()], loc="lower right")
    ax.set_xlabel("平均 |SHAP|（log-odds），三個測試年平均")
    ax.set_title("LightGBM（非 EMIC 標籤）特徵重要度", fontsize=11)
    ax.grid(axis="y", visible=False)
    plotting.save(fig, path)


def plot_calibration(frame: pd.DataFrame, path: Path) -> pd.DataFrame:
    """每個測試年各畫一條（三個 fold 的模型尺度不同，合在一起畫沒有意義）。"""
    rows = []
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.4))
    year_colors = dict(zip([2022, 2023, 2024], plotting.SERIES[:3]))
    for ax, label in zip(axes, LABEL_NAMES):
        top = 0.0
        for year, color in year_colors.items():
            part = frame[frame["year"] == year]
            p = part[f"lgbm_{label}"].to_numpy()
            y = part[label].to_numpy().astype(float)
            edges = np.unique(np.quantile(p, np.linspace(0, 1, 11)))
            idx = np.clip(np.searchsorted(edges, p, side="right") - 1, 0, len(edges) - 2)
            cal = (pd.DataFrame({"bin": idx, "p": p, "y": y}).groupby("bin")
                   .agg(pred=("p", "mean"), obs=("y", "mean"), n=("y", "size")).reset_index())
            cal.insert(0, "test_year", year)
            cal.insert(0, "label", label)
            rows.append(cal)
            top = max(top, cal["pred"].max(), cal["obs"].max())
            ax.plot(cal["pred"], cal["obs"], marker="o", ms=5, lw=2, color=color,
                    markeredgecolor="white", label=f"測試年 {year}")
        top = min(1.0, top * 1.1)
        ax.plot([0, top], [0, top], color=plotting.BASELINE, lw=1, ls="--")
        ax.set_xlim(0, top)
        ax.set_ylim(0, top)
        ax.set_xlabel("預測機率（十分位分箱平均）")
        ax.set_ylabel("實際陽性比例")
        ax.set_title(LABEL_NAMES[label], fontsize=10)
    axes[0].legend(loc="upper left")
    fig.suptitle("LightGBM 校準曲線（留一年樣本外）：虛線＝完美校準", x=0.01, ha="left", fontsize=12)
    fig.tight_layout()
    plotting.save(fig, path)
    return pd.concat(rows, ignore_index=True)


def main() -> None:
    for folder in (TABLES, FIGURES):
        folder.mkdir(parents=True, exist_ok=True)
    warnings.simplefilter("ignore")
    plotting.use_style()
    con = warehouse.connect()
    frame = load(con)
    features = vy.MODEL_FEATURES
    folds = []
    importances = []
    for label in LABEL_NAMES:
        oof, fold_info, boosters = flood_lgbm.cross_validate(frame, features, label)
        frame[f"lgbm_{label}"] = oof
        folds.append(fold_info)
        imp = flood_lgbm.shap_importance(boosters, frame, features)
        imp.insert(0, "label", label)
        importances.append(imp)
    folds = pd.concat(folds, ignore_index=True)
    folds.to_csv(TABLES / "m6_lgbm_folds.csv", index=False)
    print(folds.round(4).to_string())

    results = evaluate_all(frame)
    results.to_csv(TABLES / "m6_results_by_year.csv", index=False)
    summary = (results.groupby(["label", "scope", "method"], sort=False)
               [["pr_auc", "recall@10", "recall@20", "recall@50", "recall@1%", "recall@5%", "precision@20",
                 "precision@50", "base_rate", "n_pos"]]
               .mean().reset_index())
    summary.to_csv(TABLES / "m6_results_summary.csv", index=False)
    print(summary.round(3).to_string())
    plot_comparison(results, FIGURES / "m6_method_comparison.png")

    sample = silent_samples(frame)
    sample.to_csv(TABLES / "m6_silent_samples.csv", index=False)
    print(f"沉默災區實際樣本：{len(sample)} 個村里×年")
    sample_summary = silent_sample_summary(sample, frame.groupby("year").size())
    sample_summary.to_csv(TABLES / "m6_silent_sample_summary.csv", index=False)
    print(sample_summary.round(3).to_string())
    print(sample.groupby(["year", "county_name"]).size().to_string())
    # 公平檢驗：只看沉默鄉鎮內的村里，各方法能不能分出哪些村里真的有非 EMIC 災點
    within = frame[frame["town_silent"]].assign(score_lgbm=frame["lgbm_flooded_indep"])
    within_table = metrics.evaluate_frame(within, "flooded_indep", METHODS, ["year"])
    within_table.to_csv(TABLES / "m6_within_silent_towns.csv", index=False)
    print(within_table.groupby("method", sort=False)[["n", "n_pos", "pr_auc", "base_rate", "recall@20"]]
          .mean().round(3).to_string())

    importance = pd.concat(importances, ignore_index=True)
    importance.to_csv(TABLES / "m6_feature_importance.csv", index=False)
    plot_importance(importance[importance["label"] == "flooded_indep"], FIGURES / "m6_shap_importance.png")
    calibration = plot_calibration(frame, FIGURES / "m6_calibration.png")
    calibration.to_csv(TABLES / "m6_calibration.csv", index=False)

    keep = ["village_id", "year", "town_code", "county_name", "town_name", "village_name", "x", "y",
            "flooded_all", "flooded_indep", "n_points_all", "n_points_indep", "town_silent", "town_min_silence_p",
            "score_rule", "score_rain", "score_v2", "lgbm_flooded_indep", "lgbm_flooded_all"]
    out = config.LAKE_DIR / "village_year_scored"
    out.mkdir(parents=True, exist_ok=True)
    frame[keep].to_parquet(out / "village_year_scored.parquet", index=False)
    warehouse.create_views(con)
    con.close()


if __name__ == "__main__":
    main()

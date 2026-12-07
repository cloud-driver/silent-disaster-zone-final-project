"""M7：規則公式權重擾動（Monte Carlo）、Moran's I、空間落後特徵。

用法：.venv/bin/python scripts/bigdata/run_stability_spatial.py [--n-sims 1000]
"""

from __future__ import annotations

import argparse
import sys
import time
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy import stats  # noqa: E402

from src.bigdata import config, plotting, warehouse  # noqa: E402
from src.bigdata.evaluation import metrics, spatial_autocorr, stability  # noqa: E402
from src.bigdata.features import village_year as vy  # noqa: E402
from src.bigdata.models import flood_lgbm  # noqa: E402

TABLES = config.TABLES_DIR
FIGURES = config.FIGURES_DIR
SCHEMES = {"dirichlet": "Dirichlet（c = 50）", "uniform": "各權重 ±20% 均勻"}
LAG_FEATURES = ["max_24h_mm", "typhoon_rain_mm", "hours_24h_ge200", "max_3h_mm", "typhoon_max_1h_mm",
                "flood_area_ratio", "population_density", "mean_nearest_km"]
DEMO_EVENT = "TY202418"


# ---------------------------------------------------------------- M7-1 Monte Carlo


def monte_carlo(events: pd.DataFrame, scored: pd.DataFrame, n_sims: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    keys = scored[scored["year"] == 2024][["village_id", "year", "flooded_indep"]].reset_index(drop=True)
    ev24 = events[events["year"] == 2024].reset_index(drop=True)
    demo = events[(events["event_id"] == DEMO_EVENT) & events["village_id"].str.startswith("10015")]
    demo = demo.reset_index(drop=True)
    all_keys = scored[["village_id", "year", "flooded_indep"]].reset_index(drop=True)

    base_annual = stability.annual_max(ev24, stability.rule_score(ev24, stability.Weights()), keys).to_numpy()
    base_demo = stability.rule_score(demo, stability.Weights())
    base_top_demo = set(demo["village_id"].iloc[metrics.rank_order(base_demo, demo["village_id"].to_numpy())[:20]])
    base_top_nat = set(keys["village_id"].iloc[metrics.rank_order(base_annual, keys["village_id"].to_numpy())[:20]])

    rows, counts = [], []
    for scheme in SCHEMES:
        rng = np.random.default_rng(2026)
        top_demo, top_nat = {}, {}
        for i in range(n_sims):
            w = stability.sample_weights(rng, scheme)
            annual = stability.annual_max(ev24, stability.rule_score(ev24, w), keys).to_numpy()
            demo_score = stability.rule_score(demo, w)
            all_scores = stability.annual_max(events, stability.rule_score(events, w), all_keys).to_numpy()
            pr = np.mean([metrics.pr_auc(part["flooded_indep"].to_numpy(), all_scores[part.index])
                          for _, part in all_keys.groupby("year")])
            top_d = demo["village_id"].iloc[metrics.rank_order(demo_score, demo["village_id"].to_numpy())[:20]]
            top_n = keys["village_id"].iloc[metrics.rank_order(annual, keys["village_id"].to_numpy())[:20]]
            for v in top_d:
                top_demo[v] = top_demo.get(v, 0) + 1
            for v in top_n:
                top_nat[v] = top_nat.get(v, 0) + 1
            rows.append({
                "scheme": scheme, "sim": i,
                "w_static": w.evidence[0], "w_sensor": w.evidence[1], "w_event": w.evidence[2],
                "w_recent": w.report[0], "gap_base": w.gap_base,
                "tau_national_2024": stats.kendalltau(base_annual, annual).statistic,
                "tau_hualien_krathon": stats.kendalltau(base_demo, demo_score).statistic,
                "top20_overlap_national": len(base_top_nat & set(top_n)) / 20,
                "top20_overlap_hualien": len(base_top_demo & set(top_d)) / 20,
                "pr_auc_indep_mean": pr,
            })
        for scope, table, base_top in [("花蓮・山陀兒", top_demo, base_top_demo), ("全臺・2024", top_nat, base_top_nat)]:
            for v, c in table.items():
                counts.append({"scheme": scheme, "scope": scope, "village_id": v, "freq": c / n_sims,
                               "in_original_top20": v in base_top})
    return pd.DataFrame(rows), pd.DataFrame(counts)


def plot_monte_carlo(sims: pd.DataFrame, reference: dict, path: Path) -> None:
    fig, axes = plt.subplots(1, 3, figsize=(14, 3.8))
    panels = [("tau_national_2024", "Kendall τ：全臺 2024 年度排名"),
              ("tau_hualien_krathon", "Kendall τ：花蓮・山陀兒颱風"),
              ("pr_auc_indep_mean", "PR-AUC（非 EMIC 標籤，三年平均）")]
    for ax, (col, title) in zip(axes, panels):
        lo = sims[col].min()
        hi = sims[col].max()
        if col == "pr_auc_indep_mean":
            lo = min(lo, reference["base_rate"]) * 0.95
            hi = max(hi, reference["lgbm"]) * 1.05
        bins = np.linspace(lo, hi, 40)
        for i, (scheme, name) in enumerate(SCHEMES.items()):
            ax.hist(sims.loc[sims["scheme"] == scheme, col], bins=bins, alpha=0.65,
                    color=plotting.SERIES[i], label=name, edgecolor="white", linewidth=0.5)
        if col == "pr_auc_indep_mean":
            top = ax.get_ylim()[1]
            for value, text, ls, height in [
                (reference["base_rate"], f"隨機排序 {reference['base_rate']:.3f}", ":", 0.95),
                (reference["rule"], f"原權重 {reference['rule']:.3f}", "-", 0.80),
                (reference["lgbm"], f"LightGBM {reference['lgbm']:.3f}", "--", 0.95),
            ]:
                ax.axvline(value, color=plotting.TEXT, lw=1, ls=ls)
                ha = "right" if text.startswith("LightGBM") else "left"
                ax.annotate(text, (value, top * height), xytext=(-4 if ha == "right" else 4, 0),
                            textcoords="offset points", fontsize=7, color=plotting.TEXT, ha=ha,
                            bbox={"facecolor": "white", "edgecolor": "none", "pad": 1})
        ax.set_title(title, fontsize=10)
        ax.set_ylabel("模擬次數")
    axes[0].legend(loc="upper left")
    fig.suptitle("規則公式權重擾動 1,000 次：排名很穩定，但換權重也救不了預測力", x=0.01, ha="left", fontsize=12)
    fig.tight_layout()
    plotting.save(fig, path)


def plot_top20(counts: pd.DataFrame, names: pd.DataFrame, path: Path) -> None:
    part = counts[(counts["scheme"] == "dirichlet") & (counts["scope"] == "花蓮・山陀兒")]
    part = part.merge(names, on="village_id").sort_values("freq", ascending=True).tail(30)
    fig, ax = plt.subplots(figsize=(7, 7))
    colors = [plotting.SERIES[0] if t else plotting.BLUE_RAMP[1] for t in part["in_original_top20"]]
    ax.barh(part["town_name"] + " " + part["village_name"], part["freq"], color=colors, height=0.7)
    ax.axvline(0.5, color=plotting.BASELINE, lw=1, ls="--")
    ax.set_xlim(0, 1)
    ax.set_xlabel("進入前 20 名的比例（1,000 次 Dirichlet 擾動）")
    ax.set_title("花蓮・山陀兒颱風：規則公式前 20 名的穩定度（深藍＝原權重下的前 20 名）", fontsize=10)
    ax.grid(axis="y", visible=False)
    plotting.save(fig, path)


# ---------------------------------------------------------------- M7-2 Moran's I


def residual(y: pd.Series, p: pd.Series) -> pd.Series:
    """y − p̃，p̃ 是把當年預測機率等比例縮放到實際陽性率（LightGBM 分數沒有校準，見 M6-7）。"""
    y = y.astype(float)
    return y - p * (y.mean() / p.mean())


def plot_lisa(gdf, labels: pd.Series, path: Path, title: str) -> None:
    colors = {"高-高": "#c42f30", "高-低": "#f39a9a", "低-高": "#84b9f3", "低-低": "#1757ac", "不顯著": "#efefef"}
    gdf = gdf.assign(cluster=labels.to_numpy())
    fig, ax = plt.subplots(figsize=(6, 8))
    for name, color in colors.items():
        sub = gdf[gdf["cluster"] == name]
        if len(sub):
            sub.plot(ax=ax, color=color, linewidth=0)
    from matplotlib.patches import Patch

    counts = gdf["cluster"].value_counts()
    ax.legend(handles=[Patch(color=c, label=f"{n}（{counts.get(n, 0):,}）") for n, c in colors.items()],
              loc="lower right")
    ax.set_axis_off()
    ax.set_title(title, fontsize=10)
    plotting.save(fig, path)


def main() -> None:
    for folder in (TABLES, FIGURES):
        folder.mkdir(parents=True, exist_ok=True)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n-sims", type=int, default=1000)
    parser.add_argument("--plot-only", action="store_true", help="只用既有的模擬結果重畫 M7-1 的圖")
    args = parser.parse_args()
    warnings.simplefilter("ignore")
    plotting.use_style()
    con = warehouse.connect()
    started = time.time()

    events = con.execute("SELECT * FROM village_event_score").df()
    scored = con.execute("SELECT * FROM village_year_scored ORDER BY year, village_id").df()
    names = scored.drop_duplicates("village_id")[["village_id", "town_name", "village_name"]]

    # ---- M7-1
    if args.plot_only:
        sims = pd.read_csv(TABLES / "m7_monte_carlo.csv")
        counts = pd.read_csv(TABLES / "m7_top20_frequency.csv", dtype={"village_id": str}).drop(columns=["town_name", "village_name"])
    else:
        sims, counts = monte_carlo(events, scored, args.n_sims)
    sims.to_csv(TABLES / "m7_monte_carlo.csv", index=False)
    counts.merge(names, on="village_id").sort_values(["scheme", "scope", "freq"], ascending=[True, True, False]) \
        .to_csv(TABLES / "m7_top20_frequency.csv", index=False)
    summary = sims.groupby("scheme")[["tau_national_2024", "tau_hualien_krathon", "top20_overlap_national",
                                      "top20_overlap_hualien", "pr_auc_indep_mean"]].describe(
        percentiles=[0.05, 0.5, 0.95]).T
    summary.to_csv(TABLES / "m7_monte_carlo_summary.csv")
    print(summary.round(3).to_string())
    reference = {
        "rule": np.mean([metrics.pr_auc(p["flooded_indep"], p["score_rule"]) for _, p in scored.groupby("year")]),
        "lgbm": np.mean([metrics.pr_auc(p["flooded_indep"], p["lgbm_flooded_indep"]) for _, p in scored.groupby("year")]),
        "base_rate": float(scored.groupby("year")["flooded_indep"].mean().mean()),
    }
    plot_monte_carlo(sims, reference, FIGURES / "m7_monte_carlo.png")
    if args.plot_only:
        return
    plot_top20(counts, names, FIGURES / "m7_top20_stability_hualien.png")
    print(f"[M7-1] {time.time() - started:.0f}s")

    # ---- M7-2
    villages = plotting.village_geoms(con, config.LAKE_DIR)
    villages = villages[villages["village_id"].isin(scored["village_id"])].reset_index(drop=True)
    villages, w_village = spatial_autocorr.queen_weights(villages, "village_id")
    print(f"村里 Queen 權重：{w_village.n:,} 個（剔除離島後），平均鄰居數 {w_village.mean_neighbors:.1f}")
    rows = []
    residuals = {}
    for year, part in scored.groupby("year"):
        part = part.set_index("village_id").reindex(villages["village_id"])
        resid = residual(part["flooded_indep"], part["lgbm_flooded_indep"])
        residuals[year] = resid.to_numpy()
        for name, values in [("非 EMIC 災點標籤", part["flooded_indep"].astype(float)),
                             ("LightGBM 殘差", resid),
                             ("規則公式分數", part["score_rule"])]:
            rows.append({"層級": "村里", "年": year, "變數": name,
                         **spatial_autocorr.global_moran(values.to_numpy(), w_village)})

    towns = plotting.town_geoms(con, config.LAKE_DIR)
    town_scores = con.execute("SELECT * FROM township_event_scored").df()
    towns = towns[towns["town_code"].isin(town_scores["town_code"])].reset_index(drop=True)
    towns, w_town = spatial_autocorr.queen_weights(towns, "town_code")
    for event_id, part in town_scores.groupby("event_id"):
        if part["n_reports"].sum() < 1000:
            continue
        part = part.set_index("town_code").reindex(towns["town_code"])
        for name, values in [("NB 沉默程度 1 − P", part["silence_factor_nb_loyo"]),
                             ("NB 標準化殘差 z", part["silence_z"])]:
            rows.append({"層級": "鄉鎮", "年": part["event_name"].dropna().iloc[0], "變數": name,
                         **spatial_autocorr.global_moran(values.fillna(values.mean()).to_numpy(), w_town)})
    moran = pd.DataFrame(rows)
    print(moran.round(4).to_string())

    labels = spatial_autocorr.lisa_clusters(residuals[2024], w_village)
    plot_lisa(villages, labels, FIGURES / "m7_lisa_residual_2024.png",
              "LightGBM 殘差的 LISA 群聚（2024，非 EMIC 標籤；高-高＝連片低估）")
    print(f"[M7-2] {time.time() - started:.0f}s")

    # ---- M7-3 空間落後特徵
    lagged = scored[["village_id", "year"]].merge(
        con.execute("SELECT * FROM village_year").df(), on=["village_id", "year"], how="left")
    lag_cols = []
    for feature in LAG_FEATURES:
        col = f"lag_{feature}"
        lag_cols.append(col)
        lagged[col] = np.nan
        for year, part in lagged.groupby("year"):
            series = part.set_index("village_id")[feature].reindex(villages["village_id"])
            lag = pd.Series(spatial_autocorr.spatial_lag(w_village, series.fillna(series.mean()).to_numpy()),
                            index=villages["village_id"])
            lagged.loc[part.index, col] = part["village_id"].map(lag).to_numpy()
    features = vy.MODEL_FEATURES + lag_cols
    oof, folds, _ = flood_lgbm.cross_validate(lagged, features, "flooded_indep")
    lagged["lgbm_lag"] = oof
    lagged["lgbm_base"] = scored["lgbm_flooded_indep"].to_numpy()
    compare = metrics.evaluate_frame(lagged, "flooded_indep", {"LightGBM": "lgbm_base", "LightGBM＋空間落後": "lgbm_lag"},
                                     ["year"])
    compare.to_csv(TABLES / "m7_spatial_lag_comparison.csv", index=False)
    print(compare[["year", "method", "pr_auc", "recall@1%", "recall@5%", "precision@50"]].round(3).to_string())
    for year, part in lagged.groupby("year"):
        part = part.set_index("village_id").reindex(villages["village_id"])
        resid = residual(part["flooded_indep"], part["lgbm_lag"])
        rows.append({"層級": "村里", "年": year, "變數": "LightGBM＋空間落後 殘差",
                     **spatial_autocorr.global_moran(resid.to_numpy(), w_village)})
    moran = pd.DataFrame(rows)
    moran.to_csv(TABLES / "m7_moran.csv", index=False)
    print(moran.tail(3).round(4).to_string())
    print(f"總耗時 {time.time() - started:.0f}s")
    con.close()


if __name__ == "__main__":
    main()

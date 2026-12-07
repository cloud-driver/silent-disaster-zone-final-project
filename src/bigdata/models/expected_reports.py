"""M5：預期通報模型（鄉鎮 × 颱風，負二項迴歸）。

n_reports ~ log1p(事件平均雨量) + 最大時雨量/10 + 淹水潛勢% + 土石流潛勢% + log(人口) + 高齡比 + 事件固定效果

設計（理由見 docs/expected_reports.md）
- 先跑 Poisson GLM，用 Pearson χ²/df 檢查過度離散。
- 颱風之間的通報量差很多（瑪娃 1 件、凱米 18,719 件），主要來自風力與應變中心開設層級，
  雨量解釋不了；不加事件固定效果的話，這些差異全被 α 吸收，沒有任何鄉鎮能被判為沉默。
  加上事件固定效果後，「沉默」的意思是：**同一場颱風裡**，比雨量、暴露條件相近的鄉鎮通報得少。
- 主模型用 NB1（Var = μ(1+α)）：AIC 比 NB2（Var = μ + αμ²）低，PIT 也較均勻。NB2 列為對照。
- 沉默機率 silence_p = P(Y ≤ y_obs | μ̂, α̂)；< 0.1 定義為沉默鄉鎮。
  silence_factor_nb = 1 − silence_p，越大越沉默（給 silent_risk_v2 用）。
- 樣本外（留一事件／留一年）：共變數係數與 α 由其他事件估計；被留下的事件只估一個截距
  （事件總通報數 ÷ 期望總數，對數連結下的動差估計），所以比較的是事件內的相對排序。
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass

import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf
from scipy import stats

SILENT_THRESHOLD = 0.1

COVARIATES = [
    "log_rain",
    "max_1h_10mm",
    "flood_area_pct",
    "debris_area_pct",
    "log_population",
    "elderly_ratio",
]

LABELS = {
    "Intercept": "截距",
    "log_rain": "log(1 + 事件平均雨量 mm)",
    "max_1h_10mm": "最大時雨量（每 10 mm）",
    "flood_area_pct": "淹水潛勢面積比（每 1 個百分點）",
    "debris_area_pct": "土石流潛勢面積比（每 1 個百分點）",
    "log_population": "log(人口)",
    "elderly_ratio": "65 歲以上比例",
    "alpha": "α（離散參數）",
}


@dataclass(frozen=True)
class Spec:
    name: str
    method: str = "nb1"  # nb1 / nb2 / poisson
    event_fe: bool = True
    offset: bool = False  # True：log(戶數) 當 offset，不放 log(人口)

    @property
    def covariates(self) -> list[str]:
        return [c for c in COVARIATES if not (self.offset and c == "log_population")]

    @property
    def formula(self) -> str:
        rhs = " + ".join(self.covariates)
        if self.event_fe:
            rhs += " + C(event_id)"
        return f"n_reports ~ {rhs}"


MAIN = Spec("NB1＋事件固定效果（主模型）")
SPECS = [
    Spec("Poisson＋事件固定效果", method="poisson"),
    Spec("NB2，無事件固定效果（計畫原始設定）", method="nb2", event_fe=False),
    Spec("NB2＋事件固定效果", method="nb2"),
    MAIN,
    Spec("NB1＋事件固定效果，log(戶數) offset", offset=True),
]


def prepare(frame: pd.DataFrame) -> pd.DataFrame:
    data = frame.dropna(subset=["rain_mean_mm", "max_1h_mm"]).copy()
    data = data[data["population_total"] > 0]
    data["log_rain"] = np.log1p(data["rain_mean_mm"])
    data["max_1h_10mm"] = data["max_1h_mm"] / 10
    data["flood_area_pct"] = data["flood_area_ratio"] * 100
    data["debris_area_pct"] = data["debris_area_ratio"] * 100
    data["log_population"] = np.log(data["population_total"])
    data["log_households"] = np.log(data["household_count"].clip(lower=1))
    return data.reset_index(drop=True)


def fit(data: pd.DataFrame, spec: Spec = MAIN):
    """Poisson GLM；NB 以 Poisson 係數 + α = 1 為起始值，用 Newton 法。"""
    kwargs = {"offset": data["log_households"]} if spec.offset else {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        poisson = smf.glm(spec.formula, data=data, family=sm.families.Poisson(), **kwargs).fit()
        if spec.method == "poisson":
            return poisson
        model = smf.negativebinomial(spec.formula, data=data, loglike_method=spec.method, **kwargs)
        start = np.append(poisson.params.to_numpy(), 1.0)
        result = model.fit(start_params=start, method="newton", maxiter=300, disp=False)
        if not result.mle_retvals.get("converged", False):
            # 某事件完全沒有通報時，該事件的固定效果趨向 -∞，Newton 的步長判準不會宣告收斂
            # （小型 fixture 的梅花颱風就是如此）。改用 BFGS 從 Newton 的結果接著找；
            # 全量資料 Newton 已收斂，不會走到這裡。
            result = model.fit(start_params=result.params.to_numpy(), method="bfgs", maxiter=2000, disp=False)
    if not result.mle_retvals.get("converged", False):
        raise RuntimeError(f"{spec.name} 沒有收斂")
    return result


def overdispersion(poisson_result) -> dict:
    df_resid = poisson_result.df_resid
    return {
        "pearson_chi2_df": float(poisson_result.pearson_chi2 / df_resid),
        "deviance_df": float(poisson_result.deviance / df_resid),
        "df_resid": float(df_resid),
    }


def _nb_params(mu: np.ndarray, alpha: float, method: str) -> tuple[np.ndarray, np.ndarray]:
    """scipy nbinom 的 (n, p)。NB1：Var = μ(1+α)；NB2：Var = μ + αμ²。"""
    mu = np.asarray(mu, dtype=float)
    if method == "nb1":
        return mu / alpha, np.full_like(mu, 1.0 / (1.0 + alpha))
    size = 1.0 / alpha
    return np.full_like(mu, size), size / (size + mu)


def nb_cdf(y, mu, alpha: float, method: str = "nb1") -> np.ndarray:
    y = np.asarray(y, dtype=float)
    mu = np.asarray(mu, dtype=float)
    out = np.ones_like(mu)
    ok = mu > 0
    n, p = _nb_params(mu[ok], alpha, method)
    out[ok] = stats.nbinom.cdf(y[ok], n, p)
    return out


def nb_pmf(y, mu, alpha: float, method: str = "nb1") -> np.ndarray:
    y = np.asarray(y, dtype=float)
    mu = np.asarray(mu, dtype=float)
    out = np.where(y == 0, 1.0, 0.0)
    ok = mu > 0
    n, p = _nb_params(mu[ok], alpha, method)
    out[ok] = stats.nbinom.pmf(y[ok], n, p)
    return out


def nb_var(mu, alpha: float, method: str = "nb1") -> np.ndarray:
    mu = np.asarray(mu, dtype=float)
    return mu * (1 + alpha) if method == "nb1" else mu + alpha * mu**2


def pit_histogram(y, mu, alpha: float, method: str, seed: int = 0, bins: int = 10) -> np.ndarray:
    """隨機化 PIT：模型校準良好時應接近均勻分布。"""
    cdf = nb_cdf(y, mu, alpha, method)
    pmf = nb_pmf(y, mu, alpha, method)
    u = np.random.default_rng(seed).uniform(size=len(cdf))
    return np.histogram(cdf - pmf * u, bins=bins, range=(0, 1))[0]


def compare_specs(data: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for spec in SPECS:
        result = fit(data, spec)
        mu = result.predict() if spec.method != "poisson" else result.fittedvalues
        if spec.offset:
            mu = np.asarray(mu)
        row = {
            "模型": spec.name,
            "AIC": float(result.aic),
            "參數數": int(len(result.params)),
            "α": float(result.params["alpha"]) if "alpha" in result.params else np.nan,
        }
        if spec.method == "poisson":
            row.update({k: v for k, v in overdispersion(result).items() if k != "df_resid"})
            row["沉默鄉鎮×事件（p<0.1）"] = int((stats.poisson.cdf(data["n_reports"], mu) < SILENT_THRESHOLD).sum())
            pit = None
        else:
            alpha = float(result.params["alpha"])
            row["沉默鄉鎮×事件（p<0.1）"] = int(
                (nb_cdf(data["n_reports"], mu, alpha, spec.method) < SILENT_THRESHOLD).sum()
            )
            pit = pit_histogram(data["n_reports"], mu, alpha, spec.method)
        if pit is not None:
            # PIT 最低 10% 的實際比例（理想是 10%）：太低代表模型太寬，抓不到沉默
            row["PIT 最低一成比例"] = float(pit[0] / pit.sum())
        rows.append(row)
    return pd.DataFrame(rows)


def coefficient_table(result) -> pd.DataFrame:
    ci = result.conf_int()
    table = pd.DataFrame({
        "term": result.params.index,
        "coef": result.params.values,
        "se": result.bse.values,
        "p_value": result.pvalues.values,
        "ci_low": ci[0].values,
        "ci_high": ci[1].values,
    })
    table = table[~table["term"].str.startswith("C(event_id)")].reset_index(drop=True)
    is_alpha = table["term"] == "alpha"
    table["irr"] = np.where(is_alpha, np.nan, np.exp(table["coef"]))
    table["irr_ci_low"] = np.where(is_alpha, np.nan, np.exp(table["ci_low"]))
    table["irr_ci_high"] = np.where(is_alpha, np.nan, np.exp(table["ci_high"]))
    table["label"] = table["term"].map(LABELS).fillna(table["term"])
    return table


def score(data: pd.DataFrame, result, spec: Spec = MAIN) -> pd.DataFrame:
    alpha = float(result.params["alpha"])
    out = data.copy()
    out["expected_reports"] = np.asarray(result.predict())
    y, mu = out["n_reports"].to_numpy(), out["expected_reports"].to_numpy()
    out["silence_p"] = nb_cdf(y, mu, alpha, spec.method)
    out["silence_z"] = (y - mu) / np.sqrt(nb_var(mu, alpha, spec.method))
    out["is_silent"] = out["silence_p"] < SILENT_THRESHOLD
    out["silence_factor_nb"] = 1 - out["silence_p"]
    return out


def _covariate_eta(result, data: pd.DataFrame, spec: Spec) -> np.ndarray:
    """X·β（不含截距與事件固定效果）。"""
    params = result.params
    eta = np.zeros(len(data))
    for name in spec.covariates:
        eta += params[name] * data[name].to_numpy()
    if spec.offset:
        eta += data["log_households"].to_numpy()
    return eta


def out_of_sample(data: pd.DataFrame, group: str, spec: Spec = MAIN) -> tuple[pd.DataFrame, pd.DataFrame]:
    """依 ``group``（event_id 或 year）留一組。回傳樣本外預測與每次的係數。"""
    preds, coefs = [], []
    for held in sorted(data[group].unique()):
        train, test = data[data[group] != held], data[data[group] == held]
        result = fit(train, spec)
        alpha = float(result.params["alpha"])
        parts = []
        for _, event in test.groupby("event_id"):
            base = np.exp(_covariate_eta(result, event, spec))
            level = event["n_reports"].sum() / base.sum()  # 事件截距的動差估計
            mu = base * level
            part = event[["event_id", "town_code"]].copy()
            part["expected_oos"] = mu
            part["silence_p_oos"] = nb_cdf(event["n_reports"], mu, alpha, spec.method)
            parts.append(part)
        preds.append(pd.concat(parts))
        row = result.params[[c for c in ["Intercept", *spec.covariates, "alpha"] if c in result.params]]
        row = row.to_frame().T
        row.insert(0, "held_out", held)
        coefs.append(row)
    preds_frame = pd.concat(preds, ignore_index=True)
    preds_frame["silence_factor_nb_oos"] = 1 - preds_frame["silence_p_oos"]
    return preds_frame, pd.concat(coefs, ignore_index=True)


def held_out_metrics(data: pd.DataFrame, preds: pd.DataFrame) -> pd.DataFrame:
    merged = data[["event_id", "event_name", "town_code", "n_reports"]].merge(preds, on=["event_id", "town_code"])
    rows = []
    for (event_id, event_name), part in merged.groupby(["event_id", "event_name"]):
        rho = stats.spearmanr(part["expected_oos"], part["n_reports"]).statistic
        rows.append({
            "event_id": event_id,
            "event_name": event_name,
            "actual_total": int(part["n_reports"].sum()),
            "towns_with_reports": int((part["n_reports"] > 0).sum()),
            "spearman_rho": float(rho) if np.isfinite(rho) else np.nan,
            "n_silent_oos": int((part["silence_p_oos"] < SILENT_THRESHOLD).sum()),
        })
    return pd.DataFrame(rows)

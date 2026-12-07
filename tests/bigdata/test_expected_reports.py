"""M5：NB 分布參數化、樣本外事件截距、係數還原。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from src.bigdata.models import expected_reports as er


@pytest.mark.parametrize("method", ["nb1", "nb2"])
def test_nb_parameterisation_mean_and_variance(method):
    mu, alpha = np.array([0.5, 3.0, 40.0]), 2.0
    n, p = er._nb_params(mu, alpha, method)
    assert stats.nbinom.mean(n, p) == pytest.approx(mu)
    assert stats.nbinom.var(n, p) == pytest.approx(er.nb_var(mu, alpha, method))


def test_cdf_handles_zero_mean():
    # 期望值 0 的鄉鎮：觀察到 0 件不算沉默
    assert er.nb_cdf([0], [0.0], 2.0)[0] == 1.0


def _synthetic(seed: int = 0, n_towns: int = 300) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    for k, level in enumerate([-1.0, 0.5, 1.5]):
        log_pop = rng.normal(10, 1, n_towns)
        rain = rng.gamma(2, 50, n_towns)
        mu = np.exp(level - 8 + 0.8 * log_pop + 0.4 * np.log1p(rain))
        alpha = 3.0  # NB1：Var = μ(1+α)
        y = rng.negative_binomial(mu / alpha, 1 / (1 + alpha))
        rows.append(pd.DataFrame({
            "event_id": f"E{k}", "event_name": f"事件{k}", "year": 2022 + k, "town_code": np.arange(n_towns).astype(str),
            "n_reports": y, "rain_mean_mm": rain, "max_1h_mm": rng.uniform(0, 1, n_towns),
            "flood_area_ratio": rng.uniform(0, 0.001, n_towns), "debris_area_ratio": rng.uniform(0, 0.0001, n_towns),
            "population_total": np.exp(log_pop), "household_count": np.exp(log_pop) / 2.5,
            "elderly_ratio": rng.uniform(0.2, 0.21, n_towns),
        }))
    return er.prepare(pd.concat(rows, ignore_index=True))


def test_main_spec_recovers_coefficients():
    data = _synthetic()
    result = er.fit(data, er.MAIN)
    assert result.params["log_population"] == pytest.approx(0.8, abs=0.12)
    assert result.params["log_rain"] == pytest.approx(0.4, abs=0.12)
    assert result.params["alpha"] == pytest.approx(3.0, rel=0.35)


def test_out_of_sample_event_level_matches_event_total():
    data = _synthetic(seed=1)
    preds, coefs = er.out_of_sample(data, "event_id")
    merged = preds.merge(data[["event_id", "town_code", "n_reports"]], on=["event_id", "town_code"])
    totals = merged.groupby("event_id")[["expected_oos", "n_reports"]].sum()
    assert totals["expected_oos"].to_numpy() == pytest.approx(totals["n_reports"].to_numpy())
    assert len(coefs) == 3
    assert preds["silence_p_oos"].between(0, 1).all()

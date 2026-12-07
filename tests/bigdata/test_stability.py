"""M7：向量化規則公式與比賽版一致、權重抽樣、Moran's I。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.bigdata.evaluation import stability
from src.scoring.silent_risk import apply_silent_risk_scoring


def _components(n: int = 200, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    frame = pd.DataFrame({
        "static_risk_score": rng.uniform(0, 1, n),
        "sensor_realtime_score": rng.uniform(0, 1, n),
        "realtime_event_score": rng.uniform(0, 1, n),
        "sensor_gap_score": rng.uniform(0, 1, n),
        "report_count_6h": rng.integers(0, 5, n).astype(float),
    })
    frame["report_count_24h"] = frame["report_count_6h"] + rng.integers(0, 8, n)
    return frame


def test_vectorised_rule_matches_competition_formula():
    comps = _components()
    expected = apply_silent_risk_scoring(comps)["silent_risk_score"].to_numpy()
    assert stability.rule_score(comps, stability.Weights()) == pytest.approx(expected)


@pytest.mark.parametrize("scheme", ["dirichlet", "uniform"])
def test_sampled_weights_are_valid(scheme):
    rng = np.random.default_rng(1)
    for _ in range(50):
        w = stability.sample_weights(rng, scheme)
        assert w.evidence.sum() == pytest.approx(1)
        assert w.report.sum() == pytest.approx(1)
        assert (w.evidence > 0).all() and 0 <= w.gap_base <= 1


def test_moran_detects_clustered_pattern():
    import geopandas as gpd
    from shapely.geometry import box

    from src.bigdata.evaluation import spatial_autocorr

    cells = [box(x, y, x + 1, y + 1) for x in range(10) for y in range(10)]
    gdf = gpd.GeoDataFrame({"id": [str(i) for i in range(100)]}, geometry=cells)
    gdf, w = spatial_autocorr.queen_weights(gdf, "id")
    clustered = np.array([1.0 if c.centroid.x < 5 else 0.0 for c in gdf.geometry])
    result = spatial_autocorr.global_moran(clustered, w, permutations=199)
    assert result["I"] > 0.5 and result["p_sim"] < 0.01
    noise = np.random.default_rng(0).normal(size=100)
    assert abs(spatial_autocorr.global_moran(noise, w, permutations=199)["I"]) < 0.2

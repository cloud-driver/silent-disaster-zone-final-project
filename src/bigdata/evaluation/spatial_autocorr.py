"""M7-2：全域 Moran's I（Queen 鄰接、permutation）與 LISA。

離島（沒有 Queen 鄰居的多邊形）會讓列標準化權重出現全零列，先剔除再算。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from esda.moran import Moran, Moran_Local
from libpysal.weights import Queen


def queen_weights(gdf, id_col: str):
    """回傳（剔除離島後的 GeoDataFrame, 列標準化 Queen 權重）。"""
    w = Queen.from_dataframe(gdf, ids=gdf[id_col].tolist(), use_index=False, silence_warnings=True)
    if w.islands:
        gdf = gdf[~gdf[id_col].isin(w.islands)].reset_index(drop=True)
        w = Queen.from_dataframe(gdf, ids=gdf[id_col].tolist(), use_index=False, silence_warnings=True)
    w.transform = "r"
    return gdf, w


def spatial_lag(w, values: np.ndarray) -> np.ndarray:
    from libpysal.weights import lag_spatial

    return lag_spatial(w, np.asarray(values, dtype=float))


def global_moran(values: np.ndarray, w, permutations: int = 999, seed: int = 0) -> dict:
    np.random.seed(seed)
    m = Moran(np.asarray(values, dtype=float), w, permutations=permutations)
    return {"I": float(m.I), "expected_I": float(m.EI), "z_sim": float(m.z_sim), "p_sim": float(m.p_sim),
            "n": int(w.n)}


LISA_LABELS = {1: "高-高", 2: "低-高", 3: "低-低", 4: "高-低"}


def lisa_clusters(values: np.ndarray, w, permutations: int = 999, alpha: float = 0.05, seed: int = 0) -> pd.Series:
    np.random.seed(seed)
    local = Moran_Local(np.asarray(values, dtype=float), w, permutations=permutations, seed=seed)
    labels = pd.Series(local.q).map(LISA_LABELS)
    labels[local.p_sim >= alpha] = "不顯著"
    return labels

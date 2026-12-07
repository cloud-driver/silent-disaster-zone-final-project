"""M6-2：排序指標。

- Recall@K：分數最高的 K 個村里中，抓到幾成的陽性村里。
- Precision@K：前 K 名中陽性的比例。
- PR-AUC：average precision（不受陽性率很低影響，比 ROC-AUC 適合）。
- 同分時用 village_id 排序，結果可重現（規則公式在沒有雨的年份常常同分）。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

K_VALUES = (10, 20, 50)
K_SHARES = (0.01, 0.05)


def rank_order(score: np.ndarray, tiebreak: np.ndarray | None = None) -> np.ndarray:
    """回傳由高到低的索引；同分時依 tiebreak（字典序）。"""
    score = np.asarray(score, dtype=float)
    score = np.where(np.isnan(score), -np.inf, score)
    if tiebreak is None:
        tiebreak = np.arange(len(score))
    return np.lexsort((np.asarray(tiebreak), -score))


def recall_at_k(y: np.ndarray, score: np.ndarray, k: int, tiebreak=None) -> float:
    y = np.asarray(y, dtype=bool)
    if y.sum() == 0:
        return np.nan
    top = rank_order(score, tiebreak)[: min(k, len(y))]
    return float(y[top].sum() / y.sum())


def precision_at_k(y: np.ndarray, score: np.ndarray, k: int, tiebreak=None) -> float:
    y = np.asarray(y, dtype=bool)
    top = rank_order(score, tiebreak)[: min(k, len(y))]
    return float(y[top].mean())


def pr_auc(y: np.ndarray, score: np.ndarray) -> float:
    y = np.asarray(y, dtype=bool)
    if y.sum() == 0:
        return np.nan
    score = np.nan_to_num(np.asarray(score, dtype=float), nan=-1e9)
    return float(average_precision_score(y, score))


def ranks(score: np.ndarray, tiebreak=None) -> np.ndarray:
    """每一列的名次（1 = 最高分）。"""
    order = rank_order(score, tiebreak)
    out = np.empty(len(order), dtype=int)
    out[order] = np.arange(1, len(order) + 1)
    return out


def evaluate(y: np.ndarray, score: np.ndarray, tiebreak=None) -> dict:
    y = np.asarray(y, dtype=bool)
    n = len(y)
    row = {"n": n, "n_pos": int(y.sum()), "base_rate": float(y.mean()) if n else np.nan,
           "pr_auc": pr_auc(y, score)}
    for k in K_VALUES:
        row[f"recall@{k}"] = recall_at_k(y, score, k, tiebreak)
        row[f"precision@{k}"] = precision_at_k(y, score, k, tiebreak)
    for share in K_SHARES:
        k = max(1, int(round(n * share)))
        row[f"recall@{share:.0%}"] = recall_at_k(y, score, k, tiebreak)
    return row


def evaluate_frame(frame: pd.DataFrame, label: str, score_cols: dict[str, str],
                   group_cols: list[str], id_col: str = "village_id") -> pd.DataFrame:
    rows = []
    for keys, part in frame.groupby(group_cols):
        keys = keys if isinstance(keys, tuple) else (keys,)
        for method, col in score_cols.items():
            row = dict(zip(group_cols, keys))
            row.update({"label": label, "method": method})
            row.update(evaluate(part[label].to_numpy(), part[col].to_numpy(), part[id_col].to_numpy()))
            rows.append(row)
    return pd.DataFrame(rows)


def bootstrap_pr_auc(y: np.ndarray, score: np.ndarray, n_boot: int = 500, seed: int = 0) -> tuple[float, float]:
    """村里重抽樣的 95% 信賴區間。"""
    y = np.asarray(y, dtype=bool)
    score = np.asarray(score, dtype=float)
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(n_boot):
        idx = rng.integers(0, len(y), len(y))
        if y[idx].any():
            values.append(pr_auc(y[idx], score[idx]))
    return float(np.percentile(values, 2.5)), float(np.percentile(values, 97.5))

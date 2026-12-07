"""M7-1：規則公式權重的 Monte Carlo 擾動。

規則公式（src/scoring/silent_risk.py）的權重：
- 證據：0.55 × 靜態風險 + 0.20 × 感測 + 0.25 × 即時事件
- 通報活動：0.70 × 近 6 小時 + 0.30 × 6–24 小時
- 觀測缺口：base 0.50 + 0.50 × gap

兩種擾動方式：
- dirichlet：三組權重各自從 Dirichlet(c × 原權重) 抽樣（c = 50，平均等於原權重）；base 從 Beta(c × 0.5, c × 0.5) 抽樣。
- uniform：每個權重乘上 U(0.8, 1.2) 再正規化回總和 1；base 乘上 U(0.8, 1.2)。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

EVIDENCE = np.array([0.55, 0.20, 0.25])
REPORT = np.array([0.70, 0.30])
GAP_BASE = 0.50


@dataclass(frozen=True)
class Weights:
    evidence: np.ndarray = field(default_factory=lambda: EVIDENCE.copy())
    report: np.ndarray = field(default_factory=lambda: REPORT.copy())
    gap_base: float = GAP_BASE


def sample_weights(rng: np.random.Generator, scheme: str, concentration: float = 50.0) -> Weights:
    if scheme == "dirichlet":
        return Weights(
            evidence=rng.dirichlet(concentration * EVIDENCE),
            report=rng.dirichlet(concentration * REPORT),
            gap_base=float(rng.beta(concentration * GAP_BASE, concentration * (1 - GAP_BASE))),
        )
    if scheme == "uniform":
        evidence = EVIDENCE * rng.uniform(0.8, 1.2, 3)
        report = REPORT * rng.uniform(0.8, 1.2, 2)
        return Weights(evidence / evidence.sum(), report / report.sum(),
                       float(np.clip(GAP_BASE * rng.uniform(0.8, 1.2), 0, 1)))
    raise ValueError(scheme)


def rule_score(components: pd.DataFrame, w: Weights) -> np.ndarray:
    """向量化的規則公式，與 apply_silent_risk_scoring 在原權重下完全相同。"""
    report_6h = components["report_count_6h"].to_numpy(dtype=float)
    report_24h = np.maximum(components["report_count_24h"].to_numpy(dtype=float), report_6h)
    recent = np.clip(report_6h / 3, 0, 1)
    older = np.clip(np.clip(report_24h - report_6h, 0, None) / 6, 0, 1)
    silence = np.clip(1 - np.clip(w.report[0] * recent + w.report[1] * older, 0, 1), 0, 1)
    evidence = np.clip(
        w.evidence[0] * components["static_risk_score"].to_numpy(dtype=float)
        + w.evidence[1] * components["sensor_realtime_score"].to_numpy(dtype=float)
        + w.evidence[2] * components["realtime_event_score"].to_numpy(dtype=float),
        0, 1,
    )
    gap = np.clip(components["sensor_gap_score"].to_numpy(dtype=float), 0, 1)
    return np.clip(evidence * (w.gap_base + (1 - w.gap_base) * gap) * silence, 0, 1)


def annual_max(components: pd.DataFrame, scores: np.ndarray, keys: pd.DataFrame) -> pd.Series:
    """逐事件分數 → 村里年度最大值，依 keys（village_id, year）的順序回傳。"""
    frame = pd.DataFrame({"village_id": components["village_id"].to_numpy(),
                          "year": components["year"].to_numpy(), "s": scores})
    annual = frame.groupby(["village_id", "year"])["s"].max()
    return annual.reindex(pd.MultiIndex.from_frame(keys[["village_id", "year"]])).fillna(0.0)

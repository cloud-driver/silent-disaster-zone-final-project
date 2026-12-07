"""比賽版神經網路層（已棄用）。

比賽版的 MLPRegressor 拿規則公式算出來的分數當訓練標籤（pseudo-label），
所以 R² 0.9995 只代表它會模仿公式，不代表能預測真實災情；
訓練時用的公式（scripts/train_silent_risk_nn.py 的 compute_rule_label）
也和正式公式（src/scoring/silent_risk.py）不同。

期末專題起，NN 分數只保留在 ``silent_risk_nn_score`` 欄位供歷史對照：
- 正式排序欄位 ``silent_risk_score`` 一律等於規則分數。
- ``model_status`` 固定為 ``deprecated_pseudo_label``。
- 真實標籤的模型改由 M5／M6（NB、LightGBM）提供。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.scoring.silent_risk import assign_level

MODEL_STATUS_DEPRECATED = "deprecated_pseudo_label"
SCORING_MODE_RULE = "rule_based_mvp"
NN_REASON = "正式排序採規則式分數；神經網路分數為偽標籤模型、已棄用，僅供歷史對照"


def attach_deprecated_nn_score(
    frame: pd.DataFrame,
    nn_scores,
) -> pd.DataFrame:
    """把 NN 分數附在 ``silent_risk_nn_score``，正式分數與等級仍完全由規則分數決定。

    ``frame`` 必須已經有規則式的 ``silent_risk_score``（例如 apply_silent_risk_scoring 的輸出）。
    """
    if "silent_risk_score" not in frame.columns:
        raise ValueError("缺少規則式 silent_risk_score，不能附加 NN 分數")

    result = frame.copy()
    rule_score = pd.to_numeric(result["silent_risk_score"], errors="coerce").fillna(0).astype(float)

    result["silent_risk_rule_score"] = rule_score
    result["silent_risk_nn_score"] = np.clip(np.asarray(nn_scores, dtype=float), 0, 1)
    result["silent_risk_score"] = rule_score
    result["silent_risk_level"] = rule_score.apply(assign_level)
    result["scoring_mode"] = SCORING_MODE_RULE
    result["model_status"] = MODEL_STATUS_DEPRECATED
    return result

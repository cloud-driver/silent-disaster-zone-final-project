"""M6-3：LightGBM 村里 × 年淹水預測。

- 特徵：village_year.MODEL_FEATURES（不含同年通報數與標籤）。
- 類別不平衡：scale_pos_weight = 負例數 / 正例數。
- 早停：訓練年內再切，最後一個訓練年當驗證集；選出迭代數後用全部訓練年重訓。
- 超參數只在很小的範圍內搜尋（num_leaves、min_child_samples），以驗證集 PR-AUC 挑選，避免對三年資料過擬合。
"""

from __future__ import annotations

import itertools

import lightgbm as lgb
import numpy as np
import pandas as pd

from src.bigdata.evaluation import cv, metrics

BASE_PARAMS = {
    "objective": "binary",
    # 早停看 average precision：加權後的 logloss 會在前幾輪就開始上升，不適合當早停指標
    "metric": "average_precision",
    "learning_rate": 0.03,
    "feature_fraction": 0.8,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "lambda_l2": 1.0,
    "verbosity": -1,
    "seed": 42,
    "deterministic": True,
    "num_threads": 8,
}
GRID = {"num_leaves": [7, 15, 31], "min_child_samples": [20, 80]}
MAX_ROUNDS = 2000
EARLY_STOP = 100


def _dataset(frame: pd.DataFrame, features: list[str], label: str) -> lgb.Dataset:
    return lgb.Dataset(frame[features], label=frame[label].astype(int), free_raw_data=False)


def _pos_weight(y: pd.Series) -> float:
    pos = float(y.sum())
    return (len(y) - pos) / pos if pos else 1.0


def tune_and_fit(train: pd.DataFrame, features: list[str], label: str) -> tuple[lgb.Booster, dict]:
    inner_train_idx, valid_idx = cv.inner_time_split(train)
    inner, valid = train.iloc[inner_train_idx], train.iloc[valid_idx]
    best = None
    for leaves, min_child in itertools.product(GRID["num_leaves"], GRID["min_child_samples"]):
        params = {**BASE_PARAMS, "num_leaves": leaves, "min_child_samples": min_child,
                  "scale_pos_weight": _pos_weight(inner[label])}
        booster = lgb.train(
            params, _dataset(inner, features, label), num_boost_round=MAX_ROUNDS,
            valid_sets=[_dataset(valid, features, label)],
            callbacks=[lgb.early_stopping(EARLY_STOP, verbose=False)],
        )
        score = metrics.pr_auc(valid[label].to_numpy(), booster.predict(valid[features],
                                                                         num_iteration=booster.best_iteration))
        if best is None or score > best["valid_pr_auc"]:
            best = {"num_leaves": leaves, "min_child_samples": min_child,
                    "best_iteration": max(int(booster.best_iteration), 10), "valid_pr_auc": score}
    params = {**BASE_PARAMS, "num_leaves": best["num_leaves"], "min_child_samples": best["min_child_samples"],
              "scale_pos_weight": _pos_weight(train[label])}
    final = lgb.train(params, _dataset(train, features, label), num_boost_round=best["best_iteration"])
    return final, best


def cross_validate(frame: pd.DataFrame, features: list[str], label: str):
    """留一年：回傳樣本外分數、每 fold 的設定、每 fold 的 booster。"""
    oof = np.full(len(frame), np.nan)
    folds, boosters = [], {}
    for test_year, train_idx, test_idx in cv.leave_one_year_out(frame):
        train, test = frame.iloc[train_idx], frame.iloc[test_idx]
        booster, best = tune_and_fit(train, features, label)
        oof[test_idx] = booster.predict(test[features])
        folds.append({"label": label, "test_year": test_year, **best})
        boosters[test_year] = booster
    return oof, pd.DataFrame(folds), boosters


def shap_importance(boosters: dict, frame: pd.DataFrame, features: list[str]) -> pd.DataFrame:
    """LightGBM 內建 TreeSHAP（pred_contrib）：各 fold 在自己測試年上的平均 |SHAP|，以及 gain。"""
    rows = []
    for test_year, booster in boosters.items():
        test = frame[frame["year"] == test_year]
        contrib = booster.predict(test[features], pred_contrib=True)[:, :-1]
        gain = booster.feature_importance(importance_type="gain")
        for i, name in enumerate(features):
            rows.append({"test_year": test_year, "feature": name,
                         "mean_abs_shap": float(np.abs(contrib[:, i]).mean()),
                         "gain": float(gain[i])})
    out = pd.DataFrame(rows)
    out["gain_share"] = out["gain"] / out.groupby("test_year")["gain"].transform("sum")
    return out

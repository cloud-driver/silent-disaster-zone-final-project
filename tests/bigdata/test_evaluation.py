"""M6：留一年切分不洩漏、排序指標。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.bigdata.evaluation import cv, metrics


def test_leave_one_year_out_never_mixes_years():
    frame = pd.DataFrame({"year": [2022] * 3 + [2023] * 2 + [2024] * 4})
    folds = list(cv.leave_one_year_out(frame))
    assert [f[0] for f in folds] == [2022, 2023, 2024]
    for test_year, train_idx, test_idx in folds:
        assert set(frame["year"].iloc[test_idx]) == {test_year}
        assert test_year not in set(frame["year"].iloc[train_idx])
        assert len(train_idx) + len(test_idx) == len(frame)


def test_inner_split_uses_last_training_year_for_validation():
    train = pd.DataFrame({"year": [2022, 2022, 2024, 2024, 2024]})
    fit_idx, valid_idx = cv.inner_time_split(train)
    assert set(train["year"].iloc[valid_idx]) == {2024}
    assert set(train["year"].iloc[fit_idx]) == {2022}


def test_recall_and_precision_at_k():
    y = np.array([1, 0, 1, 0, 0, 1], dtype=bool)
    score = np.array([0.9, 0.8, 0.7, 0.1, 0.2, 0.05])
    assert metrics.recall_at_k(y, score, 2) == pytest.approx(1 / 3)
    assert metrics.recall_at_k(y, score, 3) == pytest.approx(2 / 3)
    assert metrics.precision_at_k(y, score, 3) == pytest.approx(2 / 3)
    assert metrics.recall_at_k(y, score, 100) == pytest.approx(1.0)


def test_ties_are_broken_by_id_not_by_input_order():
    y = np.array([0, 1], dtype=bool)
    score = np.array([0.5, 0.5])
    # 同分時依 id 字典序：B 排在 A 後面 → 第一名是 A（陰性）
    assert metrics.recall_at_k(y, score, 1, tiebreak=np.array(["A", "B"])) == 0.0
    assert metrics.recall_at_k(y, score, 1, tiebreak=np.array(["B", "A"])) == 1.0
    assert list(metrics.ranks(score, np.array(["B", "A"]))) == [2, 1]


def test_nan_scores_rank_last_and_pr_auc_bounds():
    y = np.array([1, 0, 0], dtype=bool)
    score = np.array([np.nan, 0.2, 0.1])
    assert metrics.recall_at_k(y, score, 2) == 0.0
    assert metrics.pr_auc(np.array([1, 0, 1, 0], dtype=bool), np.array([0.9, 0.1, 0.8, 0.2])) == pytest.approx(1.0)
    assert np.isnan(metrics.pr_auc(np.zeros(3, dtype=bool), np.ones(3)))

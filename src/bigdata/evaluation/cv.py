"""M6-1：以年為 fold 的留一年交叉驗證。

同一場颱風只屬於一個年份，所以按年切就保證同一場颱風不會同時出現在訓練與測試。
"""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np
import pandas as pd


def leave_one_year_out(frame: pd.DataFrame, year_col: str = "year") -> Iterator[tuple[int, np.ndarray, np.ndarray]]:
    years = sorted(frame[year_col].unique())
    if len(years) < 2:
        raise ValueError("至少要兩個年份才能做留一年驗證")
    for test_year in years:
        test_mask = (frame[year_col] == test_year).to_numpy()
        train_idx, test_idx = np.flatnonzero(~test_mask), np.flatnonzero(test_mask)
        assert not set(frame[year_col].iloc[train_idx]) & {test_year}
        yield int(test_year), train_idx, test_idx


def inner_time_split(train: pd.DataFrame, year_col: str = "year") -> tuple[np.ndarray, np.ndarray]:
    """訓練年內再切：最後一個訓練年當驗證集（早停用），其餘當訓練集。"""
    years = sorted(train[year_col].unique())
    valid_mask = (train[year_col] == years[-1]).to_numpy()
    return np.flatnonzero(~valid_mask), np.flatnonzero(valid_mask)

"""M8-4：API 的 scoring_mode。

- rule_based_mvp（預設）：比賽版即時規則公式，行為完全不變。
- lgbm_v1：期末版 LightGBM，村里 × 年淹水風險（2024 留一年樣本外分數）。
- silent_v2：規則公式＋NB 沉默因子（2024 年度最大值）。

新模型是**離線的年度分數**（來源 sample_outputs/bigdata_model_scores.json，
由 scripts/bigdata/export_dashboard.py 產生），不是即時分數；回傳時另外放在
ranking_score，原本的 silent_risk_score 欄位不覆寫，舊 Client 不受影響。
AI 使用界線不變：指揮建議（/advisor）仍只使用規則式分數。
"""

from __future__ import annotations

import json
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODEL_SCORES_PATH = PROJECT_ROOT / "sample_outputs" / "bigdata_model_scores.json"


class ScoringMode(str, Enum):
    rule_based_mvp = "rule_based_mvp"
    lgbm_v1 = "lgbm_v1"
    silent_v2 = "silent_v2"


@lru_cache(maxsize=1)
def load_model_scores(path: str = str(MODEL_SCORES_PATH)) -> dict[str, Any] | None:
    file = Path(path)
    if not file.exists():
        return None
    with open(file, "r", encoding="utf-8") as handle:
        return json.load(handle)


def model_metadata(mode: ScoringMode) -> dict[str, Any]:
    bundle = load_model_scores()
    meta: dict[str, Any] = {"scoring_mode": mode.value}
    if bundle is None:
        return meta
    validation = bundle.get("validation", {})
    meta["validation_scheme"] = validation.get("scheme")
    meta["validation_metrics"] = validation.get("metrics", {}).get(mode.value)
    if mode != ScoringMode.rule_based_mvp:
        meta["model_version"] = bundle.get("model_versions", {}).get(mode.value)
        meta["model_year"] = bundle.get("year")
        meta["model_note"] = bundle.get("notes", {}).get(mode.value)
    return meta


def apply_scoring_mode(rows: list[dict[str, Any]], mode: ScoringMode) -> list[dict[str, Any]]:
    """回傳新串列：每列加上 ranking_score 與 scoring_mode，原欄位不動。"""
    if mode == ScoringMode.rule_based_mvp:
        return [{**row, "ranking_score": row.get("silent_risk_score", 0)} for row in rows]

    bundle = load_model_scores()
    if bundle is None:
        raise FileNotFoundError(str(MODEL_SCORES_PATH))
    scores = bundle["scores"]
    version = bundle.get("model_versions", {}).get(mode.value)
    out = []
    for row in rows:
        entry = scores.get(str(row.get("village_id")), {})
        value = entry.get(mode.value)
        out.append({
            **row,
            "ranking_score": value,
            "scoring_mode": mode.value,
            "model_version": version,
            "model_score_available": value is not None,
            "lgbm_v1_percentile": entry.get("lgbm_v1_percentile"),
        })
    return out


def sort_key(row: dict[str, Any]) -> float:
    value = row.get("ranking_score")
    return float(value) if value is not None else float("-inf")

"""把比賽版規則公式（src/scoring/silent_risk.py）套到歷史資料上。

比賽版是「即時」公式，輸入欄位在歷史資料裡沒有一模一樣的，對應如下（每個村里 × 每場颱風算一次）：

| 規則公式欄位 | 比賽版來源 | 期末版替代 |
|---|---|---|
| static_risk_score | 0.75×(0.6×淹水 + 0.4×土石流) + 0.25×高齡比，皆 min-max | 同公式，min-max 改在全臺已編定村里上做 |
| sensor_gap_score | 村里內有沒有淹水／雨量感測器 | clip(事件期間平均最近測站距離 / 10 km) |
| sensor_realtime_score | 0.7×淹水深度/30cm + 0.3×10 分鐘雨量/10mm | clip(事件最大時雨量 / 40 mm)（只有雨量站） |
| realtime_event_score | 0.45×時雨量/40 + 0.35×坍方 + 0.20×道路事件 | clip(事件最大 24h 雨量 / 200 mm)（豪雨門檻，代替坍方、道路事件） |
| report_count_6h／24h | 該村里 6／24 小時內的通報數 | 所屬鄉鎮該場颱風案件數 ÷ 鄉鎮村里數（案件只到鄉鎮） |

權重（0.55／0.20／0.25、0.70／0.30、0.50）完全沿用比賽版；年度分數取該年各場颱風的最大值。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.scoring.silent_risk import apply_silent_risk_scoring

GAP_FULL_KM = 10.0
RAIN_1H_FULL_MM = 40.0
RAIN_24H_FULL_MM = 200.0


def minmax(series: pd.Series) -> pd.Series:
    series = series.astype(float)
    lo, hi = series.min(), series.max()
    if not np.isfinite(lo) or hi <= lo:
        return pd.Series(0.0, index=series.index)
    return ((series - lo) / (hi - lo)).fillna(0.0)


def static_risk(static: pd.DataFrame) -> pd.DataFrame:
    """static: village_static（只放已編定村里）。回傳 village_id + 三個靜態分數。"""
    out = static[["village_id"]].copy()
    flood = minmax(static["flood_weighted_ratio"].fillna(0))
    debris = minmax(static["debris_area_ratio"].fillna(0))
    vulnerability = minmax(static["elderly_ratio"].fillna(static["elderly_ratio"].median()))
    out["hazard_score"] = 0.6 * flood + 0.4 * debris
    out["vulnerability_score"] = vulnerability
    out["static_risk_score"] = 0.75 * out["hazard_score"] + 0.25 * out["vulnerability_score"]
    return out


def rule_inputs(village_event: pd.DataFrame, static_scores: pd.DataFrame) -> pd.DataFrame:
    """village_event 需有 event_max_1h、event_max_24h、event_mean_nearest_km、reports_per_village。"""
    frame = village_event.merge(static_scores, on="village_id", how="inner")
    frame["sensor_gap_score"] = (frame["event_mean_nearest_km"].fillna(GAP_FULL_KM) / GAP_FULL_KM).clip(0, 1)
    frame["sensor_realtime_score"] = (frame["event_max_1h"].fillna(0) / RAIN_1H_FULL_MM).clip(0, 1)
    frame["realtime_event_score"] = (frame["event_max_24h"].fillna(0) / RAIN_24H_FULL_MM).clip(0, 1)
    frame["report_count_6h"] = frame["reports_per_village"].fillna(0)
    frame["report_count_24h"] = frame["reports_per_village"].fillna(0)
    return frame


def score_rule(frame: pd.DataFrame) -> pd.DataFrame:
    scored = apply_silent_risk_scoring(frame)
    keep = [
        "risk_evidence_score",
        "observation_gap_score",
        "silence_factor",
        "silent_risk_score",
    ]
    return pd.concat([frame, scored[keep]], axis=1)


def score_with_silence(frame: pd.DataFrame, silence: pd.Series) -> pd.Series:
    """同一個規則公式，但把 silence_factor 換成外部的沉默分數（silent_risk_v2 用）。"""
    return (
        frame["risk_evidence_score"]
        * (0.50 + 0.50 * frame["observation_gap_score"])
        * silence.clip(0, 1)
    ).clip(0, 1)

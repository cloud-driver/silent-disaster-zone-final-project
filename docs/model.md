# Model Card: Silent Risk MLP

> ## ⚠ 已棄用（DEPRECATED）
>
> 這個模型是比賽版的偽標籤模型，期末專題起不再使用：
>
> 1. **標籤不是真實災情**：訓練標籤是規則公式算出的分數，R² 0.9995 只代表它學會模仿公式，不能解讀成災情預測能力。
> 2. **訓練公式和正式公式不同**：`scripts/train_silent_risk_nn.py` 的 `compute_rule_label()` 用舊權重（0.45／0.20／0.15／0.20、通報只看有無），正式版是 `src/scoring/silent_risk.py`。
> 3. **處理方式**：`apply_silent_risk_nn.py` 已移出 API 即時更新流程；若仍執行，只會附加 `silent_risk_nn_score`，`silent_risk_score` 維持規則分數，`model_status = deprecated_pseudo_label`（`src/scoring/deprecated_nn.py`，測試 `tests/test_deprecated_nn.py`）。
> 4. **取代方案**：以真實標籤訓練的負二項通報模型與 LightGBM，見 `docs/DEVELOPMENT_PLAN.md` 的 M5／M6。
>
> 以下為比賽版原始內容，保留作為歷史紀錄。

## Model Type

This project uses a small `MLPRegressor` neural network as the scoring layer for silent disaster risk.

## Purpose

The model converts village-level features into a `silent_risk_nn_score`.

It is designed as a replaceable scoring layer. The feature pipeline can stay the same while the model can later be retrained with real disaster labels.

## Important Limitation

The current MVP model is not trained on real disaster ground truth.

It is trained using pseudo-labels generated from the rule-based MVP formula. Therefore, the model should be interpreted as a proof-of-concept AI scoring layer, not as a verified disaster prediction model.

## Features

- static_risk_score
- sensor_gap_score
- sensor_realtime_score
- realtime_event_score
- rainfall_realtime_score
- landslide_realtime_score
- road_realtime_score
- report_count_6h
- report_count_24h
- elderly_ratio
- flood_risk_model
- debris_risk_model

## Output

- silent_risk_nn_score

## Training Command

```bash
python3 scripts/train_silent_risk_nn.py
````

## Inference Command

```bash
python3 scripts/apply_silent_risk_nn.py
```

## Future Training Labels

Future versions should use real labels such as:

* confirmed disaster reports
* field inspection results
* rescue dispatch records
* delayed-report disaster zones
* expert-labeled priority-check villages
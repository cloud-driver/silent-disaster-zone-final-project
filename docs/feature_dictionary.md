# 特徵字典（M4）

重建：`.venv/bin/python scripts/bigdata/build_features.py`（需先跑完 M2 `build_lake.py`、M3 `build_spatial.py`）。

所有表都在 `data/lake/`，`warehouse.duckdb` 有同名 VIEW。時間一律是 UTC+8；`obs_time` 是**該小時的結束時刻**（例如 01:00 代表 00:00–01:00 的雨量）。

## 共用定義

| 名稱 | 定義 |
|---|---|
| 颱風雨量窗 | 氣象署海上警報發布到解除，再往後延 24 小時：`(start, end + 24h]`。地震事件不納入 |
| 村里 | 7,975 個村里，其中 206 個「未編定村里」沒有戶籍人口，模型只用 7,769 個已編定村里 |
| 強降雨門檻 | 大雨 1h ≥ 40 mm、時雨量 ≥ 50 mm、豪雨 24h ≥ 200 mm（`config.py`） |

## 1. `village_hour`（村里 × 小時，209,691,640 列，339 MB）

來源：`village_rain_hourly`（M3 IDW）＋ `events`。依 year／month 分割，月初的 rolling 視窗會讀前一個月最後 23 小時。

| 欄位 | 單位 | 說明 |
|---|---|---|
| village_id | — | 內政部村里代碼 |
| obs_time | 時間 | 小時結束時刻 |
| rain_mm | mm | IDW 內插時雨量 |
| rain_3h／rain_6h／rain_24h | mm | 往前 3／6／24 小時累積（含當小時）。用時間區間（RANGE）算，缺測小時視為 0、不會讓視窗變長 |
| n_stations_used | 站 | 這一小時 IDW 實際用到的測站數（≤ 5） |
| nearest_station_km | km | 當下最近、有回傳有效值的測站距離（動態觀測缺口） |
| event_id | — | 落在某場颱風的雨量窗內就填事件代碼，否則 NULL |

## 2. `township_event`（鄉鎮 × 颱風，368 × 13 = 4,784 列）

NB 預期通報模型（M5）用。中間表 `village_event`（村里 × 颱風，103,637 列）存每個村里在每場颱風的雨量統計。

| 欄位 | 單位 | 計算方式 |
|---|---|---|
| event_id、event_name、year | — | 颱風事件 |
| town_code、county_name、town_name | — | 鄉鎮 |
| n_villages、area_km2 | 個、km² | 鄉鎮內村里數與面積（含未編定村里） |
| population_total、household_count | 人、戶 | 村里人口加總（2026/04 戶政資料） |
| elderly_ratio | 比例 | 65 歲以上人口 ÷ 總人口 |
| population_density | 人/km² | |
| flood_area_ratio | 比例 | 淹水潛勢（24h 350 mm）圖斑面積 ÷ 鄉鎮面積 |
| flood_weighted_ratio | 比例 | 同上但每塊圖斑乘上 class/5（比賽版 flood_risk 的作法），面積加權平均 |
| debris_area_ratio、debris_count | 比例、條 | 土石流潛勢影響範圍面積比、相交的潛勢溪流數 |
| n_active_stations | 站 | 鄉鎮內在雨量窗中回傳過有效值的雨量站 |
| stations_per_100km2 | 站/100 km² | 測站密度 |
| rain_mean_mm／rain_max_mm | mm | 事件累積雨量：村里面積加權平均／村里最大值 |
| max_1h_mm、mean_max_1h_mm | mm | 事件最大時雨量：村里最大值／面積加權平均 |
| max_24h_mm | mm | 事件中最大 24 小時累積（村里最大值） |
| hours_ge40、hours_ge50 | 小時 | 事件中時雨量 ≥ 40／50 mm 的時數（取村里最大值） |
| mean_nearest_km | km | 事件期間平均最近測站距離（面積加權） |
| **n_reports** | 件 | **應變數**：應變中心該場颱風在該鄉鎮的災情案件數 |
| n_reports_water、n_reports_flood | 件 | 只算積淹水＋土石／只算積淹水 |

金門烏坵鄉 30 km 內沒有雨量站，雨量欄位是 NULL（13 列），NB 模型排除。

## 3. `village_year`（村里 × 年，2022–2024，23,305 列）

災情預測模型（M6）用。烏坵 2 個村里沒有雨量，所以是 7,767 × 3。

### 模型特徵（`village_year.MODEL_FEATURES`）

| 欄位 | 單位 | 計算方式 |
|---|---|---|
| annual_rain_mm | mm | 年雨量 |
| max_1h_mm、max_3h_mm、max_24h_mm | mm | 年度最大 1／3／24 小時雨量 |
| hours_ge40、hours_ge50 | 小時 | 年度時雨量 ≥ 40／50 mm 時數 |
| hours_24h_ge200 | 小時 | 24h 累積 ≥ 200 mm（豪雨）的時數 |
| typhoon_rain_mm | mm | 當年所有颱風雨量窗內的累積雨量 |
| typhoon_max_1h_mm、typhoon_max_24h_mm | mm | 颱風期間最大 1／24 小時雨量 |
| n_typhoon_events_ge200 | 場 | 當年 24h 雨量曾達 200 mm 的颱風場數 |
| mean_nearest_km、max_nearest_km | km | 年度平均／最大的最近測站距離（觀測缺口） |
| share_hours_lt5_stations | 比例 | IDW 只湊得到不到 5 站的小時比例 |
| area_km2、population_total、population_density、elderly_ratio | | 靜態，同上 |
| flood_area_ratio、flood_weighted_ratio、flood_max_class | | 淹水潛勢 |
| debris_area_ratio、debris_count、debris_residents_exposed | | 土石流潛勢與影響人數 |

### 標籤

只用 `coord_usable = true` 的災點（排除外島與座標錯誤的點）。

| 欄位 | 定義 | 2022 | 2023 | 2024 |
|---|---|---:|---:|---:|
| flooded_all | 當年有任何災點 | 294（3.8%） | 363（4.7%） | 1,625（20.9%） |
| **flooded_indep** | 當年有非 EMIC 災點（**主標籤**） | 143（1.8%） | 144（1.9%） | 468（6.0%） |

### 規則公式與不可當特徵的欄位

| 欄位 | 說明 |
|---|---|
| silent_risk_score | 比賽版規則公式，每場颱風算一次（`village_event_score` 表），年度取最大值。欄位對應見 `src/bigdata/features/rule_score.py` 開頭 |
| risk_evidence_score、static_risk_score | 規則公式的中間分數 |
| town_reports_typhoon、town_reports_water | 所屬鄉鎮當年颱風案件數。**洩漏欄位**：它決定了「沉默」，也和 EMIC 災點同源，不能當 LightGBM 特徵 |
| n_points_all、n_points_indep、n_points_emic | 災點數（標籤來源） |

## 洩漏檢查（M4-5）

- 所有雨量特徵只用當年資料；靜態特徵（潛勢、人口）不隨年份變動。
- `tests/bigdata/test_features.py::test_model_features_exclude_labels_and_same_year_reports` 確認 `MODEL_FEATURES` 不含標籤、災點數、案件數與規則分數。
- 跨年驗證時以年為 fold（M6-1），同一場颱風不會同時出現在訓練與測試。
- 剩下的已知風險：人口是 2026 年的戶籍資料，不是當年的；潛勢圖也是最新版。這兩者三年間變化很小，報告中註明。

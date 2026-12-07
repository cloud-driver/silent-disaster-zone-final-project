# 期末專題開發計劃：沉默災區偵測（多年颱風資料驗證版）

> 依據：[`docs/proposal/沉默災區偵測.pdf`](proposal/沉默災區偵測.pdf)（巨量資料分析期末提案）
> 起點：比賽版 [`silent-disaster-zone-api`](https://github.com/cloud-driver/silent-disaster-zone-api)（本 repo 的 git 歷史即從它延續）
> 期末 repo：<https://github.com/cloud-driver/silent-disaster-zone-final-project>
> 報告時段志願：① 2026/12/15 ② 2026/12/14 ③ 2027/1/4

---

## 0. 目標與成功標準

### 要回答的兩個問題

1. **「沉默」能不能被量化？** 用多年颱風事件的雨量與災情案件，估計每個鄉鎮在某場颱風「應有」的通報數；實際通報明顯偏低者就是沉默區。這個估計取代比賽版手動訂的 `silence_factor`。
2. **模型能不能比規則公式更準？** 以獨立的淹水災點當標籤，比較 LightGBM 與比賽版規則公式（`src/scoring/silent_risk.py`），看哪個能把事後確認有災情的村里排得更前面。

### 要修掉的比賽版問題

| # | 比賽版問題 | 期末版怎麼處理 |
|---|---|---|
| P1 | 只有單一時間點、178 列 | 擴到全臺約 7,700 村里 × 3 年逐時雨量（約 2 億列） |
| P2 | 權重手動訂、沒驗證 | 用真實災點標籤做跨年驗證，報 Recall@K、PR-AUC |
| P3 | NN 拿規則分數當標籤（R² 0.9995 只是在模仿公式），訓練公式又和正式版不同 | NN 降為歷史附錄，`model_status` 標成 `deprecated_pseudo_label`；新模型一律用真實標籤 |

### 成功標準（Definition of Done）

- [x] 三張特徵表（村里 × 小時、鄉鎮 × 事件、村里 × 年）可由一個指令從原始資料重建。
- [x] 負二項模型能輸出每個「鄉鎮 × 事件」的期望通報數、實際通報數與沉默分數。
- [x] LightGBM 與規則公式在同一套跨年驗證下比較，結果表含 Recall@10/20/50 與 PR-AUC。
- [x] Monte Carlo 權重擾動的 Kendall τ 分布圖，以及 Moran's I 結果。
- [x] 儀表板能重播 2024 山陀兒、康芮颱風期間的花蓮，並排顯示兩種方法的前 20 名，疊上 2024 年災點。
- [x] pandas 與 DuckDB 跑同一個 geojoin 的效能比較表。
- [x] 簡報與書面報告。

---

## 1. 資料清單

| 代號 | 資料 | 來源 | 粒度 | 年份 | 用途 |
|---|---|---|---|---|---|
| R | 雨量觀測 | 氣象署 CODiS／[data.gov.tw 9177](https://data.gov.tw/dataset/9177) | 測站 × 小時 | 2022–2024 | 降雨強度特徵 |
| E | 應變中心災情案件 | 消防署 [111](https://data.gov.tw/dataset/173934)、[112](https://data.gov.tw/dataset/173935)、[113](https://data.gov.tw/dataset/173936) 年 | 鄉鎮 × 事件（15 個颱風與地震） | 2022–2024 | 被通報的災情（NB 模型的應變數） |
| F | 近 5 年淹水災點 | 國科會 [data.gov.tw 130016](https://data.gov.tw/dataset/130016) | TWD97 座標點 × 年 | 近 5 年 | 獨立災情標籤（LightGBM 的 y） |
| S | 淹水／土石流潛勢、村里界、人口與高齡比 | 比賽版已整理（`scripts/normalize_*`） | 村里 | 靜態 | 風險與脆弱度特徵 |
| T | 颱風事件時間窗 | 氣象署颱風資料庫（警報發布～解除） | 事件 | 2022–2024 | 切事件窗、對齊雨量與災情 |

**規模估算**：7,700 村里 × 26,304 小時（2022–2024，含 2024 閏年）≈ 2.03 億列。

**粒度限制（報告裡要寫明）**：災情案件只到鄉鎮，災點只有年份。所以兩個模型分開做在不同粒度，災點**無法**精準對到某一場颱風。

---

## 2. 目標目錄結構（新增部分）

```text
silent-disaster-zone-final-project/
├── data/                       # 全部 gitignore
│   ├── raw/{rainfall,disaster_cases,flood_points,typhoon_tracks}/
│   ├── lake/                   # Parquet 資料湖
│   │   ├── rainfall_hourly/year=YYYY/month=M/*.parquet
│   │   ├── disaster_cases/year=YYYY/*.parquet
│   │   └── flood_points/*.parquet
│   └── warehouse.duckdb
├── src/bigdata/
│   ├── ingest/                 # 原始檔 → Parquet
│   ├── spatial/                # DuckDB spatial：IDW、點落面
│   ├── features/               # 三張特徵表
│   ├── models/                 # expected_reports.py (NB)、flood_lgbm.py
│   ├── evaluation/             # metrics.py、cv.py、stability.py、spatial_autocorr.py
│   └── config.py               # 路徑、年份、事件清單
├── scripts/bigdata/            # 每步一支 CLI，外加 run_all.py
├── benchmarks/geojoin_pandas_vs_duckdb.py
├── notebooks/                  # EDA 與報告圖
├── dashboard/                  # 地圖重播儀表板
├── reports/{figures,tables}/   # 報告用的圖表輸出
└── tests/bigdata/
```

比賽版的 `src/api`、`src/scoring` 等保留不動，期末版是加在旁邊，最後再接回 API。

---

## 3. 開發項目（WBS）

> 編號格式 `階段-序號`。⏱ 是預估工時。★ = 12/15 報告前一定要完成的 MVP 項目。

### M0 專案整理與環境 ⏱ 0.5 天

- [x] **M0-1** ★ repo 轉移：clone 比賽版、`origin` 改指向期末 repo、保留 `upstream` 指向比賽版。
- [x] **M0-2** ★ 加入相依套件：`duckdb`、`pyarrow`、`statsmodels`、`lightgbm`、`scipy`、`libpysal`、`esda`、`matplotlib`、`folium` 或 `pydeck`（分成 `requirements-bigdata.txt`，不影響 API 部署）。
- [x] **M0-3** ★ `.gitignore` 加上 `data/lake/`、`*.parquet`、`*.duckdb`。
- [x] **M0-4** `src/bigdata/config.py`：資料根目錄、年份範圍、座標系（TWD97 = EPSG:3826、WGS84 = EPSG:4326）、事件清單路徑。
- [x] **M0-5** 比賽版 NN 處理（P3）：`docs/model.md` 加註「偽標籤、已棄用」，`model_status` 改成 `deprecated_pseudo_label`，並補一則測試確認正式排序不使用 NN 分數。

### M1 資料取得 ⏱ 1.5 天

- [x] **M1-1** ★ 雨量：寫 `ingest/fetch_rainfall.py` 下載 2022–2024 全臺測站逐時雨量。要處理分批下載、斷點續傳、原始檔 SHA256 記錄。
  - 驗收：測站數、每站時數覆蓋率報表；缺值率 > 30% 的測站列入清單。
- [x] **M1-2** ★ 測站中繼資料：站號、經緯度、啟用／撤站日期（IDW 內插時只用當時有運作的測站）。
- [x] **M1-3** ★ 災情案件：下載 111–113 年三份 CSV，統一欄位名稱（三年欄位可能不同），對應到鄉鎮代碼。
  - 驗收：事件清單（15 個颱風與地震）× 鄉鎮的案件數交叉表。
- [x] **M1-4** ★ 淹水災點：下載後檢查座標系（TWD97 → 轉 EPSG:3826 幾何），保留年份欄。
- [x] **M1-5** 颱風事件時間窗：整理 2022–2024 各颱風的警報起訖時間，存成 `data/raw/typhoon_tracks/events.csv`（event_id、name、start、end、type）。地震事件標記 `type=earthquake`，NB 模型只用颱風。
- [x] **M1-6** 全臺村里界與人口：比賽版只做花蓮，要擴到全臺（重用 `src/ingest/village_boundary.py`、`population.py`，拿掉花蓮篩選）。潛勢資料也要確認有全臺版本。
- [x] **M1-7** `docs/data_sources.md`：每份資料的網址、下載日期、授權、欄位說明、已知問題。

### M2 Parquet 資料湖 ⏱ 1 天

- [x] **M2-1** ★ `src/bigdata/lake/rainfall.py`（DuckDB COPY … PARTITION_BY）：原始檔 → `rainfall_hourly/year=/month=/`，欄位 `station_id, obs_time (UTC+8), precip_mm, qc_flag`。用 pyarrow 串流寫入，不要整批載入記憶體。
- [x] **M2-2** ★ 雨量清理：負值、儀器錯誤代碼（如 -998、-999 這類特殊值）改成 NULL；單小時 > 200 mm 標記為可疑。
- [x] **M2-3** ★ 災情案件、災點 → Parquet。
- [x] **M2-4** `warehouse.duckdb`：建 VIEW 指向 Parquet（`read_parquet(..., hive_partitioning=true)`），並 `INSTALL spatial; LOAD spatial;`。
- [x] **M2-5** 資料品質報告（改用可重跑的腳本 `scripts/bigdata/report_quality.py` → `docs/data_quality.md`）：每月列數、缺值率、測站數變化、颱風期間缺口、縣市測站密度。

### M3 空間對應（DuckDB spatial）⏱ 1.5 天

- [x] **M3-1** ★ 村里代表點：每個村里的 centroid（或 point-on-surface，避免不規則多邊形的中心落在界外）。
- [x] **M3-2** ★ 雨量 IDW 內插：每個村里取最近 k 個（預設 k=5）**當下有資料**的測站，權重 `1/d^p`（p=2），搜尋半徑上限 30 km。
  - 作法：先算一次「村里 × 最近測站」的距離表（7,700 × k），再逐月與雨量表 join 後加權彙總，避免 2 億列 × 全測站的笛卡兒積。
  - 輸出：`village_rain_hourly`（village_id、obs_time、rain_mm、n_stations_used、nearest_station_km）。
  - `nearest_station_km` 同時就是「觀測缺口」特徵，取代比賽版的 `sensor_gap_score`。
- [x] **M3-3** ★ 淹水災點點落面：`ST_Contains(village_geom, point)` → 村里 × 年的災點數。
- [x] **M3-4** 災情案件 → 鄉鎮：用鄉鎮代碼或名稱對應（處理「臺／台」、改制前後名稱）。
- [x] **M3-5** ★ 效能基準 `benchmarks/geojoin_pandas_vs_duckdb.py`：同一個點落面（災點 × 村里），分別用 geopandas `sjoin` 與 DuckDB spatial，記錄時間與記憶體峰值。有時間的話再加上「雨量 × 村里」的 IDW 比較，並列出 1×、10×、100× 資料量的曲線。
  - 結果與 IDW 統計見 [`docs/spatial.md`](spatial.md)；重建用 `scripts/bigdata/build_spatial.py`。

### M4 特徵表 ⏱ 1 天

- [x] **M4-1** ★ `village_hour`（村里 × 小時）：rain_mm、rolling 3h／6h／24h 累積、事件旗標 event_id。
- [x] **M4-2** ★ `township_event`（鄉鎮 × 事件）：
  - 降雨：事件期間累積雨量（村里平均與最大值）、最大時雨量、≥ 50 mm/h 的時數。
  - 暴露與脆弱度：淹水潛勢面積比、土石流潛勢面積比、人口、65 歲以上比例、測站密度。
  - 應變數：該事件該鄉鎮的災情案件數 `n_reports`。
- [x] **M4-3** ★ `village_year`（村里 × 年）：
  - 特徵：年度最大時雨量、最大 24h 累積、超過門檻的時數、颱風期間累積雨量、潛勢、人口、高齡比、`nearest_station_km`，以及所屬鄉鎮的年度通報數。
  - 標籤（兩種，見下方「標籤決策」）：
    - `flooded_all = 可用災點數 > 0`（全部來源）
    - `flooded_indep = 非 EMIC 可用災點數 > 0`（淹水感測、新聞、輿情、AI 辨識、水利署等）
  - 兩種標籤都只用 `coord_usable = True` 的點。
  - 規則公式分數：把比賽版 `apply_silent_risk_scoring` 套在同一組特徵上（缺的即時欄位以年度雨量特徵替代，對應方式寫進文件）。
- [x] **M4-4** 特徵字典 `docs/feature_dictionary.md`：欄位、單位、計算方式、來源表。
- [x] **M4-5** 洩漏檢查：`village_year` 的特徵只能用當年的資料；鄉鎮通報數不能直接當特徵預測同年災點（它是用來定義「沉默」的，要另外處理，見 M6-4）。
  - 完成：欄位與規則公式對應見 [`docs/feature_dictionary.md`](feature_dictionary.md)；重建用 `scripts/bigdata/build_features.py`。

### M5 預期通報模型（鄉鎮 × 事件，負二項迴歸）⏱ 1 天

- [x] **M5-1** ★ `models/expected_reports.py`：statsmodels `NegativeBinomial` GLM，
  `n_reports ~ log(累積雨量) + 最大時雨量 + 潛勢面積比 + log(人口) + 高齡比`，以 log(人口) 或 log(戶數) 當 offset 另跑一版比較。
- [x] **M5-2** ★ 過度離散檢定：先跑 Poisson，用 deviance／df 證明需要 NB；報 α 值。
- [x] **M5-3** ★ 沉默分數：`silence_z = (實際 − 期望) / sqrt(Var)` 或用 NB 的 CDF 算「實際通報這麼少」的機率 `P(Y ≤ y_obs)`；機率 < 0.1 定義為沉默鄉鎮。
- [x] **M5-4** 留一事件驗證：每次拿掉一場颱風訓練，再預測該場，確認係數穩定。
- [x] **M5-5** 產出：係數表（含 IRR 與信賴區間）、各事件沉默鄉鎮清單、花蓮縣的沉默鄉鎮地圖。
- [x] **M5-6** 用 NB 的沉默分數取代規則公式的 `silence_factor`，做成 `silent_risk_v2`，進入 M6 一起比較。
  - 完成。模型改為 **NB1＋事件固定效果**（計畫原始的無固定效果 NB2 判不出任何沉默鄉鎮），理由與結果見 [`docs/expected_reports.md`](expected_reports.md)。

### M6 災情預測模型（村里 × 年，LightGBM）⏱ 1.5 天

> **標籤決策（2026-12-07 確認）**：淹水災點 71% 來自 EMIC，與災情案件同一通報系統。驗證時**兩種標籤都報**——`flooded_all`（全部災點）與 `flooded_indep`（只用非 EMIC 災點）——並**以 `flooded_indep` 為主要結論**；`flooded_all` 當作對照，說明 EMIC 標籤會如何高估「有人通報地區」的表現。

- [x] **M6-1** ★ 驗證切分 `evaluation/cv.py`：**以年為 fold 的留一年交叉驗證**（2022／2023／2024 輪流當測試年），確保同一場颱風不會同時出現在訓練與測試。
- [x] **M6-2** ★ `evaluation/metrics.py`：Recall@K（K = 10、20、50，以及前 1%／5% 村里）、PR-AUC、基準陽性率。全臺與花蓮分開報，`flooded_all` 與 `flooded_indep` 兩種標籤也分開報。
- [x] **M6-3** ★ `models/flood_lgbm.py`：LightGBM 二元分類，處理類別不平衡（`scale_pos_weight` 或 focal），早停用訓練年內的時間切分。超參數小範圍搜尋就好，不要過擬合三年的資料。
- [x] **M6-4** ★ 比較組（同一套 fold、同一組指標，兩種標籤各跑一次；LightGBM 也分別用兩種標籤訓練）：
  1. 比賽版規則公式（`silent_risk_score`）
  2. 只用雨量的基準（年最大時雨量排序）
  3. `silent_risk_v2`（規則公式 + NB 沉默因子）
  4. LightGBM
- [x] **M6-5** ★ 「沉默災區實際樣本」：村里當年有**非 EMIC** 災點（`flooded_indep`）、但所屬鄉鎮 NB 沉默機率 < 0.1。列出清單並看各方法把它們排在第幾名，這是本專題最核心的一張表。只用非 EMIC 災點，是因為 EMIC 災點本身就是「有人通報」的結果，用它定義沉默會循環論證。
- [x] **M6-6** 可解釋性：SHAP 或 LightGBM gain importance；和規則公式權重對照（例如模型認為觀測缺口比 0.5 重還是輕）。
- [x] **M6-7** 校準曲線（reliability diagram），判斷分數能不能解讀成機率。
  - 完成，結果見 [`docs/flood_model.md`](flood_model.md)：非 EMIC 標籤下規則公式 PR-AUC 0.035（≈ 隨機 0.032），LightGBM 0.090；M6-5 另加「沉默鄉鎮內」的公平比較。

### M7 穩定度與空間分析 ⏱ 0.5 天

- [x] **M7-1** ★ Monte Carlo 權重擾動 `evaluation/stability.py`：規則公式的權重（0.55／0.20／0.25、0.70／0.30、0.50）各自以 Dirichlet 或 ±20% 均勻擾動，跑 1,000 次，計算每次排名與原排名的 Kendall τ，畫分布圖；同時統計前 20 名村里的出現頻率。
- [x] **M7-2** ★ Moran's I `evaluation/spatial_autocorr.py`：對模型殘差與沉默分數算全域 Moran's I（Queen 鄰接權重），用 permutation（999 次）求 p 值；有時間的話加 LISA 熱點圖。
- [x] **M7-3** 若殘差有顯著空間群聚 → 加入鄰近村里雨量／災點的空間落後特徵再跑一次 M6，報告差異。
  - 完成，結果見 [`docs/stability_spatial.md`](stability_spatial.md)：權重擾動下排名穩定（τ 中位數 0.93），但 PR-AUC 最高只到 0.040；空間落後特徵讓 LightGBM PR-AUC 從 0.090 升到 0.109。

### M8 儀表板與 API 整合 ⏱ 1 天

- [x] **M8-1** ★ `dashboard/`：花蓮地圖（folium／pydeck 或沿用 `silent_zone_console_local/index.html` 的前端），時間軸滑桿重播：
  - 2024 山陀兒（Krathon，約 9/29–10/4）
  - 2024 康芮（Kong-rey，約 10/29–11/1）
  - 圖層：逐時內插雨量、鄉鎮沉默分數、2024 年災點。
- [x] **M8-2** ★ 並排兩欄：規則公式前 20 名 vs 新模型前 20 名，命中災點的村里標色；顯示各自的 Recall@20。
- [x] **M8-3** 由 DuckDB 預先輸出成 GeoJSON／Parquet 給前端，不要在前端讀 2 億列。
- [x] **M8-4** API 整合：比賽版 FastAPI 新增 `scoring_mode=lgbm_v1`／`silent_v2`，回傳時附上模型版本與驗證指標；規則式仍為預設，AI 使用界線不變。
- [x] **M8-5** 儀表板也顯示 M3-5 的 pandas vs DuckDB 執行時間表。

### M9 測試與可重現性 ⏱ 0.5 天（分散在各階段）

- [x] **M9-1** ★ `scripts/bigdata/run_all.py`：一鍵從 raw → lake → features → models → reports，每步可單獨跑、可跳過已完成的步驟。
- [x] **M9-2** 單元測試：IDW（已知座標手算對照）、Recall@K、CV 切分不洩漏（同年不跨 fold）、點落面邊界案例。
- [x] **M9-3** 小型 fixture 資料（1 個縣、1 個月），讓 CI 和老師可以不下載全量資料就跑完整流程。
- [x] **M9-4** 原有 `tests/` 必須持續通過（`pytest`）。
- [x] **M9-5** 每次產出記錄 run manifest（沿用 `src/runtime/run_manifest.py`）：資料版本、參數、指標。

### M10 報告與簡報 ⏱ 1 天

- [x] **M10-1** ★ 簡報（約 10–15 分鐘，15 張，講稿在備忘稿）：問題 → 比賽版的三個問題 → 資料與規模 → 管線 → NB 結果 → LightGBM vs 規則公式 → 沉默災區實際樣本 → Demo → 限制。
- [x] **M10-2** ★ Demo 腳本與備援錄影（現場網路或資料載入失敗時用）。
- [x] **M10-3** 書面報告：方法、結果表、圖、限制（粒度不一致、災點只有年份、通報≠災情、三年樣本少）。
- [x] **M10-4** README 改寫：期末版定位、如何重現、結果摘要。

---

## 4. 時程

今天是 2026/12/07。第一志願報告日 12/15，只剩 8 天，所以分兩段：**12/14 前完成 ★ 項目（可報告的 MVP）**，1/4 前補齊其餘項目與書面報告。

| 日期 | 主要工作 | 對應項目 | 當天結束時要有 |
|---|---|---|---|
| 12/07（一） | repo 轉移、環境、開始下載 | M0、M1-1～M1-4 | 下載腳本在背景跑 |
| 12/08（二） | 完成下載、事件時間窗、全臺村里界 | M1 | 原始資料齊全、資料來源文件 |
| 12/09（三） | Parquet 資料湖、清理 | M2 | DuckDB 可查詢 3 年雨量 |
| 12/10（四） | IDW、點落面、效能基準 | M3 | `village_rain_hourly`、benchmark 數字 |
| 12/11（五） | 三張特徵表 | M4 | 特徵表 + 特徵字典 |
| 12/12（六） | NB 模型 | M5 | 沉默鄉鎮清單、係數表 |
| 12/13（日） | LightGBM、跨年驗證、比較表、Monte Carlo、Moran's I | M6、M7-1、M7-2 | 核心結果表 |
| 12/14（一） | 儀表板、簡報、彩排（若被排在 12/14，這天就是報告日，簡報需提前到 12/13 晚上完成） | M8-1、M8-2、M10-1、M10-2 | 可 Demo 的版本 |
| 12/15（二） | **報告** | — | — |
| 12/16～1/03 | 補完非 ★ 項目、API 整合、測試、書面報告 | M7-3、M8-4、M9、M10-3 | 完整版 |
| 1/04 | 第三志願報告日／最終繳交 | — | — |

---

## 5. 風險與備案

| 風險 | 影響 | 備案 |
|---|---|---|
| CODiS 逐時雨量下載量大或有頻率限制 | M1 延誤 | 先下載花蓮與周邊縣市跑通流程，全臺資料在背景補齊；報告時註明規模 |
| 三年災情案件欄位不一致 | M3-4、M5 | 先做欄位對照表，無法對應的鄉鎮列出來人工處理 |
| 災點只有年份，無法對到單一颱風 | 標籤雜訊 | 明確定義為「村里 × 年」任務；儀表板只說「對照 2024 年災點」，不宣稱是該颱風造成 |
| 陽性樣本太少（村里 × 年淹水比例很低） | 指標不穩 | 報告用 Recall@K、PR-AUC 而非 accuracy；附 bootstrap 信賴區間 |
| 只有 3 個年度 fold | 驗證變異大 | 每個 fold 結果都列出，不只報平均 |
| 2 億列超出筆電記憶體 | M3、M4 卡住 | 一律用 DuckDB 逐月處理並寫回 Parquet，不載入 pandas；設定 `memory_limit` 與 `temp_directory` |
| **（M1 發現）淹水災點 71% 來自 EMIC，與災情案件同一通報系統** | 「沉默災區」驗證有循環論證風險：沒人通報的地方本來就不會有 EMIC 災點 | M6 分開報兩種標籤：全部災點、只用非 EMIC 災點（淹水感測、新聞、輿情等）；M6-5 的沉默樣本以非 EMIC 標籤為主。見 `docs/data_sources.md` |
| 模型沒有贏規則公式 | 結論 | 這本身就是有效結論：報告規則公式在哪些情況夠用、模型在哪些村里比較好 |

---

## 6. Git 工作流

- `origin` = 期末 repo（本 repo），`upstream` = 比賽版 `silent-disaster-zone-api`（唯讀參考）。
- 每個階段開一個 branch（如 `feat/m2-parquet-lake`），完成後合併回 `main` 並推到 `origin`。
- 原始資料與 Parquet 不進 git；只提交程式、文件、小型 fixture 與報告用的圖表。

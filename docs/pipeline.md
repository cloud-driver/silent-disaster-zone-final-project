# M9 一鍵管線、fixture 與 run manifest

## 1. 一鍵重跑（M9-1）

```bash
.venv/bin/python scripts/bigdata/run_all.py --list     # 各步驟是否已完成
.venv/bin/python scripts/bigdata/run_all.py            # 跳過已完成的步驟，從缺的地方接著跑
```

`run_all.py` 依序呼叫既有的 `scripts/bigdata/*.py`，每一步是獨立子行程：

| 步驟 | 腳本 | 完成的判斷 |
|---|---|---|
| `fetch_rainfall` | `fetch_rainfall.py` | `data/raw/rainfall/hourly/` 有檔案（需網路，預設不跑） |
| `fetch_typhoons` | `fetch_typhoon_warnings.py` | `events.csv` 存在（需網路，預設不跑） |
| `disasters` | `prepare_disaster_records.py` | `data/interim/bigdata/*.csv` |
| `lake` | `build_lake.py` | `rainfall_hourly`、`villages`、`warehouse.duckdb` |
| `quality` | `report_quality.py` | `m2_rainfall_qc_by_year.csv` |
| `spatial` | `build_spatial.py` | `village_static`、`village_flood_year`、每個月份的 `village_rain_hourly` |
| `features` | `build_features.py` | 每個月份的 `village_hour`、`village_year` |
| `expected_reports` | `run_expected_reports.py` | `village_year_v2`、`m5_model_comparison.csv` |
| `flood_models` | `run_flood_models.py` | `village_year_scored`、`m6_results_summary.csv` |
| `stability` | `run_stability_spatial.py` | `m7_moran.csv`、`m7_monte_carlo_summary.csv` |
| `dashboard` | `export_dashboard.py` | `dashboard/data.js`、`bigdata_model_scores.json` |

常用參數：

| 參數 | 作用 |
|---|---|
| `--from STEP` | 從這一步起全部重跑（前面的步驟不碰） |
| `--until STEP` | 跑到這一步為止 |
| `--only STEP …` | 只考慮這幾步；加 `--force` 才會重算已完成的 |
| `--force` | 選到的步驟一律重跑 |
| `--fetch` | 包含下載步驟 |
| `--quick` | M7 蒙地卡羅只跑 50 次 |

某一步失敗就停下，manifest 記為 `failed`；修好後直接再跑一次，已完成的步驟會略過。
M3-5 的 pandas vs DuckDB 基準測試（`benchmarks/`）不在管線內，因為它故意重複做同一件事、要跑數分鐘。

## 2. 小型 fixture（M9-3）

```bash
.venv/bin/python scripts/bigdata/run_all.py --fixture --clean   # 約 20 秒
```

`tests/fixtures/bigdata/raw/`（3.8 MB，已進版控）是從全量資料切出來的花蓮縣子集，結構與 `data/raw/` 相同：

| 內容 | 數量 |
|---|---:|
| 雨量站／逐時雨量檔（gzip） | 97 站／231 檔 |
| 月份 | 2022-09、2023-07、2024-09、2024-10 |
| 颱風事件 | 軒嵐諾、梅花、杜蘇芮、山陀兒、康芮 |
| 村里（圖資）／災情案件／淹水災點 | 180／2,528／165 |

計畫寫的是「1 個縣、1 個月」，實際取了 4 個月：留一年交叉驗證至少要三個年份，NB 事件固定效果也要好幾場颱風，只有 1 個月的話 M5、M6 根本跑不起來。

`--fixture` 透過環境變數把所有路徑導到 `data/fixture_run/`（可用 `--workdir` 改），不會動到正式的 lake、報表與儀表板：

| 環境變數 | fixture 的值 |
|---|---|
| `BIGDATA_RAW_DIR` | `tests/fixtures/bigdata/raw` |
| `BIGDATA_DATA_DIR` | `<workdir>/data` |
| `BIGDATA_OUTPUT_DIR` | `<workdir>` |
| `BIGDATA_MONTHS` | `2022-09,2023-07,2024-09,2024-10` |

這些變數也可以單獨用，例如只重跑某幾個月份的 IDW。fixture 的數字**不能拿來解讀**：只有 178 個村里、每年 6–11 個陽性，例如 LightGBM 的 PR-AUC 會跳到 0.35，那只是小樣本的結果，報告一律用全量數字。表格裡的 scope 欄仍寫「全臺」，是因為腳本把整份輸入當作全國；manifest 的 `data_mode` 會標 `fixture`。

重做 fixture（需要全量 `data/raw` 與 `data/lake`）：

```bash
.venv/bin/python scripts/bigdata/make_fixture.py
```

為了讓 fixture 能跑完，順手修了兩個只在小資料才會出現的問題：

- **NB 不收斂**：梅花颱風在花蓮 0 筆通報，該事件的固定效果趨向 −∞，Newton 法不會宣告收斂。現在 Newton 沒收斂時改用 BFGS 接著找（對數概似與 Newton 停下的位置相同）；全量資料 Newton 本來就收斂，結果不變。
- **輸出資料夾不存在**：各腳本開頭先建立 `reports/tables`、`reports/figures`；沒有基準測試表時儀表板的基準表留空。

## 3. 單元測試（M9-2、M9-4）

```bash
.venv/bin/python -m pytest -q        # 72 個測試，約 25 秒（含 fixture 端到端）
```

| 項目 | 測試檔 |
|---|---|
| IDW：已知座標手算權重、半徑、k 上限、該小時沒資料的測站不算 | `tests/bigdata/test_idw.py` |
| Recall@K、Precision@K、同分以 village_id 決定、NaN 排最後 | `tests/bigdata/test_evaluation.py` |
| CV 不洩漏：同一年不會同時出現在訓練與測試、內層驗證用訓練集最後一年 | `tests/bigdata/test_evaluation.py` |
| 點落面邊界：共用邊、共用頂點、外框邊上、所有村里之外 | `tests/bigdata/test_point_in_polygon.py` |
| 管線：月份環境變數、步驟選擇、fixture 從 raw 跑到儀表板再續跑 | `tests/bigdata/test_pipeline.py` |
| 比賽版原有測試 | `tests/test_*.py` |

點落面原本只用 `ST_Contains`，剛好落在兩村共同邊界上的點兩邊都不算「包含」而被丟掉。改用 `ST_Intersects` 後再挑一個村里（優先嚴格在內部者，其次 village_id 較小者）。全量資料 8,646 個點的對應結果與修改前完全相同（實際上沒有點剛好壓在邊界上），但之後新增的資料不會再默默遺失。

## 4. Run manifest（M9-5）

每次執行 `run_all.py` 都會寫：

- `reports/run_manifest_bigdata.json`：最近一次（進版控）
- `data/runs/bigdata/<run_id>.json`：每次一份（不進版控）

格式沿用 `src/runtime/run_manifest.py`（`schema_version`、`run_id`、`pipeline_status`、`created_at`／`generated_at`）並加上：

| 欄位 | 內容 |
|---|---|
| `git` | commit 與工作目錄是否有未提交的修改 |
| `parameters` | 研究期間、月份、雨量門檻、IDW（k、次方、半徑）、規則公式、NB 規格與沉默門檻、LightGBM 特徵與超參數格點 |
| `data_versions` | 每個原始資料來源的檔案數、位元組數與內容 SHA-256；資料一變，雜湊就變 |
| `steps` | 每一步 `ok`／`skipped_done`／`failed`／`not_selected`、耗時、指令 |
| `lake` | 每張 lake 表的列數（讀 Parquet metadata，不掃資料） |
| `metrics` | M5 各規格 AIC／α／沉默組數、M6 各方法 PR-AUC／Recall、M7 Kendall τ 中位數與 Moran's I |

路徑一律記成相對專案根目錄的路徑，不含本機使用者目錄。全量資料算一次雜湊（約 600 MB）約 2 秒。

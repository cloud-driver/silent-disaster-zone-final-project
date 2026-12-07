# M8 儀表板與 API 整合

## 1. 怎麼跑

```bash
# 1) 由 lake 預先輸出前端資料（約 10 秒）
.venv/bin/python scripts/bigdata/export_dashboard.py

# 2) 用任何靜態伺服器開啟（data.js 要走 HTTP，不能直接用 file:// 開）
python3 -m http.server 8765 --directory dashboard
# 瀏覽器開 http://localhost:8765
```

`export_dashboard.py` 會產生兩個檔：

| 檔案 | 大小 | 內容 |
|---|---:|---|
| `dashboard/data.js` | 0.40 MB | 花蓮村里／鄉鎮邊界（簡化 40 m、投影成 SVG 座標）、97 個雨量站、2024 年災點、兩場颱風逐時村里雨量與測站可用性、鄉鎮沉默結果、規則與新模型前 20 名、全國指標、M3-5 基準測試 |
| `sample_outputs/bigdata_model_scores.json` | 0.63 MB | 全臺 7,767 個村里的 `lgbm_v1`／`silent_v2` 分數、模型版本、留一年驗證指標，給 API 用 |

前端不讀 Parquet，也不碰 2 億列的 `village_hour`；所有彙總都在 DuckDB 先做完（M8-3）。

## 2. 畫面

- **事件**：2024 山陀兒（TY202418）、2024 康芮（TY202421），時間軸可播放或拖曳，雨量可切「逐時」或「累積」。
- **地圖圖層**：村里雨量（藍色單色階）、鄉鎮外框（被 NB 模型判為沉默的鄉鎮畫橘色）、雨量站（實心＝該小時有資料）、2024 年災點。
- **兩欄前 20 名**（M8-2）：左邊是比賽版規則公式；右邊可切 LightGBM（2024 留一年樣本外）或 silent_v2。命中 2024 年災點的村里打 ✓，標題列出 Recall@20。
- **表格**：該事件的鄉鎮沉默結果、全國留一年指標、pandas vs DuckDB 執行時間（M8-5）。

標籤只說「對照 2024 年災點」，不宣稱災點是該颱風造成（災點只有年份）。

花蓮的 Recall@20（非 EMIC 標籤，花蓮 2024 年有 11 個淹水村里）：

| 事件 | 規則公式 | LightGBM 2024 | silent_v2 |
|---|---:|---:|---:|
| 山陀兒 | 0.09（1/11） | 0.36（4/11） | — |
| 康芮 | 0.00 | — | 0.09 |

LightGBM 是年度分數，兩場颱風共用同一份排名；規則公式與 silent_v2 依事件重算。

## 3. API：`scoring_mode`（M8-4）

`GET /silent-risk` 與 `GET /silent-risk/top` 新增 query 參數 `scoring_mode`：

| 值 | 意義 |
|---|---|
| `rule_based_mvp`（預設） | 比賽版即時規則公式，行為與原本完全相同 |
| `lgbm_v1` | LightGBM 村里 × 年淹水風險（2024 留一年樣本外分數） |
| `silent_v2` | 規則公式＋NB 沉默因子（2024 年度最大值） |

- 每列多回 `ranking_score`（`/top` 依它排序）與 `scoring_mode`；新模型另附 `model_version`、`model_score_available`、`lgbm_v1_percentile`。原本的 `silent_risk_score` 不覆寫。
- `meta` 附上 `model_version`、`validation_scheme`、`validation_metrics`（PR-AUC、Recall@5%、基準陽性率）與模型說明。
- 不合法的值回 422；`bigdata_model_scores.json` 不存在時回 503 並提示先跑匯出腳本。
- 新模型是**離線年度分數**，不會隨 `refresh=true` 即時更新。AI 指揮建議（`/advisor`）仍只用規則式分數，AI 使用界線不變。

實作在 `src/api/model_scores.py`，測試在 `tests/test_api_scoring_mode.py`。

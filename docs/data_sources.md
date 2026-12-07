# 資料來源與已知問題（M1）

> 下載日期：2026-12-07。原始資料都放在 `data/raw/`（gitignore，不進 git），用下列腳本重建。

## 重建指令

```bash
python3 scripts/bigdata/fetch_rainfall.py            # 雨量＋測站清單（約 2.5 小時，可中斷續傳）
python3 scripts/bigdata/prepare_disaster_records.py  # 災情案件、淹水災點整理（需先手動下載，見下）
python3 scripts/bigdata/fetch_typhoon_warnings.py    # 颱風警報期間 → events.csv
gh release download v0.1.0-mvp -R cloud-driver/silent-disaster-zone-api -p raw_data_minimal.zip -D release_assets
shasum -a 256 -c release_assets/raw_data_minimal.sha256
unzip -n release_assets/raw_data_minimal.zip 'data/raw/village_boundary/*' 'data/raw/population/*' 'data/raw/flood_potential/*' 'data/raw/debris_flow/*' -d .

# M2：Parquet 資料湖、DuckDB 倉儲、品質報告（需 .venv）
.venv/bin/python scripts/bigdata/build_lake.py
.venv/bin/python scripts/bigdata/report_quality.py
```

災情案件與淹水災點直接用 curl 下載（網址見下表），存成
`data/raw/disaster_cases/disaster_cases_{111,112,113}.csv`、`data/raw/flood_points/flood_points_5y.csv`。

## 資料總表

| 代號 | 資料 | 來源／網址 | 存放位置 | 規模 |
|---|---|---|---|---|
| R | 測站逐時雨量 2022–2024 | 氣象署 CODiS（`https://codis.cwa.gov.tw/api/station`，網頁 StationData 背後的 API） | `data/raw/rainfall/hourly/YYYY-MM/<站號>.csv` | 770 站、25,807 個站×月檔、18,825,162 列（605 MB） |
| R | 測站清單 | CODiS `api/station_list` | `data/raw/rainfall/stations.csv`、`station_list.json` | 1,268 站（含已撤站） |
| E | 災情案件 111–113 年 | 消防署，data.gov.tw [173934](https://data.gov.tw/dataset/173934)、[173935](https://data.gov.tw/dataset/173935)、[173936](https://data.gov.tw/dataset/173936) | `data/raw/disaster_cases/` | 57,677 筆（去重後） |
| F | 近 5 年淹水災點 | 國科會，data.gov.tw [130016](https://data.gov.tw/dataset/130016) | `data/raw/flood_points/flood_points_5y.csv` | 8,838 點（2021–2025） |
| T | 颱風警報期間 | 氣象署颱風資料庫 `https://rdc28.cwa.gov.tw/TDB/public/warning_typhoon_list/` | `data/raw/typhoon_tracks/events.csv` | 13 個颱風＋2 場地震 |
| S | 村里界 | 國土測繪中心 VILLAGE_NLSC_1150407（比賽版 Release `raw_data_minimal.zip`） | `data/raw/village_boundary/` | 7,975 個多邊形、22 縣市、368 鄉鎮 |
| S | 村里人口與年齡 | 內政部 115 年 4 月（opendata11504M030） | `data/raw/population/` | 7,770 村里 |
| S | 淹水潛勢（24 小時 350 mm） | 經濟部水利署 Flood_350mm_24HR | `data/raw/flood_potential/` | 1,739 圖斑、22 縣市 |
| S | 土石流影響範圍 | 農業部 debris1745_20250114 | `data/raw/debris_flow/` | 1,884 範圍、17 縣市 |

data.gov.tw 的「雨量資料」（[9177](https://data.gov.tw/dataset/9177)，O-A0002-001）只有**當下**的觀測，沒有歷史資料，所以改用 CODiS。

## 各資料細節

### R 雨量（CODiS）

- 請求：`POST api/station`，`type=report_date`、`stn_type` 為 `cwb`（局屬）／`auto_C0`（自動氣象站）／`auto_C1`（自動雨量站）／`agr`（農業站）。
- 單次最多約 30 天（720 小時），超過回 500，所以每站每月拆成兩次請求。
- **時間是 hour-ending、UTC+8**：`2024-10-01T01:00:00` 是 00:00–01:00 的雨量；查詢區間為 (start, end]。每月檔案保留 (月初, 下月初]。
- 只保留 `Precipitation.Accumulation`（mm）與品質旗標 `Accumulationf`；其他氣象欄位不落地（全欄位約 15 GB）。
- 選站條件：設站期間與 2022–2024 重疊。局屬 35、農業 80、自動站 655（C0 503、C1 151、其他 1），共 770 站。
- 下載順序：花蓮 → 宜蘭 → 臺東 → 南投 → 其他，中途中斷也能先做 Demo 區域。
- 下載耗時 2 小時 16 分（3.2 件／秒，4 執行緒、請求間隔 0.15 秒），0 失敗。中途 Wi‑Fi 短暫斷線，靠重試接住。
- 重建：`python3 scripts/bigdata/check_rainfall_completeness.py` 產生 `data/raw/rainfall/completeness.csv`（每站每月的列數、缺漏、負值代碼）。

#### 完整性（2026-12-07 檢查）

| 項目 | 數值 |
|---|---|
| 列數 / 應有 | 18,825,162 / 18,857,808（**99.83%**） |
| 小時數不足的站×月 | 280（完全空白 26）。全部刪掉重抓一次，結果完全相同 → 是 CODiS 端本來就缺，不是下載問題 |
| 其中設站或撤站當月 | 77（例如一批 C0E520、C0F930 等站 2024-01-08 撤站） |
| 其他缺漏 | 203 個站×月、共 7,184 小時；集中在 2023-12、2024-10（山陀兒期間）、2024-05 |
| 花蓮縣 58 站 | **100%** 完整 |
| 空值 | 59,463 |
| 負值代碼（2.11%） | `-9.8` ×55,410、`-999.1` ×48,675、`-999.5` ×66,841、`-999.6` ×226,240 |

M2 清理規則（已對照 CODiS 前端 `Common/global.js` 的特殊值表確認，實作在 `src/bigdata/lake/rainfall.py`）：
- `-9.8`＝雨跡 T → 0.0 mm（`qc_code = trace`）。
- `-9.5`、尾數 1／5／9 的 `-999.x`＝故障 X → NULL（`fault`）。
- 尾數 6 的 `-999.6`＝累積於後 & → NULL（`accum_later`）；下一筆有效值標 `is_accumulated`、`accum_hours`。
- 尾數 7＝不明 / → NULL（`unknown`）。
- **時間**：CODiS 把每天第 24 小時記成 `23:59`（不是隔天 `00:00`），轉 Parquet 時統一成整點。
- 2024-10 有站在山陀兒期間缺資料，可能正是颱風造成的停電或斷訊。這也是一種「觀測缺口」，M3 計算 `n_stations_used` 時會反映出來。

### E 災情案件

- 欄位：序號、災害名稱、發生時間、縣市、鄉鎮市區、災情類別（「大類-細類」）。**只到鄉鎮**，沒有座標。
- 15 個事件：颱風 13 個（2022：軒嵐諾、梅花、尼莎；2023：瑪娃、杜蘇芮、卡努、蘇拉、海葵、小犬；2024：凱米、山陀兒、康芮、天兔），地震 2 場（0918、0403 花蓮）。
- 111 年檔案裡有 1 筆 2023 年瑪娃颱風的案件，和 112 年檔案重複，已刪除。同一檔案內時間、地點、類別都相同的列是不同案件（如地震時同區多棟建物），保留。
- 案件時間常超出警報期間（例如康芮颱風警報 11/1 解除，案件到 11/5），M4 切事件窗時要往後延長（暫定 +72 小時）。
- 2024 年案件量（凱米 18,719、康芮 11,989）遠高於 2022 年，可能有通報系統使用習慣的變化，NB 模型要加年份或事件固定效果。

### F 淹水災點 ⚠ 標籤獨立性

- 欄位：FID、year、X_97、Y_97（TWD97 TM2）、source。**只有年份**，無法對到單一颱風。
- **來源有 71% 是 EMIC**（消防署應變管理資訊雲端服務），和災情案件是同一個通報系統。提案原本寫「獨立的災情標籤」，但 EMIC 災點其實就是「有人通報」的結果。直接拿來驗證「沉默」會有循環論證：沒人通報的地方，本來就不會有 EMIC 災點。
- 比較獨立的來源：淹水感測（2,303 點）、新聞媒體、輿情、AI 辨識、水利署等。
- 座標問題（已在 `coord_status` 標記）：
  - 2023 年 191 點 X 被 Y 值蓋掉（X == Y），無法修復 → `invalid_x_equals_y`。
  - 1 點座標為 0；金門 16 點、馬祖 5 點用 121 分帶表示，位置正確但需另外處理。
  - `coord_usable` = 本島或澎湖且座標正常。

| 年 | 可用（EMIC） | 可用（非 EMIC） | 不可用 |
|---|---|---|---|
| 2021 | 1,166 | 641 | 5 |
| 2022 | 229 | 203 | 1 |
| 2023 | 374 | 196 | 196 |
| 2024 | 3,654 | 711 | 0 |
| 2025 | 726 | 725 | 11 |

### T 颱風事件時間窗

- 颱風：海上警報發布～解除。地震：災情案件的第一筆～最後一筆時間。
- 13 個颱風全部對得上災情案件的事件名稱。

### S 靜態資料

- 村里界、人口是 2026 年版本，研究期間是 2022–2024：期間內若有村里合併或改名會對不上。人口用 2026 年值當近似；若時間允許，改抓 111–113 年各年底的村里人口。
- 村里界 7,975 個多邊形 vs 人口 7,770 村里：差異多為無人口或山地的區塊，M3 對應時列出未對上的清單。

## 已知限制總覽

1. 災情案件只到鄉鎮、災點只有年份，因此兩個模型分別在「鄉鎮 × 事件」與「村里 × 年」兩種粒度。
2. EMIC 災點與災情案件同源，驗證時需分開報「全部災點」與「非 EMIC 災點」兩種標籤的結果。
3. 雨量測站分布不均，山區稀疏；IDW 內插時記錄最近測站距離，同時當作觀測缺口特徵。
4. 空間整合（村里點、災點對位、IDW）的涵蓋情況與效能基準見 [`spatial.md`](spatial.md)。

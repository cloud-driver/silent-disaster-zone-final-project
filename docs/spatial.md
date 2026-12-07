# M3 空間整合

重建指令（需先完成 M2）：

```bash
.venv/bin/python scripts/bigdata/build_spatial.py              # villages → assign → idw → views
.venv/bin/python scripts/bigdata/build_spatial.py idw --overwrite
.venv/bin/python benchmarks/geojoin_pandas_vs_duckdb.py        # 效能基準（約 2 分鐘）
```

所有運算都在 DuckDB spatial 裡完成，座標一律 EPSG:3826（TWD97 TM2，單位公尺），輸出寫回 `data/lake/`，並在 `warehouse.duckdb` 建立同名 VIEW。

## 產出表

| 表 | 列數 | 說明 |
|---|---:|---|
| `village_points` | 7,975 | 村里代表點（`ST_PointOnSurface`，保證落在村里內）；`is_assigned = false` 的 206 筆是「未編定村里」 |
| `village_static` | 7,975 | 人口、65 歲以上比例、人口密度、淹水潛勢面積／比例／最高等級、土石流潛勢面積／比例／條數／影響人數 |
| `townships` | 368 | 鄉鎮界（由村里 union 而來） |
| `disaster_cases_town` | 57,677 | 災情案件加上 `town_code`，**0 筆對不到** |
| `flood_points_village` | 8,646 | 淹水災點加上 `village_id`、`town_code`；只有 `coord_usable` 的點參與點落面 |
| `village_flood_year` | 3,840 | 村里 × 年災點數：`n_points_all`、`n_points_indep`（非 EMIC，主標籤）、`n_points_emic`、`n_points_sensor` |
| `idw_candidates` | 115,919 | 每個村里 30 km 內最近 15 個測站（平均 14.5 個） |
| `village_rain_hourly` | 209,691,640 | 村里逐時 IDW 雨量，依 year/month 分割，65 MB |

### 涵蓋情況

- **人口**：7,769 個已編定村里全部對到戶政人口；206 個未編定村里（山區、河川地、離島無人區）沒有人口，後續建模時排除。
- **淹水災點**：8,625 個可用點全部落在村里內（2,648 個村里有過災點，非 EMIC 點 2,476 個）。唯一沒有對到的是一筆座標落在馬祖外海、`coord_usable = false` 的 EMIC 點。
- **IDW**：7,973／7,975 個村里有雨量。缺的兩個是高雄市旗津區的未編定區（東沙、南沙），30 km 內沒有測站。

## IDW 雨量內插

- 參數：k = 5、權重 `1/d²`、搜尋半徑 30 km、最小距離 0.1 km（避免測站就在代表點上時權重爆掉）。
- 「當下有資料」：先排除 `precip_mm IS NULL`（故障、缺測、累計待補），再對每個 (村里, 時間) 用 `min_by(struct, dist, k)` 取最近 k 站，所以測站斷線時會自動改用下一近的測站。
- 為了控制記憶體，每月再切成 2 天一塊寫入暫存表（整月一次算在 16 GB 下會 OOM），每月約 4 秒，36 個月共約 140 秒、峰值約 2.1 GB。
- 輸出欄位 `n_stations_used`、`nearest_station_km` 同時當作「觀測缺口」特徵：

| 用到的測站數 | 列數 | 比例 |
|---:|---:|---:|
| 5 | 201,943,991 | 96.31% |
| 4 | 375,305 | 0.18% |
| 3 | 2,143,279 | 1.02% |
| 2 | 3,843,594 | 1.83% |
| 1 | 1,385,471 | 0.66% |

最近測站距離平均 2.57 km、P95 5.33 km、最遠 29.37 km。

## 效能基準：geopandas vs DuckDB 點落面

把 8,625 個淹水災點各加上 500 m 隨機擾動複製成 1×、10×、100×、1000×，對 7,975 個村里做點落面；每個方法、每個規模都在獨立子行程跑 3 次取中位數，用 `ru_maxrss` 量峰值記憶體，並確認兩種方法對到的點數完全相同。

![benchmark](../reports/figures/m3_geojoin_benchmark.png)

| 點數 | geopandas join (s) | DuckDB join (s) | geopandas 端到端 (s) | DuckDB 端到端 (s) | geopandas 峰值 (MB) | DuckDB 峰值 (MB) |
|---:|---:|---:|---:|---:|---:|---:|
| 8,625 | 0.021 | 0.029 | 0.32 | 0.16 | 325 | 225 |
| 86,250 | 0.070 | 0.258 | 0.38 | 0.39 | 341 | 260 |
| 862,500 | 0.489 | 0.604 | 0.94 | 0.76 | 691 | 267 |
| 8,625,000 | 6.36 | 5.75 | 8.29 | 5.94 | 4,519 | 573 |

原始數據：`reports/tables/m3_geojoin_benchmark.csv`。

解讀：

- 小資料量時 geopandas 的 STRtree 純 join 比較快（DuckDB 有建立查詢計畫與 R-tree 的固定成本）。
- 到 860 萬點時 DuckDB 的 join 反超，端到端（含讀 Parquet）快 28%。
- 最大的差別在記憶體：geopandas 要把所有點變成 shapely 物件放進記憶體，峰值隨資料量線性成長到 4.5 GB；DuckDB 用串流處理，峰值只有 573 MB，約 1/8。2 億列的雨量表因此只能走 DuckDB。

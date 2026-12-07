# Demo 腳本（M10-2）

報告總長 10–15 分鐘，Demo 約 2 分鐘，放在簡報第 13 張。簡報每張的講稿在投影片的備忘稿裡。

## 1. 報告前（前一天）

```bash
cd silent-disaster-zone-final-project
.venv/bin/python scripts/bigdata/export_dashboard.py      # 有全量資料時才需要；data.js 已在 repo
python3 -m http.server 8765 --directory dashboard
```

- 用瀏覽器開 <http://localhost:8765>，確認地圖和兩欄前 20 名都有出來。
- 把下面三個網址各開一個分頁，現場直接切換，不用點按鈕找畫面：

| 分頁 | 網址 | 畫面 |
|---|---|---|
| A | `http://localhost:8765/#ev=0&t=0` | 山陀兒第一個小時，準備按播放 |
| B | `http://localhost:8765/#ev=0&rain=cum&t=999` | 山陀兒結束時的事件累積雨量 |
| C | `http://localhost:8765/#ev=1&right=v2&rain=cum&t=999` | 康芮結束時，右欄切成 silent_risk_v2 |

網址參數：`ev`（0 山陀兒、1 康芮）、`t`（第幾小時，超過會停在最後一小時）、`rain`（`hour` 時雨量／`cum` 累積）、`label`（`indep` 非 EMIC／`all` 全部災點）、`right`（`lgbm`／`v2`）。

- 儀表板只讀本機的 `data.js`，不需要網路；地圖底圖也是內建的村里邊界。

## 2. 現場流程（約 2 分鐘）

| 時間 | 畫面 | 要講的話 |
|---|---|---|
| 0:00 | 分頁 A，按 ▶ 播放 | 「這是 2024 年山陀兒颱風期間的花蓮，每一格是一個村里，顏色是逐時內插的雨量；三角形是雨量站，實心代表那個小時有資料。」 |
| 0:20 | 播放中 | 「雨從南邊山區進來。注意橘色框的三個鄉鎮：花蓮市、新城、吉安。照雨量和人口，模型預期花蓮市有 55 筆通報，實際只有 8 筆，新城是 0 筆，所以被判成沉默。」 |
| 0:45 | 切到分頁 B | 「這是整場颱風的累積雨量。右邊兩欄是前 20 名，打勾的是 2024 年真的淹水的村里。」 |
| 1:00 | 指左欄 | 「比賽版規則公式的前 20 名大多在南部山區，只命中卓溪村 1 個，Recall@20 是 0.09。」 |
| 1:15 | 指右欄 | 「LightGBM 命中 4 個：吉安南昌、玉里大禹、花蓮主權、壽豐共和，Recall@20 是 0.36。」 |
| 1:30 | 滑鼠移到吉安鄉南昌村 | 「每個村里可以看雨量、兩種方法的名次，還有鄉鎮的實際與預期通報。」 |
| 1:45 | （可略）分頁 C | 「康芮颱風也一樣可以看；右欄切成 silent_risk_v2，是規則公式乘上 NB 的沉默因子。」 |
| 2:00 | 回簡報 | 「要提醒的是，災點只有年份，所以只能說是 2024 年淹水的村里，不能說是這場颱風造成的。」 |

## 3. 出狀況時

| 狀況 | 備援 |
|---|---|
| 本機伺服器起不來 | 直接講簡報第 13 張的截圖（`reports/figures/m8_dashboard_krathon.png`），數字都在上面 |
| 投影電腦不能跑 Python | 播放 `reports/demo/demo_backup_replay.mp4`（16 秒：山陀兒逐 3 小時重播，接著康芮），邊播邊照上表講 |
| 被問到全國結果 | 簡報第 10 張：規則公式 PR-AUC 0.035、LightGBM 0.090 |
| 被問到怎麼重現 | `run_all.py --fixture`，20 秒跑完花蓮小樣本（見 [`pipeline.md`](pipeline.md)） |

備援影片由 `dashboard/index.html` 的網址參數逐小時截圖後合成；需要重做時，在伺服器開著的狀態下執行：

```bash
C="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
mkdir -p /tmp/frames
"$C" --headless=new --hide-scrollbars --window-size=1600,1000 --virtual-time-budget=3000 \
  --screenshot=/tmp/frames/f0000.png "http://localhost:8765/#ev=0&t=0"
# 對每個 t 重複，再用 ffmpeg 合成：
ffmpeg -framerate 6 -i /tmp/frames/f%04d.png -vf format=yuv420p -c:v libx264 reports/demo/demo_backup_replay.mp4
```

## 4. 可能被問的問題

| 問題 | 回答重點 |
|---|---|
| 為什麼不用 accuracy？ | 陽性率只有 3%，全部猜「沒淹水」就有 97% accuracy。所以看 PR-AUC 和 Recall@K。 |
| EMIC 災點為什麼排除？ | 71% 的災點來自 EMIC，也就是應變中心的通報系統。用它來驗證「沒人通報」會循環論證。 |
| 規則公式調權重能不能救？ | 權重擾動 1,000 次，最好的一組 PR-AUC 也只有 0.040。問題在公式缺資訊，不在權重。 |
| 為什麼用 NB1 不用 NB2？ | NB1 的 AIC 較低、PIT 較接近均勻；不加事件固定效果的 NB2 一組沉默都抓不到。 |
| 分數可以當機率嗎？ | 不行。LightGBM 有類別加權，分數只能排序。 |
| 為什麼用 DuckDB？ | 860 萬點落面時記憶體只要 geopandas 的八分之一；2 億列雨量可以逐月串流處理。 |

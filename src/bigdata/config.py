"""期末專題（巨量資料）共用設定：路徑、年份、座標系。"""

from __future__ import annotations

from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
LAKE_DIR = DATA_DIR / "lake"
WAREHOUSE_PATH = DATA_DIR / "warehouse.duckdb"

RAINFALL_RAW_DIR = RAW_DIR / "rainfall"
RAINFALL_HOURLY_RAW_DIR = RAINFALL_RAW_DIR / "hourly"
STATIONS_CSV = RAINFALL_RAW_DIR / "stations.csv"
STATION_LIST_JSON = RAINFALL_RAW_DIR / "station_list.json"

DISASTER_CASES_RAW_DIR = RAW_DIR / "disaster_cases"
FLOOD_POINTS_RAW_DIR = RAW_DIR / "flood_points"
TYPHOON_EVENTS_CSV = RAW_DIR / "typhoon_tracks" / "events.csv"

# 研究期間：2022–2024（民國 111–113 年）
STUDY_START = date(2022, 1, 1)
STUDY_END = date(2024, 12, 31)

# 座標系
CRS_TWD97 = "EPSG:3826"  # TWD97 / TM2 zone 121，災點與距離計算
CRS_WGS84 = "EPSG:4326"  # 測站經緯度、網頁地圖

# 下載優先順序：先花蓮與周邊，流程卡住時至少有 Demo 區域的資料。
PRIORITY_COUNTIES = ["花蓮縣", "宜蘭縣", "臺東縣", "南投縣"]

# 事件雨量窗：颱風警報期間再往後延 24 小時（警報解除後常仍有外圍環流降雨）
EVENT_RAIN_TAIL_HOURS = 24

# 年度強降雨門檻（中央氣象署：豪雨 = 24h ≥ 200 mm 或 3h ≥ 100 mm；大雨 = 1h ≥ 40 mm）
HEAVY_RAIN_1H_MM = 40
EXTREME_RAIN_1H_MM = 50
TORRENTIAL_RAIN_24H_MM = 200

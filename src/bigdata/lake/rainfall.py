"""M2-1／M2-2：CODiS 逐時雨量 CSV → Parquet 資料湖（依年月分區），同時清理特殊值。

時間：obs_time 為 hour-ending（UTC+8）；CODiS 原始資料把每天第 24 小時記成 23:59，
這裡統一改成隔天 00:00。hour_start = obs_time − 1 小時。

特殊值（對照 CODiS 前端 https://codis.cwa.gov.tw/Common/global.js 的 SpecialVal）：

| 原始值 | CODiS 符號 | 意義 | 清理後 precip_mm | qc_code |
|---|---|---|---|---|
| -9.8 | T | 雨跡（微量，< 0.5 mm） | 0.0 | trace |
| -9.5 | X | 故障 | NULL | fault |
| < -90，尾數 1／5／9 | X | 故障 | NULL | fault |
| < -90，尾數 6 | & | 累積於後：雨量併入下一筆有效值 | NULL | accum_later |
| < -90，尾數 7 | / | 不明 | NULL | unknown |
| 空白 | -- | 無資料 | NULL | missing |
| ≥ 0 | | 正常 | 原值 | ok |

「累積於後」之後的第一筆非 accum_later 紀錄，其值包含前面幾小時的雨量：
標記 ``is_accumulated = TRUE``、``accum_hours`` = 涵蓋小時數（含自己）。
計算最大時雨量時要排除這些列，計算累積雨量時則照常加總。

另外單小時 > 200 mm 且不是承接累積的值，標記 ``is_suspicious``（臺灣時雨量紀錄約 180–200 mm 等級），不刪除。
"""

from __future__ import annotations

from pathlib import Path

import duckdb

SUSPICIOUS_MM_PER_HOUR = 200.0

QC_CASE = """
CASE
    WHEN raw_value IS NULL THEN 'missing'
    WHEN raw_value >= 0 THEN 'ok'
    WHEN raw_value = -9.8 THEN 'trace'
    WHEN raw_value = -9.5 THEN 'fault'
    WHEN raw_value < -90 AND right(printf('%.1f', raw_value), 1) IN ('1', '5', '9') THEN 'fault'
    WHEN raw_value < -90 AND right(printf('%.1f', raw_value), 1) = '6' THEN 'accum_later'
    WHEN raw_value < -90 AND right(printf('%.1f', raw_value), 1) = '7' THEN 'unknown'
    ELSE 'unknown'
END
"""


def cleaned_rainfall_sql(source_glob: str) -> str:
    """回傳清理後逐時雨量的 SELECT（不含輸出）。source_glob 指向 hourly/*/*.csv。"""
    return f"""
WITH raw AS (
    SELECT
        station_id,
        -- CODiS 把每天第 24 小時記成 23:59（而不是隔天 00:00），統一成整點
        CASE
            WHEN minute(CAST(obs_time AS TIMESTAMP)) = 59
                THEN CAST(obs_time AS TIMESTAMP) + INTERVAL 1 MINUTE
            ELSE CAST(obs_time AS TIMESTAMP)
        END AS obs_time,
        TRY_CAST(NULLIF(NULLIF(precip_mm, ''), 'None') AS DOUBLE) AS raw_value,
        NULLIF(NULLIF(precip_flag, ''), 'None') AS source_flag
    FROM read_csv(
        '{source_glob}',
        header = true,
        columns = {{
            'station_id': 'VARCHAR',
            'obs_time': 'VARCHAR',
            'precip_mm': 'VARCHAR',
            'precip_flag': 'VARCHAR'
        }}
    )
),
coded AS (
    SELECT *, {QC_CASE} AS qc_code
    FROM raw
),
grouped AS (
    -- 每遇到一筆「不是累積於後」的紀錄，序號 +1。
    -- 累積於後的列與前一筆有效列同序號，因此「下一個序號」的列就是承接累積雨量的列。
    SELECT
        *,
        SUM(CASE WHEN qc_code = 'accum_later' THEN 0 ELSE 1 END)
            OVER (PARTITION BY station_id ORDER BY obs_time ROWS UNBOUNDED PRECEDING) AS seq
    FROM coded
),
accum_runs AS (
    SELECT station_id, seq + 1 AS receiving_seq, COUNT(*) AS n_accum
    FROM grouped
    WHERE qc_code = 'accum_later'
    GROUP BY station_id, seq
)
SELECT
    g.station_id,
    g.obs_time,
    g.obs_time - INTERVAL 1 HOUR AS hour_start,
    CASE
        WHEN g.qc_code = 'ok' THEN g.raw_value
        WHEN g.qc_code = 'trace' THEN 0.0
        ELSE NULL
    END AS precip_mm,
    g.raw_value,
    g.qc_code,
    g.source_flag,
    (a.n_accum IS NOT NULL AND g.qc_code IN ('ok', 'trace')) AS is_accumulated,
    CASE
        WHEN a.n_accum IS NOT NULL AND g.qc_code IN ('ok', 'trace') THEN a.n_accum + 1
        ELSE 1
    END AS accum_hours,
    -- 承接累積的值本來就會很大，不算可疑
    (g.qc_code = 'ok' AND g.raw_value > {SUSPICIOUS_MM_PER_HOUR} AND a.n_accum IS NULL) AS is_suspicious,
    -- 分區用「該小時的開始時刻」，讓 2024-02-01 00:00（＝1 月最後一小時）留在 1 月
    year(g.obs_time - INTERVAL 1 HOUR) AS year,
    month(g.obs_time - INTERVAL 1 HOUR) AS month
FROM grouped AS g
LEFT JOIN accum_runs AS a
    ON a.station_id = g.station_id AND a.receiving_seq = g.seq
"""


def build_rainfall_lake(
    con: duckdb.DuckDBPyConnection,
    source_dir: Path,
    lake_dir: Path,
) -> dict:
    """把 source_dir/YYYY-MM/<站>.csv 轉成 lake_dir/year=YYYY/month=M/*.parquet。

    obs_time 是 hour-ending，分區依「小時開始時刻」的年月，
    與下載時的月份資料夾 (月初, 下月初] 一致。
    """
    lake_dir.mkdir(parents=True, exist_ok=True)
    source_glob = (source_dir / "*" / "*.csv*").as_posix()  # 也讀 fixture 的 .csv.gz
    con.execute(
        f"""
        COPY ({cleaned_rainfall_sql(source_glob)})
        TO '{lake_dir.as_posix()}'
        (FORMAT parquet, COMPRESSION zstd, PARTITION_BY (year, month), OVERWRITE_OR_IGNORE true)
        """
    ).fetchall()
    return summarize_rainfall_lake(con, lake_dir)


def summarize_rainfall_lake(con: duckdb.DuckDBPyConnection, lake_dir: Path) -> dict:
    rows = con.execute(
        f"""
        SELECT
            COUNT(*) AS n_rows,
            COUNT(DISTINCT station_id) AS n_stations,
            MIN(obs_time) AS first_obs,
            MAX(obs_time) AS last_obs,
            SUM(CASE WHEN precip_mm IS NULL THEN 1 ELSE 0 END) AS n_null_precip,
            SUM(CASE WHEN is_accumulated THEN 1 ELSE 0 END) AS n_accumulated,
            SUM(CASE WHEN is_suspicious THEN 1 ELSE 0 END) AS n_suspicious
        FROM read_parquet('{lake_dir.as_posix()}/**/*.parquet', hive_partitioning = true)
        """
    ).fetchall()[0]
    keys = ["n_rows", "n_stations", "first_obs", "last_obs", "n_null_precip", "n_accumulated", "n_suspicious"]
    return dict(zip(keys, rows))

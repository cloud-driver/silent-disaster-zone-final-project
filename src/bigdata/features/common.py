"""特徵表共用：lake 路徑與事件窗。"""

from __future__ import annotations

from pathlib import Path

from src.bigdata import config


def lake_rel(lake_dir: Path, name: str, hive: bool = False) -> str:
    """回傳 read_parquet(...) 片段；分割表用 ``**`` 並開 hive_partitioning。"""
    if hive:
        return f"read_parquet('{(lake_dir / name).as_posix()}/**/*.parquet', hive_partitioning = true)"
    return f"read_parquet('{(lake_dir / name).as_posix()}/*.parquet')"


def typhoon_windows_sql(lake_dir: Path, tail_hours: int = config.EVENT_RAIN_TAIL_HOURS) -> str:
    """颱風事件的雨量窗：(start, end + tail]；obs_time 為該小時結束時刻。地震不算。"""
    return f"""(
        SELECT event_id, event_name, start AS win_start,
               "end" + INTERVAL {int(tail_hours)} HOUR AS win_end,
               year(start) AS year
        FROM {lake_rel(lake_dir, 'events')}
        WHERE event_type = 'typhoon'
    )"""

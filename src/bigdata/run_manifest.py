"""M9-5：巨量資料管線的 run manifest。

沿用 src/runtime/run_manifest.py 的格式慣例（schema_version、run_id、pipeline_status、
created_at／generated_at、sources、outputs）與原子寫入方式，另外加上：

- data_versions：每個原始資料來源的檔案數、位元組數與內容 SHA-256（同一份資料 → 同一個雜湊）
- lake：每張 lake 表的列數
- parameters：研究期間、月份、雨量門檻、IDW、NB、LightGBM 等設定
- steps：每一步是執行、略過或失敗，以及耗時
- metrics：從輸出表摘出的關鍵指標（M5 AIC、M6 PR-AUC、M7 Kendall τ／Moran's I）
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from src.bigdata import config
from src.runtime.run_manifest import now_iso

SCHEMA_VERSION = "bigdata-1.0"
RAW_SOURCES = {
    "rainfall_hourly": "rainfall/hourly",
    "stations": "rainfall/stations.csv",
    "typhoon_events": "typhoon_tracks/events.csv",
    "disaster_cases": "disaster_cases",
    "flood_points": "flood_points",
    "population": "population",
    "village_boundary": "village_boundary",
    "flood_potential": "flood_potential",
    "debris_flow": "debris_flow",
}


def create(run_id: str, data_mode: str, step_names: list[str]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "data_mode": data_mode,
        "pipeline_status": "running",
        "created_at": now_iso(),
        "generated_at": None,
        "git": git_info(),
        "paths": {
            "raw": relative(config.RAW_DIR),
            "lake": relative(config.LAKE_DIR),
            "output": relative(config.OUTPUT_DIR),
        },
        "parameters": parameters(),
        "data_versions": {},
        "steps": {name: {"status": "pending"} for name in step_names},
        "lake": {},
        "metrics": {},
    }


def relative(path: Path) -> str:
    """專案內的路徑記成相對路徑，manifest 不帶本機使用者目錄。"""
    try:
        return Path(path).resolve().relative_to(config.PROJECT_ROOT).as_posix() or "."
    except ValueError:
        return Path(path).name


def git_info() -> dict[str, Any]:
    def run(*args: str) -> str | None:
        try:
            return subprocess.run(
                ["git", *args], cwd=config.PROJECT_ROOT, capture_output=True, text=True, check=True
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None

    status = run("status", "--porcelain")
    return {"commit": run("rev-parse", "HEAD"), "dirty": bool(status) if status is not None else None}


def parameters() -> dict[str, Any]:
    from src.bigdata.features import rule_score, village_year
    from src.bigdata.models import expected_reports, flood_lgbm
    from src.bigdata.spatial import idw

    months = config.study_months()
    return {
        "study_period": [config.STUDY_START.isoformat(), config.STUDY_END.isoformat()],
        "months": [f"{y}-{m:02d}" for y, m in months],
        "crs": config.CRS_TWD97,
        "event_rain_tail_hours": config.EVENT_RAIN_TAIL_HOURS,
        "rain_thresholds_mm": {
            "heavy_1h": config.HEAVY_RAIN_1H_MM,
            "extreme_1h": config.EXTREME_RAIN_1H_MM,
            "torrential_24h": config.TORRENTIAL_RAIN_24H_MM,
        },
        "idw": {
            "k": idw.DEFAULT_K,
            "power": idw.DEFAULT_POWER,
            "radius_km": idw.DEFAULT_RADIUS_KM,
            "max_candidates": idw.DEFAULT_MAX_CANDIDATES,
        },
        "rule_score": {"gap_full_km": rule_score.GAP_FULL_KM},
        "expected_reports": {
            "main_spec": expected_reports.MAIN.name,
            "silent_threshold": expected_reports.SILENT_THRESHOLD,
            "covariates": list(expected_reports.COVARIATES),
        },
        "flood_model": {
            "features": list(village_year.MODEL_FEATURES),
            "base_params": flood_lgbm.BASE_PARAMS,
            "grid": flood_lgbm.GRID,
            "max_rounds": flood_lgbm.MAX_ROUNDS,
            "early_stop": flood_lgbm.EARLY_STOP,
        },
    }


def fingerprint(path: Path) -> dict[str, Any]:
    """檔案數、大小與內容雜湊（依相對路徑排序後逐檔串流計算）。"""
    files = sorted(p for p in ([path] if path.is_file() else path.rglob("*")) if p.is_file() and p.name != ".DS_Store")
    digest = hashlib.sha256()
    total = 0
    for file in files:
        digest.update(file.relative_to(path.parent if path.is_file() else path).as_posix().encode())
        with open(file, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        total += file.stat().st_size
    return {"files": len(files), "bytes": total, "sha256": digest.hexdigest() if files else None}


def data_versions() -> dict[str, Any]:
    out = {}
    for name, relative in RAW_SOURCES.items():
        path = config.RAW_DIR / relative
        out[name] = fingerprint(path) if path.exists() else {"files": 0, "bytes": 0, "sha256": None}
    return out


def lake_row_counts() -> dict[str, int]:
    counts = {}
    if not config.LAKE_DIR.exists():
        return counts
    con = duckdb.connect()
    for table in sorted(p for p in config.LAKE_DIR.iterdir() if p.is_dir()):
        files = list(table.rglob("*.parquet"))
        if not files:
            continue
        glob = (table / "**" / "*.parquet").as_posix()
        counts[table.name] = int(
            con.execute(f"SELECT SUM(num_rows) FROM (SELECT DISTINCT file_name, row_group_id, row_group_num_rows AS num_rows FROM parquet_metadata('{glob}'))").fetchall()[0][0]
        )
    con.close()
    return counts


def _read(name: str) -> pd.DataFrame | None:
    path = config.TABLES_DIR / f"{name}.csv"
    return pd.read_csv(path) if path.exists() else None


def _clean(value: Any) -> Any:
    if isinstance(value, float):
        return None if pd.isna(value) else round(value, 4)
    return value


def collect_metrics() -> dict[str, Any]:
    metrics: dict[str, Any] = {}

    comparison = _read("m5_model_comparison")
    if comparison is not None:
        metrics["m5_expected_reports"] = [
            {"model": row["模型"], "aic": _clean(row["AIC"]), "alpha": _clean(row["α"]),
             "silent_pairs": _clean(row["沉默鄉鎮×事件（p<0.1）"])}
            for _, row in comparison.iterrows()
        ]

    summary = _read("m6_results_summary")
    if summary is not None:
        metrics["m6_flood_models"] = [
            {k: _clean(row[k]) for k in ["label", "scope", "method", "pr_auc", "recall@5%", "recall@20", "base_rate"]}
            for _, row in summary.iterrows()
        ]

    mc = _read("m7_monte_carlo_summary")
    if mc is not None:
        mc = mc.rename(columns={mc.columns[0]: "metric", mc.columns[1]: "stat"})
        median = mc[mc["stat"] == "50%"].set_index("metric")
        metrics["m7_weight_perturbation_median"] = {
            scheme: {metric: _clean(float(value)) for metric, value in median[scheme].items()}
            for scheme in median.columns if scheme != "stat"
        }

    moran = _read("m7_moran")
    if moran is not None:
        metrics["m7_moran"] = [
            {"level": row["層級"], "period": str(row["年"]), "variable": row["變數"], "I": _clean(row["I"]),
             "p_sim": _clean(row["p_sim"])}
            for _, row in moran.iterrows()
        ]
    return metrics


def write(manifest: dict[str, Any], *paths: Path) -> None:
    text = json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False, default=str)
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(text + "\n", encoding="utf-8")
        os.replace(temporary, path)

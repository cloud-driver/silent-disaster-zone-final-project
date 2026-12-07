"""M9-1：一鍵重跑巨量資料管線 raw → lake → spatial → features → models → reports。

每一步都是既有的 scripts/bigdata/*.py，以子行程執行；輸出已存在的步驟預設略過，可中斷後續跑。
每次執行都寫一份 run manifest（M9-5）。

用法：
    .venv/bin/python scripts/bigdata/run_all.py                    # 全量資料，跳過已完成的步驟
    .venv/bin/python scripts/bigdata/run_all.py --list             # 列出步驟與完成狀態
    .venv/bin/python scripts/bigdata/run_all.py --from features    # 從 features 起全部重跑
    .venv/bin/python scripts/bigdata/run_all.py --only flood_models --force
    .venv/bin/python scripts/bigdata/run_all.py --fetch            # 連下載步驟一起跑（需要網路）
    .venv/bin/python scripts/bigdata/run_all.py --fixture          # 用 tests/fixtures 的小資料跑完整流程

--fixture 把所有路徑導到 data/fixture_run/（或 --workdir），不會動到正式的 lake、報表與儀表板。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

FIXTURE_RAW = PROJECT_ROOT / "tests" / "fixtures" / "bigdata" / "raw"
FIXTURE_MONTHS = "2022-09,2023-07,2024-09,2024-10"
DEFAULT_WORKDIR = PROJECT_ROOT / "data" / "fixture_run"


@dataclass
class Step:
    name: str
    script: str
    description: str
    done: Callable[[], bool]
    args: list[str] = field(default_factory=list)
    network: bool = False


def build_steps(quick: bool) -> list[Step]:
    from src.bigdata import config  # 環境變數設好之後才匯入

    lake = config.LAKE_DIR

    def has(*paths: Path) -> Callable[[], bool]:
        return lambda: all(p.exists() and (p.is_file() or any(p.iterdir())) for p in paths)

    def months_done(table: str) -> Callable[[], bool]:
        return lambda: all(
            (lake / table / f"year={y}" / f"month={m}" / "data.parquet").exists() for y, m in config.study_months()
        )

    return [
        Step("fetch_rainfall", "fetch_rainfall.py", "下載 CODiS 逐時雨量（M1-1）",
             has(config.RAINFALL_HOURLY_RAW_DIR), network=True),
        Step("fetch_typhoons", "fetch_typhoon_warnings.py", "下載颱風警報期間（M1-2）",
             has(config.TYPHOON_EVENTS_CSV), network=True),
        Step("disasters", "prepare_disaster_records.py", "整理災情案件與淹水災點（M1-3／M1-4）",
             has(config.INTERIM_DIR / "disaster_cases.csv", config.INTERIM_DIR / "flood_points.csv")),
        Step("lake", "build_lake.py", "Parquet 資料湖與 DuckDB 倉儲（M2）",
             has(lake / "rainfall_hourly", lake / "villages" / "villages.parquet", config.WAREHOUSE_PATH)),
        Step("quality", "report_quality.py", "資料品質報表（M2-4）",
             has(config.TABLES_DIR / "m2_rainfall_qc_by_year.csv")),
        Step("spatial", "build_spatial.py", "村里、點落面、IDW 雨量（M3）",
             lambda: has(lake / "village_static", lake / "village_flood_year")() and months_done("village_rain_hourly")()),
        Step("features", "build_features.py", "逐時特徵、鄉鎮事件、村里 × 年（M4）",
             lambda: months_done("village_hour")() and has(lake / "village_year")()),
        Step("expected_reports", "run_expected_reports.py", "NB 期望通報量與沉默分數（M5）",
             has(lake / "village_year_v2", config.TABLES_DIR / "m5_model_comparison.csv")),
        Step("flood_models", "run_flood_models.py", "LightGBM 與規則公式比較（M6）",
             has(lake / "village_year_scored", config.TABLES_DIR / "m6_results_summary.csv")),
        Step("stability", "run_stability_spatial.py", "權重擾動與空間自相關（M7）",
             has(config.TABLES_DIR / "m7_moran.csv", config.TABLES_DIR / "m7_monte_carlo_summary.csv"),
             args=["--n-sims", "50"] if quick else []),
        Step("dashboard", "export_dashboard.py", "儀表板資料與 API 模型分數（M8）",
             has(config.DASHBOARD_DIR / "data.js", config.SAMPLE_OUTPUTS_DIR / "bigdata_model_scores.json")),
    ]


def fixture_environment(workdir: Path) -> dict[str, str]:
    return {
        "BIGDATA_RAW_DIR": str(FIXTURE_RAW),
        "BIGDATA_DATA_DIR": str(workdir / "data"),
        "BIGDATA_OUTPUT_DIR": str(workdir),
        "BIGDATA_MONTHS": FIXTURE_MONTHS,
    }


def select(steps: list[Step], args: argparse.Namespace) -> tuple[list[Step], set[str]]:
    """回傳（要考慮的步驟, 強制重跑的步驟）。"""
    names = [s.name for s in steps]
    if args.only:
        chosen = [s for s in steps if s.name in args.only]
        return chosen, {s.name for s in chosen} if args.force else set()
    chosen = [s for s in steps if args.fetch or not s.network]
    if args.until:
        chosen = [s for s in chosen if names.index(s.name) <= names.index(args.until)]
    forced: set[str] = set()
    if args.from_step:
        start = names.index(args.from_step)
        chosen = [s for s in chosen if names.index(s.name) >= start or s.network]
        forced = {s.name for s in chosen if names.index(s.name) >= start}
    if args.force:
        forced = {s.name for s in chosen}
    return chosen, forced


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    step_names = [
        "fetch_rainfall", "fetch_typhoons", "disasters", "lake", "quality", "spatial", "features",
        "expected_reports", "flood_models", "stability", "dashboard",
    ]
    parser.add_argument("--only", nargs="+", choices=step_names, help="只跑這幾步")
    parser.add_argument("--from", dest="from_step", choices=step_names, help="從這一步起全部重跑")
    parser.add_argument("--until", choices=step_names, help="跑到這一步為止")
    parser.add_argument("--force", action="store_true", help="選到的步驟即使已完成也重跑")
    parser.add_argument("--fetch", action="store_true", help="包含需要網路的下載步驟")
    parser.add_argument("--fixture", action="store_true", help="用 tests/fixtures/bigdata 的小資料跑")
    parser.add_argument("--workdir", type=Path, default=DEFAULT_WORKDIR, help="--fixture 的輸出目錄")
    parser.add_argument("--clean", action="store_true", help="--fixture 時先清空 workdir")
    parser.add_argument("--quick", action="store_true", help="M7 蒙地卡羅只跑 50 次（--fixture 預設開啟）")
    parser.add_argument("--list", action="store_true", help="只列出步驟與完成狀態")
    args = parser.parse_args()

    env = dict(os.environ)
    if args.fixture:
        if args.fetch:
            parser.error("--fixture 不能和 --fetch 一起用")
        workdir = args.workdir.resolve()
        if args.clean and workdir.exists():
            shutil.rmtree(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        env.update(fixture_environment(workdir))
        os.environ.update(fixture_environment(workdir))
        args.quick = True

    from src.bigdata import config, run_manifest  # noqa: E402

    steps = build_steps(args.quick)
    chosen, forced = select(steps, args)

    if args.list:
        for step in steps:
            state = "完成" if step.done() else "未完成"
            flag = "（需網路）" if step.network else ""
            print(f"  {step.name:17s} {state:4s}  {step.description}{flag}")
        return

    run_id = datetime.now().strftime("%Y%m%dT%H%M%S")
    mode = "fixture" if args.fixture else "full"
    manifest = run_manifest.create(run_id, mode, [s.name for s in steps])
    manifest_paths = [
        config.OUTPUT_DIR / "reports" / "run_manifest_bigdata.json",
        config.DATA_DIR / "runs" / "bigdata" / f"{run_id}.json",
    ]
    print(f"run {run_id}（{mode}）raw = {config.RAW_DIR}")

    chosen_names = {s.name for s in chosen}
    started_all = time.perf_counter()
    failed = None
    for step in steps:
        record = manifest["steps"][step.name]
        if step.name not in chosen_names:
            record["status"] = "not_selected"
            continue
        if step.name not in forced and step.done():
            record["status"] = "skipped_done"
            print(f"[{step.name}] 已完成，略過")
            continue
        command = [sys.executable, str(PROJECT_ROOT / "scripts" / "bigdata" / step.script), *step.args]
        print(f"[{step.name}] {step.description} …", flush=True)
        started = time.perf_counter()
        result = subprocess.run(command, cwd=PROJECT_ROOT, env=env)
        record.update(
            {
                "status": "ok" if result.returncode == 0 else "failed",
                "seconds": round(time.perf_counter() - started, 1),
                "command": " ".join(["python", f"scripts/bigdata/{step.script}", *step.args]),
                "finished_at": run_manifest.now_iso(),
            }
        )
        print(f"[{step.name}] {record['status']}（{record['seconds']} 秒）", flush=True)
        if result.returncode != 0:
            record["returncode"] = result.returncode
            failed = step.name
            break
        run_manifest.write(manifest, *manifest_paths)

    manifest["data_versions"] = run_manifest.data_versions()
    manifest["lake"] = run_manifest.lake_row_counts()
    manifest["metrics"] = run_manifest.collect_metrics()
    manifest["pipeline_status"] = "failed" if failed else "completed"
    manifest["generated_at"] = run_manifest.now_iso()
    manifest["total_seconds"] = round(time.perf_counter() - started_all, 1)
    run_manifest.write(manifest, *manifest_paths)
    print(f"manifest → {manifest_paths[0]}")
    if failed:
        sys.exit(f"步驟 {failed} 失敗")


if __name__ == "__main__":
    main()

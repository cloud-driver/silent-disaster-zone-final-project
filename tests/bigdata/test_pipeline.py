"""M9-1／M9-3／M9-5：一鍵管線、fixture、run manifest。"""

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from src.bigdata import config

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUN_ALL = PROJECT_ROOT / "scripts" / "bigdata" / "run_all.py"
FIXTURE_RAW = PROJECT_ROOT / "tests" / "fixtures" / "bigdata" / "raw"


def load_run_all():
    spec = importlib.util.spec_from_file_location("run_all", RUN_ALL)
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_all"] = module  # dataclass 需要模組已註冊
    spec.loader.exec_module(module)
    return module


def test_study_months_default_and_override(monkeypatch):
    monkeypatch.delenv("BIGDATA_MONTHS", raising=False)
    months = config.study_months()
    assert months[0] == (2022, 1) and months[-1] == (2024, 12) and len(months) == 36
    monkeypatch.setenv("BIGDATA_MONTHS", "2024-10, 2022-09")
    assert config.study_months() == [(2022, 9), (2024, 10)]


def args(**kwargs):
    base = {"only": None, "from_step": None, "until": None, "force": False, "fetch": False}
    return argparse.Namespace(**{**base, **kwargs})


def test_step_selection():
    run_all = load_run_all()
    steps = [run_all.Step(n, f"{n}.py", n, lambda: True, network=n.startswith("fetch"))
             for n in ["fetch_a", "lake", "features", "models"]]
    names = lambda chosen: [s.name for s in chosen]  # noqa: E731

    chosen, forced = run_all.select(steps, args())
    assert names(chosen) == ["lake", "features", "models"] and forced == set()

    chosen, forced = run_all.select(steps, args(from_step="features"))
    assert names(chosen) == ["features", "models"] and forced == {"features", "models"}

    chosen, forced = run_all.select(steps, args(until="features", force=True))
    assert names(chosen) == ["lake", "features"] and forced == {"lake", "features"}

    chosen, forced = run_all.select(steps, args(only=["models"]))
    assert names(chosen) == ["models"] and forced == set()

    chosen, _ = run_all.select(steps, args(fetch=True))
    assert names(chosen)[0] == "fetch_a"


@pytest.mark.skipif(not FIXTURE_RAW.exists(), reason="沒有 fixture（先跑 make_fixture.py）")
def test_fixture_pipeline_end_to_end(tmp_path):
    """用花蓮 fixture 從 raw 跑到儀表板，約 20 秒。"""
    result = subprocess.run(
        [sys.executable, str(RUN_ALL), "--fixture", "--workdir", str(tmp_path)],
        cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=600,
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]

    manifest = json.loads((tmp_path / "reports" / "run_manifest_bigdata.json").read_text(encoding="utf-8"))
    assert manifest["data_mode"] == "fixture"
    assert manifest["pipeline_status"] == "completed"
    statuses = {name: step["status"] for name, step in manifest["steps"].items()}
    assert statuses.pop("fetch_rainfall") == statuses.pop("fetch_typhoons") == "not_selected"
    assert set(statuses.values()) == {"ok"}
    assert manifest["parameters"]["months"] == ["2022-09", "2023-07", "2024-09", "2024-10"]
    assert manifest["data_versions"]["rainfall_hourly"]["sha256"]
    assert manifest["lake"]["village_year"] == 534  # 178 個有人口的村里 × 3 年
    methods = {row["method"] for row in manifest["metrics"]["m6_flood_models"]}
    assert "LightGBM" in methods and "規則公式（比賽版）" in methods

    for path in ["dashboard/data.js", "sample_outputs/bigdata_model_scores.json",
                 "reports/tables/m5_model_comparison.csv", "reports/figures/m6_method_comparison.png"]:
        assert (tmp_path / path).exists(), path

    # 第二次執行：全部略過（可續跑）
    again = subprocess.run(
        [sys.executable, str(RUN_ALL), "--fixture", "--workdir", str(tmp_path)],
        cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=600,
    )
    assert again.returncode == 0
    manifest = json.loads((tmp_path / "reports" / "run_manifest_bigdata.json").read_text(encoding="utf-8"))
    assert {s["status"] for n, s in manifest["steps"].items() if not n.startswith("fetch")} == {"skipped_done"}

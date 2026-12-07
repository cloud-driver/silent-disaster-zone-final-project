"""M0-5：比賽版 NN（偽標籤）已棄用，正式排序只能來自規則公式。"""

import json
import unittest
from pathlib import Path

import pandas as pd

from src.api import main as api_main
from src.scoring.deprecated_nn import (
    MODEL_STATUS_DEPRECATED,
    attach_deprecated_nn_score,
)
from src.scoring.silent_risk import apply_silent_risk_scoring

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = PROJECT_ROOT / "sample_outputs"


def scored_frame() -> pd.DataFrame:
    rows = [
        # 規則分數由高到低
        {"static_risk_score": 0.9, "sensor_gap_score": 1.0, "report_count_6h": 0, "report_count_24h": 0},
        {"static_risk_score": 0.6, "sensor_gap_score": 0.5, "report_count_6h": 0, "report_count_24h": 0},
        {"static_risk_score": 0.3, "sensor_gap_score": 0.2, "report_count_6h": 1, "report_count_24h": 2},
    ]
    return apply_silent_risk_scoring(pd.DataFrame(rows))


class DeprecatedNNTests(unittest.TestCase):
    def test_nn_score_cannot_change_official_ranking(self):
        scored = scored_frame()
        rule_scores = scored["silent_risk_score"].tolist()
        rule_levels = scored["silent_risk_level"].tolist()

        # NN 給出完全相反的排序
        result = attach_deprecated_nn_score(scored, [0.0, 0.5, 1.0])

        self.assertEqual(result["silent_risk_score"].tolist(), rule_scores)
        self.assertEqual(result["silent_risk_rule_score"].tolist(), rule_scores)
        self.assertEqual(result["silent_risk_level"].tolist(), rule_levels)
        self.assertEqual(
            result.sort_values("silent_risk_score", ascending=False).index.tolist(),
            [0, 1, 2],
        )
        self.assertEqual(result["silent_risk_nn_score"].tolist(), [0.0, 0.5, 1.0])
        self.assertTrue((result["model_status"] == MODEL_STATUS_DEPRECATED).all())
        self.assertTrue((result["scoring_mode"] == "rule_based_mvp").all())

    def test_nn_scores_are_clipped(self):
        result = attach_deprecated_nn_score(scored_frame(), [-0.2, 0.4, 1.7])
        self.assertEqual(result["silent_risk_nn_score"].tolist(), [0.0, 0.4, 1.0])

    def test_requires_rule_score(self):
        with self.assertRaises(ValueError):
            attach_deprecated_nn_score(pd.DataFrame({"x": [1]}), [0.1])

    def test_realtime_refresh_does_not_run_nn(self):
        calls = []
        original = api_main.run_script
        api_main.run_script = lambda name: calls.append(name) or {"script": name}
        try:
            api_main.refresh_realtime_pipeline()
        finally:
            api_main.run_script = original
        self.assertNotIn("apply_silent_risk_nn.py", calls)
        self.assertEqual(calls[-1], "compute_silent_risk_realtime.py")


class SampleOutputTests(unittest.TestCase):
    """API 在沒有 outputs/latest 時會回傳 sample_outputs，必須同樣遵守規則式排序。"""

    def check_records(self, records):
        self.assertGreater(len(records), 0)
        for record in records:
            self.assertEqual(record["silent_risk_score"], record["silent_risk_rule_score"])
            self.assertEqual(record["model_status"], MODEL_STATUS_DEPRECATED)
            self.assertEqual(record["scoring_mode"], "rule_based_mvp")
            self.assertNotIn("神經網路模型判定", record.get("silent_reason") or "")

    def test_sample_json(self):
        records = json.loads((SAMPLE_DIR / "silent_risk_sample.json").read_text(encoding="utf-8"))
        self.check_records(records)
        scores = [record["silent_risk_score"] for record in records]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_sample_geojson(self):
        geojson = json.loads((SAMPLE_DIR / "silent_risk_sample.geojson").read_text(encoding="utf-8"))
        self.check_records([feature["properties"] for feature in geojson["features"]])

    def test_sample_csv(self):
        frame = pd.read_csv(SAMPLE_DIR / "silent_risk_sample.csv", dtype={"village_id": str})
        self.check_records(frame.to_dict(orient="records"))


if __name__ == "__main__":
    unittest.main()

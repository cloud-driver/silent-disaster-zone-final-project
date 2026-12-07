"""M8-4：/silent-risk 的 scoring_mode。"""

import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.api.main import app
from src.api.model_scores import load_model_scores
from src.auth.store import hash_password

AUTH_ENV = {
    "AUTH_LOGIN_USERNAME": "test-admin",
    "AUTH_STORAGE_SECRET": "test-storage-secret",
    "AUTH_TRUST_PROXY_HEADERS": "true",
}


class AuthedClient:
    """沿用 tests/test_api_auth.py 的登入流程，每個請求帶 Bearer token。"""

    def __init__(self, client, token):
        self.client = client
        self.headers = {"Authorization": f"Bearer {token}"}

    def get(self, url, **kwargs):
        return self.client.get(url, headers=self.headers, **kwargs)


class ScoringModeTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        keys = list(AUTH_ENV) + ["AUTH_DB_PATH", "AUTH_LOGIN_PASSWORD_HASH"]
        self.env_backup = {key: os.environ.get(key) for key in keys}
        os.environ.update(AUTH_ENV)
        os.environ["AUTH_DB_PATH"] = str(Path(self.temp_dir.name) / "auth.sqlite3")
        os.environ["AUTH_LOGIN_PASSWORD_HASH"] = hash_password("test-password")

        raw = TestClient(app)
        response = raw.post(
            "/auth/login",
            json={"username": "test-admin", "password": "test-password"},
            headers={"X-Forwarded-For": "203.0.113.20"},
        )
        self.assertEqual(response.status_code, 200)
        self.client = AuthedClient(raw, response.json()["access_token"])

    def tearDown(self):
        for key, value in self.env_backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.temp_dir.cleanup()

    def test_default_mode_keeps_rule_ranking(self):
        default = self.client.get("/silent-risk/top", params={"limit": 10}).json()
        explicit = self.client.get(
            "/silent-risk/top", params={"limit": 10, "scoring_mode": "rule_based_mvp"}
        ).json()
        self.assertEqual(
            [r["village_id"] for r in default["data"]],
            [r["village_id"] for r in explicit["data"]],
        )
        scores = [r["silent_risk_score"] for r in default["data"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(default["meta"]["scoring_mode"], "rule_based_mvp")

    def test_lgbm_mode_sorts_by_model_score_and_reports_validation(self):
        body = self.client.get(
            "/silent-risk/top", params={"limit": 20, "scoring_mode": "lgbm_v1"}
        ).json()
        ranking = [r["ranking_score"] for r in body["data"]]
        self.assertEqual(ranking, sorted(ranking, reverse=True))
        bundle = load_model_scores()
        for row in body["data"]:
            self.assertEqual(row["ranking_score"], bundle["scores"][row["village_id"]]["lgbm_v1"])
            self.assertEqual(row["scoring_mode"], "lgbm_v1")
            # 原本的規則分數欄位不被覆寫
            self.assertIn("silent_risk_score", row)
        meta = body["meta"]
        self.assertEqual(meta["model_version"], bundle["model_versions"]["lgbm_v1"])
        self.assertIn("pr_auc", meta["validation_metrics"])
        self.assertGreater(meta["validation_metrics"]["pr_auc"], meta["validation_metrics"]["base_rate"])

    def test_silent_v2_mode_on_list_endpoint(self):
        body = self.client.get("/silent-risk", params={"scoring_mode": "silent_v2"}).json()
        self.assertTrue(all(r["scoring_mode"] == "silent_v2" for r in body["data"]))
        self.assertEqual(body["meta"]["scoring_mode"], "silent_v2")

    def test_invalid_mode_rejected(self):
        response = self.client.get("/silent-risk/top", params={"scoring_mode": "nn"})
        self.assertEqual(response.status_code, 422)

    def test_scoring_mode_documented(self):
        schema = self.client.get("/openapi.json").json()
        params = schema["paths"]["/silent-risk/top"]["get"]["parameters"]
        mode = next(p for p in params if p["name"] == "scoring_mode")
        self.assertIn("lgbm_v1", mode["description"])


if __name__ == "__main__":
    unittest.main()

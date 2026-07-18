"""Tests for the AgentRAM client.

Uses only the standard library (unittest + mock), matching the SDK's
zero-dependency design. Run with:  python -m unittest discover -s tests
"""

import io
import json
import unittest
import urllib.error
import urllib.request
from unittest import mock

from agentram import AgentRAM, InsufficientCreditsError

BASE = "https://api.agentram.dev"


def http_error(code, message):
    body = io.BytesIO(json.dumps({"success": False, "error": message}).encode())
    return urllib.error.HTTPError("url", code, "err", {}, body)


class _FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.captured = {}
        self.routes = {
            ("POST", BASE + "/memory"): {"success": True, "data": {"agent_id": "a", "key": "k", "credits_remaining": 999}},
            ("GET", BASE + "/memory"): {"success": True, "data": {"value": "French", "credits_remaining": 998}},
            ("GET", BASE + "/memories"): {"success": True, "data": [{"key": "a", "value": "1"}], "credits_remaining": 997},
            ("GET", BASE + "/credits"): {"success": True, "data": {"credits": 995}},
        }

    def _urlopen(self, req, timeout=None):
        self.captured["url"] = req.full_url
        self.captured["method"] = req.get_method()
        self.captured["headers"] = {k.lower(): v for k, v in req.headers.items()}
        self.captured["body"] = req.data.decode() if req.data else None
        payload = self.routes[(req.get_method(), req.full_url.split("?")[0])]
        if isinstance(payload, urllib.error.HTTPError):
            raise payload
        return _FakeResp(json.dumps(payload).encode())

    def client(self):
        return AgentRAM(api_key="agentram_test", agent_id="a")

    def test_store_sends_api_key_and_body(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.client().store("k", "v")
        self.assertEqual(self.captured["headers"]["x-api-key"], "agentram_test")
        self.assertEqual(json.loads(self.captured["body"]), {"agent_id": "a", "key": "k", "value": "v"})

    def test_store_includes_ttl_only_when_given(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.client().store("k", "v", ttl_days=30)
        self.assertEqual(json.loads(self.captured["body"])["ttl_days"], 30)

    def test_recall_returns_value(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.assertEqual(self.client().recall("user_language"), "French")

    def test_recall_missing_returns_none(self):
        self.routes[("GET", BASE + "/memory")] = http_error(404, "Not found")
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.assertIsNone(self.client().recall("missing"))

    def test_list_returns_records_and_tracks_credits(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            client = self.client()
            records = client.list()
        self.assertEqual(records[0]["key"], "a")
        self.assertEqual(client.credits_remaining, 997)

    def test_credits_reads_balance(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.assertEqual(self.client().credits(), 995)

    def test_insufficient_credits_raises(self):
        self.routes[("POST", BASE + "/memory")] = http_error(402, "Insufficient credits")
        with mock.patch("urllib.request.urlopen", self._urlopen):
            with self.assertRaises(InsufficientCreditsError) as ctx:
                self.client().store("k", "v")
        self.assertEqual(ctx.exception.status_code, 402)

    def test_missing_agent_id_raises(self):
        with self.assertRaises(ValueError):
            AgentRAM(api_key="x").store("k", "v")


if __name__ == "__main__":
    unittest.main()

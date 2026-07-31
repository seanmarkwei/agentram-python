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

from agentram import (
    AgentRAM,
    ConflictError,
    InsufficientCreditsError,
    LAST_WRITE_WINS,
)

BASE = "https://api.agentram.dev"


def http_error(code, message, extra=None):
    payload = {"success": False, "error": message}
    if extra:
        payload.update(extra)
    body = io.BytesIO(json.dumps(payload).encode())
    return urllib.error.HTTPError("url", code, "err", {}, body)


# Two live assertions for one key, newest first, as the server sends them.
CONFLICT_BODY = {
    "conflict": {
        "agent_id": "a",
        "key": "invoice",
        "assertions": [
            {"assertion_id": "id-new", "value": "9999", "written_by": "agent-b",
             "written_at": "2026-07-31T10:00:00Z", "context": None},
            {"assertion_id": "id-old", "value": "1044", "written_by": "agent-a",
             "written_at": "2026-07-31T09:00:00Z", "context": None},
        ],
    }
}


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
            ("POST", BASE + "/assertion"): {"success": True, "data": {"assertion_id": "id-new", "key": "invoice", "value": "1044", "state": "live", "credits_remaining": 990}},
            ("GET", BASE + "/assertion"): {"success": True, "data": {"assertion_id": "id-old", "key": "invoice", "value": "1043", "written_by": "agent-a", "credits_remaining": 991}},
            ("POST", BASE + "/assertion/retire"): {"success": True, "data": {"assertion_id": "id-tomb", "state": "retired", "cleared": 1}},
            ("GET", BASE + "/assertions"): {"success": True, "data": {"agent_id": "a", "assertions": [{"key": "tone", "value": "formal", "contested": False, "assertion_count": 1, "assertion_id": "id-a"}, {"key": "language", "contested": True, "assertion_count": 2}], "truncated": False}},
            ("GET", BASE + "/assertion/history"): {"success": True, "data": {"agent_id": "a", "key": "invoice", "assertions": [{"assertion_id": "id-new", "state": "live"}, {"assertion_id": "id-old", "state": "superseded"}], "truncated": False}},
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


    # ---- assertions (v0.2.0) ----

    def test_assert_fact_sends_supersedes_and_provenance(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.client().assert_fact(
                "invoice", "1044", supersedes="id-old",
                written_by="agent-a", context="billing",
            )
        body = json.loads(self.captured["body"])
        self.assertEqual(body["supersedes"], "id-old")
        self.assertEqual(body["written_by"], "agent-a")
        self.assertEqual(body["context"], "billing")

    def test_assert_fact_omits_optional_fields_when_unset(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.client().assert_fact("invoice", "1044")
        body = json.loads(self.captured["body"])
        self.assertNotIn("supersedes", body)
        self.assertNotIn("ttl_days", body)
        self.assertNotIn("written_by", body)

    def test_current_returns_record_with_provenance(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            fact = self.client().current("invoice")
        self.assertEqual(fact["value"], "1043")
        self.assertEqual(fact["written_by"], "agent-a")

    def test_current_missing_returns_none(self):
        self.routes[("GET", BASE + "/assertion")] = http_error(404, "No current assertion")
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.assertIsNone(self.client().current("gone"))

    def test_current_passes_resolve_when_given(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.client().current("invoice", resolve=LAST_WRITE_WINS)
        self.assertIn("resolve=last-write-wins", self.captured["url"])

    def test_contested_read_raises_conflict_carrying_assertions(self):
        self.routes[("GET", BASE + "/assertion")] = http_error(
            409, "Key has conflicting live assertions", CONFLICT_BODY
        )
        with mock.patch("urllib.request.urlopen", self._urlopen):
            with self.assertRaises(ConflictError) as ctx:
                self.client().current("invoice")
        err = ctx.exception
        self.assertEqual(err.status_code, 409)
        self.assertEqual(len(err.assertions), 2)
        # Newest first, so [0] is the one to supersede when resolving.
        self.assertEqual(err.assertions[0]["assertion_id"], "id-new")
        self.assertEqual(err.key, "invoice")

    def test_stale_supersede_raises_conflict_with_no_assertions(self):
        self.routes[("POST", BASE + "/assertion")] = http_error(
            409, "The assertion you tried to supersede is no longer current."
        )
        with mock.patch("urllib.request.urlopen", self._urlopen):
            with self.assertRaises(ConflictError) as ctx:
                self.client().assert_fact("invoice", "x", supersedes="id-old")
        self.assertEqual(ctx.exception.assertions, [])

    def test_update_fact_links_supersede_from_current(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.client().update_fact("invoice", "1044")
        # The last captured request is the write; it must carry the id the
        # read returned, which is what stops the key becoming contested.
        self.assertEqual(json.loads(self.captured["body"])["supersedes"], "id-old")

    def test_update_fact_asserts_fresh_when_nothing_live(self):
        self.routes[("GET", BASE + "/assertion")] = http_error(404, "No current assertion")
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.client().update_fact("invoice", "first")
        self.assertNotIn("supersedes", json.loads(self.captured["body"]))

    def test_update_fact_propagates_conflict_rather_than_guessing(self):
        self.routes[("GET", BASE + "/assertion")] = http_error(
            409, "Key has conflicting live assertions", CONFLICT_BODY
        )
        with mock.patch("urllib.request.urlopen", self._urlopen):
            with self.assertRaises(ConflictError):
                self.client().update_fact("invoice", "1044")

    def test_retire_returns_true_and_false(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.assertTrue(self.client().retire("invoice", written_by="agent-c"))
        self.routes[("POST", BASE + "/assertion/retire")] = http_error(404, "No live assertion")
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.assertFalse(self.client().retire("invoice"))

    def test_history_unwraps_the_assertions_list(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            chain = self.client().history("invoice")
        self.assertEqual(len(chain), 2)
        self.assertEqual(chain[0]["state"], "live")



    def test_list_facts_returns_entries_and_flags_contested(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            facts = self.client().list_facts()
        self.assertEqual(len(facts), 2)
        self.assertEqual(facts[0]["value"], "formal")
        # A contested entry is reported without a value rather than guessing.
        self.assertTrue(facts[1]["contested"])
        self.assertNotIn("value", facts[1])

    def test_list_facts_passes_resolve_and_limit(self):
        with mock.patch("urllib.request.urlopen", self._urlopen):
            self.client().list_facts(resolve=LAST_WRITE_WINS, limit=10)
        self.assertIn("resolve=last-write-wins", self.captured["url"])
        self.assertIn("limit=10", self.captured["url"])

    def test_missing_agent_id_raises(self):
        with self.assertRaises(ValueError):
            AgentRAM(api_key="x").store("k", "v")


if __name__ == "__main__":
    unittest.main()

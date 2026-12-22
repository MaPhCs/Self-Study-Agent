from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from rdflib import Graph, PROV, RDF, URIRef

from ai_log_collector.coach_profile import STORE, evidence_pool, profile_view, update_profile, versions
from ai_log_collector.coach_session_rdf import COACH, learning_graph
from ai_log_collector.semantic_graph import KG, SPAN


class ProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.quote = "영어 어순을 연습하고 싶어요."
        self.source = dict(chunk_id="m1", edition="one", conversation_id="c", timestamp=None,
                           offset=5, role="user", context="앞말. " + self.quote)
        self.result = {"items": [dict(chunk_id="m1", text=self.quote, category="학습 목표", quote=self.quote)],
                       "tools": ["read_profile_evidence"], "model": "fixture"}

    def test_pool_checks_original_author_and_conversation(self):
        with sqlite3.connect(self.state / "knowledge.sqlite3") as db:
            db.execute("CREATE TABLE messages(id TEXT, role TEXT, conversation TEXT, timestamp TEXT, text TEXT)")
            db.executemany("INSERT INTO messages VALUES (?, ?, ?, NULL, ?)", [
                ("m1", "user", "c", self.quote), ("m2", "assistant", "c", self.quote), ("m3", "user", "other", self.quote)])
        records = {"edition": "one", "notes": [{"conversation_id":"c", "evidence":[
            {"message_id": mid, "role":"user"} for mid in ("m1","m2","m3")]}]}
        with patch("ai_log_collector.rdf_memory.query_records", return_value=records):
            self.assertEqual([s["chunk_id"] for s in evidence_pool(self.state, "one")], ["m1"])
            with self.assertRaises(ValueError):
                evidence_pool(self.state, "other")

    def test_source_validated_drafts_survive_regeneration_review_and_stale_requests(self):
        cmd = {"revision": 0, "action":"generate"}
        model = Mock(return_value=self.result)
        with patch("ai_log_collector.coach_profile.evidence_pool", return_value=[self.source]):
            p = update_profile(self.state,"one",cmd,model)
            item, = p["items"]
            self.assertEqual((item["status"], item["source"]["quote_offset"]), ("draft",9))
            self.assertEqual(p["recommendations"], [])
            body = {"action":"edit","item":item["id"],"category":"관심사","text":"거래일별 주가 데이터 정리를 공부해요.", "revision":1}
            updated = update_profile(self.state,"one",body)
            self.assertIn("stock-price-data", [c["unit"] for c in updated["recommendations"]])
            self.assertEqual(updated["items"][0]["source"], item["source"])
            excluded = update_profile(self.state,"one",{"action":"exclude","item":item["id"],"revision":2})
            self.assertEqual(excluded["recommendations"], [])
            self.assertEqual(update_profile(self.state,"one",cmd,model), excluded)
            self.assertEqual(update_profile(self.state,"one",body), excluded)
            with self.assertRaises(ValueError):
                update_profile(self.state,"one",{"action":"confirm","item":item["id"],"revision":1})
            later = update_profile(self.state,"two",{"action":"generate","revision":3},model)
            self.assertEqual(later["items"],excluded["items"])
            model.assert_called_once()
        self.assertEqual(profile_view(versions(self.state),1)["items"][0], item)
        g=Graph()
        g.add((SPAN.m1,RDF.type,KG.EvidenceSpan))
        graph=learning_graph([], "one", g, versions(self.state))
        node=URIRef("urn:personal-kg:whoami:2/item/"+item["id"])
        self.assertEqual(graph.value(node, COACH.originalDraftSource), SPAN.m1)
        self.assertIsNone(graph.value(node, PROV.wasDerivedFrom))
        original = URIRef("urn:personal-kg:whoami:1/item/"+item["id"])
        self.assertEqual(graph.value(original, PROV.wasDerivedFrom), SPAN.m1)

    def test_final_review_saves_inclusion_and_wording_in_one_version(self):
        with patch("ai_log_collector.coach_profile.evidence_pool", return_value=[self.source]):
            draft = update_profile(self.state, "one", {"action": "generate", "revision": 0}, lambda _: self.result)
        first, = draft["items"]
        entries = [{"id": first["id"], "included": False, "category": "어려움", "text": "어순이 어려워요."},
                   {"id": None, "included": True, "category": "학습 목표", "text": "주가 수익률을 연습하고 싶어요."}]
        body = {"revision": 1, "action": "finalize", "entries": entries}
        saved = update_profile(self.state, "one", body)
        self.assertTrue(saved["finalized"])
        self.assertEqual(saved["revision"], 2)
        self.assertEqual([i["status"] for i in saved["items"]], ["excluded", "confirmed"])
        self.assertEqual(saved["items"][0]["source"], first["source"])
        self.assertEqual(saved["items"][0]["origin"], "user")
        self.assertEqual([r["unit"] for r in saved["recommendations"]], ["stock-price-returns"])
        self.assertEqual(update_profile(self.state, "one", body), saved)
        old = profile_view(versions(self.state), 1)
        self.assertEqual(old["items"], draft["items"])
        self.assertFalse(old["finalized"])
        toggles = [{"id": i["id"], "included": i["status"] == "confirmed"} for i in saved["items"]]
        self.assertEqual(update_profile(self.state, "one", {"revision": 2, "action": "finalize", "entries": toggles}), saved)
        toggles[1]["included"] = False
        empty = update_profile(self.state, "one", {"revision": 2, "action": "finalize", "entries": toggles})
        self.assertTrue(empty["finalized"])
        self.assertEqual(empty["recommendations"], [])
        self.assertEqual(empty["revision"], 3)

    def test_invalid_or_stale_final_review_never_partially_changes_the_profile(self):
        item = update_profile(self.state, "one", {"action":"add", "revision":0, "category":"학습 목표",
                                                  "text":"영어 어순을 배우고 싶어요."})["items"][0]
        entry = {"id": item["id"], "included": False}
        baseline = (self.state/STORE).read_bytes()
        for entries in ([], [entry, entry], [{"id": "unknown", "included": True}],
                        [entry | {"included": 1}], [entry, {"id": None,"included": True, "category":"경험","text":""}],
                        [{"id": None, "included": True, "category": "경험", "text":"차트를 그렸습니다."}]):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                update_profile(self.state, "one", {"action":"finalize","revision":1,"entries":entries})
        with self.assertRaises(ValueError):
            update_profile(self.state, "one", {"action":"finalize","revision":0,"entries":[entry]})
        self.assertEqual((self.state/STORE).read_bytes(), baseline)

    def test_invalid_model_citations_are_atomic_and_retryable(self):
        with patch("ai_log_collector.coach_profile.evidence_pool",return_value=[self.source]):
            bad={**self.result,"items":[{**self.result["items"][0],"quote":"없는 인용"}]}
            with self.assertRaises(ValueError):
                update_profile(self.state,"one",{"action":"generate","revision":0},lambda pool:bad)
            self.assertFalse((self.state/STORE).exists())
            valid = update_profile(self.state,"one",{"action":"generate","revision":0},lambda pool:self.result)
            self.assertEqual(valid["revision"],1)

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from rdflib import RDF, RDFS, Graph, Literal, URIRef

from ai_log_collector.coach_direction_view import journey_files
from ai_log_collector.coach_journey import cited_source
from ai_log_collector.coach_session_rdf import COACH
from ai_log_collector.semantic_graph import KG, NODE, SPAN


class JourneyTests(unittest.TestCase):
    def test_edited_profile_preserves_exact_quote_in_original_message(self):
        profile = URIRef("urn:personal-kg:whoami:2")
        entry = URIRef(f"{profile}/item/goal")
        nodes = {
            NODE.msg: {"preview": "처음. 공부하고 싶다.", "role": "user", "node_id": "turn-a"},
            NODE.thread: {"label": "학습", "zip_member": "conversations.json", "array_index": 0},
        }
        item = {
            "id": "goal",
            "text": "공부하고 싶다.",
            "origin": "user",
            "source": {
                "conversation_id": "thread",
                "role": "user",
                "chunk_id": "piece",
                "quote": "공부",
                "quote_offset": 1,
            },
        }
        records, learning = Graph(), Graph()
        for triple in [
            (SPAN.piece, RDF.type, KG.EvidenceSpan),
            (SPAN.piece, KG.source_message, NODE.msg),
            (SPAN.piece, KG.start, Literal(3)),
            (SPAN.piece, KG.end, Literal(12)),
            (NODE.msg, KG.authored_by, NODE.user),
            (NODE.msg, KG.in_conversation, NODE.thread),
            (NODE.request, KG.cites, SPAN.piece),
            (NODE.request, RDFS.label, Literal("학습 요청")),
        ]:
            records.add(triple)
        learning.add((profile, COACH.profileItem, entry))
        learning.add((entry, COACH.originalDraftSource, SPAN.piece))
        row = cited_source(item, profile, nodes, records, learning)
        self.assertEqual((row["message"], row["statement"]), ("처음. 공부하고 싶다.", "학습 요청"))
        self.assertEqual(row["pointer"], "conversations.json[0].mapping[turn-a]")
        item["source"]["quote_offset"] = 0
        with self.assertRaises(ValueError):
            cited_source(item, profile, nodes, records, learning)
        item["source"]["quote_offset"] = 1
        records.remove((NODE.msg, KG.authored_by, NODE.user))
        with self.assertRaises(ValueError):
            cited_source(item, profile, nodes, records, learning)

    def test_only_published_rehearsal_pages_and_snapshot_pairs_are_served(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("index.html", "rdf.html", "learning.ttl", "private.txt"):
                (root / name).write_text(name)
            (root / "report.json").write_text(json.dumps({"hasSnapshots": False}))
            pages = journey_files(root)
            self.assertEqual(
                set(pages), {"/journey/", "/journey/index.html", "/journey/rdf.html", "/journey/learning.ttl"}
            )
            (root / "report.json").write_text(
                json.dumps({"frames": [{"stem": "../private"}], "hasSnapshots": True})
            )
            with self.assertRaises(ValueError):
                journey_files(root)

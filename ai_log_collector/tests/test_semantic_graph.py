from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

if not all(find_spec(name) for name in ("rdflib", "owlrl", "pyshacl")):
    raise unittest.SkipTest("Install rdf_requirements.txt to run RDF tests")

from pyshacl import validate
from rdflib import Graph, Literal, RDF, SH

from ai_log_collector.personal_graph import FILENAME, ONTOLOGY
from ai_log_collector.rdf_memory import query_records
from ai_log_collector.semantic_graph import KG, NODE, SCHEMAS, SPAN, inferred_types, publish, rdf_data


def fixture():
    return {
        "schema": "personal-web-graph-v1", "ontology": ONTOLOGY,
        "source": {"archive": "sample.zip", "sha256": "0"*64, "model": "test"},
        "extraction": {"model_revision": "test", "extractor": "test"},
        "nodes": [
            {"id": "user", "kind": "actor", "label": "사용자"},
            {"id": "assistant", "kind": "actor", "label": "ChatGPT"},
            {"id": "c", "kind": "conversation", "native_id": "c0", "zip_member": "conversations.json",
             "array_index": 0, "label": "학습"},
            {"id": "m", "kind": "message", "native_id": "m0", "node_id": "node0", "role": "user",
             "part_indexes": [0, 2], "timestamp": None},
            {"id": "s", "kind": "statement", "category": "decision", "date": "unknown-date",
             "label": "회화를 연습하기로 했다.", "detail": "", "status": "draft"}],
        "edges": [
            {"source": "m", "predicate": "in_conversation", "target": "c"},
            {"source": "m", "predicate": "authored_by", "target": "user"},
            {"source": "user", "predicate": "decided", "target": "s"},
            {"source": "s", "predicate": "supported_by", "target": "m", "chunk_id": "1"*64, "text_range": [0, 8]},
            {"source": "s", "predicate": "supported_by", "target": "m", "chunk_id": "2"*64, "text_range": [8, 16]}]}


class SemanticGraphTests(unittest.TestCase):
    def test_query_published_records_by_type_and_speaker(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            doc = fixture()
            doc["nodes"].extend([
                {"id": "a", "kind": "message", "role": "assistant", "native_id": "a1", "node_id": "a1",
                 "part_indexes": [0], "timestamp": None},
                {"id": "p", "kind": "statement", "category": "proposal", "label": "회화 공부 제안",
                 "detail": "영어 일기", "status": "draft"}])
            doc["edges"].extend([
                {"source": "a", "predicate": "authored_by", "target": "assistant"},
                {"source": "a", "predicate": "in_conversation", "target": "c"},
                {"source": "c", "predicate": "records_proposal", "target": "p"},
                *[{"source": s, "predicate": "supported_by", "target": "a",
                   "chunk_id": "3"*64, "text_range": [0, 8]} for s in ("s", "p")]])
            (root / FILENAME).write_text(json.dumps(doc))
            publish(root)
            with ThreadPoolExecutor(max_workers=3) as pool:
                calls = [pool.submit(query_records, root, k, t) for k, t in
                         (("decision", "회화"), ("decision", "영어"), ("proposal", "영어"))]
                self.assertEqual([c.result()["matches"] for c in calls], [1, 0, 1])
            decisions = query_records(root, "decision", "회화")
            self.assertEqual(decisions["matches"], 1)
            self.assertEqual(decisions["notes"][0]["conversation_title"], "학습")
            self.assertEqual(query_records(root, "decision", conversation_id="c")["matches"], 1)
            self.assertEqual(query_records(root, "decision", conversation_id="other")["matches"], 0)
            self.assertEqual(decisions["notes"][0]["evidence"],
                             [{"message_id": c*64, "role": "user"} for c in ("1", "2")])
            proposals = query_records(root, "proposal", "영어")
            self.assertEqual(proposals["notes"][0]["evidence"], [{"message_id": "3"*64, "role": "assistant"}])
            self.assertEqual(query_records(root, "decision", "영어")["matches"], 0)
            self.assertEqual(query_records(root, "user_intent")["matches"], 1)
            self.assertEqual(query_records(root, "all", "회화")["matches"], 2)
            self.assertEqual(query_records(root, "all", '회화 "B"')["notes"], [])

    def test_parallel_spans_and_failed_edition(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            doc = fixture()
            path = root / FILENAME
            path.write_text(json.dumps(doc))
            summary = publish(root)
            edition = Path(summary["directory"])
            self.assertEqual(summary["inferred_types"]["UserIntentRecord"], 1)
            self.assertEqual(summary["evidence_links"], 2)
            self.assertEqual(summary["validation_results"], 0)
            data = Graph().parse(edition / "data.ttl")
            self.assertEqual(set(data.objects(NODE.s, KG.supported_by)), {NODE.m})
            self.assertEqual(set(data.objects(NODE.s, KG.cites)), {SPAN["1"*64], SPAN["2"*64]})
            self.assertEqual(data.value(SPAN["2"*64], KG.start), Literal(8))
            self.assertEqual(json.loads(str(data.value(NODE.m, KG.part_indexes))), [0, 2])
            self.assertEqual(publish(root), summary)
            pointer = (root / "rdf/latest.json").read_bytes()
            next(n for n in doc["nodes"] if n["id"] == "m")["role"] = "assistant"
            next(e for e in doc["edges"] if e["predicate"] == "authored_by")["target"] = "assistant"
            path.write_text(json.dumps(doc))
            with self.assertRaisesRegex(ValueError, "SHACL constraints failed"):
                publish(root)
            self.assertEqual((root / "rdf/latest.json").read_bytes(), pointer)
            report = Graph().parse(next((root / "rdf").glob("failed-*.ttl")))
            self.assertIn(NODE.s, report.objects(None, SH.focusNode))

    def test_bad_offsets_and_mismatched_evidence(self):
        ontology = Graph().parse(SCHEMAS / "personal.ttl")
        shapes = Graph().parse(SCHEMAS / "shapes.ttl")
        for broken in ("offset", "direct link", "other conversation"):
            with self.subTest(broken=broken):
                data = rdf_data(fixture())
                if broken == "offset":
                    data.set((SPAN["1"*64], KG.end, Literal(0)))
                elif broken == "direct link":
                    data.add((NODE.s, KG.supported_by, NODE.invented))
                else:
                    data.remove((NODE.s, RDF.type, KG.Decision))
                    data.remove((NODE.user, KG.decided, NODE.s))
                    data.add((NODE.s, RDF.type, KG.Proposal))
                    for pred, obj in list(data.predicate_objects(NODE.c)):
                        data.add((NODE.other, pred, obj))
                    data.add((NODE.other, KG.records_proposal, NODE.s))
                conforms, _, _ = validate(data, ont_graph=ontology, shacl_graph=shapes, inference="none")
                self.assertFalse(conforms)

    def test_learning_request_is_inferred_as_request(self):
        ontology = Graph().parse(SCHEMAS / "personal.ttl")
        data = Graph()
        data.add((NODE.example, RDF.type, KG.LearningRequest))
        derived = inferred_types(data, ontology)
        for cls in (KG.Request, KG.UserIntentRecord, KG.Statement):
            self.assertIn((NODE.example, RDF.type, cls), derived)
        self.assertNotIn((NODE.example, RDF.type, KG.Decision), derived)

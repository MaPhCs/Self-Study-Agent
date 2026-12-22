from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from self_study_agent.knowledge import Knowledge
from self_study_agent.personal_graph import FILENAME, build_personal_graph, search_personal_graph
from self_study_agent.settings import Config
from self_study_agent.summaries import summarize
from self_study_agent.web_export_graph import WEB_PROMPT, stage_archive, visible_turns
from self_study_agent.web_concepts import shared_concepts


def turn(key, parent, role, parts, **extra):
    message = {"id": "message-" + key, "author": {"role": role}, "create_time": 100,
               "content": {"content_type": "multimodal_text", "parts": parts}, **extra}
    return {"parent": parent, "message": message}


class WebGraphTests(unittest.TestCase):
    def setUp(self):
        self.conversation = {
            "id": "conversation-native", "title": "언어 공부", "current_node": "a",
            "mapping": {"root": {"parent": None, "message": None},
                        "old": turn("old", "root", "user", ["다른 가지"]),
                        "u": turn("u", "root", "user", ["영어", {"asset_pointer": "x"}, "회화를 연습하자."]),
                        "tool": turn("tool", "u", "tool", ["도구 결과"]),
                        "hidden": turn("hidden", "tool", "assistant", ["내부 메시지"],
                                       metadata={"is_visually_hidden_from_conversation": True}),
                        "internal": turn("internal", "hidden", "assistant", ["내부 메시지"], channel="analysis"),
                        "call": turn("call", "internal", "assistant", ["호출"], recipient="tool"),
                        "a": turn("a", "call", "assistant", ["영어 회화 일기를 제안합니다."])}}

    def test_active_web_branch_and_visible_text(self):
        turns = list(visible_turns(self.conversation))
        self.assertEqual([m["node_id"] for m in turns], ["u", "a"])
        self.assertEqual(turns[0]["source_parts"], [0, 2])
        self.assertEqual(turns[0]["content"], "영어\n회화를 연습하자.")
        self.conversation["mapping"]["u"]["parent"] = "a"
        with self.assertRaises(ValueError):
            list(visible_turns(self.conversation))

    def test_common_concept_requires_distinct_conversations_and_uses_cache(self):
        with TemporaryDirectory() as temp:
            config_path = Path(temp) / "config.toml"
            config_path.write_text('device_id="test"\nstate_dir="state"\n')
            tree = {"nodes": [
                {"id": "t1", "label": "음성 인식"}, {"id": "t2", "label": "음성 합성"},
                {"id": "d1", "conversation": "c1"}, {"id": "d2", "conversation": "c2"}],
                "edges": [{"kind": "shared_topic_candidate", "source": "t1", "target": "d1"},
                          {"kind": "shared_topic_candidate", "source": "t2", "target": "d2"}]}
            config = Config.read(config_path)
            with patch("self_study_agent.web_concepts.extract", return_value={"term_ids": ["t0"]}) as model:
                for _ in range(2):
                    self.assertEqual(shared_concepts(config, tree, "fixture"), {"음성": "음성"})
                self.assertEqual(model.call_count, 1)
                tree["nodes"][-1]["conversation"] = "c1"
                self.assertEqual(shared_concepts(config, tree, "fixture"), {})

    def test_graph_preserves_sources_attribution_and_cache(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "input.zip"
            with ZipFile(path, "w") as archive:
                archive.writestr("export/conversations-000.json",
                                 json.dumps([self.conversation], ensure_ascii=False))
                archive.writestr("attachments/other.json", "{}")
            config_path = root / "config.toml"
            config_path.write_text('device_id="test"\nstate_dir="state"\n')
            config = Config.read(config_path)
            config = replace(config, llm=config.llm | {"model": "fixture", "enabled": True})
            library = Knowledge(config)
            self.addCleanup(library.close)
            source = {"archive": str(path)}
            counts = stage_archive(path, config.state)
            self.assertEqual(counts["visible_messages"], {"user": 1, "assistant": 1})
            self.assertEqual(library.ingest()["messages_added"], 2)
            stage_archive(path, config.state)
            self.assertEqual(library.ingest()["already_ingested"], 1)
            output = {"title": "회화 연습", "topics": ["영어"], "items": [
                {"kind": "decision", "text": "영어 회화를 연습하기로 했다.", "detail": "",
                 "evidence": [{"message_id": "m1"}]},
                {"kind": "proposal", "text": "영어 회화 일기 쓰기", "detail": "",
                 "evidence": [{"message_id": "m2"}]}]}
            with patch("self_study_agent.summaries.extract", return_value=output) as model:
                report = summarize(library, prompt=WEB_PROMPT)
                counts = build_personal_graph(library, report, source)
                original = (config.state / FILENAME).read_bytes()
                cached = summarize(library, prompt=WEB_PROMPT)
                build_personal_graph(library, cached, source)
                self.assertEqual(model.call_count, 1)
                self.assertEqual(cached["cached_batches"], 1)
                self.assertEqual(original, (config.state / FILENAME).read_bytes())
            graph = json.loads(original)
            nodes = {n["id"]: n for n in graph["nodes"]}
            self.assertEqual(counts["statement_types"], {"decision": 1, "proposal": 1})
            self.assertEqual(search_personal_graph(config.state, "회화")["matches"], 2)
            self.assertFalse(search_personal_graph(config.state, "다른 가지")["notes"])
            self.assertEqual([e["source"] for e in graph["edges"] if e["predicate"] == "decided"], ["user"])
            self.assertTrue(all(e["source"] != "user" for e in graph["edges"]
                                if e["predicate"] == "records_proposal"))
            for edge in graph["edges"]:
                spec = graph["ontology"]["properties"][edge["predicate"]]
                self.assertEqual(nodes[edge["source"]]["kind"], spec["domain"])
                self.assertEqual(nodes[edge["target"]]["kind"], spec["range"])
                if edge["predicate"] == "supported_by":
                    msg = nodes[edge["target"]]
                    orig = self.conversation["mapping"][msg["node_id"]]["message"]
                    self.assertEqual(msg["native_id"], orig["id"])
                    text = "\n".join(orig["content"]["parts"][i] for i in msg["part_indexes"])
                    a, b = edge["text_range"]
                    row = library.db.execute("SELECT text FROM messages WHERE id=?", (edge["chunk_id"],)).fetchone()
                    self.assertEqual(text[a:b], row["text"])
            with self.assertRaises(ValueError):
                build_personal_graph(library, report | {"complete": False}, source)

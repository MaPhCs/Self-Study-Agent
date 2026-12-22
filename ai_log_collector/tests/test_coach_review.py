import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ai_log_collector.coach_review import add_message_previews, attempts, write_review
from ai_log_collector.examples.personal_ontology.rehearse import export_fixture
from ai_log_collector.sources import digest


class CoachReviewTests(unittest.TestCase):
    def test_remediation_answer_keeps_the_question_actually_asked(self):
        first = {"prompt": "첫 표?", "orders": {"A": [3], "B": [1]}}
        follow = {"stage": 1, "task_id": "1-2", "question": "각 주문 수부터 적어 보세요."}
        result = {"action": "review", "card": follow, "reason": "합계로 비교"}
        answer = {"kind": "answer", "id": "a", "task_id": "1-1", "answer": "A", "at": "t", "revision": 1,
                  "assessment": {"tools": ["read_attempt"]}, "result": result}
        events = [{"kind": "accept", "schedule": {"sessions": [first]}}, answer,
                  {"kind": "check-in"}, {**answer, "id": "b", "task_id": "1-2",
                                         "result": {"action": "advance", "card": None}}]
        rows = attempts({"events": events, "session": "wrong", "source": {"quote": "목표"}})
        self.assertEqual([r["exercise"]["question"] for r in rows], [first["prompt"], follow["question"]])
        self.assertEqual([r["attempt"] for r in rows], [1, 2])

    def test_uncited_assistant_message_is_shown_as_its_original_speaker(self):
        with TemporaryDirectory() as temp:
            archive = Path(temp) / "public.zip"
            export_fixture({"conversation_id": "chat", "title": "표 연습",
                            "turns": [{"id": "m", "role": "assistant", "text": "표를 채워 보세요."}]}, archive)
            message = {"id": "graph-message", "kind": "message", "node_id": "m", "native_id": "m", "role": "assistant"}
            graph = {"source": {"sha256": digest(archive.read_bytes())},
                     "nodes": [{"id": "c", "kind": "conversation", "zip_member": "conversations.json",
                                "array_index": 0, "native_id": "chat"}, message],
                     "edges": [{"source": "graph-message", "predicate": "in_conversation", "target": "c"}]}
            add_message_previews(archive, graph)
            self.assertEqual(message["preview"], "표를 채워 보세요.")
            message["role"] = "user"
            with self.assertRaises(ValueError):
                add_message_previews(archive, graph)

    def test_embedded_message_cannot_close_the_data_script(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "review.css").write_text("body{}")
            (root / "review.js").write_text("void 0;")
            payload = {"quote": "문장에서 </script>를 언급"}
            with patch("ai_log_collector.coach_review.review_data", return_value=payload):
                html = write_review(root, root).read_text()
            raw = html.split('type="application/json">')[1].split("</script>", 1)[0]
            self.assertEqual(json.loads(raw), payload)
            self.assertNotIn("<", raw)

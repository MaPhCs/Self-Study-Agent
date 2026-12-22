from argparse import Namespace
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from ai_log_collector.coach_assessment import checked_action
from ai_log_collector.learning_coach import run_coach, suggestions


class LearningCoachTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.store = self.state / "learning-coach/s1/session.json"
        self.initial = dict(source=None, question="매장별 주문당 판매량은?", days=["2026-12-23", "2026-12-25"],
                            minutes=15)
        self.grader = Mock(side_effect=AssertionError("unexpected model call"))

    def run_command(self, cmd, **fields):
        args = Namespace(state=self.state, session="s1", command=cmd, **fields)
        return run_coach(args, grader=self.grader)

    def test_suggestion_checks_speaker_and_the_cited_passage(self):
        transcript = "주문 배송을 확인해 주세요. " + "가" * 400 + "주문당 판매량을 비교하고 싶어요."
        db = sqlite3.connect(self.state / "knowledge.sqlite3")
        try:
            db.execute("CREATE TABLE messages(id TEXT, role TEXT, conversation TEXT, timestamp TEXT, text TEXT)")
            db.executemany("INSERT INTO messages VALUES (?, ?, 'c', '2026-12-21', ?)",
                           [("m1", "assistant", "주문당 판매량을 공부해 보세요."), ("m2", "user", transcript)])
            db.commit()
        finally:
            db.close()
        notes = [{"conversation_id": "c", "evidence": [{"message_id": mid, "role": "user"}]} for mid in ("m1", "m2")]
        with patch("ai_log_collector.rdf_memory.query_records", return_value={"edition": "e", "notes": notes}):
            record, = suggestions(self.state)
        source = record["source"]
        self.assertEqual(source["chunk_id"], "m2")
        self.assertIn("판매량", source["quote"])
        self.assertIn(source["quote"], transcript)
        self.assertNotIn("배송", source["quote"])

    def test_draft_revision_and_agreement(self):
        with self.assertRaises(ValueError):
            self.run_command("plan", **(self.initial | {"question": "평균 주문 배송시간은?"}))
        draft = self.run_command("plan", **self.initial)
        self.assertIsNone(draft["card"])
        self.assertEqual((draft["schedule"]["days"], draft["schedule"]["planned_minutes"]), (3, 30))
        self.assertEqual(draft["source"]["quote"], self.initial["question"])
        revised = self.run_command("revise", revision=1, days=self.initial["days"], minutes=10)
        self.assertEqual(revised["schedule"]["planned_minutes"], 20)
        for session in revised["schedule"]["sessions"]:
            self.assertEqual(sum(a["minutes"] for a in session["activities"]), 10)
            self.assertEqual(len(session["activities"]), 1)
        with self.assertRaises(ValueError):
            self.run_command("accept", revision=1)
        self.assertEqual(self.run_command("accept", revision=2)["card"]["stage"], 1)
        self.run_command("reject", revision=2)
        quiet = self.run_command("answer", task="1-1", event="cancelled", text="B")
        self.assertEqual((quiet["action"], quiet["card"]), ("silent", None))

    def test_cli_shortcut_asks_for_a_goal_for_related_or_mixed_topics(self):
        for question in ("Tableau 설치 방법은?", "주문 수와 영어 어순을 배우고 싶어."):
            with self.assertRaisesRegex(ValueError, "--unit"):
                self.run_command("plan", **(self.initial | {"question": question}))
        self.assertFalse(self.store.exists())
        plan = self.run_command("plan", **(self.initial | {"question": "태블로에서 막대 차트의 필드를 어떻게 배치할까?"}))
        self.assertEqual(plan["unit"], "chart-choice")

    def test_idempotency_and_stale_answer_do_not_call_grader(self):
        self.run_command("plan", **self.initial)
        card = self.run_command("accept", revision=1)["card"]
        self.grader = Mock(return_value={"action": "clarify", "reason": "분모가 필요합니다."})
        event = dict(task=card["task_id"], event="q1", text="B")
        follow = self.run_command("answer", **event)["card"]
        self.assertNotEqual(follow["task_id"], card["task_id"])
        checkpoint = self.store.read_bytes()
        self.assertTrue(self.run_command("answer", **event)["duplicate"])
        self.assertEqual(checkpoint, self.store.read_bytes())
        with self.assertRaises(ValueError):
            self.run_command("answer", **(event | {"text": "A"}))
        stale = self.run_command("answer", **(event | {"event": "late"}))
        self.assertIsNone(stale["card"])
        self.assertEqual(self.run_command("show")["attempts"], 1)
        self.grader.assert_called_once()
        self.grader.side_effect = RuntimeError("model failed")
        checkpoint = self.store.read_bytes()
        with self.assertRaises(RuntimeError):
            self.run_command("answer", task=follow["task_id"], event="q2", text="계산한 값")
        self.assertEqual(checkpoint, self.store.read_bytes())

    def test_diagnosis_uses_verified_criteria_and_can_keep_original_schedule(self):
        draft = self.run_command("plan", **self.initial)
        # Old drafts lacked the diagnostic exercise snapshot.
        old = json.loads(self.store.read_bytes())
        old.pop("diagnostic_exercise")
        old.pop("diagnostic_reference")
        self.store.write_text(json.dumps(old))
        self.grader.side_effect = None
        for revision, (statuses, quote, route) in enumerate([
            (("met","missing"), "A는 3", "focus"),
            (("met","met"), "답에 없는 근거", "baseline"),
            (("missing","missing"), "", "baseline"),
            (("met","contradicted"), "A는 3", "guided"),
        ], 1):
            self.grader.return_value = {"model":"fixture", "tools":["read_attempt"], "reason":"판정",
                "criteria": [{"number":i, "status":s, "quote":quote if s!="missing" else ""} for i,s in enumerate(statuses,1)]}
            proposal = self.run_command("diagnose", revision=revision, event=f"d{revision}", text="A는 3")
            self.assertEqual(proposal["diagnosis"]["route"], route)
            changed = proposal["suggested_schedule"]
            first = changed["sessions"][0]
            self.assertLessEqual(first["minutes"], 15)
            self.assertEqual(sum(a["minutes"] for a in first["activities"]), first["minutes"])
            self.assertEqual(changed["sessions"][1], draft["schedule"]["sessions"][1])
            if route == "baseline":
                self.assertEqual(changed, draft["schedule"])
        active = self.run_command("accept", revision=5)
        self.assertFalse(active["diagnosis_applied"])
        self.assertEqual(active["schedule"], draft["schedule"])
        self.assertEqual(active["attempts"], 0)

    def test_check_in_leaves_progress_and_waits_for_new_evidence(self):
        self.run_command("plan", **self.initial)
        card = self.run_command("accept", revision=1)["card"]
        actions = [self.run_command("check-in", on=d)["action"] for d in
                   ("2026-12-22", "2026-12-23", "2026-12-23", "2026-12-25")]
        self.assertEqual(actions, ["silent", "check-in", "silent", "silent"])
        self.assertEqual(self.run_command("show")["card"], card)
        events = json.loads(self.store.read_bytes())["events"]
        self.assertEqual(sum(e["kind"] == "check-in" and bool(e["result"]["card"]) for e in events), 1)

    def test_advance_requires_numerical_and_verbatim_evidence_from_the_learner(self):
        quote = "각 매장의 주문 수로 나눴다"
        judgment = {"action": "advance", "leader": "B", "mean_a": "4", "mean_b": "9",
                    "denominator_quote": quote, "reason": "충족"}
        context = {"previous_answers": ["B"], "answer": "A는 4.0개, B는 9개. " + quote,
                   "exercise": {"orders": {"A": [2,4,6], "B": [9]}}}
        self.assertEqual(checked_action(judgment, context)[0], "advance")
        for change in ({"answer": "B"}, {"answer": "A -4, B 9. " + quote},
                       {"answer": "A 14, B 9. " + quote}, {"answer": "A 4, B 9."}):
            self.assertEqual(checked_action(judgment, context | change)[0], "clarify")

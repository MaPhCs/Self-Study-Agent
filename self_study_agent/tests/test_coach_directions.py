from argparse import Namespace
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from self_study_agent.coach_assessment import checked_action
from self_study_agent.coach_directions import suggestions
from self_study_agent.coach_units import WORD_ORDER
from self_study_agent.learning_coach import run_coach


class DirectionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.notes = []
        self.lookup = patch("self_study_agent.rdf_memory.query_records", return_value={"edition": "one", "notes": self.notes})
        self.lookup.start()
        self.addCleanup(self.lookup.stop)
        with closing(sqlite3.connect(self.state / "knowledge.sqlite3")) as db:
            db.execute("CREATE TABLE messages(id TEXT, role TEXT, conversation TEXT, timestamp TEXT, text TEXT)")

    def turn(self, mid, day, text, *, speaker="user", indexed=True):
        with closing(sqlite3.connect(self.state / "knowledge.sqlite3")) as db:
            db.execute("INSERT INTO messages VALUES (?, ?, 'c', ?, ?)", (mid, speaker, day, text))
            db.commit()
        if indexed:
            self.notes.append({"kind": "request", "conversation_id": "c", "evidence": [{"message_id": mid, "role": "user"}]})

    def test_two_distinct_directions_use_recent_firsthand_requests(self):
        self.turn("other", "2026-12-22", "친구가 영어 어순을 공부하고 싶다고 말했어요.")
        self.turn("assistant", "2026-12-22", "Tableau를 연습해 봅시다.", speaker="assistant")
        self.turn("interest", "2026-12-20T10:00:00+09:00", "영어 어순을 연습하고 싶어요.")
        self.turn("utc", "2026-12-20T03:00:00+00:00", "Tableau가 궁금해요.")
        self.turn("older", "2026-12-01", "Tableau를 배우고 싶어요.")
        self.turn("mention", "2026-12-21", "Tableau를 설치했다. 피아노가 궁금해요.")
        choices = suggestions(self.state)
        self.assertEqual([c["source"]["chunk_id"] for c in choices], ["utc", "interest"])
        self.assertEqual([c["unit"] for c in choices], ["chart-choice", "english-word-order"])
        self.turn("stop", "2026-12-21", "Tableau 공부는 이미 완료했어.", indexed=False)
        self.assertEqual([c["unit"] for c in suggestions(self.state)], ["english-word-order"])
        self.turn("again", "2026-12-22", "Tableau를 다시 배우고 싶어요.")
        self.assertEqual(suggestions(self.state)[0]["source"]["chunk_id"], "again")

    def test_old_card_cannot_create_a_different_plan_and_retry_is_idempotent(self):
        self.turn("m1", "2026-12-20", "영어 어순을 연습하고 싶어요.")
        choice, = suggestions(self.state)
        args = Namespace(command="plan", session="current", state=self.state, days=["2026-12-23", "2026-12-28"],
                         minutes=10, source="m1", expected_choice=choice)
        self.assertEqual(run_coach(args), run_coach(args))
        self.assertEqual(run_coach(args)["goal"], WORD_ORDER.goal)
        changed = Namespace(**(vars(args) | {"session":"stale", "expected_choice": choice | {"unit":"chart-choice"}}))
        with self.assertRaises(ValueError):
            run_coach(changed)
        self.assertFalse((self.state/"learning-coach/stale/session.json").exists())
        active = run_coach(Namespace(command="accept", revision=1, state=self.state, session="current"))
        self.assertNotIn("orders", active["card"])
        self.assertIn("사과", active["card"]["question"])

    def test_rubric_checks_coverage_and_verbatim_learner_evidence(self):
        context = {"exercise": {"rubric": ["a", "b"]}, "answer": "동사를 먼저", "previous_answers": ["I like apples."]}
        rows = [{"number":1,"status":"met","quote":"I like apples."}, {"number":2,"status":"met","quote":"동사를 먼저"}]
        def action(items):
            return checked_action({"reason":"판정", "criteria":items}, context)[0]
        self.assertEqual(action(rows), "advance")
        self.assertEqual(action(rows[:1]), "clarify")
        self.assertEqual(action([rows[0], rows[0]]), "clarify")
        self.assertEqual(action([rows[0], rows[1] | {"quote":"문제에서만 나온 말"}]), "clarify")
        self.assertEqual(action([rows[0], rows[1] | {"status":"contradicted"}]), "review")
        self.assertEqual(action([rows[0], rows[1] | {"status":"missing","quote":""}]), "clarify")

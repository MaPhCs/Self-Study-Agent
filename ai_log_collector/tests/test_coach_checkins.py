from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from functools import partial
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from rdflib import Literal, RDF

from ai_log_collector.__main__ import state_lock
from ai_log_collector.coach_api_feedback import FeedbackStore
from ai_log_collector.coach_backend import Backend
from ai_log_collector.coach_checkins import CheckinClock, checkin_inbox, run_due
from ai_log_collector.coach_direction_view import CoachHTTPServer, DirectionHandler
from ai_log_collector.coach_session_rdf import COACH, learning_graph
from ai_log_collector.learning_coach import run_coach
from ai_log_collector.semantic_graph import new_graph


EARLY = date(2026, 12, 22)
DUE = date(2026, 12, 23)
LATE = date(2026, 12, 24)


class ClockTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.path = self.state / "learning-coach/sample/session.json"
        self.command("plan", source=None, question="주문당 판매량은?", days=["2026-12-23", "2026-12-26"], minutes=10)

    def command(self, command, grader=None, **fields):
        return run_coach(Namespace(command=command, session="sample", state=self.state, **fields), grader)

    def read(self):
        return json.loads(self.path.read_bytes())

    def inbox(self, day=DUE):
        return checkin_inbox(self.state, day)["notices"]

    def test_daily_and_manual_feedback_share_storage_without_duplicate_calls(self):
        self.command("accept", revision=1)
        backend = Backend("api", "test", "https://example.com/v1", "EXAMPLE_KEY", "daily_and_on_request")
        calls = []

        def answer(_backend, day, question, goals):
            calls.append((day, question, [g["session"] for g in goals]))
            return {"message": "두 매장의 자료를 비교해 보세요.", "sources": [goals[0]["session"]], "model": "test"}

        store = FeedbackStore(self.state, backend, answer)
        self.assertIsNone(store.request(EARLY))
        store.tick(DUE)
        store.worker.join(2)
        self.assertEqual(store.recent()[0]["status"], "done")
        restarted = FeedbackStore(self.state, backend, answer)
        self.assertEqual(restarted.request(DUE), store.recent()[0])
        self.assertEqual(len(calls), 1)
        row = restarted.request(DUE, event="user-1", question="어디부터 할까요?")
        self.assertEqual(row, restarted.request(LATE, event="user-1", question="어디부터 할까요?"))
        with self.assertRaises(ValueError):
            restarted.request(DUE, event="user-1", question="다른 질문")
        self.assertEqual(len(calls), 2)
        manual = FeedbackStore(self.state, Backend("api", "test", "https://example.com/v1", "KEY"), answer)
        self.assertIsNone(manual.request(DUE))
        self.assertEqual(manual.request(LATE, event="user-2", question="다른 날은요?")["status"], "done")
        self.assertEqual(len(calls), 3)

    def test_scheduled_goals_are_batched_and_next_planned_date_gets_one_new_request(self):
        self.command("accept", revision=1)
        common = dict(state=self.state, session="second")
        run_coach(Namespace(**common, command="plan", source=None, question="주문당 판매량은?",
                            days=[str(DUE), "2026-12-26"], minutes=15))
        run_coach(Namespace(**common, command="accept", revision=1))
        batches = []

        def inspect(_backend, _day, _question, goals):
            batches.append([g["session"] for g in goals])
            return {"message": "두 목표를 점검하세요.", "sources": batches[-1], "model": "test"}

        store = FeedbackStore(self.state, Backend("api", "test", "https://example.com/v1", "KEY",
                                                   "daily_and_on_request"), inspect)
        self.assertIsNone(store.request(EARLY))
        store.request(DUE)
        store.request(DUE)
        self.assertEqual(batches, [["sample", "second"]])
        self.assertIsNone(store.request(LATE))
        plan = self.read()
        plan["schedule"]["sessions"][0]["study_days"] = [{"date": str(DUE), "minutes": 5},
                                                         {"date": str(LATE), "minutes": 5}]
        self.path.write_text(json.dumps(plan))
        store.request(LATE)
        self.assertEqual(batches[-1], ["sample"])
        self.assertEqual(len(batches), 2)

    def test_inflight_and_failed_calls_are_not_automatically_repeated(self):
        self.command("accept", revision=1)
        backend = Backend("api", "test", "https://example.com/v1", "KEY", "daily_and_on_request")
        entered, finish = Event(), Event()
        calls = []

        def failing(*args):
            calls.append(1)
            entered.set()
            finish.wait(2)
            raise TimeoutError()

        store = FeedbackStore(self.state, backend, failing)
        store.tick(DUE)
        self.assertTrue(entered.wait(2))
        other = FeedbackStore(self.state, backend, failing)
        self.assertEqual(other.request(DUE)["status"], "pending")
        finish.set()
        store.worker.join(2)
        self.assertEqual(other.request(DUE)["status"], "failed")
        self.assertEqual(calls, [1])

    def test_no_http_requests_needed_for_midnight_restart_and_overdue_catchup(self):
        self.command("accept", revision=1)
        today = [EARLY]

        first_poll = Event()

        def read_day():
            day = today[0]
            first_poll.set()
            return day

        def serve():
            clock = CheckinClock(self.state, today=read_day, interval=0.01)
            handler = partial(DirectionHandler, state=self.state, page=self.state / "unused", choices=[])
            server = CoachHTTPServer(("127.0.0.1", 0), handler, clock)
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.005})
            thread.start()
            return server, thread

        def stop(server, thread):
            server.shutdown()
            thread.join(timeout=2)
            server.server_close()

        server, thread = serve()
        try:
            self.assertTrue(first_poll.wait(timeout=2))
            self.assertFalse(self.inbox(EARLY))
            today[0] = DUE
            deadline = monotonic() + 3
            while not self.inbox() and monotonic() < deadline:
                sleep(0.01)
            notice, = self.inbox()
            self.assertEqual((notice["task_id"], notice["scheduled_date"], notice["issued_on"]), ("1-1", str(DUE), str(DUE)))
        finally:
            stop(server, thread)
        before = self.path.read_bytes()
        today[0] = LATE
        clock = CheckinClock(self.state, today=lambda: today[0])
        clock.poll()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.inbox(LATE), [notice])
        self.assertEqual(self.read()["events"][-1]["trigger"], "server-clock")
        self.assertEqual(self.command("show")["attempts"], 0)

    def test_missed_day_dismissal_and_idempotence(self):
        self.command("accept", revision=1)
        self.assertEqual(run_due(self.state, LATE)["created"], 1)
        notice, = self.inbox(LATE)
        self.assertEqual((notice["issued_on"], notice["scheduled_date"]), (str(LATE), str(DUE)))
        with patch("ai_log_collector.learning_coach.korean_today", return_value=LATE):
            with self.assertRaises(ValueError):
                self.command("dismiss-check-in", task="other")
            self.command("dismiss-check-in", task="1-1")
            before = self.path.read_bytes()
            self.command("dismiss-check-in", task="1-1")
        self.assertFalse(self.inbox(LATE))
        self.assertEqual(run_due(self.state, date(2026, 12, 28))["created"], 0)
        self.assertEqual(self.path.read_bytes(), before)
        graph = learning_graph([self.read()], "edition", new_graph())
        check, = graph.subjects(RDF.type, COACH.ScheduleCheckIn)
        self.assertTrue(graph.value(check, COACH.dismissedAt))
        self.assertEqual(graph.value(check, COACH.trigger), Literal("calendar-tick"))
        self.assertEqual(str(graph.value(check, COACH.checkedTask)).split("/")[-1], "1-1")
        self.assertFalse(list(graph.subjects(RDF.type, COACH.Assessment)))

    def test_same_korean_day_answer_closes_old_card_without_immediate_repeat(self):
        self.command("accept", revision=1)
        run_due(self.state, DUE)
        with patch("ai_log_collector.learning_coach.now", return_value="2026-12-22T15:00:04+00:00"):
            follow = self.command("answer", task="1-1", event="a", text="B", grader=lambda _: {"action": "clarify", "reason": "분모를 설명해 주세요."})
        self.assertFalse(self.inbox())
        same_day = run_due(self.state, DUE)
        self.assertIn("이미 답안", same_day["sessions"][0]["reason"])
        self.assertEqual(same_day["created"], 0)
        self.assertEqual(run_due(self.state, LATE)["created"], 1)
        self.assertEqual(self.inbox(LATE)[0]["task_id"], follow["card"]["task_id"])
        self.command("reject", revision=1)
        self.assertFalse(self.inbox(LATE))
        self.assertEqual(run_due(self.state, LATE)["created"], 0)

    def test_busy_session_and_invalid_sibling_do_not_lose_due_event(self):
        self.assertEqual(run_due(self.state, DUE)["created"], 0)
        self.command("revise", revision=1, days=["2026-12-24", "2026-12-26"], minutes=8)
        self.command("accept", revision=2)
        self.assertEqual(run_due(self.state, DUE)["created"], 0)
        with state_lock(self.path.parent):
            self.assertEqual(run_due(self.state, LATE)["sessions"][0]["action"], "busy")
        broken = self.path.parent.parent / "other/session.json"
        broken.parent.mkdir()
        broken.write_text("invalid")
        result = run_due(self.state, LATE)
        self.assertEqual(result["created"], 1)
        self.assertIn("error", {s["action"] for s in result["sessions"]})
        self.assertEqual(checkin_inbox(self.state, LATE)["unavailable"], 1)
        self.assertEqual(self.inbox(LATE)[0]["revision"], 2)

    def test_two_clocks_create_only_one_notice(self):
        self.command("accept", revision=1)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: run_due(self.state, DUE), range(8)))
        self.assertEqual(sum(r["created"] for r in results), 1)
        self.assertEqual(len([e for e in self.read()["events"] if e["kind"] == "check-in"]), 1)

    def test_next_scheduled_stage_and_completion(self):
        self.command("accept", revision=1)
        run_due(self.state, DUE)
        card = self.command("show")["card"]
        for event, date_text, leader, a, b in [("one", "2026-12-23", "B", "4", "9"),
                                              ("two", "2026-12-26", "A", "7", "3")]:
            quote = "매장별 주문 수로 나눕니다"
            judgment = {"action": "advance", "reason": "계산과 이유 충족", "leader": leader,
                        "mean_a": a, "mean_b": b, "denominator_quote": quote}
            with patch("ai_log_collector.learning_coach.now", return_value=date_text + "T03:00:00+00:00"):
                result = self.command("answer", event=event, task=card["task_id"], grader=lambda _: judgment,
                                      text=f"{leader}점입니다. A는 {a}, B는 {b}. {quote}")
            card = result["card"]
            if card:
                self.assertEqual(run_due(self.state, LATE)["created"], 0)
                self.assertEqual(run_due(self.state, date(2026, 12, 26))["created"], 1)
                self.assertEqual(self.inbox(date(2026, 12, 26))[0]["stage"], 2)
        self.assertEqual(self.command("show")["status"], "final")
        self.assertFalse(self.inbox(date(2026, 12, 27)))
        self.assertEqual(run_due(self.state, date(2026, 12, 27))["created"], 0)

    def test_legacy_manual_reminder_is_reused_without_an_extra_card(self):
        self.command("accept", revision=1)
        self.command("check-in", on=str(DUE))
        plan = self.read()
        del plan["events"][-1]["trigger"]
        self.path.write_text(json.dumps(plan))
        checkpoint = self.path.read_bytes()
        self.assertEqual(run_due(self.state, LATE)["created"], 0)
        self.assertEqual(checkpoint, self.path.read_bytes())
        self.assertEqual(len(self.inbox(LATE)), 1)
        graph = learning_graph([plan], "edition", new_graph())
        self.assertEqual(list(graph.objects(None, COACH.trigger)), [Literal("manual")])

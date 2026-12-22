from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
import unittest
from unittest.mock import patch

from ai_log_collector.coach_direction_view import DirectionHandler
from ai_log_collector.learning_coach import run_coach


class StudyWebTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(
            DirectionHandler, state=self.state, choices=[], page=self.state / "unused"))
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.port = server.server_port
        run_coach(Namespace(state=self.state, session="lesson", command="plan", source=None,
                            question="영어 어순을 어떻게 연습할까?", days=["2026-12-23", "2026-12-25"], minutes=15))
        self.store = self.state / "learning-coach/lesson/session.json"
        logging = patch.object(DirectionHandler, "log_message")
        logging.start()
        self.addCleanup(logging.stop)

    def call(self, path, body=None, **override):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=4)
        headers = {"Origin": f"http://127.0.0.1:{self.port}", "X-Coach-View": "personal",
                   "Content-Type": "application/json", **override}
        try:
            conn.request("GET" if body is None else "POST", path, body=json.dumps(body) if body is not None else None,
                         headers=headers)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read())
        finally:
            conn.close()

    def test_saved_sessions_resume_and_check_revision_before_starting(self):
        status, rows = self.call("/plans")
        self.assertEqual((status, rows[0]["session"], rows[0]["status"]), (200, "lesson", "draft"))
        status, changed = self.call("/plans/lesson/revise", {"revision": 1, "days": ["2026-12-23", "2026-12-25"], "minutes": 10})
        self.assertEqual((status, changed["revision"], changed["schedule"]["planned_minutes"]), (200, 2, 20))
        self.assertEqual(self.call("/plans/lesson/accept", {"revision": 1})[0], 400)
        self.assertEqual(self.call("/plans/lesson/accept", {"revision": 2})[1]["card"]["stage"], 1)
        self.assertEqual(self.call("/plans/lesson/reject", {"revision": 2})[1]["status"], "rejected")
        with patch.object(DirectionHandler, "grade", side_effect=AssertionError("unexpected call")):
            status, quiet = self.call("/plans/lesson/answer", {"task": "1-1", "event": "late", "text": "abc"})
        self.assertEqual((status, quiet["history"], quiet["card"]), (200, [], None))
        self.assertTrue(quiet["notice"])
        self.assertEqual(self.call("/plans/lesson")[1]["status"], "rejected")

    def test_entry_diagnosis_changes_only_the_recommendation_until_accepted(self):
        path = "/plans/lesson"
        original = self.call(path)[1]
        self.assertIn("음악", original["diagnostic_exercise"]["prompt"])
        self.assertEqual(self.call(path + "/accept", {"revision": 1, "use_diagnosis": True})[0], 400)
        body = {"revision": 1, "event": "entry-one", "text": "I like music. like는 동사, music은 목적어."}
        judgment = {"model": "fixture", "tools": ["read_attempt"], "reason": "충족",
                    "criteria": [{"number": 1, "status": "met", "quote": "I like music."},
                                 {"number": 2, "status": "met", "quote": "like는 동사, music은 목적어."}]}
        baseline = self.store.read_bytes()
        with patch("ai_log_collector.coach_direction_view.grade_local", side_effect=[RuntimeError("failed"), judgment]) as grade:
            self.assertEqual(self.call(path + "/diagnose", body, Origin="http://example.test")[0], 403)
            self.assertEqual(self.call(path + "/diagnose", body)[0], 503)
            self.assertEqual(self.store.read_bytes(), baseline)
            _, draft = self.call(path + "/diagnose", body)
            checkpoint = self.store.read_bytes()
            self.assertEqual(self.call(path + "/diagnose", body)[1], draft)
            self.assertEqual(self.call(path + "/diagnose", body | {"text":"다른 답"})[0], 400)
            self.assertEqual(self.store.read_bytes(), checkpoint)
            self.assertEqual(grade.call_count, 2)
        self.assertEqual((draft["status"], draft["attempts"], draft["history"], draft["card"]), ("draft", 0, [], None))
        self.assertEqual(draft["schedule"], original["schedule"])
        first = draft["suggested_schedule"]["sessions"][0]
        self.assertEqual((draft["revision"], draft["diagnosis"]["route"], first["minutes"]), (2, "independent", 10))
        self.assertNotEqual(first["prompt"], original["schedule"]["sessions"][0]["prompt"])
        self.assertEqual(self.call(path + "/accept", {"revision": 1})[0], 400)
        _, revised = self.call(path + "/revise", {"revision": 2, "days": ["2026-12-24","2026-12-27"], "minutes": 6})
        self.assertEqual(revised["suggested_schedule"]["planned_minutes"], 12)
        _, active = self.call(path + "/accept", {"revision": 3, "use_diagnosis": True})
        self.assertTrue(active["diagnosis_applied"])
        self.assertEqual((active["card"]["minutes"], active["card"]["date"], active["card"]["question"]), (6, "2026-12-24", first["prompt"]))
        self.assertEqual(self.call(path + "/diagnose", body | {"event":"late","revision":3})[0], 400)

    def open_second_stage(self, revision=1):
        path = "/plans/lesson"
        self.call(path + "/accept", {"revision": revision})
        judgment = {"criteria": [{"number": i, "status": "met", "quote": "I like apples."}
                                 for i in range(1, 4)], "reason": "충족", "tools": ["read_attempt"], "model": "test"}
        with patch.object(DirectionHandler, "grade", return_value=judgment):
            status, active = self.call(path + "/answer", {"task": "1-1", "event": "pass", "text": "I like apples."})
        self.assertEqual((status, active["card"]["stage"]), (200, 2))
        return path, active

    def test_time_report_correction_and_workload_retries(self):
        path = "/plans/lesson"
        report = {"stage": 1, "minutes": 22, "revision": 1}
        self.assertEqual(self.call(path + "/report-time", report)[0], 400)
        _, active = self.open_second_stage()
        self.assertIsNone(active["pacing"]["stages"][0]["actual_minutes"])
        for bad in (True, "22", 1.5, 0, -1):
            self.assertEqual(self.call(path + "/report-time", report | {"minutes": bad})[0], 400)
        self.assertEqual(self.call(path + "/report-time", report | {"stage": 2})[0], 400)
        _, recorded = self.call(path + "/report-time", report)
        self.assertEqual(self.call(path + "/report-time", report)[1], recorded)
        self.assertEqual(recorded["card"], active["card"])
        self.assertEqual(recorded["pacing"]["proposal"]["minutes"], 10)
        self.assertEqual(self.call(path + "/apply-pacing", {"revision": 1})[0], 400)
        _, changed = self.call(path + "/apply-pacing", {"revision": 2})
        stored = self.store.read_bytes()
        self.assertEqual(self.call(path + "/apply-pacing", {"revision": 2})[1], changed)
        self.assertEqual(self.store.read_bytes(), stored)
        self.assertEqual(changed["attempts"], 1)
        self.assertEqual(changed["card"]["task_id"], active["card"]["task_id"])
        self.assertEqual((changed["schedule"]["planned_minutes"], changed["card"]["minutes"]), (25, 10))
        self.assertEqual(changed["history"][0]["result"]["card"], active["card"])
        _, fixed = self.call(path + "/report-time", {"revision": 3, "stage": 1, "minutes": 12})
        self.assertEqual(fixed["pacing"]["proposal"]["minutes"], 15)
        self.assertEqual(self.call(path + "/report-time", report)[1], fixed)
        _, restored = self.call(path + "/apply-pacing", {"revision": 4})
        self.assertEqual(restored["card"], active["card"])
        self.assertIsNone(restored["pacing"]["proposal"])
        self.assertEqual(self.call(path)[1], restored)

    def test_short_schedule_keeps_the_only_activity(self):
        path = "/plans/lesson"
        self.call(path + "/revise", {"revision": 1, "days": ["2026-12-23", "2026-12-25"], "minutes": 7})
        _, active = self.open_second_stage(revision=2)
        _, report = self.call(path + "/report-time", {"stage": 1, "minutes": 12, "revision": 2})
        self.assertIsNone(report["pacing"]["proposal"])
        self.assertIn("필수 활동만", report["pacing"]["note"])
        self.assertEqual(report["card"], active["card"])

    def test_second_stage_submission_closes_pacing_but_keeps_actual_time_editable(self):
        path, active = self.open_second_stage()
        self.call(path + "/report-time", {"revision": 1, "stage": 1, "minutes": 24})
        body = {"event": "partial", "task": active["card"]["task_id"], "text": "We read books."}
        def grade(context):
            return {"criteria": [{"number": i, "status": "missing", "quote": ""} for i in range(1, 4)],
                    "reason": "근거 부족", "tools": ["read_attempt"], "model": "test"}
        with patch.object(DirectionHandler, "grade", side_effect=grade):
            self.assertEqual(self.call(path + "/answer", body)[0], 200)
        self.assertIsNone(self.call(path)[1]["pacing"]["proposal"])
        self.assertEqual(self.call(path + "/apply-pacing", {"revision": 2})[0], 400)
        _, edited = self.call(path + "/report-time", {"revision": 2, "stage": 1, "minutes": 22})
        self.assertEqual(edited["pacing"]["stages"][0]["actual_minutes"], 22)

    def test_reviewed_profile_routes_new_or_freeform_directions_and_pins_the_plan(self):
        self.assertEqual(self.call("/whoami", **{"X-Coach-View":"wrong"})[0],403)
        change = {"revision":0, "action":"add", "text":"수채화 풍경을 그려보고 싶어요.", "category":"학습 목표"}
        self.assertEqual(self.call("/whoami",change,Origin="http://example.test")[0],403)
        profile = self.call("/whoami",change)[1]
        item = profile["items"][0]["id"]
        choice, = profile["recommendations"]
        self.assertEqual(choice["unit"],"question-exploration")
        selection = {"session":"from-profile", "unit":choice["unit"], "profile_item":item, "profile_revision":1,
                     "days":["2026-12-24","2026-12-26"], "minutes":12}
        status, first = self.call("/plans",selection)
        self.assertEqual(status,201)
        self.assertEqual((first["source"]["quote"],first["source"]["profile_revision"]),(change["text"],1))
        self.assertEqual(self.call("/plans",selection | {"session":"different","unit":"orders"})[0],400)
        self.call("/whoami", {"revision":1,"action":"exclude","item":item})
        self.assertFalse(self.call("/whoami")[1]["recommendations"])
        self.assertEqual(self.call("/whoami/1")[1]["items"][0]["status"],"confirmed")
        self.assertEqual(self.call("/plans",selection)[1],first)
        self.assertEqual(self.call("/plans",selection | {"session":"stale"})[0],400)
        preview = self.call("/question-options",{"question":"판화로 작품을 만들고 싶어요."})[1]
        status, direct = self.call("/plans", {**selection, "session":"direct-new", "question":preview["question"],
                                              "profile_revision":preview["profile_revision"], "profile_item":item})
        self.assertEqual(status,400)
        args = {k:v for k,v in selection.items() if k != "profile_item"}
        status, direct = self.call("/plans", args | {"session":"direct-new","question":preview["question"],"profile_revision":2})
        self.assertEqual((status,direct["source"]["origin"],direct["source"]["profile_revision"]),(201,"direct",2))

    def test_goal_design_web_validates_context_and_reschedules_saved_stages(self):
        self.assertEqual(self.call("/planning-context", **{"X-Coach-View":"none"})[0], 403)
        ctx = self.call("/planning-context")[1]
        self.assertEqual((ctx["items"], ctx["profile_revision"]), ([],0))
        design = {"start_date":ctx["today"], "daily_minutes":8, "weekdays":[0,2,4], "difficulty":"기초",
                  "outcome":"표를 만든다", "success":"항목 세 개를 설명한다", "profile_items":[]}
        data = {"session":"designed", "question":"박물관 전시를 비교하고 싶어요.", "unit":"question-exploration",
                "profile_revision":0, "design":design}
        result = {"goal":"전시 비교표 만들기", "rationale":"직접 비교", "model":"fixture", "tools":["read_goal_brief"],
                  "stages":[{"title":t, "method":t, "minutes":16,"prompt":"표를 제출하세요.","rubric":[t]}
                            for t in ("항목 선정","비교 설명")]}
        with patch.object(DirectionHandler,"design", return_value=result) as model:
            self.assertEqual(self.call("/plans", data | {"profile_revision":1})[0],400)
            self.assertEqual(self.call("/plans", data | {"days":["2026-12-22","2026-12-28"]})[0],400)
            self.assertEqual(self.call("/plans",data)[0],201)
            draft = self.call("/plans",data)[1]
            model.assert_called_once()
            self.assertEqual(draft["schedule"]["study_day_count"],4)
            status, r = self.call("/plans/designed/revise",{"revision":1,"calendar":{**design,"daily_minutes":16}})
            self.assertEqual((status,r["schedule"]["study_day_count"]),(200,2))
            self.assertEqual(self.call("/plans/designed/revise",{"revision":2,"days":["2026-12-23","2026-12-25"],"minutes":5})[0],400)
            self.assertEqual(self.call("/plans/designed/accept",{"revision":2})[1]["card"]["stage"],1)

    def test_direct_question_preview_without_archive_or_saved_state(self):
        before = self.store.read_bytes()
        status, preview = self.call("/question-options", {"question": "  Tableau 설치와 영어 어순을 공부할까?  "})
        self.assertEqual(status, 200)
        self.assertEqual(preview["question"], "Tableau 설치와 영어 어순을 공부할까?")
        chart, english = preview["options"]
        self.assertEqual((chart["unit"], chart["matched"]), ("chart-choice", ["Tableau"]))
        self.assertIn("차트", chart["goal"])
        self.assertEqual(english["matched"], ["영어", "어순"])
        self.assertEqual(self.call("/question-options", {"question": "피아노 페달을 어떻게 연습하지?"})[1]["options"], [])
        self.assertEqual(self.call("/question-options", {"question": "주문 수 비교"})[1]["options"][0]["orders"]["B"], [9])
        for value in (None, [], "   ", "가" * 501):
            self.assertEqual(self.call("/question-options", {"question": value})[0], 400)
        self.assertEqual(self.call("/question-options", {"question": "영어"}, Origin="http://example.test")[0], 403)
        self.assertEqual(self.store.read_bytes(), before)
        self.assertEqual(len(self.call("/plans")[1]), 1)

    def test_confirmed_goal_keeps_input_separate_and_retries_once(self):
        question = "Tableau와 영어 중 어느 것부터 연습할까?"
        body = {"question": question, "unit": "english-word-order", "session": "chosen",
                "days": ["2026-12-23", "2026-12-26"], "minutes": 12}
        for change in ({"unit": None}, {"unit": "orders"}, {"source": "m1"}, {"edition": "old"},
                       {"question": "피아노를 배울까?"}):
            self.assertEqual(self.call("/plans", body | change)[0], 400)
        self.assertEqual(len(self.call("/plans")[1]), 1)
        status, plan = self.call("/plans", body)
        self.assertEqual((status, plan["status"], plan["card"]), (201, "draft", None))
        self.assertIn("주어", plan["question"])
        self.assertEqual(plan["source"], {"origin": "direct", "role": "user", "quote": question, "matched_terms": ["영어"]})
        stored = self.state / "learning-coach/chosen/session.json"
        original = stored.read_bytes()
        self.assertEqual(self.call("/plans", body), (201, plan))
        for change in ({"question": "영어 어순은?"}, {"unit": "chart-choice"}, {"minutes": 18}):
            self.assertEqual(self.call("/plans", body | change)[0], 400)
        self.assertEqual(original, stored.read_bytes())
        self.assertIn("사과", self.call("/plans/chosen/accept", {"revision": 1})[1]["card"]["question"])
        self.assertEqual(self.call("/plans", body)[0], 400)

    def test_stock_preparation_routes_both_skills_and_starts_the_selected_exercise(self):
        question = "주식 관련해서 수학/데이터적 측면에서 준비할 것은?"
        status, preview = self.call("/question-options", {"question": question})
        self.assertEqual(status, 200)
        data, math = preview["options"]
        self.assertEqual((data["matched"], math["matched"]), (["주식", "데이터"], ["주식", "수학"]))
        self.assertIn("거래일", data["preparation"])
        self.assertIn("백분율", math["preparation"])
        for text, wanted in (("주가 결측치는?", [data["unit"]]), ("주식 수익률은?", [math["unit"]]),
                             ("주식 분석은 어디부터 시작하지?", [data["unit"], math["unit"]]),
                             ("주식회사 채용 데이터는?", []), ("연주가의 데이터는?", [])):
            self.assertEqual([o["unit"] for o in self.call("/question-options", {"question": text})[1]["options"]], wanted)
        for option in (data, math):
            unit = option["unit"]
            body = {"question": question, "unit": unit, "session": unit, "days": ["2026-12-24", "2026-12-26"], "minutes": 15}
            status, draft = self.call("/plans", body)
            self.assertEqual((status, draft["source"]["quote"], draft["source"]["matched_terms"]), (201, question, option["matched"]))
            _, active = self.call(f"/plans/{unit}/accept", {"revision": 1})
            self.assertEqual((active["card"]["question"], active["card"]["rubric"]), (option["first_task"], option["rubric"]))

    def test_uncovered_question_can_keep_its_own_exploration_plan(self):
        question = "피아노 페달을 어떻게 연습하지?"
        _, result = self.call("/question-options", {"question": question})
        self.assertEqual(result["options"], [])
        exploration = result["exploration"]
        body = {"question": question, "unit": exploration["unit"], "session": "open-topic",
                "days": ["2026-12-24", "2026-12-26"], "minutes": 15}
        self.assertEqual(self.call("/plans", body | {"question": "주가 수익률은?"})[0], 400)
        status, draft = self.call("/plans", body)
        self.assertEqual((status, draft["question"], draft["source"]), (201, question, {"origin":"direct", "quote":question, "role":"user"}))
        self.assertEqual(draft["schedule"]["sessions"][0]["rubric"], exploration["rubric"])
        self.assertIn("실제로", draft["schedule"]["sessions"][1]["rubric"][0])
        self.assertEqual(self.call("/plans", body)[1], draft)

    def test_model_failure_then_network_retry_records_only_one_answer(self):
        self.call("/plans/lesson/accept", {"revision": 1})
        payload = {"task": "1-1", "event": "retry-me", "text": "I like apples."}
        before = self.store.read_bytes()
        judgment = {"model": "fixture", "tools": ["read_attempt"], "reason": "문장 성분을 더 짚어 주세요.",
                    "criteria": [{"number": 1, "quote": "I like apples.", "status": "met"},
                                 {"number": 2, "quote": "", "status": "missing"},
                                 {"number": 3, "quote": "", "status": "missing"}]}
        with patch("ai_log_collector.coach_direction_view.grade_local", side_effect=[RuntimeError("failed"), judgment]) as grade:
            self.assertEqual(self.call("/plans/lesson/answer", payload)[0], 503)
            self.assertEqual(before, self.store.read_bytes())
            status, detail = self.call("/plans/lesson/answer", payload)
            original = self.store.read_bytes()
            duplicate = self.call("/plans/lesson/answer", payload)[1]
            self.assertEqual(grade.call_count, 2)
        self.assertEqual(status, 200)
        self.assertEqual(detail["history"][0]["result"]["action"], "clarify")
        self.assertEqual(duplicate["history"], detail["history"])
        self.assertIn("이미", duplicate["notice"])
        self.assertEqual(self.store.read_bytes(), original)
        self.assertEqual(self.call("/plans/lesson")[1], detail)

    def test_study_log_retries_corrections_deletion_and_daily_validation(self):
        path = "/plans/lesson"
        entry = {"entry": "notes", "version": 0, "day": "2020-01-01", "stage": 1,
                 "minutes": 8, "activity": "예문 두 개 읽기", "outcome": "노트 1쪽"}
        self.assertEqual(self.call(path + "/save-log", entry)[0], 400)
        self.call(path + "/accept", {"revision": 1})
        for invalid in ({"day": "9999-12-31"}, {"minutes": True}, {"stage": 3}, {"activity": " "}):
            self.assertEqual(self.call(path + "/save-log", entry | invalid)[0], 400)
        self.assertEqual(self.call(path)[1]["journal"]["entries"], [])
        for _ in range(2):
            status, result = self.call(path + "/save-log", entry)
            self.assertEqual((status, result["journal"]["minutes"], result["history"]), (200, 8, []))
        newer = entry | {"minutes": 15, "outcome": "예문 세 개", "version": 1}
        self.assertEqual(self.call(path + "/save-log", newer)[1]["journal"]["minutes"], 15)
        self.assertEqual(self.call(path + "/save-log", entry | {"minutes": 20})[0], 400)
        self.call(path + "/save-log", entry | {"entry": "practice", "minutes": 3})
        self.assertEqual(self.call(path)[1]["journal"]["minutes"], 18)
        self.assertEqual(self.call("/whoami")[1]["pending_achievements"], [])
        for _ in range(2):
            status, result = self.call(path + "/delete-log", {"entry":"notes","version":2})
            self.assertEqual((status, result["journal"]["minutes"]), (200, 3))
        self.assertEqual(self.call(path + "/save-log", newer | {"version":3})[0], 400)
        from rdflib import Graph, URIRef
        from ai_log_collector.coach_session_rdf import COACH, learning_graph
        graph = learning_graph([json.loads(self.store.read_bytes())], "edition", Graph())
        self.assertEqual(list(graph.objects(URIRef("urn:personal-kg:study:lesson"), COACH.studyLog)),
                         [URIRef("urn:personal-kg:study:lesson/log/practice")])

    def test_completed_goal_review_recommendation_and_plan_provenance(self):
        from rdflib import Graph, PROV, URIRef
        from ai_log_collector.coach_profile import versions
        from ai_log_collector.coach_session_rdf import COACH, learning_graph
        path, active = self.open_second_stage()
        self.assertEqual(self.call("/whoami")[1]["pending_achievements"], [])
        body = {"event":"finish", "task":active["card"]["task_id"], "text":"We read books."}
        judgment = {"criteria":[{"number":i, "status":"met", "quote":"We read books."} for i in range(1,4)],
                    "reason":"통과", "tools":["read_attempt"], "model":"fixture"}
        with patch.object(DirectionHandler, "grade", return_value=judgment) as grade:
            for _ in range(2):
                self.assertEqual(self.call(path + "/answer", body)[1]["status"], "final")
            grade.assert_called_once()
        self.assertFalse(self.call("/whoami")[1]["pending_achievements"])
        with patch.object(DirectionHandler, "exam", return_value={
            "material":"그들은 지도를 그린다.", "prompt":"문장을 영어로 바꾸고 성분을 짚으세요.",
            "reference":"They draw maps.", "model":"fixture", "tools":["read_goal_brief"]}):
            status, opened = self.call(path+"/open-final", {"event":"open","version":0})
        self.assertEqual((status,opened["final"]["phase"]),(200,"testing"))
        self.assertNotIn("reference",opened["final"]["rounds"][0])
        text = "They draw maps. They는 주어, draw는 동사, maps는 목적어로 한국어와 동사 위치가 다르다."
        with patch.object(DirectionHandler,"grade",return_value=judgment | {
            "criteria":[{"number":i,"status":"met","quote":text} for i in range(1,4)]}):
            self.assertEqual(self.call(path+"/final-answer", {"event":"test-pass","version":1,"text":text})[1]["status"],"completed")
        self.assertEqual(self.call(path+"/final-choice", {"event":"decide","version":2,"choice":"finish"})[1]["final"]["phase"],"closed")
        snapshot = self.call("/whoami")[1]
        self.assertEqual((snapshot["revision"], snapshot["recommendations"]), (0, []))
        candidate, = snapshot["pending_achievements"]
        self.assertEqual(candidate["achievement"]["final_event"], "test-pass")
        self.assertEqual(candidate["achievement"]["assessments"], ["pass", "finish"])
        key = candidate["id"]
        finalize = {"action":"finalize", "revision":0, "entries":[{"id":key, "included": False}]}
        self.assertEqual(self.call("/whoami",finalize)[1]["pending_achievements"], [])
        self.assertEqual(self.call("/whoami",finalize)[1]["recommendations"], [])
        self.assertEqual(len(versions(self.state)), 1)
        finalize.update(revision=1, entries=[{"id":key,"included":True}])
        profile = self.call("/whoami",finalize)[1]
        choice, = profile["recommendations"]
        self.assertEqual(choice["basis"],candidate["text"])
        self.assertIn("새로운 사례",choice["question"])
        self.assertEqual(self.call("/whoami/1")[1]["recommendations"], [])
        self.assertNotIn("pending_achievements",self.call("/whoami/1")[1])
        self.call(path + "/save-log", {"entry":"log1","version":0,"day":"2020-01-01","stage":2,
                                      "minutes":8,"activity":"예문 쓰기","outcome":"예문 세 개"})
        follow = {"session":"next", "unit":choice["unit"], "profile_item":key, "profile_revision":2,
                  "design":{"outcome":"새 예문", "success":"스스로 예문 설명", "difficulty":"기초",
                            "profile_items":[key], "start_date":"2026-12-22", "daily_minutes":8, "weekdays":[0,2]}}
        def design(context):
            experience, = context["whoami"]
            self.assertEqual((experience["category"], experience["text"]), ("경험", candidate["text"]))
            self.assertEqual(experience["practice"]["outcome"]["outcome"], "예문 세 개")
            self.assertEqual(context["question"], choice["question"])
            return {"goal":"새 예문 두 개를 만들고 비교한다.", "model":"fixture", "tools":["read_goal_brief"],
                    "stages":[{"title":"적용","method":"직접 쓰기","prompt":"새 예문은?","minutes":8,"rubric":["예문 제시"]},
                              {"title":"비교","method":"서로 대조","prompt":"차이점은?","minutes":8,"rubric":["차이 제시"]}]}
        with patch.object(DirectionHandler, "design", side_effect=design):
            status, plan = self.call("/plans",follow)
        self.assertEqual((status,plan["source"]["profile_revision"]), (201,2))
        self.call(path + "/delete-log", {"entry":"log1","version":1})
        self.assertNotIn("practice", self.call("/planning-context")[1]["items"][0])
        stored = self.call("/plans/next")[1]["design"]["profile_items"][0]
        self.assertEqual(stored["practice"]["outcome"]["version"], 1)
        root = "urn:personal-kg:study:lesson"
        node = URIRef("urn:personal-kg:whoami:2/item/" + key)
        plans = [json.loads(p.read_bytes()) for p in self.state.glob("learning-coach/*/session.json")]
        graph = learning_graph(plans, "edition", Graph(), versions(self.state))
        self.assertIn((URIRef("urn:personal-kg:study:next"), COACH.designInput, node), graph)
        evidence = graph.value(URIRef("urn:personal-kg:study:next"), COACH.priorPractice)
        self.assertEqual(str(graph.value(evidence, COACH.studyOutcome)), "예문 세 개")
        self.assertIn((node, PROV.wasDerivedFrom, URIRef(root+"/achievement")), graph)
        self.assertIn((URIRef(root+"/achievement"), PROV.wasDerivedFrom, URIRef(root+"/assessment/finish")), graph)

    def test_three_active_goals_concurrent_accept_and_release(self):
        for name in ("two", "three", "four"):
            run_coach(Namespace(state=self.state, session=name, command="plan", source=None,
                                question="영어 어순을 연습할까?", days=["2026-12-23","2026-12-24"], minutes=10))
        def accept(name):
            return self.call("/plans/"+name+"/accept", {"revision":1})[0]
        self.assertEqual([accept("lesson"), accept("two")], [200,200])
        barrier = Barrier(2)
        def race(name):
            barrier.wait(timeout=3)
            return accept(name)
        with ThreadPoolExecutor(2) as workers:
            statuses = list(workers.map(race, ["three","four"]))
        self.assertEqual(statuses.count(200), 1)
        snapshot = self.call("/study-overview")[1]
        waiting, = [p["session"] for p in snapshot["plans"] if p["status"] == "draft"]
        self.assertEqual(self.call("/plans/"+waiting)[1]["capacity"], {"active":3, "limit":snapshot["limit"]})
        self.assertEqual(accept(waiting), 400)
        self.call("/plans/two/reject", {"revision":1})
        self.assertEqual(accept(waiting), 200)

    def test_local_controls_and_missing_session(self):
        for path in ["/plans", "/plans/lesson", "/check-ins"]:
            self.assertEqual(self.call(path, **{"X-Coach-View": ""})[0], 403)
            self.assertEqual(self.call(path, Host="example.test")[0], 403)
        self.assertEqual(self.call("/plans/missing")[0], 404)
        stored = self.store.read_bytes()
        self.assertEqual(self.call("/plans/lesson/accept", {"revision": 1}, Origin="http://example.test")[0], 403)
        self.assertEqual(self.call("/plans/lesson/dismiss-check-in", {"task": "1-1"}, Origin="http://example.test")[0], 403)
        self.assertEqual(self.call("/plans/lesson/accept", {"revision": True})[0], 400)
        self.assertEqual(self.call("/plans/lesson/revise", {"revision": 1, "days": 3, "minutes": 10})[0], 400)
        self.assertEqual(self.store.read_bytes(), stored)

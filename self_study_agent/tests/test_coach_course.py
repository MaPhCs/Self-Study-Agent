from argparse import Namespace
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from rdflib import Graph, URIRef

from self_study_agent.coach_course import availability, course_schedule
from self_study_agent.coach_profile import update_profile
from self_study_agent.coach_session_rdf import COACH, learning_graph
from self_study_agent.learning_coach import run_coach


class CourseDesignTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.path = self.state / "learning-coach/s/session.json"
        self.input = {"start_date":"2026-12-31", "daily_minutes":10, "weekdays":[0, 4],
                      "outcome":"스케치 한 장", "success":"명암 세 단계가 뚜렷하다", "starting_point":"연필 선 연습",
                      "difficulty":"응용", "profile_items":[]}
        self.args = Namespace(command="plan", session="s", state=self.state, source=None, question="수채화에 쓸 스케치를 그리고 싶다",
                              chosen_unit="question-exploration", profile_revision=0, design=self.input)
        self.stages = [{"title":f"단계 {i}", "minutes":n, "method":"관찰하고 선 그리기", "prompt":f"스케치 {i} 점검",
                        "rubric":[f"단계 {i} 결과 확인"]} for i,n in enumerate([12, 10, 18], 1)]
        self.result = {"goal":"혼자 관찰 스케치를 그린다", "rationale":"연필 선 연습을 활용한다.",
                       "model":"fixture", "tools":["read_goal_brief"], "stages":self.stages}

    def command(self, name, **fields):
        return run_coach(Namespace(command=name, state=self.state, session="s", **fields))

    def test_goal_plan_retry_reschedule_and_checkpoints(self):
        designer=Mock(side_effect=lambda ctx: deepcopy(self.result))
        draft=run_coach(self.args,designer=designer)
        self.assertEqual(run_coach(self.args,designer=designer),draft)
        designer.assert_called_once()
        self.assertEqual(draft["goal"],self.result["goal"])
        self.assertNotIn("diagnostic_exercise",draft)
        sessions=draft["schedule"]["sessions"]
        self.assertEqual([s["date"] for s in sessions],["2027-01-04","2027-01-08","2027-01-15"])
        self.assertEqual(sessions[0]["study_days"][0],{"date":"2027-01-01","minutes":10})
        self.assertEqual(draft["schedule"]["planned_minutes"],40)
        self.assertIn(self.input["success"],sessions[-1]["rubric"])
        for s in sessions:
            self.assertEqual(sum(d["minutes"] for d in s["study_days"]),s["minutes"])
        with self.assertRaises(ValueError):
            self.command("diagnose", revision=1)
        revised=self.command("revise", revision=1, calendar={"start_date":"2026-12-31","daily_minutes":30,"weekdays":[0,4]})
        self.assertEqual([s["date"] for s in revised["schedule"]["sessions"]],["2027-01-01","2027-01-04","2027-01-08"])
        self.assertEqual(revised["goal"],draft["goal"])
        active=self.command("accept",revision=2)
        for index,row in enumerate(sessions,1):
            def grade(ctx):
                self.assertEqual(ctx["unit"],"designed-course")
                return {"reason":"달성","model":"fixture","tools":["read_attempt"],"criteria":[
                    {"number":j,"status":"met","quote":"연습 완료"} for j,_ in enumerate(ctx["exercise"]["rubric"],1)]}
            ans=Namespace(command="answer",session="s",state=self.state,task=active["card"]["task_id"],event=f"a{index}",text="연습 완료")
            active=run_coach(ans,grader=grade)
            self.assertEqual(active["action"],"advance")
        self.assertEqual(active["status"],"final")
        self.assertIn(self.input["success"], [c["criterion"] for c in self.command("show")["final"]["criteria"]])
        final=self.command("report-time",stage=3,minutes=20,revision=2)
        self.assertEqual(final["pacing"]["stages"][-1]["actual_minutes"],20)
        graph=learning_graph([json.loads(self.path.read_bytes())], "edition", Graph())
        self.assertEqual(str(graph.value(URIRef("urn:personal-kg:study:s"),COACH.targetOutcome)),self.input["outcome"])

    def test_only_selected_approved_profile_evidence_reaches_the_model(self):
        p=update_profile(self.state,None,{"action":"add","revision":0,"category":"선호 방법","text":"직접 그리며 익혀요."})
        item=p["items"][0]["id"]
        update_profile(self.state,None,{"action":"add","revision":1,"category":"경험","text":"저장만 한 내용"})
        self.args.profile_revision=2
        self.input["profile_items"]=[item]
        def verify(ctx):
            self.assertEqual(ctx["whoami"],[{"category":"선호 방법","text":"직접 그리며 익혀요."}])
            self.assertEqual(ctx["stage_count"],3)
            self.assertEqual(ctx["answers"]["outcome"],self.input["outcome"])
            return deepcopy(self.result)
        draft=run_coach(self.args,designer=verify)
        self.assertEqual(draft["design"]["profile_items"][0]["id"],item)
        self.args.session="s2"
        update_profile(self.state,None,{"action":"exclude","revision":2,"item":item})
        with self.assertRaises(ValueError):
            run_coach(self.args,designer=Mock(side_effect=AssertionError))
        self.args.profile_revision=3
        with self.assertRaises(ValueError):
            run_coach(self.args,designer=Mock(side_effect=AssertionError))

    def test_invalid_input_and_failed_design_are_retryable(self):
        for change in ({"weekdays":[]},{"weekdays":[False]},{"weekdays":[1,1]},{"daily_minutes":0},
                       {"start_date":"2026-02-30"},{"success":" "},{"difficulty":"미정"}):
            self.args.design=self.input | change
            with self.assertRaises(ValueError):
                run_coach(self.args,designer=Mock(side_effect=AssertionError))
            self.assertFalse(self.path.exists())
        self.args.design=self.input
        with self.assertRaises(RuntimeError):
            run_coach(self.args, designer=Mock(side_effect=RuntimeError("model unavailable")))
        with self.assertRaises(ValueError):
            run_coach(self.args,designer=lambda ctx:self.result | {"stages":[]})
        self.assertFalse(self.path.exists())
        self.assertEqual(run_coach(self.args,designer=lambda ctx:deepcopy(self.result))["revision"],1)
        self.args.design=self.input | {"difficulty":"기초"}
        with self.assertRaises(ValueError):
            run_coach(self.args,designer=Mock(side_effect=AssertionError))
        with self.assertRaises(ValueError):
            course_schedule(self.stages, availability(self.input | {"start_date":"9999-12-31"}))

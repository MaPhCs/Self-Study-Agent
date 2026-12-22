from argparse import Namespace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from rdflib import Graph, PROV, URIRef

from ai_log_collector.coach_journal import achievement_item
from ai_log_collector.coach_session_rdf import COACH, learning_graph
from ai_log_collector.learning_coach import run_coach


class FinalReviewTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.file = self.state / "learning-coach/a/session.json"
        self.draft("a")
        active = self.call("accept", revision=1)
        for i in range(2):
            active = self.call("answer", task=active["card"]["task_id"], event=f"s{i}", text="연습 예문")
        self.case = {"material": "그들은 지도를 그린다.", "prompt": "이 문장을 영어로 쓰고 어순을 설명하세요.",
                     "reference": "They draw maps.", "model": "fixture", "tools": ["read_goal_brief"]}

    def draft(self, session):
        return self.call("plan", session=session, source=None, question="영어 어순을 익히고 싶어요.",
                         days=["2026-12-23","2026-12-24"], minutes=15)

    @staticmethod
    def good(ctx):
        return {"model": "fixture", "tools": ["read_attempt"], "reason": "답안에서 확인",
                "criteria": [{"number":i, "status":"met", "quote":ctx["answer"]}
                             for i in range(1,len(ctx["exercise"]["rubric"])+1)]}

    def call(self, cmd, *, session="a", grade=None, examiner=None, **fields):
        return run_coach(Namespace(command=cmd, state=self.state, session=session, **fields),
                         grader=grade or self.good, examiner=examiner)

    def test_errors_retries_capacity_and_leave_without_claim(self):
        for s in ["b","c","d"]:
            self.draft(s)
            if s != "d":
                self.call("accept",session=s,revision=1)
        with self.assertRaisesRegex(ValueError,"3개"):
            self.call("accept",session="d",revision=1)
        args = {"event":"o", "version":0}
        with self.assertRaises(ValueError):
            self.call("open-final",examiner=lambda _:dict(self.case,material=""),**args)
        self.assertEqual(self.call("show")["final"]["version"],0)
        generator = Mock(return_value=self.case)
        for _ in range(2):
            view = self.call("open-final",examiner=generator,**args)
            self.assertNotIn("reference",view["final"]["rounds"][0])
        generator.assert_called_once()
        def incomplete(ctx):
            return self.good(ctx) | {"criteria":[{"number":i,"status":"met","quote":"They draw maps."} for i in range(1,4)]}
        req = {"event":"x","version":1,"text":"모르겠습니다."}
        grader = Mock(side_effect=incomplete)
        for _ in range(2):
            view = self.call("final-answer", grade=grader, **req)
            self.assertEqual(view["final"]["phase"],"clarify")
        grader.assert_called_once()
        checks = view["final"]["rounds"][0]["attempts"][0]["checks"]
        self.assertTrue(all(c["status"]=="unverified" and c["quote"]=="" for c in checks))
        with self.assertRaises(ValueError):
            self.call("final-answer", **(req | {"text":"다른 답안"}))
        with self.assertRaises(ValueError):
            self.call("final-choice", event="stale",version=1,choice="direction")
        closed=self.call("final-choice", event="leave",version=2,choice="direction")
        self.assertEqual((closed["status"],closed["final"]["choice"]),("rejected","direction"))
        self.assertIsNone(achievement_item(json.loads(self.file.read_bytes())))
        self.assertEqual(self.call("accept",session="d",revision=1)["status"],"active")

    def test_targeted_practice_new_test_and_scoped_supplement_quotes(self):
        self.call("open-final", event="o",version=0, examiner=lambda _:self.case)
        def wrong(ctx):
            return self.good(ctx) | {"criteria":[{"number":i,"status":s,"quote":ctx["answer"]}
                    for i,s in enumerate(("met","met","contradicted"),1)]}
        review=self.call("final-answer",event="wrong",version=1,text="순서가 같다.",grade=wrong)
        self.assertEqual(review["final"]["phase"],"review")
        practice=self.call("final-choice",event="back",version=2,choice="practice")["final"]["rounds"][0]["practice"][0]
        self.assertEqual((len(practice["criteria"]),practice["stage"]),(1,1))
        ready=self.call("final-answer",event="repair",version=3,text="영어는 동사가 목적어 앞이다.")
        self.assertEqual(ready["final"]["phase"],"ready")
        with self.assertRaisesRegex(ValueError,"새 사례"):
            self.call("open-final",event="new",version=4,examiner=lambda _: self.case)
        seen = {}
        def generate(ctx):
            seen.update(ctx)
            return dict(self.case,material="그는 종이를 접는다.",reference="He folds paper.")
        self.call("open-final",event="new",version=4,examiner=generate)
        self.assertIn(self.case["material"],seen["previous"])
        def partial(ctx):
            self.assertFalse(ctx["previous_answers"])
            self.assertEqual(ctx["reference"],"He folds paper.")
            rows=self.good(ctx)
            rows["criteria"][-1].update(status="missing",quote="")
            return rows
        first="He folds paper. He가 주어이고 folds가 동사, paper가 목적어다."
        self.call("final-answer",event="partial",version=5,text=first,grade=partial)
        def supplement(ctx):
            self.assertEqual(ctx["previous_answers"],[first])
            self.assertEqual(len(ctx["prior_met"]),2)
            rows=self.good(ctx)
            for row in rows["criteria"][:2]:
                row["quote"]=first
            return rows
        done=self.call("final-answer",event="last",version=6,text="한국어와 달리 동사가 목적어 앞에 있다.",grade=supplement)
        self.assertEqual((done["status"],done["final"]["phase"]),("completed","passed"))
        self.call("final-choice",event="elsewhere",version=7,choice="direction")
        plan=json.loads(self.file.read_bytes())
        self.assertEqual(achievement_item(plan)["achievement"]["final_event"],"last")
        graph=learning_graph([plan],"edition",Graph())
        node=lambda path: URIRef("urn:personal-kg:study:a/"+path)
        self.assertIn((node("achievement"), PROV.wasDerivedFrom,node("final-review/last")),graph)
        self.assertIn((node("final-review/last/check/1"),COACH.quotedAnswer,node("final-answer/partial")),graph)
        self.assertIn((node("decision/elsewhere"),PROV.wasDerivedFrom,node("final-review/last")),graph)
        self.assertIn((node("final/2"),PROV.wasDerivedFrom,node("final-review/repair")),graph)
        plan["final"]["rounds"][-1]["attempts"][-1]["checks"][0]["quote"]="다른 과제의 인용"
        self.assertIsNone(achievement_item(plan))
        with self.assertRaisesRegex(ValueError, "SHACL"):
            learning_graph([plan], "edition", Graph())

    def test_existing_completion_keeps_original_evidence(self):
        old=json.loads(self.file.read_bytes())
        old.pop("final")
        old["status"]="completed"
        old["events"][-1]["result"]["status"]="completed"
        self.file.write_text(json.dumps(old))
        self.assertIsNone(self.call("show")["final"])
        claim=achievement_item(old)
        self.assertNotIn("final_event",claim["achievement"])
        self.assertNotIn("최종 테스트",claim["text"])
        learning_graph([old],"edition",Graph())

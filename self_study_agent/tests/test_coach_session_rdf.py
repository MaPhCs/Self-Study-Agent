from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from rdflib import Graph, Literal, PROV, RDF, RDFS, URIRef
from pyshacl import validate

from self_study_agent.coach_rdf_view import rdf_documents
from self_study_agent.coach_session_rdf import COACH, STUDY, learning_graph
from self_study_agent.learning_coach import run_coach
from self_study_agent.semantic_graph import KG, SCHEMAS, SPAN, new_graph


class CoachingProvenanceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.records = new_graph()
        self.path = self.state / "learning-coach/test/session.json"
        self.session = STUDY.test

    def command(self, name, grader=None, **fields):
        return run_coach(Namespace(state=self.state, session="test", command=name, **fields), grader)

    def graph(self, plan=None, edition="one"):
        return learning_graph([plan or json.loads(self.path.read_bytes())], edition, self.records)

    def make_plan(self):
        self.command("plan", source=None, question="영어 어순을 연습하고 싶습니다.",
                     days=["2026-12-23", "2026-12-25"], minutes=10)

    def test_diagnostic_rdf_links_only_a_chosen_proposal_to_the_first_task(self):
        self.make_plan()
        answer = "I like music. like는 동사이고 music은 목적어다."
        def grade(context):
            return {"model":"fixture", "tools":["read_attempt"], "reason":"충족", "criteria":[
                {"number":1, "status":"met", "quote":"I like music."},
                {"number":2, "status":"met", "quote":"like는 동사이고 music은 목적어다."}]}
        self.command("diagnose", revision=1, event="entry", text=answer, grader=grade)
        node = URIRef(f"{self.session}/diagnosis/entry")
        graph = self.graph()
        self.assertEqual(graph.value(node, PROV.value), Literal(answer))
        self.assertEqual(len(list(graph.objects(node, COACH.entryCheck))), 2)
        self.assertFalse(list(graph.subjects(RDF.type, COACH.Task)))
        self.command("accept", revision=2, use_diagnosis=True)
        graph = self.graph()
        self.assertEqual(graph.value(node, COACH.informedTask), URIRef(f"{self.session}/task/1-1"))
        self.assertFalse(list(graph.subjects(RDF.type, COACH.LearnerAnswer)))
        graph.set((URIRef(f"{node}/check/1"), PROV.value, Literal("원문에 없는 말")))
        shapes = Graph().parse(SCHEMAS / "coach-shapes.ttl", format="turtle")
        self.assertFalse(validate(graph, shacl_graph=shapes)[0])

    def test_self_report_and_accepted_change_preserve_task_history(self):
        from self_study_agent.coach_review import attempts
        from self_study_agent.coach_checkins import check_in, pending_checkin
        from datetime import date

        self.command("plan", source=None, question="영어 어순을 연습하고 싶습니다.",
                     days=["2026-12-23", "2026-12-25"], minutes=20)
        self.command("accept", revision=1)
        grade = self.grade("I", ("met", "met", "met"))
        first = self.command("answer", task="1-1", event="first", text="I like apples.", grader=grade)
        task_id = first["card"]["task_id"]
        self.command("check-in", on="2030-01-01")
        self.command("report-time", stage=1, minutes=29, revision=1)
        self.command("apply-pacing", revision=2)
        plan = json.loads(self.path.read_bytes())
        self.assertEqual(pending_checkin(plan, date(2030, 1, 2))["minutes"], 15)
        self.assertIsNone(check_in(plan, date(2030, 1, 2))["card"])
        self.command("answer", task=task_id, event="second", text="I read books.", grader=grade)
        done = self.command("report-time", stage=2, minutes=17, revision=3)
        self.assertEqual((done["status"], done["attempts"]), ("final", 2))
        self.assertEqual([(s["actual_minutes"], s["planned_minutes"]) for s in done["pacing"]["stages"]],
                         [(29, 20), (17, 15)])
        history = attempts(json.loads(self.path.read_bytes()))
        self.assertEqual((history[0]["result"]["card"]["minutes"], history[1]["exercise"]["minutes"]), (20, 15))
        self.command("report-time", stage=1, minutes=27, revision=4)
        graph = self.graph()
        report, change = URIRef(f"{self.session}/time/2"), URIRef(f"{self.session}/pacing/3")
        self.assertEqual(graph.value(change, PROV.wasDerivedFrom), report)
        self.assertEqual(graph.value(change, COACH.adjustedTask), URIRef(f"{self.session}/task/{task_id}"))
        self.assertEqual(graph.value(report, COACH.completion), URIRef(f"{self.session}/assessment/first"))
        self.assertEqual(graph.value(URIRef(f"{self.session}/time/5"), PROV.wasRevisionOf), report)
        self.assertEqual(graph.value(URIRef(f"{self.session}/time/4"), COACH.actualMinutes), Literal(17))
        graph.set((change, PROV.wasDerivedFrom, URIRef(f"{self.session}/answer/first")))
        shapes = Graph().parse(SCHEMAS / "coach-shapes.ttl", format="turtle")
        self.assertFalse(validate(graph, shacl_graph=shapes)[0])

    def test_direct_question_rdf_records_original_wording_and_chosen_goal(self):
        text = "주문 수와 영어 어순 중 하나를 배우고 싶어."
        plan = self.command("plan", source=None, question=text, chosen_unit="orders",
                            days=["2026-12-23", "2026-12-25"], minutes=10)
        graph = self.graph()
        self.assertEqual(graph.value(self.session, COACH.questionSource), Literal(text))
        self.assertEqual(graph.value(self.session, COACH.questionOrigin), Literal("direct"))
        self.assertEqual(set(graph.objects(self.session, COACH.matchedTerm)), {Literal("주문")})
        self.assertEqual(graph.value(self.session, RDFS.label), Literal(plan["question"]))
        self.assertEqual(graph.value(self.session, COACH.goal), Literal(plan["goal"]))
        self.assertFalse(list(graph.objects(self.session, PROV.wasDerivedFrom)))

    def grade(self, quote, statuses):
        def evaluate(context):
            return {"criteria": [{"number": i, "status": status, "quote": "" if status == "missing" else quote}
                                 for i, status in enumerate(statuses, 1)],
                    "reason": "저장한 판정", "tools": ["read_attempt"], "model": "test"}
        return evaluate

    def test_previous_clarification_is_evidence_and_retry_does_not_create_a_second_attempt(self):
        self.make_plan()
        self.assertFalse(list(self.graph().subjects(RDF.type, COACH.Task)))
        self.command("accept", revision=1)
        first = self.command("answer", task="1-1", event="a", text="I like apples.",
                             grader=self.grade("I like apples.", ("met", "missing", "missing")))
        body = dict(task=first["card"]["task_id"], event="b", text="I는 주어입니다.")
        def continuation(context):
            self.assertEqual(context["previous_answers"], ["I like apples."])
            self.assertEqual([c["quote"] for c in context["prior_met"]], ["I like apples."])
            return self.grade("I like apples.", ("met", "met", "met"))(context)
        second = self.command("answer", **body, grader=continuation)
        self.assertEqual(second["action"], "advance")
        graph = self.graph()
        checked = URIRef(f"{self.session}/assessment/b/check/1")
        self.assertEqual(set(graph.objects(checked, COACH.quotedAnswer)), {URIRef(f"{self.session}/answer/a")})
        task = URIRef(f"{self.session}/task/{second['card']['task_id']}")
        self.assertEqual(set(graph.subjects(COACH.nextTask, task)), {URIRef(f"{self.session}/assessment/b")})
        duplicate = self.command("answer", **body)
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(set(graph), set(self.graph()))
        # A quote left over from a different stage is not attributable to its answer.
        third = self.command("answer", task=second["card"]["task_id"], event="c", text="We read books.",
                             grader=self.grade("We read books.", ("met", "met", "met")))
        self.assertEqual(third["status"], "final")
        plan = json.loads(self.path.read_bytes())
        plan["events"][-1]["result"]["checks"][0]["quote"] = "I like apples."
        graph = self.graph(plan)
        orphan = URIRef(f"{self.session}/assessment/c/check/1")
        self.assertEqual(graph.value(orphan, COACH.status), Literal("unverified"))
        self.assertFalse(list(graph.objects(orphan, COACH.quote)))
        self.assertFalse(list(graph.objects(URIRef(f"{self.session}/assessment/c"), COACH.nextTask)))

    def test_matches_all_eligible_answers_but_no_evidence_for_a_missing_criterion(self):
        self.make_plan()
        self.command("accept", revision=1)
        first = self.command("answer", task="1-1", event="a", text="I like apples.",
                             grader=self.grade("I", ("met", "missing", "missing")))
        self.command("answer", task=first["card"]["task_id"], event="b", text="I는 주어.",
                     grader=self.grade("I", ("met", "missing", "missing")))
        graph = self.graph()
        check = URIRef(f"{self.session}/assessment/b/check/1")
        self.assertEqual(set(graph.objects(check, COACH.quotedAnswer)),
                         {URIRef(f"{self.session}/answer/{event}") for event in ("a", "b")})
        missing = URIRef(f"{self.session}/assessment/b/check/2")
        self.assertFalse(list(graph.objects(missing, COACH.quotedAnswer)))
        graph.set((check, COACH.quote, Literal("제출하지 않은 인용")))
        self.assertFalse(validate(graph, shacl_graph=str(SCHEMAS / "coach-shapes.ttl"))[0])

    def test_live_html_and_turtle_follow_cli_state_without_restarting(self):
        directory = self.state / "rdf" / ("a" * 64)
        directory.mkdir(parents=True)
        (directory / "summary.json").write_text(json.dumps({"edition": directory.name, "conforms": True}))
        (directory / "validation.ttl").write_text(
            "@prefix sh: <http://www.w3.org/ns/shacl#> . [] a sh:ValidationReport ; sh:conforms true .")
        for name in ("data.ttl", "inferred-types.ttl", "ontology.ttl"):
            (directory / name).write_text("")
        _, turtle = rdf_documents(self.state, directory, [])
        self.assertEqual(len(Graph().parse(data=turtle, format="turtle")), 0)
        self.make_plan()
        self.command("accept", revision=1)
        self.command("answer", task="1-1", event="a", text="I like apples.",
                     grader=self.grade("I like apples.", ("met", "missing", "missing")))
        html, turtle = rdf_documents(self.state, directory, [])
        graph = Graph().parse(data=turtle, format="turtle")
        payload = json.loads(html.split(b'id="payload">')[1].split(b"</script>")[0])
        self.assertEqual(len(graph), payload["rdf"]["counts"]["learning"])
        self.assertIn(payload["rdf"]["lastAssessment"], {str(s) for s in graph.subjects(RDF.type, COACH.Assessment)})
        self.assertEqual(len(set(graph.objects(None, COACH.nextTask))), 1)
        self.assertEqual((html, turtle), rdf_documents(self.state, directory, []))

    def test_only_a_source_in_the_same_edition_links_to_the_archive(self):
        self.make_plan()
        self.command("reject", revision=1)
        self.command("answer", task="1-1", event="late", text="늦은 답")
        plan = json.loads(self.path.read_bytes())
        plan["source"] = {"chunk_id": "m1", "edition": "one", "quote": "영어 어순", "role": "user"}
        graph = self.graph(plan)
        self.assertFalse(list(graph.objects(self.session, PROV.wasDerivedFrom)))
        self.records.add((SPAN.m1, RDF.type, KG.EvidenceSpan))
        self.assertEqual(self.graph(plan).value(self.session, PROV.wasDerivedFrom), SPAN.m1)
        stale = self.graph(plan, edition="two")
        self.assertFalse(list(stale.objects(self.session, PROV.wasDerivedFrom)))
        self.assertEqual(stale.value(self.session, COACH.sourceEdition), Literal("one"))
        self.assertFalse(list(stale.subjects(RDF.type, COACH.Assessment)))
        self.assertFalse(list(stale.subjects(RDF.type, COACH.LearnerAnswer)))

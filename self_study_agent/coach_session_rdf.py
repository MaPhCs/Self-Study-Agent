"""Project stored coaching decisions and their learner evidence into RDF."""

from urllib.parse import quote

from rdflib import Graph, Literal, Namespace, PROV, RDF, RDFS, URIRef, XSD

from .coach_course import design_reason
from .coach_journal import achievement_item, journal_rows
from .coach_review import attempts, first_exercise
from .semantic_graph import KG, NODE, SCHEMAS, SPAN, new_graph
from .settings import identifier
from .sources import encoded


COACH = Namespace("urn:personal-kg:coach:")
STUDY = Namespace("urn:personal-kg:study:")
ACTIONS = {"review": "보완 과제", "clarify": "확인 질문", "advance": "단계 진행"}


def add_diagnoses(graph, root, plan):
    for event in plan["events"]:
        if event["kind"] != "diagnose":
            continue
        d = event["diagnosis"]
        node = URIRef(f"{root}/diagnosis/{identifier(d['event'])}")
        graph.add((root, COACH.entryDiagnosis, node))
        graph.add((node, RDF.type, COACH.EntryDiagnosis))
        graph.add((node, RDFS.label, Literal(f"초기 진단 · 초안 {event['revision']}판")))
        graph.add((node, COACH.prompt, Literal(d["exercise"]["prompt"])))
        graph.add((node, PROV.value, Literal(d["answer"])))
        graph.add((node, COACH.route, Literal(d["route"])))
        graph.add((node, COACH.reason, Literal(d["reason"])))
        graph.add((node, COACH.revision, Literal(event["revision"])))
        graph.add((node, COACH.recordedAt, Literal(event["at"], datatype=XSD.dateTime)))
        first = event["suggested_schedule"]["sessions"][0]
        graph.add((node, COACH.recommendedMinutes, Literal(first["minutes"])))
        graph.add((node, COACH.recommendedPrompt, Literal(first["prompt"])))
        graph.add((node, COACH.model, Literal(d["model"])))
        for tool in d["tools"]:
            graph.add((node, COACH.usedTool, Literal(tool)))
        for i, row in enumerate(d["checks"], 1):
            check = URIRef(f"{node}/check/{i}")
            graph.add((node, COACH.entryCheck, check))
            graph.add((check, RDF.type, COACH.EntryCheck))
            graph.add((check, RDFS.label, Literal(row["criterion"])))
            graph.add((check, COACH.status, Literal(row["status"])))
            if row["quote"]:
                graph.add((check, PROV.value, Literal(row["quote"])))
        if plan.get("diagnosis_applied") and plan["diagnosis"]["event"] == d["event"]:
            graph.add((node, COACH.informedTask, URIRef(f"{root}/task/1-1")))


def add_pacing(graph, root, plan):
    latest = {}
    for event in plan["events"]:
        if event["kind"] == "report-time":
            stage = event["stage"]
            node = URIRef(f"{root}/time/{event['revision']}")
            graph.add((root, COACH.timeReport, node))
            graph.add((node, RDF.type, COACH.StageTimeReport))
            graph.add((node, RDFS.label, Literal(f"{stage}회차 직접 기록 · {event['minutes']}분")))
            graph.add((node, COACH.stage, Literal(stage)))
            graph.add((node, COACH.actualMinutes, Literal(event["minutes"])))
            graph.add((node, COACH.plannedMinutes, Literal(event["planned_minutes"])))
            graph.add((node, COACH.completion, URIRef(f"{root}/assessment/{identifier(event['completion'])}")))
            graph.add((node, PROV.wasAttributedTo, NODE.user))
            if stage in latest:
                graph.add((node, PROV.wasRevisionOf, latest[stage]))
            latest[stage] = node
        elif event["kind"] == "apply-pacing":
            node = URIRef(f"{root}/pacing/{event['revision']}")
            graph.add((node, RDF.type, COACH.WorkloadChange))
            graph.add((node, RDFS.label, Literal(f"둘째 회차 분량 조정 · {event['from_minutes']}분 → {event['minutes']}분")))
            graph.add((node, COACH.adjustedTask, URIRef(f"{root}/task/{identifier(event['task_id'])}")))
            graph.add((node, PROV.wasDerivedFrom, URIRef(f"{root}/time/{event['report_revision']}")))
            graph.add((node, COACH.plannedMinutes, Literal(event["from_minutes"])))
            graph.add((node, COACH.adjustedMinutes, Literal(event["minutes"])))
            graph.add((node, COACH.reason, Literal(event["reason"])))
            graph.add((node, PROV.wasAttributedTo, NODE.user))
        else:
            continue
        graph.add((node, COACH.recordedAt, Literal(event["at"], datatype=XSD.dateTime)))


def add_final_tests(graph, root, plan):
    final = plan.get("final")
    if not final:
        return
    origins = {}
    for event in plan["events"]:
        if event["kind"] == "answer" and event.get("assessment") and event["result"]["action"] == "advance":
            task = URIRef(f"{root}/task/{identifier(event['task_id'])}")
            stage = int(event["task_id"].split("-")[0])
            for criterion in graph.objects(task, COACH.criterion):
                origins[stage, str(graph.value(criterion, RDFS.label))] = criterion
    stage_for = {c["criterion"]: c["stage"] for c in final["criteria"]}

    def project_task(path, label, prompt, criteria, attempts, kind):
        task = URIRef(f"{root}/{path}")
        graph.add((root, COACH.task, task))
        graph.add((task, RDF.type, COACH.Task))
        graph.add((task, RDF.type, kind))
        graph.add((task, RDFS.label, Literal(label)))
        graph.add((task, COACH.prompt, Literal(prompt)))
        nodes = {}
        for i, criterion in enumerate(criteria, 1):
            node = URIRef(f"{task}/criterion/{i}")
            nodes[criterion] = node
            origin = origins[stage_for[criterion], criterion]
            graph.add((node, PROV.wasDerivedFrom, origin))
            graph.add((task, COACH.criterion, node))
            graph.add((node, RDF.type, COACH.Criterion))
            graph.add((node, RDFS.label, Literal(criterion)))
        sources = []
        for row in attempts:
            key = identifier(row["event"])
            answer = URIRef(f"{root}/final-answer/{key}")
            review = URIRef(f"{root}/final-review/{key}")
            graph.add((answer, RDF.type, COACH.LearnerAnswer))
            graph.add((answer, RDFS.label, Literal(label + " 답안")))
            graph.add((answer, PROV.value, Literal(row["answer"])))
            graph.add((answer, PROV.wasAttributedTo, NODE.user))
            graph.add((answer, COACH.answersTask, task))
            graph.add((answer, COACH.recordedAt, Literal(row["at"], datatype=XSD.dateTime)))
            graph.add((review, RDF.type, COACH.Assessment))
            graph.add((review, RDFS.label, Literal(label + " 판정")))
            graph.add((review, COACH.evaluatedAnswer, answer))
            graph.add((review, COACH.reason, Literal(row["reason"])))
            graph.add((review, COACH.model, Literal(row["model"])))
            for tool in row["tools"]:
                graph.add((review, COACH.usedTool, Literal(tool)))
            action = {"passed":"advance", "review":"review", "clarify":"clarify"}[row["result"]]
            status = "completed" if kind == COACH.FinalTest and action == "advance" else "final"
            graph.add((review, COACH.action, Literal(action)))
            graph.add((review, COACH.status, Literal(status)))
            sources.append((answer, row["answer"]))
            for i, check in enumerate(row["checks"], 1):
                node = URIRef(f"{review}/check/{i}")
                graph.add((review, COACH.check, node))
                graph.add((node, RDF.type, COACH.CriterionCheck))
                graph.add((node, RDFS.label, Literal(check["criterion"])))
                graph.add((node, COACH.criterion, nodes[check["criterion"]]))
                status = check["status"]
                if status in ("met","contradicted") and not add_quote(graph, node, check["quote"], sources):
                    status = "unverified"
                graph.add((node, COACH.status, Literal(status)))
        return task

    for case in final["rounds"]:
        path = f"final/{case['number']}"
        test = project_task(path, f"최종 테스트 {case['number']}차", case["material"]+"\n"+case["prompt"],
                            [c["criterion"] for c in final["criteria"]], case["attempts"], COACH.FinalTest)
        for choice in case["decisions"]:
            node = URIRef(f"{root}/decision/{identifier(choice['event'])}")
            graph.add((node, RDF.type, COACH.LearningDecision))
            graph.add((root, COACH.followupDecision, node))
            graph.add((node, RDFS.label, Literal({"practice":"해당 단계 재학습","direction":"다른 학습 방향","finish":"검토 마침"}[choice["choice"]])))
            graph.add((node, COACH.recordedAt, Literal(choice["at"], datatype=XSD.dateTime)))
            graph.add((node, PROV.wasAttributedTo, NODE.user))
            graph.add((node, PROV.wasDerivedFrom, URIRef(f"{root}/final-review/{identifier(choice['basis'])}")))
        for entry in case["practice"]:
            stage = entry["stage"]
            exercise = plan["schedule"]["sessions"][stage-1]
            task = project_task(f"{path}/practice/{stage}", f"{stage}단계 보완", exercise["prompt"],
                                entry["criteria"], entry["attempts"], COACH.RemedialTask)
            graph.add((task, COACH.stage, Literal(stage)))
            graph.add((task, PROV.wasDerivedFrom, test))
            if case["decisions"]:
                decision = next(d for d in case["decisions"] if d["choice"] == "practice")
                graph.add((task, PROV.wasDerivedFrom, URIRef(f"{root}/decision/{identifier(decision['event'])}")))
        if case["number"] > 1:
            prior = final["rounds"][case["number"] - 2]["practice"][-1]["attempts"][-1]["event"]
            graph.add((test, PROV.wasDerivedFrom, URIRef(f"{root}/final-review/{identifier(prior)}")))


def add_learning_records(graph, root, plan):
    for row in journal_rows(plan):
        node = URIRef(f"{root}/log/{identifier(row['id'])}")
        graph.add((root, COACH.studyLog, node))
        graph.add((node, RDF.type, COACH.StudyLog))
        graph.add((node, RDFS.label, Literal(f"{row['day']} · {row['stage']}단계 학습 로그")))
        graph.add((node, COACH.studyDate, Literal(row["day"], datatype=XSD.date)))
        graph.add((node, COACH.loggedMinutes, Literal(row["minutes"])))
        graph.add((node, COACH.stage, Literal(row["stage"])))
        graph.add((node, PROV.value, Literal(row["activity"])))
        graph.add((node, PROV.wasAttributedTo, NODE.user))
        if row["outcome"]:
            graph.add((node, COACH.studyOutcome, Literal(row["outcome"])))
    if item := achievement_item(plan):
        node = URIRef(f"{root}/achievement")
        graph.add((root, COACH.achievement, node))
        graph.add((node, RDF.type, COACH.GoalAchievement))
        graph.add((node, RDFS.label, Literal(item["text"])))
        if final_event := item["achievement"].get("final_event"):
            graph.add((node, PROV.wasDerivedFrom, URIRef(f"{root}/final-review/{identifier(final_event)}")))
        for event in item["achievement"]["assessments"]:
            graph.add((node, PROV.wasDerivedFrom, URIRef(f"{root}/assessment/{identifier(event)}")))


def add_session(graph, plan, edition, records):
    root = STUDY[identifier(plan["session"])]
    graph.add((root, RDF.type, COACH.LearningSession))
    graph.add((root, RDFS.label, Literal(plan["question"])))
    graph.add((root, COACH.goal, Literal(plan["goal"])))
    graph.add((root, COACH.status, Literal(plan["status"])))
    graph.add((root, COACH.revision, Literal(plan["revision"])))
    source = plan["source"]
    if "profile_revision" in source:
        profile = URIRef(f"urn:personal-kg:whoami:{source['profile_revision']}")
        graph.add((root, COACH.basedOnProfile, profile))
        if "profile_item" in source:
            graph.add((root, COACH.chosenFromItem, URIRef(f"{profile}/item/{identifier(source['profile_item'])}")))
            graph.add((root, COACH.questionOrigin, Literal("profile")))

    if design := plan.get("design"):
        graph.add((root, COACH.targetOutcome, Literal(design["answers"]["outcome"])))
        graph.add((root, COACH.successCriterion, Literal(design["answers"]["success"])))
        graph.add((root, COACH.difficulty, Literal(design["difficulty"])))
        graph.add((root, COACH.dailyMinutes, Literal(design["calendar"]["daily_minutes"])))
        graph.add((root, COACH.startDate, Literal(design["calendar"]["start_date"], datatype=XSD.date)))
        graph.add((root, COACH.designReason, Literal(design_reason(design))))
        for item in design["profile_items"]:
            graph.add((root, COACH.designInput, URIRef(f"urn:personal-kg:whoami:{design['profile_revision']}/item/{identifier(item['id'])}")))
            if practice := item.get("practice"):
                snapshot = URIRef(f"{root}/practice/{identifier(item['id'])}")
                graph.add((root, COACH.priorPractice, snapshot))
                graph.add((snapshot, RDF.type, COACH.PracticeSnapshot))
                graph.add((snapshot, RDFS.label, Literal("설계 당시의 이전 학습 로그 요약")))
                graph.add((snapshot, PROV.wasDerivedFrom, STUDY[identifier(practice["session"])]))
                graph.add((snapshot, COACH.logCount, Literal(practice["count"])))
                graph.add((snapshot, COACH.loggedMinutes, Literal(practice["minutes"])))
                if outcome := practice["outcome"]:
                    graph.add((snapshot, COACH.entryKey, Literal(outcome["id"])))
                    graph.add((snapshot, COACH.revision, Literal(outcome["version"])))
                    graph.add((snapshot, COACH.studyDate, Literal(outcome["day"], datatype=XSD.date)))
                    graph.add((snapshot, COACH.studyOutcome, Literal(outcome["outcome"])))
    graph.add((root, COACH.questionSource, Literal(source["quote"])))
    if source.get("origin") == "direct":
        graph.add((root, COACH.questionOrigin, Literal("direct")))
        for term in source.get("matched_terms", []):
            if term and term in source["quote"]:
                graph.add((root, COACH.matchedTerm, Literal(term)))
    if source.get("edition"):
        graph.add((root, COACH.sourceEdition, Literal(source["edition"])))
        graph.add((root, COACH.sourceChunk, Literal(source["chunk_id"])))
        span = SPAN[quote(source["chunk_id"], safe="")]
        if source["edition"] == edition and (span, RDF.type, KG.EvidenceSpan) in records:
            graph.add((root, PROV.wasDerivedFrom, span))

    def write_task(task_id, card, revision):
        task = URIRef(f"{root}/task/{identifier(task_id)}")
        graph.add((root, COACH.task, task))
        graph.add((task, RDF.type, COACH.Task))
        graph.add((task, RDFS.label, Literal(f"{card['stage']}회차 · {card['question']}")))
        graph.add((task, COACH.prompt, Literal(card["question"])))
        graph.add((task, COACH.stage, Literal(card["stage"])))
        graph.add((task, COACH.revision, Literal(revision)))
        graph.add((task, COACH.scheduledDate, Literal(card["date"], datatype=XSD.date)))
        graph.add((task, COACH.plannedMinutes, Literal(card["minutes"])))
        if "orders" in card:
            graph.add((task, COACH.orders, Literal(encoded(card["orders"]).decode(), datatype=RDF.JSON)))
        for i, text in enumerate(card["rubric"], 1):
            criterion = URIRef(f"{root}/v{revision}/stage/{card['stage']}/criterion/{i}")
            graph.add((task, COACH.criterion, criterion))
            graph.add((criterion, RDF.type, COACH.Criterion))
            graph.add((criterion, RDFS.label, Literal(text)))
        return task

    add_diagnoses(graph, root, plan)
    add_pacing(graph, root, plan)
    add_learning_records(graph, root, plan)
    accepted = next((e for e in plan["events"] if e["kind"] == "accept"), None)
    if not accepted:
        return
    write_task("1-1", first_exercise(accepted), accepted["revision"])
    context = []
    for row in attempts(plan):
        event = identifier(row["id"])
        answer = URIRef(f"{root}/answer/{event}")
        decision = URIRef(f"{root}/assessment/{event}")
        task = URIRef(f"{root}/task/{identifier(row['task'])}")
        result, assessment = row["result"], row["assessment"]
        action = result["action"]
        label = "학습 완료" if result["status"] == "completed" else ACTIONS[action]
        graph.add((answer, RDF.type, COACH.LearnerAnswer))
        graph.add((answer, RDFS.label, Literal(f"{row['attempt']}번째 답안")))
        graph.add((answer, PROV.value, Literal(row["answer"])))
        graph.add((answer, PROV.wasAttributedTo, NODE.user))
        graph.add((answer, COACH.answersTask, task))
        graph.add((answer, COACH.recordedAt, Literal(row["at"], datatype=XSD.dateTime)))
        graph.add((decision, RDF.type, COACH.Assessment))
        graph.add((decision, RDFS.label, Literal(f"{row['attempt']}번째 판정 · {label}")))
        graph.add((decision, COACH.evaluatedAnswer, answer))
        graph.add((decision, COACH.action, Literal(action)))
        graph.add((decision, COACH.status, Literal(result["status"])))
        graph.add((decision, COACH.reason, Literal(result["reason"])))
        if assessment.get("model"):
            graph.add((decision, COACH.model, Literal(assessment["model"])))
        for tool in assessment.get("tools", []):
            graph.add((decision, COACH.usedTool, Literal(tool)))
        if card := result["card"]:
            graph.add((decision, COACH.nextTask, write_task(card["task_id"], card, row["revision"])))

        context.append((answer, row["answer"]))
        if "checks" in result:
            criteria = {str(graph.value(c, RDFS.label)): c for c in graph.objects(task, COACH.criterion)}
            if len(criteria) != len(result["checks"]) or set(criteria) != {c["criterion"] for c in result["checks"]}:
                raise ValueError("저장된 기준별 판정과 제출 당시 과제 기준이 다릅니다.")
            for i, item in enumerate(result["checks"], 1):
                check = URIRef(f"{decision}/check/{i}")
                status = item["status"]
                if status in ("met", "contradicted") and not add_quote(graph, check, item["quote"], context):
                    status = "unverified"
                graph.add((decision, COACH.check, check))
                graph.add((check, RDF.type, COACH.CriterionCheck))
                graph.add((check, RDFS.label, Literal(item["criterion"])))
                graph.add((check, COACH.criterion, criteria[item["criterion"]]))
                graph.add((check, COACH.status, Literal(status)))
        elif assessment.get("denominator_quote"):
            # Older numeric assessments stored one quotation and no per-criterion statuses.
            add_quote(graph, decision, assessment["denominator_quote"], context)
        if action != "clarify":
            context.clear()

    for event in plan["events"]:
        if event["kind"] == "check-in" and event["result"]["card"]:
            task_id = identifier(event["task_id"])
            notice = URIRef(f"{root}/check-in/{task_id}")
            graph.add((notice, RDF.type, COACH.ScheduleCheckIn))
            graph.add((notice, RDFS.label, Literal(f"{event['day']} 학습 일정 점검")))
            graph.add((notice, COACH.checkedTask, URIRef(f"{root}/task/{task_id}")))
            graph.add((notice, COACH.revision, Literal(event["revision"])))
            graph.add((notice, COACH.issuedOn, Literal(event["day"], datatype=XSD.date)))
            graph.add((notice, COACH.recordedAt, Literal(event["at"], datatype=XSD.dateTime)))
            graph.add((notice, COACH.trigger, Literal(event.get("trigger", "manual"))))
            graph.add((notice, COACH.reason, Literal(event["result"]["reason"])))
            graph.add((notice, COACH.prompt, Literal(event["result"]["card"]["question"])))
        elif event["kind"] == "dismiss-check-in":
            notice = URIRef(f"{root}/check-in/{identifier(event['task_id'])}")
            graph.add((notice, COACH.dismissedAt, Literal(event["at"], datatype=XSD.dateTime)))

    add_final_tests(graph, root, plan)


def add_quote(graph, subject, text, context):
    matches = [answer for answer, body in context if text and text.strip() and text in body]
    if not matches:
        return False
    graph.add((subject, COACH.quote, Literal(text)))
    for answer in matches:
        graph.add((subject, COACH.quotedAnswer, answer))
    return True


def add_profiles(graph, history, edition, records):
    for revision, version in enumerate(history, 1):
        profile = URIRef(f"urn:personal-kg:whoami:{revision}")
        graph.add((profile, RDF.type, COACH.LearnerProfile))
        graph.add((profile, RDFS.label, Literal(f"WhoAmI · {revision}판")))
        graph.add((profile, COACH.recordedAt, Literal(version["at"], datatype=XSD.dateTime)))
        for item in version["items"]:
            node = URIRef(f"{profile}/item/{identifier(item['id'])}")
            graph.add((profile, COACH.profileItem, node))
            graph.add((node, RDF.type, COACH.ProfileItem))
            graph.add((node, RDFS.label, Literal(item["text"])))
            graph.add((node, COACH.status, Literal(item["status"])))
            graph.add((node, COACH.category, Literal(item["category"])))
            graph.add((node, COACH.wordingOrigin, Literal(item["origin"])))
            edited = item["origin"] == "user"
            if edited:
                graph.add((node, PROV.wasAttributedTo, NODE.user))
            if achieved := item.get("achievement"):
                graph.add((node, PROV.wasDerivedFrom, URIRef(f"{STUDY[identifier(achieved['session'])]}/achievement")))
            if source := item["source"]:
                graph.add((node, COACH.sourceEdition, Literal(source["edition"])))
                graph.add((node, COACH.draftExcerpt if edited else COACH.evidenceText, Literal(source["quote"])))
                graph.add((node, COACH.sourceChunk, Literal(source["chunk_id"])))
                span = SPAN[quote(source["chunk_id"], safe="")]
                if source["edition"] == edition and (span, RDF.type, KG.EvidenceSpan) in records:
                    graph.add((node, COACH.originalDraftSource if edited else PROV.wasDerivedFrom, span))


def learning_graph(plans, edition, records, profiles=()):
    from pyshacl import validate

    graph = new_graph()
    graph.bind("coach", COACH)
    graph.bind("study", STUDY)
    add_profiles(graph, profiles, edition, records)
    for plan in plans:
        add_session(graph, plan, edition, records)
    shapes = Graph().parse(SCHEMAS / "coach-shapes.ttl", format="turtle")
    conforms, _, report = validate(graph, shacl_graph=shapes, advanced=False)
    if not conforms:
        raise ValueError("학습 이력 SHACL 검증 실패: " + str(report))
    return graph

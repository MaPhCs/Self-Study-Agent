"""Verify and publish the synthetic export-to-decision rehearsal without a model call."""

import json
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile

from rdflib import PROV, RDF, RDFS, Literal, URIRef

from .coach_final import final_view
from .coach_journal import journal_rows
from .coach_profile import offline_workspace, profile_view, versions
from .coach_rdf_view import rdf_payload
from .coach_review import add_message_previews, attempts, read, write_workspace
from .coach_session_rdf import COACH, STUDY, learning_graph
from .graph_view import evidence_excerpts, graph_html
from .rdf_memory import load_edition
from .semantic_graph import KG, NODE, SPAN
from .sources import atomic_write, digest, encoded


def require(value, message):
    if not value:
        raise ValueError(f"전체 시연 검증 실패 · {message}")


def edge(graph, subject, predicate, obj):
    require((subject, predicate, obj) in graph, f"{subject} → {predicate} → {obj}")


def cited_source(item, profile, nodes, records, learning):
    source = item["source"]
    span = SPAN[quote(source["chunk_id"], safe="")]
    item_node = URIRef(f"{profile}/item/{item['id']}")
    predicate = COACH.originalDraftSource if item["origin"] == "user" else PROV.wasDerivedFrom
    edge(learning, profile, COACH.profileItem, item_node)
    edge(learning, item_node, predicate, span)
    edge(records, span, RDF.type, KG.EvidenceSpan)
    message = records.value(span, KG.source_message, any=False)
    edge(records, message, KG.authored_by, NODE.user)
    conv = NODE[source["conversation_id"]]
    edge(records, message, KG.in_conversation, conv)
    original, thread = nodes[message], nodes[conv]
    passage = original["preview"]
    offset = int(records.value(span, KG.start)) + source["quote_offset"]
    text = source["quote"]
    require(
        text
        and original["role"] == source["role"] == "user"
        and passage[offset : offset + len(text)] == text
        and offset + len(text) <= int(records.value(span, KG.end)),
        "프로필 인용과 ZIP의 사용자 원문 위치",
    )
    statements = sorted(records.subjects(KG.cites, span))
    require(statements, "원문을 인용한 그래프 기록")
    stmt = statements[0]
    return {
        "statement": str(records.value(stmt, RDFS.label)),
        "statement_uri": str(stmt),
        "conversation_uri": str(conv),
        "thread": thread["label"],
        "message": passage,
        "quote": text,
        "span": str(span),
        "message_uri": str(message),
        "pointer": f"{thread['zip_member']}[{thread['array_index']}].mapping[{original['node_id']}]",
        "profile_text": item["text"],
        "profile_uri": str(item_node),
    }


def route_report(plan, history, nodes, records, learning, edition):
    session = plan["session"]
    root = STUDY[session]
    recommended = session == "recommended"
    source, design, final = plan["source"], plan["design"], final_view(plan)
    revision = source["profile_revision"]
    profile = profile_view(history, revision)
    profile_uri = URIRef(f"urn:personal-kg:whoami:{revision}")
    require(
        final
        and final["phase"] == "closed"
        and profile["edition"] == edition
        and profile["finalized"]
        and revision == design["profile_revision"],
        "계획 채택 당시 확인한 프로필 판과 최종 검토",
    )
    edge(learning, root, COACH.basedOnProfile, profile_uri)
    edge(learning, root, COACH.questionSource, Literal(source["quote"]))
    edge(learning, root, COACH.questionOrigin, Literal("profile" if recommended else "direct"))
    (selected,) = design["profile_items"]
    item = next(i for i in profile["items"] if i["id"] == selected["id"])
    require(
        item["status"] == "confirmed"
        and selected["text"] == item["text"]
        and item["source"]["edition"] == edition,
        "설계 입력과 확인한 WhoAmI 문장",
    )
    proof = cited_source(item, profile_uri, nodes, records, learning)
    draft = next(i for i in history[0]["items"] if i["id"] == item["id"])
    proof["draft_text"] = draft["text"]
    proof["draft_revision"] = 1
    edge(learning, root, COACH.designInput, URIRef(proof["profile_uri"]))
    if recommended:
        edge(learning, root, COACH.chosenFromItem, URIRef(proof["profile_uri"]))
        require(
            source["profile_item"] == item["id"]
            and any(
                c["item"] == item["id"] and c["question"] == plan["question"]
                for c in profile["recommendations"]
            ),
            "추천을 선택한 근거",
        )
    else:
        require(source["origin"] == "direct" and "profile_item" not in source, "직접 입력한 질문의 출처")
    model = history[0]["generation"]["model"]
    require(
        history[0]["generation"]["tools"] == ["read_profile_evidence"]
        and design["model"] == model
        and design["tools"] == ["read_goal_brief"],
        "WhoAmI 생성과 설계에 사용한 모델·도구",
    )
    decisions = []
    for case in final["rounds"]:
        require(case["model"] == model and case["tools"] == ["read_goal_brief"], "새 최종 과제의 생성 기록")
        for task in [case, *case["practice"]]:
            submitted = []
            for row in task["attempts"]:
                submitted.append(row["answer"])
                require(row["model"] == model and row["tools"] == ["read_attempt"], "근거 조회를 거친 평가")
                for index, check in enumerate(row["checks"], 1):
                    node = URIRef(f"{root}/final-review/{row['event']}/check/{index}")
                    edge(learning, node, COACH.status, Literal(check["status"]))
                    if check["quote"]:
                        edge(learning, node, COACH.quote, Literal(check["quote"]))
                        require(
                            any(check["quote"] in text for text in submitted), "같은 과제에 제출한 답안 인용"
                        )
        for decision in case["decisions"]:
            base = URIRef(f"{root}/final-review/{decision['basis']}")
            node = URIRef(f"{root}/decision/{decision['event']}")
            answer = URIRef(f"{root}/final-answer/{decision['basis']}")
            edge(learning, root, COACH.followupDecision, node)
            edge(learning, node, PROV.wasDerivedFrom, base)
            edge(learning, base, COACH.evaluatedAnswer, answer)
            edge(learning, answer, PROV.wasAttributedTo, NODE.user)
            task = learning.value(answer, COACH.answersTask, any=False)
            edge(learning, root, COACH.task, task)
            decisions.append(
                {"choice": decision["choice"], "round": case["number"], "uri": str(node), "review": str(base)}
            )
    expected = ["practice", "finish"] if recommended else ["direction"]
    require(
        [d["choice"] for d in decisions] == expected and final["choice"] == expected[-1], "경로별 최종 선택"
    )
    require(plan["status"] == ("completed" if recommended else "rejected"), "최종 상태")
    latest = profile_view(history)
    if recommended:
        require(
            len(final["rounds"]) == 2
            and final["rounds"][0]["practice"]
            and final["rounds"][0]["material"] != final["rounds"][1]["material"],
            "보완 연습과 새 사례 재시험",
        )
        event = final["rounds"][-1]["attempts"][-1]["event"]
        edge(
            learning,
            URIRef(f"{root}/achievement"),
            PROV.wasDerivedFrom,
            URIRef(f"{root}/final-review/{event}"),
        )
        (claim,) = [
            i
            for i in latest["items"]
            if i.get("achievement", {}).get("session") == session and i["status"] == "confirmed"
        ]
        edge(
            learning,
            URIRef(f"urn:personal-kg:whoami:{latest['revision']}/item/{claim['id']}"),
            PROV.wasDerivedFrom,
            URIRef(f"{root}/achievement"),
        )
        next_goal = next(c["question"] for c in latest["recommendations"] if c["item"] == claim["id"])
    else:
        require(
            not list(learning.objects(root, COACH.achievement))
            and len(final["rounds"]) == 1
            and final["rounds"][0]["attempts"][-1]["result"] == "clarify",
            "근거 부족 후 방향 변경",
        )
        next_goal = None
        claim = None
    stages = []
    rows = attempts(plan)
    for num, stage in enumerate(plan["schedule"]["sessions"], 1):
        (passed,) = [a for a in rows if a["exercise"]["stage"] == num and a["result"]["action"] == "advance"]
        stages.append(
            {
                "title": stage["title"],
                "date": stage["date"],
                "minutes": stage["minutes"],
                "prompt": passed["exercise"]["question"],
                "answer": passed["answer"],
                "uri": f"{root}/assessment/{passed['id']}",
            }
        )
    logs = journal_rows(plan)
    require(logs, "실제 기록 경로를 통과한 합성 학습 로그")
    return {
        "session": session,
        "plan_uri": str(root),
        "profile_revision": revision,
        "source": proof,
        "question": plan["question"],
        "chosen": source["quote"],
        "goal": plan["goal"],
        "success": design["answers"]["success"],
        "difficulty": design["difficulty"],
        "daily_minutes": design["calendar"]["daily_minutes"],
        "stages": stages,
        "logs": logs,
        "rounds": final["rounds"],
        "decisions": decisions,
        "next_goal": next_goal,
        "claim": claim["text"] if claim else None,
        "latest_profile": latest["revision"],
        "claim_uri": f"urn:personal-kg:whoami:{latest['revision']}/item/{claim['id']}" if claim else None,
    }


def build_report(work, *, snapshots=False, handout=None):
    from .coach_direction_view import rdf_directory
    from .examples.personal_ontology.rehearse import export_record

    state, archive = work / "graph", work / "public.zip"
    fixture = read(Path(__file__).parent / "examples/learning_coach/direction_history.json")
    with ZipFile(archive) as source:
        require(
            json.loads(source.read("conversations.json")) == [export_record(t) for t in fixture],
            "지정된 합성 ChatGPT 내보내기",
        )
    raw = (state / "knowledge_graph.json").read_bytes()
    knowledge = json.loads(raw)
    add_message_previews(archive, knowledge)
    directory = rdf_directory(state)
    require(read(directory / "summary.json")["source_sha256"] == digest(raw), "RDF 판의 지식그래프 해시")
    records = load_edition(directory)
    nodes = {NODE[quote(n["id"], safe="")]: n for n in knowledge["nodes"]}
    history = versions(state)
    plans = [read(state / "learning-coach" / s / "session.json") for s in ("recommended", "direct")]
    require([p["session"] for p in plans] == ["recommended", "direct"], "세션 경로")
    learning = learning_graph(plans, directory.name, records, history)
    report = {
        "edition": directory.name,
        "archive_sha256": knowledge["source"]["sha256"],
        "model": knowledge["source"]["model"],
        "routes": [route_report(p, history, nodes, records, learning, directory.name) for p in plans],
    }
    from .examples.learning_coach.journey_frames import journey_frames

    report["frames"] = journey_frames(report, knowledge)
    report["hasSnapshots"] = snapshots
    target = handout if handout is not None else work / "review"
    graph = {
        "nodes": knowledge["nodes"],
        "edges": knowledge["edges"],
        "excerpts": evidence_excerpts(state, knowledge),
        "edition": directory.name,
        "conforms": True,
        "violations": 0,
        "rdfExplorer": True,
    }
    html = graph_html(rdf_payload(directory, [], learning, archive_label=archive.name if handout else None))
    page = write_workspace(
        target / "index.html", {"directions": [], "graph": graph, "model": report["model"], "journey": report,
                               "offline": offline_workspace(history[:1]), "handout": handout is not None},
        asset_prefix="assets/" if handout else None,
    )
    atomic_write(target / "rdf.html", html)
    atomic_write(target / "learning.ttl", learning.serialize(format="turtle", encoding="utf-8"))
    atomic_write(target / "report.json", encoded(report))
    return page

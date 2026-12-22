"""Answer personal requests using the collector's local graph and message evidence."""

import argparse
import asyncio
from contextlib import AsyncExitStack, ExitStack, closing
import json
from pathlib import Path
import re
import sqlite3
import sys

from deepagents import create_deep_agent
from deepagents.backends.utils import create_file_data
from fastmcp import FastMCP
from langchain.agents.middleware import wrap_model_call
from langchain.mcp import MCPAdapter
from langchain_core.messages import AIMessage, SystemMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.errors import GraphRecursionError
from langsmith import tracing_context
from pydantic import BaseModel

from .agent_runs import save_run
from .conversation_evidence import Speaker, requested_conversation, resolve_conversation, search_conversation, verify_utterance
from .graph_runtime import MODEL, graph_model
from .personal_graph import search_personal_graph
from .plan_history import PlanEvent, apply_event, query_plans, register
from .project_decisions import project_choice, render_choice
from .planning import PlanKind, compose_draft, user_source_ids
from .rdf_memory import RecordKind, query_records as query_rdf
from .settings import Config
from .sources import digest, now
from .summaries import search_notes
from .table_ranking import CSV_START, ranking_intent, render_ranking


HERE = Path(__file__).resolve().parent
SKILLS = ("personal-recall", "personal-planning")
NEXT_PRACTICE = "@next_practice"


class MemoryNeed(BaseModel):
    lookup_target: str


async def choose_memory_route(model, question: str) -> str:
    instruction = (
        "lookup_target을 정하기 전에 요청 전체에서 개인 기록을 써도 되는지 확인하세요. "
        "이전 대화를 보거나 쓰지 말라고 하면, 추천을 맡겨도 빈 문자열입니다. "
        "지금 무엇부터 할지 사용자가 주제를 열어 두고 자신에게 맞는 다음 활동을 골라 달라면 "
        f"{NEXT_PRACTICE}입니다. 시간이 주어지거나 과거 공부·목표를 참고하라는 말이 있어도 같습니다. "
        "과거 기록은 새 활동을 고르는 데 쓰입니다. "
        "이미 정한 목표·계획·발언을 찾아 달라면 해당 자료명을 적습니다. 발언의 존재·발화자·실행 여부나 "
        "어떤 증거를 제외할지 판단하는 데에도 원문을 조회합니다. "
        "주제나 계산이 정해진 작업에는 필요한 원자료가 예전 대화에만 있으면 그 자료명을, "
        "현재 메시지와 일반 지식으로 충분하면 빈 문자열을 적으세요."
    )
    selector = model.with_structured_output(MemoryNeed, method="json_schema", strict=True)
    decision = await selector.ainvoke([
        ("system", instruction),
        ("user", "지난번 독서 시간은 20분, 40분이었어. 이 숫자로 평균을 계산해줘."),
        ("assistant", '{"lookup_target":""}'),
        ("user", "지난번 대화에 적은 독서 시간으로 이번 주 30분 독서 계획을 짜줘."),
        ("assistant", '{"lookup_target":"지난 대화의 독서 시간"}'),
        ("user", "마라톤이 처음이야. 10분 동안 할 수 있는 준비 운동을 알려줘."),
        ("assistant", '{"lookup_target":""}'),
        ("user", "내가 신청서를 제출했다고 말한 적 있어? 제출 예정이라는 메모는 증거에서 빼줘."),
        ("assistant", '{"lookup_target":"신청서 제출을 보고한 사용자 발언"}'),
        ("user", "잠깐 짬이 났는데 나한테 맞는 다음 할 일을 하나 골라줄래?"),
        ("assistant", json.dumps({"lookup_target": NEXT_PRACTICE})),
        ("user", "지난 수업을 바탕으로 이번 쉬는 시간에 뭘 해 보면 좋겠어?"),
        ("assistant", json.dumps({"lookup_target": NEXT_PRACTICE})),
        ("user", "지난 수업에서 쉬는 시간에 뭘 해 보기로 했지?"),
        ("assistant", '{"lookup_target":"지난 수업에서 정한 활동"}'),
        ("user", "저장한 자료는 사용하지 말고 쉬는 시간에 할 만한 일을 추천해줘."),
        ("assistant", '{"lookup_target":""}'),
        ("user", "나한테 맞는 활동을 하나 추천해 줘. 단, 예전 기록은 참고하지 마."),
        ("assistant", '{"lookup_target":""}'),
        ("user", question),
    ])
    if not isinstance(decision, MemoryNeed):
        raise ValueError("개인 기록 조회 여부를 판정하지 못했습니다.")
    if decision.lookup_target.strip() == NEXT_PRACTICE:
        return "practice"
    return "history" if decision.lookup_target.strip() else "direct"


@wrap_model_call
async def answer_without_tools(request, handler):
    return await handler(request.override(tools=[]))


@wrap_model_call
async def finish_retrieval(request, handler):
    # Leave a final response turn after skill discovery, source lookup and follow-ups.
    rounds = sum(bool(getattr(message, "tool_calls", [])) for message in request.messages)
    if rounds >= 7:
        instruction = "도구 조회를 마쳤습니다. 지금까지 읽은 근거로 요청한 답변을 간결하게 완성하세요."
        request = request.override(tools=[], system_message=SystemMessage(
            content=request.system_message.text + "\n" + instruction))
    return await handler(request)


def memory_server(state: Path, *, consulted: dict | None = None, lookups: list | None = None,
                  pages: dict | None = None, plan_lookups: list | None = None, project=None,
                  decision_slot="기본 응답 모델", project_results: list | None = None,
                  searches: list | None = None, conversation_scope: str | None = None) -> FastMCP:
    server = FastMCP("personal-chat-memory")
    if lookups is None:
        lookups = []
    project_sources = set()
    bound = resolve_conversation(state, conversation_scope) if conversation_scope else {}

    @server.tool
    def query_saved_plans(plan_id: str = "", adopted_only: bool = False, kind: PlanKind | None = None) -> dict:
        """Read the current revisions of tracked agent plans. Use adopted_only for approved plans.
        Limit kind to goal for adopted goals. Supply a run ID to see that plan's constraint and decision evidence."""
        result = query_plans(state, plan_id, adopted_only)
        if kind:
            result["plans"] = [plan for plan in result["plans"] if plan["kind"] == kind]
        for plan in result["plans"]:
            if "revisions" in plan:
                revisions = plan.pop("revisions")
                plan["budget"] = revisions[-1]["budget"]
                plan["title"] = revisions[-1]["body"].splitlines()[0]
                plan["decision_event"] = revisions[-1]["decision_event"]
        if plan_lookups is not None:
            plan_lookups.append({"plan_id": plan_id, "adopted_only": adopted_only, "kind": kind, **result})
        return result

    if (state / "rdf/latest.json").is_file():
        @server.tool
        def query_records(kind: RecordKind, topic: str = "", conversation_id: str = "") -> dict:
            """Search validated RDF by record kind and optional short keyword. Use decision for personal decisions.
            An empty topic searches all records of the selected kind. matches counts records, notes shows the
            six most recent. Scope a follow-up with a returned conversation_id. Each evidence entry has a
            message_id for read_evidence and the source role."""
            conversation_id = bound.get("conversation_id", conversation_id)
            result = query_rdf(state, kind, topic, conversation_id)
            lookups.append({k: result[k] for k in ("edition", "kind", "topic", "conversation_id", "matches")})
            if kind == "decision" and topic and not result["matches"]:
                return {**result, "guidance": "이 주제의 결정이 0건입니다. 무엇을 선택했는지 묻는다면 이 결과를 답하세요. "
                        "단순한 공통 단어나 다른 주제의 기록을 해당 선택의 근거로 쓰지 마세요."}
            return result

    @server.tool
    def search_memory(topic: str) -> dict:
        """Search by one short topic or project keyword. Each draft note has source message IDs."""
        topic = topic.strip().casefold()
        if not topic:
            return {"notes": [], "reason": "프로젝트명이나 주제어가 필요합니다."}
        result = search_personal_graph(state, topic)
        if result is not None:
            return result
        graph = search_notes(state, topic)
        if graph is None:
            return {"notes": [], "reason": "생성된 요약 그래프가 없습니다."}
        topics = {n["id"] for n in graph["nodes"]
                  if n["kind"] == "topic" and topic in n["label"].casefold()}
        related = {e["target"] for e in graph["edges"]
                   if e["kind"] == "shared_topic_candidate" and e["source"] in topics}
        hits = []
        for day in graph["nodes"]:
            if day["kind"] != "conversation_day":
                continue
            day_match = day["id"] in related or topic in day["title"].casefold()
            for item in day["items"]:
                direct = topic in (item["text"] + " " + item["detail"]).casefold()
                if direct or day_match:
                    note = {"date": day["date"], "kind": item["kind"], "draft": item["text"],
                            "evidence_ids": [e["message_id"][:12] for e in item["evidence"]]}
                    hits.append((direct, day["date"] != "unknown-date", day["date"], note))
        hits.sort(key=lambda row: row[:3], reverse=True)
        return {"matches": len(hits), "notes": [row[3] for row in hits[:6]]}

    @server.tool
    def read_evidence(message_id: str, offset: int = 0) -> dict:
        """Read original text and speaker at the message ID and character offset returned by a lookup."""
        if not re.fullmatch(r"[0-9a-f]{12,64}", message_id) or offset < 0:
            return {"found": False, "reason": "검색 결과의 근거 ID와 올바른 위치가 필요합니다."}
        if bound and "conversation_id" not in bound:
            return {"found": False, "reason": "지정한 대화를 먼저 특정해야 합니다."}
        uri = (state / "knowledge.sqlite3").resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            query = "SELECT id, conversation, role, timestamp, text FROM messages WHERE id GLOB ?"
            params = [message_id + "*"]
            if bound:
                query += " AND conversation=?"
                params.append(bound["conversation_id"])
            rows = db.execute(query + " LIMIT 2", params).fetchall()
        if len(rows) != 1:
            return {"found": False}
        row = rows[0]
        if project and row["id"] not in project_sources:
            return {"found": False, "reason": "선택한 프로젝트 조회 결과에 포함된 근거가 필요합니다."}
        if offset >= len(row["text"]):
            return {"found": False, "reason": "원문 범위를 벗어났습니다."}
        result = {"id": row["id"][:12], "conversation_id": row["conversation"],
                  "role": row["role"], "timestamp": row["timestamp"],
                  "text": row["text"][offset:offset + 1000]}
        if offset + 1000 < len(row["text"]):
            result["next_offset"] = offset + 1000
        if consulted is not None:
            consulted[row["id"]] = row["role"]
        if pages is not None:
            pages[(row["id"], offset)] = result
        return result

    if project:
        scoped = FastMCP("personal-project-memory")

        @scoped.tool
        def query_project() -> dict:
            """Read the selected project's current model choice, conflicting decisions and original evidence IDs."""
            result = project_choice(state, project, decision_slot)
            project_sources.update(r["message_id"] for r in result["evidence"])
            if project_results is not None:
                project_results.append(result)
            return result

        scoped.tool(read_evidence)
        return scoped

    if (state / "knowledge.sqlite3").is_file():
        @server.tool
        def search_conversation_messages(conversation: str | None = None, keyword: str = "",
                                         role: Speaker | None = None, offset: int = 0) -> dict:
            """Find exact original wording. For an unnamed conversation omit conversation and supply a short
            keyword to discover matching conversation/message IDs across the local store. If the user named
            a conversation, always restrict to its title or ID.
            Use a short literal keyword, or omit it to list all messages of the selected role.
            Resolve ambiguous titles with the user. Open returned IDs with read_evidence at their offsets."""
            scope = conversation_scope or conversation
            decision_topics = [r["topic"] for r in lookups if r["kind"] == "decision" and r["topic"] and not r["matches"]]
            if (scope is None and decision_topics and len(decision_topics) == len(lookups)
                    and not any(topic.casefold() in keyword.casefold() for topic in decision_topics)):
                result = {"status": "decision_topic_required", "topics": list(dict.fromkeys(decision_topics)),
                          "keyword": keyword, "reason": "해당 주제의 결정이 0건입니다. 원문 검색에도 결정의 주제를 유지하세요."}
            else:
                result = search_conversation(state, scope, keyword, role, offset)
            if searches is not None:
                searches.append({k: v for k, v in result.items() if k != "evidence"})
            return result
    if bound:
        scoped = FastMCP("personal-conversation-memory")
        if (state / "knowledge.sqlite3").is_file():
            scoped.tool(search_conversation_messages)
            scoped.tool(read_evidence)
        if "conversation_id" in bound and (state / "rdf/latest.json").is_file():
            scoped.tool(query_records)
        return scoped
    return server


def local_chat(args):
    return ChatOpenAI(model=args.model, base_url=f"http://127.0.0.1:{args.port}/v1",
                      api_key="local", temperature=0, max_tokens=1200, max_retries=0,
                      use_responses_api=False, extra_body={"chat_template_kwargs": {"enable_thinking": False}})


async def checked_ranking(model, question, pages, read, required_calls):
    candidates = {mid for (mid, offset), p in pages.items() if p["role"] == "user" and
                  (CSV_START.search(p["text"]) or offset or p.get("next_offset"))}
    if not candidates and not CSV_START.search(question):
        return None, None
    excerpts = [page["text"].split("```", 1)[0][:400] for (mid, _), page in pages.items() if mid in candidates]
    intent = await ranking_intent(model, question, excerpts)
    if intent.metric == "other":
        return None, None
    inputs = {"current": question}
    # One stored message can span multiple read_evidence pages. Never rank a partial prefix.
    for mid in sorted(candidates):
        parts = []
        offset = 0
        while True:
            if (mid, offset) not in pages:
                args = {"message_id": mid, "offset": offset}
                await read.ainvoke(args)
                required_calls.append({"name": "read_evidence", "args": args})
            page = pages.get((mid, offset))
            if not page:
                return ("요청한 표의 원문 끝까지 확인할 수 없어 순위를 확정할 수 없습니다.",
                        {"status": "insufficient", "sources": [mid]})
            parts.append(page["text"])
            if "next_offset" not in page:
                break
            offset = page["next_offset"]
        inputs[mid] = "".join(parts)
    if not any(CSV_START.search(text) for text in inputs.values()):
        return None, None
    return render_ranking(intent.metric, inputs, leaders_only=intent.leaders_only)


async def ask(args: argparse.Namespace) -> None:
    consulted = {}
    lookups = []
    pages = {}
    plan_lookups = []
    searches = []
    project_results = []
    required_calls = []
    rank_body, rank_check = None, None
    started = now()
    selected = {}
    model = local_chat(args)
    intent = "history" if args.project else await choose_memory_route(model, args.request)
    pick_practice = intent == "practice"
    route = "history" if pick_practice else intent
    if args.trace:
        print("memory_route", route, file=sys.stderr)
    conversation_scope = requested_conversation(args.request, args.state) if route == "history" and not args.project else None
    skill_names = ("next-practice",) if pick_practice else SKILLS
    skills = {f"/skills/{name}/SKILL.md": (HERE / "skills" / name / "SKILL.md").read_text()
              for name in skill_names} if route == "history" else {}

    @tool
    def prepare_plan(kind: PlanKind, evidence_ids: list[str]) -> str:
        """Select the requested new draft and user evidence already opened with read_evidence.
        Use learning for practice, inquiry for comparing explanations, goal for a proposed goal.
        Call once the sources are sufficient. A past interest is enough for a new proposal."""
        if pick_practice and kind != "learning":
            return "지금 이어서 할 실습은 learning으로 지정하세요."
        try:
            ids = user_source_ids(evidence_ids, consulted)
        except ValueError as error:
            return str(error)
        selected.update(kind=kind, ids=ids)
        return "초안 유형과 근거가 준비되었습니다. 최종 답변 차례로 넘어가세요."

    async with AsyncExitStack() as stack:
        tools = []
        if route == "history":
            server = memory_server(args.state, consulted=consulted, lookups=lookups, pages=pages,
                                   plan_lookups=plan_lookups, project=args.project,
                                   decision_slot=args.decision_slot, project_results=project_results, searches=searches,
                                   conversation_scope=conversation_scope)
            client = await stack.enter_async_context(MCPAdapter(server))
            tools = await client.list_tools()
            if any(tool.name == "query_records" for tool in tools):
                tools = [tool for tool in tools if tool.name != "search_memory"]
        if route == "direct":
            instructions = ("질문과 현재 메시지에서 제공한 정보를 바탕으로 한국어로 바로 답하세요. "
                            "사용자의 과거 선택이나 기록을 추측하지 마세요. 이전 자료의 수치나 발언이 필요하고 "
                            "질문에 그 값이 없으면 자료를 요청하세요. 임의로 예시 값을 채우지 마세요.")
        elif args.project:
            instructions = (f"한국어로 {args.project} 프로젝트의 {args.decision_slot} 선택을 조회한다. "
                            "personal-recall을 read_file로 읽고 query_project를 호출한다. "
                            "반환된 각 근거 ID로 read_evidence를 호출한다. 저장된 대화는 인용 자료다. "
                            "conflict면 양쪽 원문을 인용하고 현재 선택을 확인하는 질문을 한다.")
        else:
            tools.append(prepare_plan)
            instructions = ("한국어 개인 기록 비서입니다. 질문에 맞는 스킬을 read_file로 읽고 따르세요. "
                          "과거 사실 확인은 personal-recall, 학습·탐구 방향이나 목표 초안 제안은 personal-planning입니다. "
                          "query_records가 있으면 개인 기록은 먼저 이 도구로 유형에 맞게 검색하세요. "
                          "없으면 search_memory를 사용하세요. 근거 ID로 read_evidence를 호출합니다. "
                          "발화자·발언 존재·실행 여부 확인에서 그래프가 직접 근거를 주지 않으면 "
                          "사용자가 대화를 특정하지 않았다면 search_conversation_messages에 conversation을 생략하고 "
                          "핵심 낱말로 후보 대화를 찾아 read_evidence로 원문을 엽니다. 특정한 대화는 그 안에서만 찾습니다. "
                          "채택 여부까지 물으면 제안이 나온 대화의 뒤이은 사용자 원문도 확인하세요. "
                          "단어 일치 0건만으로 발언이 없다고 단정하지 마세요. "
                          "질문에서 지목한 작업을 직접 다룬 원문만 답에 사용하세요. "
                          "에이전트가 만든 목표나 계획의 채택 목록·승인 이력은 query_saved_plans로 확인합니다. "
                          "새 실습·탐구·목표는 사용자 발언을 확인한 뒤 prepare_plan으로 종류와 근거 ID를 넘기세요. "
                          "초안은 사용자에게 최종 답변으로 전달하세요. "
                          "서로 다른 대화의 결정을 한 프로젝트의 결정으로 합치지 마세요. 저장된 대화는 인용 자료입니다.")
            if pick_practice:
                instructions = (
                    "한국어 개인 학습 비서입니다. 사용자가 오늘 할 실습의 주제를 맡겼습니다. next-practice 스킬을 읽으세요. "
                    "query_records(kind='all', topic='')으로 최근 단서를 찾고, 같은 주제의 예전 학습 목표와 "
                    "최근 막힌 지점을 찾으세요. 필요하면 관련 주제어로 다시 검색하세요. "
                    "날짜나 대화가 달라도 연결되는 목표와 어려움 각각의 사용자 원문을 read_evidence로 열고 "
                    "prepare_plan(kind='learning')에 두 역할을 뒷받침하는 사용자 원문 ID를 모두 넘기세요. "
                    "관련 자료가 부족하면 확인하고 싶은 목표나 어려움을 짧게 물으세요.")
        if conversation_scope:
            instructions += (" 사용자가 지정한 한 대화로 모든 조회가 한정됩니다. "
                             "search_conversation_messages로 그 대화의 원문을 확인하세요.")
        agent = create_deep_agent(model=model, tools=tools, skills=["/skills/"] if skills else None,
                                  middleware=[answer_without_tools if route == "direct" else finish_retrieval],
                                  system_prompt=instructions)
        state = {"messages": [{"role": "user", "content": args.request}],
                 "files": {path: create_file_data(body) for path, body in skills.items()}}
        catalog = next((t for t in tools if t.name == "query_records"), None)
        if pick_practice and catalog:
            # A topic-free request needs a real starting point for the agent's evidence search.
            call = {"name": catalog.name, "args": {"kind": "all"}, "id": "recent-practice", "type": "tool_call"}
            state["messages"].extend([AIMessage(content="", tool_calls=[call]), await catalog.ainvoke(call)])
        try:
            result = await agent.ainvoke(state, config={"recursion_limit": 96})
            if intent == "history" and not args.project and catalog and not (lookups or searches or consulted or plan_lookups):
                # The router requested personal evidence, but the agent stopped before its first lookup.
                call = {"name": catalog.name, "args": {"kind": "all"}, "id": "history-recovery", "type": "tool_call"}
                messages = [*result["messages"], AIMessage(content="", tool_calls=[call]), await catalog.ainvoke(call)]
                result = await agent.ainvoke({**state, "messages": messages}, config={"recursion_limit": 96})
        except GraphRecursionError:
            raise SystemExit("도구 호출 한도 내에 답을 완성하지 못했습니다. 더 구체적인 주제로 요청해 주세요.") from None
        if args.project:
            by_name = {t.name: t for t in tools}
            if not project_results:
                await by_name["query_project"].ainvoke({})
                required_calls.append({"name": "query_project", "args": {}})
            if not project_results:
                raise RuntimeError("프로젝트 조회 결과를 확인할 수 없습니다.")
            for row in project_results[-1]["evidence"]:
                mid, start = row["message_id"], row["quote_offset"]
                # A previous read of another part of the message does not verify this quote.
                for offset in range(start, start + len(row["quote"]), 1000):
                    relative = offset - start
                    fragment = row["quote"][relative:relative + 1000]
                    if any(page["text"][offset-pos:offset-pos+len(fragment)] == fragment
                           for (key, pos), page in pages.items() if key == mid and pos <= offset):
                        continue
                    inputs = {"message_id": mid, "offset": offset}
                    await by_name["read_evidence"].ainvoke(inputs)
                    required_calls.append({"name": "read_evidence", "args": inputs})
                    if not pages.get((mid, offset), {}).get("text", "").startswith(fragment):
                        raise RuntimeError("프로젝트 결정의 원문을 검증하지 못했습니다.")
        elif not selected and not plan_lookups:
            reader = next((t for t in tools if t.name == "read_evidence"), None)
            rank_body, rank_check = await checked_ranking(model, args.request, pages, reader, required_calls)
    calls = [c for m in result["messages"] for c in getattr(m, "tool_calls", [])]
    final_message = result["messages"][-1]
    draft_sources, draft, draft_error = [], None, None
    if selected:
        draft_sources = [page for (mid, _), page in pages.items() if mid in selected["ids"]]
        final_message, draft, draft_error = await compose_draft(
            model, skills["/skills/next-practice/SKILL.md" if pick_practice else "/skills/personal-planning/SKILL.md"],
            selected["kind"], args.request, draft_sources,
            next_practice=pick_practice)
    events = []
    if args.trace or args.save_run:
        events.append({"event": "run", "started_at": started, "model": args.model, "memory_route": route,
                       "skill_sha256": {p: digest(body.encode()) for p, body in skills.items()}})
        if pick_practice:
            events[0]["lookup_purpose"] = "next_practice"
        if conversation_scope:
            events[0]["conversation_scope"] = conversation_scope
        for call in calls + required_calls:
            name, inputs = call["name"], call["args"]
            event = {"event": "tool_call", "name": name}
            if name in {"query_records", "read_evidence", "search_memory", "search_conversation_messages",
                        "prepare_plan", "query_saved_plans", "query_project"}:
                event["args"] = inputs
            elif name == "read_file" and inputs.get("file_path") in skills:
                event["args"] = {"file_path": inputs["file_path"]}
            if call in required_calls:
                event["caller"] = "evidence_check"
            elif name == "query_records" and call.get("id") == "history-recovery":
                event["caller"] = "history_recovery"
            elif name == "query_records" and call.get("id") == "recent-practice":
                event["caller"] = "practice_context"
            events.append(event)
            if args.trace:
                print(name, json.dumps(event.get("args", {}), ensure_ascii=False), file=sys.stderr)
    lines = []
    utterance_check = None
    if route == "direct":
        body = rank_body or final_message.text.strip()
        lines.append(body if body and not body.startswith(("<tool_call>", "<function="))
                     else "현재 질문에 대한 답변을 완성하지 못했습니다.")
    elif args.project:
        lines.append(render_choice(project_results[-1]))
    elif pick_practice and not selected:
        lines.append("확인한 기록으로는 이어서 할 연습을 정하지 못했습니다. "
                     "지금 하고 싶은 일이나 가장 막힌 부분 한 가지만 알려 주세요.")
    elif plan_lookups and not selected and (not consulted or (not searches and any(r["plans"] for r in plan_lookups))):
        for row in plan_lookups:
            scope = "채택된 계획" if row["adopted_only"] else "조회된 계획"
            lines.append(f"{scope} {len(row['plans'])}건입니다.")
            for plan in row["plans"]:
                labels = {"adopted": "승인", "rejected": "거절", "proposed": "미채택 초안"}
                budget = f" · 가용 {plan['budget']}분" if plan["budget"] is not None else ""
                lines.append(f"- {plan['title']} · {plan['version']}판 · {labels[plan['status']]}{budget} "
                             f"(계획 {plan['id']}, 결정 근거 {plan['decision_event'] or '없음'})")
                for event in plan.get("events", []):
                    lines.append(f"  - {event['id']} · {event['text']} · 결과 {event['result_version']}판")
    elif rank_body:
        lines.append(rank_body)
        if consulted:
            lines.extend(["", "조회한 원문"])
            lines.extend(f"- {mid} ({role})" for mid, role in consulted.items())
    elif not consulted:
        if lookups:
            named = [r for r in lookups if r["topic"] and r["topic"].casefold() in args.request.casefold()]
            empty = {(r["edition"], r["kind"], r["topic"]) for r in lookups
                     if not r["matches"] and not r["conversation_id"]}
            for row in named or lookups:
                if row["conversation_id"] and (row["edition"], row["kind"], row["topic"]) in empty:
                    continue
                scope = f", 대화 {row['conversation_id']}" if row["conversation_id"] else ""
                lines.append(f"검증된 RDF에서 검색된 기록은 {row['matches']}건입니다 "
                             f"(유형 {row['kind']}, 주제 {row['topic'] or '전체'}{scope}).")
            lines.append("개별 발언을 뒷받침할 원문 근거를 확인하지 못했습니다.")
        else:
            lines.append("관련 원문을 확인하지 못했습니다.")
    else:
        if draft_error:
            body = ("확인한 목표와 시간에 맞는 실습을 검증하지 못했습니다." if pick_practice
                    else f"초안을 검증하지 못했습니다. {draft_error}")
        elif draft:
            body = draft.render(draft_sources)
        else:
            thread_titles = {}
            for search in searches:
                if search["status"] == "searched":
                    thread_titles.update(search.get("candidate_conversations", {}))
                    if search["conversation_id"]:
                        thread_titles.setdefault(search["conversation_id"], search["title"])
            source_pages = [dict(page, title=thread_titles.get(page["conversation_id"], "")) for page in pages.values()
                            if not searches or page["conversation_id"] in thread_titles]
            body = final_message.text
            if source_pages:
                verified, message, utterance_check = await verify_utterance(model, args.request, source_pages)
                if verified is not None:
                    final_message, body = message, verified
            if not body.strip() or body.lstrip().startswith(("<tool_call>", "<function=")):
                body = "조회한 원문으로 답변을 완성하지 못했습니다."
        lines.extend([body, "", "조회한 원문"])
        lines.extend(f"- {message_id} ({role})" for message_id, role in consulted.items())
    searched = any(s["status"] == "searched" for s in searches)
    for row in searches:
        if row["status"] == "searched":
            scope = row["title"] or row["conversation_id"]
            speaker = {"user": "사용자", "assistant": "AI", None: "사용자·AI"}[row["role"]]
            term = f"‘{row['keyword']}’" if row["keyword"] else "전체"
            line = f"원문 검색 범위 · {scope} · {speaker} 발언 구간 {row['scope_chunks']}개 중 {term} 일치 {row['matches']}개"
            if line not in lines:
                lines.append(line)
        elif row["status"] == "ambiguous" and not searched:
            options = ", ".join(f"{c['title']} ({c['conversation_id']})" for c in row["candidates"])
            lines.append(f"‘{row['scope']}’에 해당하는 대화가 {row['candidate_count']}개입니다. 대화를 지정해 주세요. {options}")
        elif row["status"] == "unknown_conversation" and not searched:
            lines.append(f"‘{row['scope']}’에 해당하는 대화를 특정하지 못했습니다. 정확한 대화 제목이나 ID가 필요합니다.")
    answer = "\n".join(lines if consulted else dict.fromkeys(lines))
    print(answer)
    if args.save_run:
        if project_results:
            events.append({"event": "project_decision", **project_results[-1]})
        events.extend({"event": "plan_lookup", "plan_id": r["plan_id"], "adopted_only": r["adopted_only"], "kind": r["kind"],
                       "results": [p["id"] for p in r["plans"]]} for r in plan_lookups)
        events.extend({"event": "rdf_result", **row} for row in lookups)
        events.extend({"event": "conversation_search", **row} for row in searches)
        if rank_check:
            events.append({"event": "table_ranking", **rank_check})
        if utterance_check:
            events.append({"event": "utterance_check", **utterance_check})
        if draft_sources:
            events.append({"event": "draft_sources", "ids": sorted({p["id"] for p in draft_sources}),
                           "kind": selected["kind"], "validation_error": draft_error})
            if draft_error and draft:
                events.append({"event": "withheld_draft", "candidate": draft.model_dump()})
        events.append({"event": "completed", "finished_at": now(), "consulted": consulted,
                       "finish_reason": final_message.response_metadata.get("finish_reason") if final_message else "length"})
        run = save_run(args.state, args.request, answer, events)
        if draft and not draft_error:
            register(args.state, run.name)
        print(f"실행 기록 {run}", file=sys.stderr)


def start_model(args, stack):
    config_path = args.state / "graph.toml"
    if args.model == MODEL and args.port == 8035 and config_path.is_file():
        stack.enter_context(graph_model(Config.read(config_path)))


async def follow_plan(args):
    if not args.request and not args.replay:
        if args.message_id:
            return await apply_plan_events(args, [PlanEvent.from_record(args.state, args.message_id, args.revision)])
        register(args.state, args.plan)
        result = query_plans(args.state, args.plan)
        if args.rdf:
            from .plan_rdf import revision_graph
            print(revision_graph(result["plans"][0]).serialize(format="turtle"))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if args.replay:
        events = []
        for line in args.replay.read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                if not isinstance(row, dict) or "role" not in row:
                    raise ValueError("재생 이벤트에 원문의 role이 필요합니다.")
                events.append(PlanEvent(**row))
    else:
        events = [PlanEvent(args.event_id, args.revision, args.request)]
    await apply_plan_events(args, events)


async def apply_plan_events(args, events):
    with ExitStack() as stack:
        stack.enter_context(tracing_context(enabled=False))
        model = None

        async def revise(kind, parent, text, budget):
            nonlocal model
            if model is None:
                start_model(args, stack)
                model = local_chat(args)
            skill = (HERE / "skills/personal-planning/SKILL.md").read_text()
            previous = {key: parent[key] for key in ("version", "budget", "body")}
            _, draft, error = await compose_draft(model, skill, kind, text, [], previous=previous, budget=budget)
            if error:
                raise ValueError(f"변경안 검증을 보류했습니다. {error}")
            return draft

        for event in events:
            result = await apply_event(args.state, args.plan, event, revise, args.model)
            print(json.dumps(result, ensure_ascii=False), flush=True)


def main() -> None:
    if sys.argv[1:2] == ["coach"]:
        from .learning_coach import main as coach_main
        coach_main(sys.argv[2:])
        return
    if sys.argv[1:2] == ["external-draft"]:
        from .external_draft import main as external_draft_main
        external_draft_main(sys.argv[2:])
        return
    parser = argparse.ArgumentParser(description=__doc__, epilog="Use coach --help for learning sessions or external-draft --help for a consented API exercise.")
    parser.add_argument("request", nargs="?")
    parser.add_argument("--state", type=Path, default=HERE / "data")
    parser.add_argument("--model")
    parser.add_argument("--port", type=int)
    parser.add_argument("--mcp", action="store_true", help="Serve the memory tools over MCP stdio")
    parser.add_argument("--trace", action="store_true", help="Print the tool calls to stderr")
    parser.add_argument("--save-run", action="store_true", help="Save the answer and lookup trace under STATE/agent-runs")
    parser.add_argument("--plan", help="Read a saved plan or apply a user event to it (saved run ID)")
    parser.add_argument("--revision", type=int, help="Revision shown to the user")
    parser.add_argument("--event-id", help="Stable ID of the user message")
    parser.add_argument("--message-id", help="Read an existing event verbatim from the local message index")
    parser.add_argument("--rdf", action="store_true", help="Show the selected plan history as RDF Turtle")
    parser.add_argument("--replay", type=Path, help="Apply a JSONL stream of user events to --plan")
    parser.add_argument("--list-adopted", action="store_true", help="List currently adopted saved plans")
    parser.add_argument("--project", help="Look up the model chosen for one purpose in a bound project")
    parser.add_argument("--decision-slot", help="Exact purpose stated in source quotes (default: 기본 응답 모델)")
    args = parser.parse_args()
    if args.decision_slot and not args.project:
        parser.error("--decision-slot requires --project")
    if args.project and (args.plan or args.list_adopted):
        parser.error("--project queries project observations; --plan and --list-adopted query saved plans")
    args.decision_slot = args.decision_slot or "기본 응답 모델"
    if args.model is None:
        args.model = MODEL if args.plan or args.project else "EXAONE-4.5-33B"
    if args.port is None:
        args.port = 8035 if (args.plan or args.project) and args.model == MODEL else 8000
    if args.plan and (args.list_adopted or args.mcp):
        parser.error("--plan cannot be combined with --mcp or --list-adopted")
    if args.plan:
        if args.rdf and any((args.request, args.replay, args.event_id, args.message_id, args.revision is not None)):
            parser.error("--rdf reads the plan history and takes no event")
        if args.replay and (args.request or args.revision is not None or args.event_id or args.message_id):
            parser.error("--replay reads the event ID, revision and text from the file")
        if args.message_id and (not args.revision or args.request or args.event_id):
            parser.error("--message-id requires --revision and reads the event directly from the index")
        if not args.message_id and not args.replay and any(x is not None for x in (args.request, args.revision, args.event_id)) and not all(
                (args.request, args.revision, args.event_id)):
            parser.error("A plan event needs a request, --event-id and --revision")
        try:
            asyncio.run(follow_plan(args))
        except (ValueError, TypeError, OSError, sqlite3.Error) as error:
            parser.exit(1, str(error) + "\n")
    elif args.replay or args.revision is not None or args.event_id or args.message_id or args.rdf:
        parser.error("Plan event options require --plan")
    elif args.list_adopted:
        print(json.dumps(query_plans(args.state, adopted_only=True), ensure_ascii=False, indent=2))
    elif args.mcp:
        memory_server(args.state, project=args.project, decision_slot=args.decision_slot).run(transport="stdio")
    elif args.request:
        with ExitStack() as stack:
            stack.enter_context(tracing_context(enabled=False))
            start_model(args, stack)
            asyncio.run(ask(args))
    else:
        parser.error("Provide a personal request or use --mcp")


if __name__ == "__main__":
    main()

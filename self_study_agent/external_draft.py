"""Request an optional, consented learning exercise for one verified model choice."""

import argparse
from collections.abc import Callable
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

from .agent_runs import save_run
from .knowledge import post_chat_json
from .planning import Draft, Step
from .project_decisions import project_choice, render_choice
from .settings import validate_llm_url
from .sources import digest, encoded


PURPOSE = "채택한 모델로 연습할 항목과 순서, 항목별 시간을 제안받습니다."
KEY_ENV = "PERSONAL_AGENT_EXTERNAL_API_KEY"
GOOGLE_CHAT_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
DEFAULT_API_MODEL = "gemma-4-31b-it"
# Each pair supplies an action and an observable answer for the same public example.
EXERCISES = {
    "extract": ("모델에 회의가 열리는 요일을 묻고 근거 한 문장을 함께 적게 한다.", "회의 요일은 수요일이다."),
    "compare": ("모델에 공지와 메모에 적힌 시작 시각을 각각 묻고 두 답을 대조한다.", "공지는 14시, 메모는 15시다."),
    "missing": ("모델에 회의 장소를 묻고, 답을 뒷받침할 문장이 있는지 확인한다.", "장소는 자료에서 확인할 수 없다."),
}
PROMPT = """Choose exercises for practising evidence-based answers with the adopted model.
The only personal fact is F1. P1 and M1 are temporary aliases.
Available exercises: extract (retrieve a stated fact), compare (compare two sources),
missing (recognise missing evidence). Choose 1 to 3 distinct exercises.
Return only JSON with exactly these fields: {"based_on":"F1","exercises":[{"exercise":"extract","minutes":1}]}.
Choose the order and positive whole minutes within the supplied total budget. No tools."""


def request_body(model: str, minutes: int, *, endpoint: str = "") -> bytes:
    fact = {"id": "F1", "project": "P1", "relation": "adopted_model", "model": "M1"}
    content = encoded({"fact": fact, "budget_minutes": minutes, "purpose": PURPOSE}).decode()
    body = {"model": model, "temperature": 0, "max_tokens": 1024, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": content}]}
    if endpoint == GOOGLE_CHAT_ENDPOINT and model == DEFAULT_API_MODEL:
        body["extra_body"] = {"google": {"thinking_config": {"thinking_level": "minimal", "include_thoughts": False}}}
        body["messages"][0]["content"] += "\nReturn the bare JSON object without Markdown fences or commentary."
    return encoded(body)


def make_draft(minutes: int, exercises: list) -> Draft:
    if not isinstance(exercises, list) or not 1 <= len(exercises) <= len(EXERCISES):
        raise ValueError("Invalid exercise count")
    steps, checks = [], {}
    for item in exercises:
        if not isinstance(item, dict) or set(item) != {"exercise", "minutes"}:
            raise ValueError("Invalid exercise fields")
        name, duration = item["exercise"], item["minutes"]
        if not isinstance(name, str) or name not in EXERCISES or name in checks or type(duration) is not int:
            raise ValueError("Invalid exercise or minutes")
        action, check = EXERCISES[name]
        checks[name] = check
        steps.append(Step(action=action, minutes=duration))
    draft = Draft(kind="learning", title="자료에서 근거를 찾는 연습", budget_minutes=minutes,
                  example_input="공지: 회의는 수요일 14시에 시작한다. 메모: 회의는 15시에 시작한다.",
                  hypotheses=[], steps=steps, deliverable="각 질문과 모델 답, 확인에 쓴 문장을 적은 실습 기록.",
                  completion_check=" ".join(checks.values()))
    if error := draft.check():
        raise ValueError(error)
    return draft


def read_response(envelope, minutes):
    choice, = envelope["choices"]
    message = choice["message"]
    if (choice.get("finish_reason") != "stop" or message.get("role") != "assistant"
            or message.get("tool_calls") or message.get("function_call") or message.get("refusal")):
        raise ValueError("Incomplete or unexpected reply")
    content = json.loads(message["content"])
    if not isinstance(content, dict) or set(content) != {"based_on", "exercises"} or content["based_on"] != "F1":
        raise ValueError("Invalid fact reference or draft")
    return make_draft(minutes, content["exercises"]), content


def ask_user(preview: str, ticket: str) -> str:
    print(preview, flush=True)
    return input(f"전송하려면 '승인 {ticket}'을 입력하세요. 거절하려면 Enter를 누르세요.\n")


def run(state: Path, project: str, slot: str, minutes: int, endpoint: str, model: str, *,
        timeout: float = 60, confirm: Callable[[str, str], str] = ask_user) -> tuple[str, Path]:
    validate_llm_url(endpoint)
    if not re.fullmatch(r"[A-Za-z0-9][\w./:@+-]{0,199}", model, re.ASCII):
        raise ValueError("API 모델 식별자를 확인하세요.")
    if type(minutes) is not int or not 1 <= minutes <= 1440:
        raise ValueError("학습 가능 시간을 1~1440분으로 입력하세요.")
    if not math.isfinite(timeout) or not 0 < timeout <= 600:
        raise ValueError("응답 대기 시간을 0초 초과 600초 이하로 입력하세요.")

    question = f"{project} 프로젝트에서 채택한 {slot}로 어떤 연습을 {minutes}분 동안 할까?"
    choice = project_choice(state, project, slot)
    events = [{"event": "project_decision", **choice}]
    draft = None
    status = "no_confirmed_fact"
    attempted = False
    usage = {}
    if choice["status"] == "confirmed":
        body = request_body(model, minutes, endpoint=endpoint)
        body_hash = digest(body)
        ticket = digest(encoded([uuid4().hex, endpoint, body_hash]))[:12]
        support = [r["message_id"] for r in choice["evidence"] if r["role"] == "user"
                   and r["relation"] == "채택" and r["polarity"] == "긍정" and r["model"] == choice["selected"]]
        preview = (f"전송 목적 · {PURPOSE}\n수신 주소 · {endpoint}\n"
                   f"전송할 개인 정보 · P1이 M1을 채택했다는 사실 F1과 가용 시간 {minutes}분\n"
                   f"인증 · {KEY_ENV}가 설정되어 있으면 승인한 주소의 인증 헤더에 사용합니다.\n"
                   f"로컬에서 확인한 대응 · P1 = {project}, M1 = {choice['selected']}, F1 = 사용자 채택\n"
                   f"전송 본문 전체 (UTF-8 JSON)\n{body.decode()}")
        events.append({"event": "preview", "endpoint": endpoint, "purpose": PURPOSE, "body": body.decode(),
                       "sha256": body_hash, "ticket": ticket, "local_F1_message_ids": support})
        try:
            approved = confirm(preview, ticket).strip() == f"승인 {ticket}"
        except (EOFError, KeyboardInterrupt):
            approved = False
        events.append({"event": "consent", "approved": approved, "ticket": ticket})
        current = project_choice(state, project, slot)
        if current != choice:
            status = "changed_fact"
            choice = current
            events.append({"event": "project_decision", **choice})
        elif not approved:
            status = "declined"
        else:
            attempted = True
            try:
                response = post_chat_json(endpoint, body, key=os.environ.get(KEY_ENV), timeout=timeout)
                if isinstance(response, dict) and isinstance(response.get("usage"), dict):
                    usage = {k: v for k, v in response["usage"].items()
                             if k in ("prompt_tokens", "completion_tokens", "total_tokens")
                             and type(v) is int and v >= 0}
                draft, selection = read_response(response, minutes)
                events.append({"event": "validated_draft", **selection})
                status = "api_draft"
            except TimeoutError:
                status = "timeout"
            except (RuntimeError, OSError, HTTPException):
                status = "unavailable"
            except (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
                status = "invalid_response"
            current = project_choice(state, project, slot)
            if current != choice:
                status, draft, choice = "changed_fact", None, current
                events.append({"event": "project_decision", **choice})
    reasons = {
        "api_draft": "승인한 요청에 대한 API 응답에서 연습과 시간을 확인했습니다.",
        "declined": "전송 승인이 없어 로컬에서 연습을 골랐습니다.",
        "timeout": "API 응답 대기 시간이 지나 로컬에서 연습을 골랐습니다.",
        "unavailable": "API 연결을 마치지 못해 로컬에서 연습을 골랐습니다.",
        "invalid_response": "API 응답의 형식·근거·시간을 확인할 수 없어 로컬에서 연습을 골랐습니다.",
        "changed_fact": "확인하는 동안 채택 근거가 바뀌어 최신 로컬 기록을 사용했습니다.",
        "no_confirmed_fact": "현재 채택을 확인할 사용자 근거가 필요합니다.",
    }
    answer = reasons[status] + "\n\n" + render_choice(choice)
    if choice["status"] == "confirmed":
        if draft is None:
            draft = make_draft(minutes, [{"exercise": "extract", "minutes": min(minutes, 5)}])
        answer += f"\n\n## {choice['selected']} 학습 실습 · 미채택 초안\n\n" + draft.render_body()
    events.append({"event": "completed", "status": status, "attempted": attempted,
                   "origin": "api" if status == "api_draft" else "local", **({"usage": usage} if usage else {})})
    return answer, save_run(state, question, answer, events)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--decision-slot", default="기본 응답 모델")
    parser.add_argument("--minutes", type=int, required=True)
    parser.add_argument("--endpoint", help=f"Final chat completions URL (default: {GOOGLE_CHAT_ENDPOINT})")
    parser.add_argument("--model", help=f"Model ID at the receiving API (default: {DEFAULT_API_MODEL})")
    parser.add_argument("--timeout", type=float, default=60)
    args = parser.parse_args(argv)
    if (args.endpoint is None) != (args.model is None):
        parser.error("별도 수신처를 선택할 때는 --endpoint와 --model을 함께 지정하세요.")
    if args.endpoint is None:
        args.endpoint, args.model = GOOGLE_CHAT_ENDPOINT, DEFAULT_API_MODEL
    try:
        answer, path = run(args.state, args.project, args.decision_slot, args.minutes,
                           args.endpoint, args.model, timeout=args.timeout)
    except ValueError as error:
        parser.error(str(error))
    print(answer)
    print(f"실행 기록 {path}", file=sys.stderr)

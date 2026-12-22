"""Design learning plans from personal evidence and assess submitted answers."""

import argparse
import asyncio
from contextlib import nullcontext
from datetime import date
import json
import os
from pathlib import Path
import sqlite3

from .__main__ import state_lock
from .coach_checkins import check_in, dismiss_checkin, korean_today, run_due
from .coach_course import availability, course_schedule, design_course, design_reason
from .coach_final import begin_final, final_view, record_final
from .coach_diagnostic import PROBES, diagnose, recommended_schedule
from .coach_directions import suggestions
from .coach_journal import ACTIVE_GOAL_LIMIT, journal_view, saved_plans, write_entry
from .coach_pacing import change_pacing, pacing_view
from .coach_profile import profile_view, versions
from .coach_units import EXPLORATION, ORDERS, TABLES, UNITS, question_options, single_question_unit
from .settings import identifier
from .sources import atomic_write, encoded, identity, now

HERE = Path(__file__).resolve().parent

def schedule(days, minutes, unit=ORDERS):
    parsed = [date.fromisoformat(value) for value in days]
    if len(parsed) != 2 or parsed[0] >= parsed[1] or minutes < 1:
        raise ValueError("서로 다른 두 학습일을 순서대로 입력하고, 회당 가능한 분을 양수로 지정하세요.")
    sessions = []
    for index, day in enumerate(parsed):
        extra = 5 if minutes >= 15 else 0
        activities = [{"activity": unit.activity, "minutes": minutes - extra}]
        if extra:
            activities.append({"activity": unit.extra, "minutes": extra})
        rubric = unit.second_rubric if index == 1 and unit.second_rubric else unit.rubric
        exercise = {"date": day.isoformat(), "minutes": minutes, "activities": activities,
                    "prompt": unit.prompts[index], "rubric": list(rubric)}
        if unit.key == ORDERS.key:
            exercise["orders"] = TABLES[index]
        sessions.append(exercise)
    return {"sessions": sessions, "days": (parsed[1] - parsed[0]).days + 1,
            "planned_minutes": minutes * 2, "basis": "학습자가 지정한 두 날짜와 회당 가용 시간"}


def current_card(plan, prompt=None):
    exercise = plan["schedule"]["sessions"][plan["step"]]
    return {"task_id": plan["task_id"], "stage": plan["step"] + 1,
            "date": exercise["date"], "minutes": exercise["minutes"],
            **({"orders": exercise["orders"]} if "orders" in exercise else {}),
            "activities": exercise["activities"],
            "question": prompt or exercise["prompt"], "rubric": exercise["rubric"]}


def new_plan(args, designer=None):
    suggested_goal = None
    chosen_unit = getattr(args, "chosen_unit", None)
    profile = profile_view(versions(args.state))
    profile_item = getattr(args, "profile_item", None)
    expected_profile = getattr(args, "profile_revision", None)
    if expected_profile is not None and (type(expected_profile) is not int or expected_profile != profile["revision"]):
        raise ValueError("WhoAmI가 바뀌었습니다. 현재 추천과 목표를 다시 확인하세요.")
    if profile_item is not None:
        choice = next((c for c in profile["recommendations"] if c["item"] == profile_item and c["unit"] == chosen_unit), None)
        if expected_profile is None or not choice:
            raise ValueError("현재 WhoAmI에서 확인한 방향을 선택하세요.")
        unit = UNITS[choice["unit"]]
        question = choice["question"]
        suggested_goal = choice["goal"]
        source = {"role": "user", "origin": "profile", "quote": choice["basis"], "profile_item": profile_item,
                  "reason": choice["reason"]}
    elif args.source:
        if profile["revision"]:
            raise ValueError("현재 WhoAmI에서 확인한 방향을 선택하세요.")
        if chosen_unit is not None:
            raise ValueError("단원 선택은 직접 입력한 질문에서 사용하세요.")
        choices = suggestions(args.state)
        choice = next((c for c in choices if c["source"]["chunk_id"] == args.source), None)
        if not choice or (getattr(args, "expected_choice", None) is not None and args.expected_choice != choice):
            raise ValueError("현재 추천에 표시된 원문 ID를 선택하세요.")
        unit = UNITS[choice["unit"]]
        question, source = choice["question"], choice["source"]
    else:
        preview = question_options(args.question)
        question = preview["question"]
        source = {"role": "user", "origin": "direct", "quote": question}
        if chosen_unit is not None:
            candidates = preview["options"] or [preview["exploration"]]
            selected = next((o for o in candidates if o["unit"] == chosen_unit), None)
            if not selected:
                raise ValueError("입력한 질문에서 확인한 학습 목표를 선택해 주세요.")
            unit = UNITS[chosen_unit]
            if unit != EXPLORATION:
                source["matched_terms"] = selected["matched"]
                question = unit.question
        else:
            unit = single_question_unit(preview)
    if profile["revision"]:
        source["profile_revision"] = profile["revision"]
    plan = {"session": args.session, "revision": 1, "status": "draft", "question": question, "source": source,
            "unit": unit.key, "goal": suggested_goal or unit.goal, "step": 0, "task_id": None,
            "events": [], "previous_answers": []}
    if getattr(args, "design", None) is not None:
        if expected_profile is None:
            raise ValueError("설계에 사용한 WhoAmI 판을 확인하세요.")
        if designer is None:
            from .coach_course_agent import draft_course
            designer = lambda context: local_judgment(args.state, draft_course, context)
        design_course(args.state, plan, profile, args.design, designer)
        if len(versions(args.state)) != expected_profile:
            raise ValueError("설계하는 동안 WhoAmI가 변경되었습니다. 현재 판으로 다시 설계하세요.")
    else:
        plan.update(schedule=schedule(args.days, args.minutes, unit),
                    diagnostic_exercise=PROBES[unit.key].exercise(), diagnostic_reference=PROBES[unit.key].reference)
    return plan


def view(plan):
    result = {key: plan[key] for key in ("session", "revision", "status", "question", "goal", "source", "schedule")}
    result["unit"] = plan.get("unit", ORDERS.key)
    if "design" in plan:
        result["design"] = {k: v for k, v in plan["design"].items() if k != "stages"}
        result["design"]["rationale"] = design_reason(plan["design"])
    elif plan["status"] == "draft":
        result["diagnostic_exercise"] = plan.get("diagnostic_exercise", PROBES[result["unit"]].exercise())
        if "suggested_schedule" in plan:
            result["suggested_schedule"] = plan["suggested_schedule"]
    for key in ("diagnosis", "diagnosis_applied"):
        if key in plan:
            result[key] = plan[key]
    result["attempts"] = sum(e["kind"] == "answer" and "assessment" in e for e in plan["events"])
    result["final"] = final_view(plan)
    result["journal"] = journal_view(plan)
    result["pacing"] = pacing_view(plan)
    result["card"] = plan.get("card")
    return result


def run_coach(args, grader=None, designer=None, examiner=None):
    command = args.command
    directory = args.state / "learning-coach" / identifier(args.session)
    path = directory / "session.json"
    if command != "plan" and not path.is_file():
        raise ValueError("이 이름의 학습 계획이 없습니다.")
    admission = state_lock(directory.parent) if command == "accept" else nullcontext()
    with admission, state_lock(directory):
        if command == "plan":
            existing = json.loads(path.read_bytes()) if path.exists() else None
            request_id = None
            if getattr(args, "profile_revision", None) is not None:
                request_id = identity("profile-plan", *(getattr(args, k, None) for k in
                                      ("session", "profile_revision", "profile_item", "chosen_unit", "question",
                                       "source", "days", "minutes")))
                if getattr(args, "design", None) is not None:
                    request_id = identity("designed-course", request_id, args.design)
                if existing and existing.get("creation_request") == request_id:
                    return view(existing)
            if existing and getattr(args, "design", None) is not None:
                raise ValueError("이미 다른 입력으로 저장한 계획입니다.")
            plan = new_plan(args, designer)
            if request_id:
                plan["creation_request"] = request_id
            if existing:
                replayable = getattr(args, "expected_choice", None) or getattr(args, "chosen_unit", None)
                if replayable and view(existing) == view(plan):
                    return view(existing)
                raise ValueError("이미 사용 중인 세션 이름입니다. show로 확인하거나 revise로 일정을 수정하세요.")
            plan["events"].append({"kind": "plan", "at": now(), "revision": 1, "schedule": plan["schedule"]})
            result = view(plan)
        else:
            plan = json.loads(path.read_bytes())
            if command == "show":
                return view(plan)
            if command == "diagnose":
                if "design" in plan:
                    raise ValueError("이 계획은 목표 구체화 시 입력한 출발점과 단계별 기준을 사용합니다.")
                if not diagnose(plan, args, grader):
                    return view(plan)
                result = view(plan)
            elif command in ("save-log", "delete-log"):
                if not write_entry(plan, args):
                    return view(plan)
                result = view(plan)
            elif command in ("report-time", "apply-pacing"):
                if not change_pacing(plan, args):
                    return view(plan)
                result = view(plan)
            elif command in ("open-final", "final-answer", "final-choice"):
                if command == "open-final" and examiner is None:
                    from .coach_course_agent import draft_final
                    examiner = lambda context: local_judgment(args.state, draft_final, context)
                if not record_final(plan, args, grader, examiner):
                    return view(plan)
                result = view(plan)
            elif command == "answer":
                result = process_answer(plan, args, grader)
                if result.get("duplicate"):
                    return result
            elif command == "check-in":
                previous_count = len(plan["events"])
                result = check_in(plan, date.fromisoformat(args.on))
                if len(plan["events"]) == previous_count:
                    return result
            elif command == "dismiss-check-in":
                changed = dismiss_checkin(plan, args.task, korean_today())
                result = view(plan)
                if not changed:
                    return result
            else:
                if args.revision != plan["revision"]:
                    raise ValueError("표시된 계획 버전이 현재 버전과 다릅니다. show로 확인하세요.")
                if command == "reject" and plan["status"] in ("draft", "active", "final"):
                    if plan.get("final"):
                        plan["final"].update(phase="closed", choice="stop", version=plan["final"]["version"] + 1)
                    plan.update(status="rejected", card=None, task_id=None)
                elif plan["status"] != "draft":
                    raise ValueError("현재 계획 상태에서는 이 변경을 적용할 수 없습니다.")
                elif command == "accept":
                    if sum(p["status"] in ("active", "final") for p in saved_plans(args.state)) >= ACTIVE_GOAL_LIMIT:
                        raise ValueError(f"동시에 진행할 수 있는 목표는 {ACTIVE_GOAL_LIMIT}개입니다. 진행 중인 목표를 완료하거나 종료하면 이 초안을 시작할 수 있습니다.")
                    apply = getattr(args, "use_diagnosis", False)
                    if apply and not plan.get("suggested_schedule"):
                        raise ValueError("권장안을 채택하려면 초안에서 진단을 먼저 제출하세요.")
                    if "diagnosis" in plan:
                        plan["diagnosis_applied"] = apply
                    if apply:
                        plan["schedule"] = plan["suggested_schedule"]
                    plan.update(status="active", task_id="1-1")
                    plan["card"] = current_card(plan)
                elif command == "revise" and "design" in plan:
                    calendar = availability(getattr(args, "calendar", {}) or {})
                    plan["schedule"] = course_schedule(plan["design"]["stages"], calendar)
                    plan["design"]["calendar"] = calendar
                    plan["revision"] += 1
                elif command == "revise":
                    if getattr(args, "calendar", None) is not None:
                        raise ValueError("기존 두 회차 계획은 두 날짜와 회차 시간을 사용하세요.")
                    unit = UNITS[plan.get("unit", ORDERS.key)]
                    plan["schedule"] = schedule(args.days, args.minutes, unit)
                    if "diagnosis" in plan:
                        plan["suggested_schedule"] = recommended_schedule(plan["schedule"], unit, plan["diagnosis"])
                    plan["revision"] += 1
                else:
                    raise ValueError("지원하지 않는 계획 변경입니다.")
                plan["events"].append({"kind": command, "at": now(), "revision": plan["revision"],
                                       "schedule": plan["schedule"]})
                result = view(plan)
        atomic_write(path, encoded(plan))
        return result


def process_answer(plan, args, grader):
    from .coach_assessment import checked_action, rubric_evidence

    event = {"kind": "answer", "id": identifier(args.event), "task_id": args.task, "answer": args.text.strip()}
    if not event["answer"]:
        raise ValueError("답안을 입력하세요.")
    for prior in plan["events"]:
        if prior.get("id") == event["id"]:
            if any(prior[key] != event[key] for key in event):
                raise ValueError("이미 다른 답안이나 과제에 쓰인 이벤트 ID입니다.")
            return {"action": "silent", "reason": "이미 처리한 답안", "card": None, "duplicate": True}
    event.update(at=now(), revision=plan["revision"])
    if plan["status"] != "active" or args.task != plan["task_id"]:
        reason = "진행 중인 계획이 없습니다." if plan["status"] != "active" else "이전 과제에 대한 답안입니다."
        result = {"action": "silent", "reason": reason, "card": None}
    else:
        exercise = plan["schedule"]["sessions"][plan["step"]]
        unit = UNITS[plan.get("unit", ORDERS.key)]
        context = {"unit": "designed-course" if "design" in plan else unit.key, "goal": plan["goal"], "revision": plan["revision"], "source": plan["source"],
                   "exercise": exercise, "task": plan["card"], "answer": event["answer"],
                   "previous_answers": plan["previous_answers"]}
        if plan["previous_answers"] and "orders" not in exercise:
            last = next(e for e in reversed(plan["events"]) if "assessment" in e)
            context["prior_met"] = [c for c in last["result"].get("checks", []) if c["status"] == "met"]
        judgment = grader(context)
        checks = rubric_evidence(judgment, context) if "orders" not in exercise else None
        action, reason = checked_action(judgment, context, checks)
        event["assessment"] = judgment
        if action == "advance":
            plan["step"] += 1
        plan["previous_answers"] = [*plan["previous_answers"], event["answer"]] if action == "clarify" else []
        if plan["step"] == len(plan["schedule"]["sessions"]):
            begin_final(plan)
        else:
            task_count = 2 + sum("assessment" in e for e in plan["events"])
            plan["task_id"] = f"{plan['step'] + 1}-{task_count}"
            prompt = None
            if "design" in plan and action != "advance":
                missing = [c["criterion"] for c in checks if c["status"] != "met"]
                prompt = exercise["prompt"] + "\n\n다음 기준을 보완해 제출하세요. " + " ".join(missing)
            elif action == "review":
                prompt = unit.review
                if any(e.get("result", {}).get("action") == "review" and
                       e["result"]["card"]["stage"] == plan["step"] + 1 for e in plan["events"]):
                    prompt = unit.retry
            elif action == "clarify":
                prompt = unit.clarify
            plan["card"] = current_card(plan, prompt)
        result = {"action": action, "reason": reason, "status": plan["status"], "card": plan["card"]}
        if checks is not None:
            result["checks"] = checks
    event["result"] = result
    plan["events"].append(event)
    return result


def local_judgment(state, operation, context):
    from .coach_backend import selected
    from .settings import Config

    backend = selected()

    async def invoke():
        if backend.provider not in {"local", "api"}:
            from .coach_cli_model import CoachCLIModel
            model = CoachCLIModel(provider=backend.provider, cli_model=backend.model, model_name=backend.label)
            return await operation(model, context)
        if backend.managed:
            from .personal_agent import local_chat
            model = local_chat(argparse.Namespace(model=backend.label, port=8035))
        else:
            from langchain_openai import ChatOpenAI
            from .settings import chat_parameters
            model = ChatOpenAI(model=backend.label, base_url=backend.base_url, api_key=backend.key(),
                               **chat_parameters(backend.label, backend.base_url, 3200),
                               max_retries=0, use_responses_api=False)
        async with model.root_async_client:
            return await operation(model, context)

    with backend.runtime(Config.read(state / "graph.toml")):
        return asyncio.run(invoke())


def grade_local(state, context):
    from .coach_assessment import assess
    return local_judgment(state, assess, context)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=HERE / "data/chatgpt-web-qwen4")
    subs = parser.add_subparsers(dest="command", required=True)
    subs.add_parser("suggest")
    preview = subs.add_parser("question-options", help="직접 입력한 질문과 연결되는 단원의 목표와 기준 보기")
    preview.add_argument("question")
    due = subs.add_parser("check-due", help="저장소의 학습 일정을 한 번 점검")
    due.add_argument("--on", type=date.fromisoformat, help="재생할 한국 날짜 YYYY-MM-DD")
    viewer = subs.add_parser("directions", help="개인 학습 질문과 원문을 화면으로 열기")
    viewer.add_argument("--journey", type=Path, help="함께 열 검증된 합성 시연 review 폴더")
    viewer.add_argument("--serve", type=int, metavar="PORT")
    for name in ["plan", "revise", "accept", "reject", "show", "diagnose", "answer", "check-in", "dismiss-check-in", "report-time", "apply-pacing", "save-log", "delete-log", "open-final", "final-answer", "final-choice"]:
        sub = subs.add_parser(name)
        sub.add_argument("session")
        if name == "plan":
            choice = sub.add_mutually_exclusive_group(required=True)
            choice.add_argument("--profile-item", help="WhoAmI 추천에 표시된 항목 ID")
            sub.add_argument("--profile-revision", type=int, help="방향을 선택할 때 확인한 WhoAmI 판")
            choice.add_argument("--source", help="추천에 표시된 chunk_id")
            choice.add_argument("--question", help="직접 정한 학습 질문")
            sub.add_argument("--unit", dest="chosen_unit", choices=list(UNITS), help="확인하고 선택한 직접 질문의 단원")
        if name in ("plan", "revise"):
            sub.add_argument("--design-file" if name == "plan" else "--calendar-file", type=Path)
            sub.add_argument("--days", nargs=2, metavar=("FIRST", "SECOND"))
            sub.add_argument("--minutes", type=int, help="회당 학습 가능 시간")
        if name in ("revise", "accept", "reject", "diagnose", "report-time", "apply-pacing"):
            sub.add_argument("--revision", type=int, required=True)
        if name in ("open-final", "final-answer", "final-choice"):
            sub.add_argument("--version", type=int, required=True)
            sub.add_argument("--event", required=True)
        if name == "final-answer":
            sub.add_argument("text")
        if name == "final-choice":
            sub.add_argument("--choice", choices=["practice", "direction", "finish"], required=True)
        if name in ("save-log", "delete-log"):
            sub.add_argument("--entry", required=True)
            sub.add_argument("--version", type=int, required=True, help="새 로그는 0, 수정·삭제는 현재 로그 버전")
        if name == "save-log":
            sub.add_argument("--day", required=True)
            sub.add_argument("--stage", type=int, required=True)
            sub.add_argument("--minutes", type=int, required=True)
            sub.add_argument("--activity", required=True)
            sub.add_argument("--outcome", default="")
        if name == "report-time":
            sub.add_argument("--stage", type=int, required=True)
            sub.add_argument("--minutes", type=int, required=True, help="보완 시도를 포함한 회차의 실제 학습 시간")
        if name == "accept":
            sub.add_argument("--use-diagnosis", action="store_true", help="미리 본 초기 진단 권장안으로 시작")
        if name == "check-in":
            sub.add_argument("--on", required=True, help="로컬 점검 이벤트의 날짜 YYYY-MM-DD")
        if name in ("answer", "dismiss-check-in"):
            sub.add_argument("--task", required=True)
        if name in ("answer", "diagnose"):
            sub.add_argument("--event", required=True)
            sub.add_argument("text")
    args = parser.parse_args(argv)
    args.state = args.state.resolve()
    os.umask(0o077)

    try:
        designer = None
        if args.command in ("plan", "revise"):
            spec = getattr(args, "design_file", None) or getattr(args, "calendar_file", None)
            if spec:
                if args.days or args.minutes is not None:
                    raise ValueError("설계 조건 파일과 수동 두 회차 일정 중 하나를 선택하세요.")
                inputs = json.loads(spec.read_bytes())
                if not isinstance(inputs, dict):
                    raise ValueError("설계 조건은 JSON 객체로 입력하세요.")
                if args.command == "plan":
                    from .coach_course_agent import draft_course
                    args.design = inputs
                    if args.profile_revision is None:
                        args.profile_revision = len(versions(args.state))
                    designer = lambda context: local_judgment(args.state, draft_course, context)
                else:
                    args.calendar = inputs
            elif not args.days or args.minutes is None:
                raise ValueError("두 학습일과 시간 또는 설계 조건 파일을 입력하세요.")
        if args.command == "directions":
            from .coach_direction_view import open_directions
            open_directions(args.state, args.serve, args.journey)
            return
        if args.command == "question-options":
            result = question_options(args.question)
        elif args.command == "check-due":
            result = run_due(args.state, args.on or korean_today())
        elif args.command == "suggest":
            profile = profile_view(versions(args.state))
            choices = profile["recommendations"] if profile["revision"] else suggestions(args.state)
            result = {"suggestions": choices}
            if profile["revision"]:
                result["profile_revision"] = profile["revision"]
            if not choices:
                result["reason"] = "지원 단원에 연결할 최근 사용자 학습 의사를 확인하지 못했습니다."
                result["next"] = "plan --question으로 원하는 단원의 질문을 직접 정할 수 있습니다."
        else:
            result = run_coach(args, grader=lambda context: grade_local(args.state, context), designer=designer)
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as error:
        parser.exit(1, str(error) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

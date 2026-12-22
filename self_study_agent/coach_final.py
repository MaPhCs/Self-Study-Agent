"""Independent final tasks, cited reviews, and learner-selected follow-up practice."""

from copy import deepcopy
import re

from .coach_review import attempts
from .settings import identifier
from .sources import now


def final_criteria(plan):
    stages = plan["schedule"]["sessions"]
    return [{"criterion": text, "stage": next(i for i, s in enumerate(stages, 1) if text in s["rubric"])}
            for text in stages[-1]["rubric"]]


def begin_final(plan):
    plan.update(status="final", card=None, task_id=None,
                final={"phase": "ready", "version": 0, "criteria": final_criteria(plan), "rounds": []})


def final_view(plan):
    if "final" not in plan:
        if plan["status"] in ("draft", "active"):
            return {"phase": "planned", "criteria": final_criteria(plan), "rounds": [], "version": 0}
        return None
    final = deepcopy(plan["final"])
    for case in final["rounds"]:
        case.pop("reference")
    return final


def compact(text):
    return re.sub(r"[\W_]+", "", text).casefold()


def make_case(plan, generate):
    final = plan["final"]
    number = len(final["rounds"]) + 1
    stages = plan["schedule"]["sessions"]
    previous = [s["prompt"] for s in stages]
    previous.extend(a["exercise"]["question"] for a in attempts(plan) if a["exercise"]["question"] not in previous)
    if diagnostic := plan.get("diagnostic_exercise"):
        previous.append(diagnostic["prompt"])
    for case in final["rounds"]:
        previous.extend([case["material"], case["prompt"]])
    if plan.get("unit", "orders") == "orders" and "design" not in plan:
        a, b = 2 * number + 4, 3 * number + 8
        if number % 2 == 0:
            a, b = b, a
        data = {"material": f"매장 A의 주문별 수량은 {a-2}, {a}, {a+2}개이고 매장 B는 {b-1}, {b+1}개입니다.",
                "prompt": "각 매장의 주문당 평균 수량과 더 높은 매장을 구하고 계산에서 사용한 분모를 설명하세요.",
                "reference": f"A 평균 {a}개, B 평균 {b}개. {'A' if a>b else 'B'}가 높다. 매장별 총수량을 각 매장 주문 건수로 나눈다.",
                "model": None, "tools": []}
    else:
        raw = generate({"unit": "designed-course" if "design" in plan else plan.get("unit"), "question": plan["question"], "goal": plan["goal"], "criteria": final["criteria"],
                        "outcome": plan.get("design", {}).get("answers", {}).get("outcome", plan["goal"]),
                        "previous": previous, "round": number})
        data = {k: raw[k] for k in ("material", "prompt", "reference", "model", "tools")}
        if any(not isinstance(data[k], str) or not data[k].strip() for k in ("material","prompt","reference")):
            raise ValueError("최종 과제의 자료와 질문을 준비하지 못했습니다. 다시 시도하세요.")
        material = compact(data["material"])
        if not material or any(material in compact(p) or compact(p) in material for p in previous if compact(p)):
            raise ValueError("연습과 다른 새 사례를 준비하지 못했습니다. 다시 시도하세요.")
    return {**data, "number": number, "attempts": [], "practice": [], "decisions": []}


def review_submission(plan, args, case, practicing, grader):
    from .coach_assessment import checked_action, rubric_evidence

    criteria = plan["final"]["criteria"]
    if practicing:
        task = case["practice"][-1]
        stage = plan["schedule"]["sessions"][task["stage"] - 1]
        question = stage["prompt"]
        if table := stage.get("orders"):
            question += f" 매장별 주문 수량 {table}"
        reference = ""
    else:
        task = case
        question = case["material"] + "\n" + case["prompt"]
        reference = case["reference"]
    rubric = task["criteria"] if practicing else [c["criterion"] for c in criteria]
    attempts = task["attempts"]
    context = {"unit": plan.get("unit") if "design" not in plan else "designed-course",
               "phase": "final-practice" if practicing else "final", "goal": plan["goal"],
               "exercise": {"prompt": question, "rubric": rubric}, "reference": reference,
               "source": plan["source"], "answer": args.text.strip(),
               "previous_answers": [a["answer"] for a in attempts],
               "prior_met": [c for c in attempts[-1]["checks"] if c["status"] == "met"] if attempts else []}
    judgment = grader(context)
    checks = rubric_evidence(judgment, context)
    action, reason = checked_action(judgment, context, checks)
    result = {"advance": "passed", "review": "review", "clarify": "clarify"}[action]
    row = {"event": args.event, "at": now(), "answer": context["answer"], "checks": checks,
           "result": result, "reason": reason, "model": judgment["model"], "tools": judgment["tools"]}
    attempts.append(row)
    return result


def record_final(plan, args, grader, generate):
    final = plan.get("final")
    if not final:
        raise ValueError("모든 단계 점검을 마치면 최종 테스트를 열 수 있습니다.")
    event = identifier(args.event)
    if type(args.version) is not int or args.version < 0:
        raise ValueError("최종 테스트 버전을 확인하세요.")
    request = {"operation": args.command, "version": args.version}
    if args.command == "final-answer":
        if not isinstance(args.text, str) or not 1 <= len(args.text.strip()) <= 8000:
            raise ValueError("답안은 1~8000자로 입력하세요.")
        request["text"] = args.text.strip()
    if args.command == "final-choice":
        request["choice"] = args.choice
    prior = next((e for e in plan["events"] if e.get("final_event") == event), None)
    if prior:
        if prior["request"] != request:
            raise ValueError("이미 다른 최종 테스트 작업에 사용된 요청입니다.")
        return False
    if final["version"] != args.version:
        raise ValueError("최종 테스트가 변경되었습니다. 다시 불러오세요.")
    phase = final["phase"]
    case = final["rounds"][-1] if final["rounds"] else None
    if args.command == "open-final" and phase == "ready":
        final["rounds"].append(make_case(plan, generate))
        final["phase"] = "testing"
    elif args.command == "final-answer" and phase in ("testing", "clarify", "practice"):
        practicing = phase == "practice"
        result = review_submission(plan, args, case, practicing, grader)
        if practicing and result == "passed":
            if case["remaining"]:
                case["practice"].append(case["remaining"].pop(0))
            else:
                final["phase"] = "ready"
        elif not practicing:
            final["phase"] = result
            if result == "passed":
                plan["status"] = "completed"
    elif args.command == "final-choice" and phase in ("review", "clarify", "passed", "practice"):
        choice = args.choice
        if choice == "practice" and phase in ("review", "clarify"):
            missing = {c["criterion"] for c in case["attempts"][-1]["checks"] if c["status"] != "met"}
            groups = {}
            for c in final["criteria"]:
                if c["criterion"] in missing:
                    groups.setdefault(c["stage"], []).append(c["criterion"])
            tasks = [{"stage": n, "criteria": criteria, "attempts": []} for n, criteria in sorted(groups.items())]
            case["practice"].append(tasks[0])
            case["remaining"] = tasks[1:]
            final["phase"] = "practice"
        elif choice == "direction" or (choice == "finish" and phase == "passed"):
            final.update(phase="closed", choice=choice)
            if plan["status"] != "completed":
                plan["status"] = "rejected"
        else:
            raise ValueError("현재 검토 결과에서 선택할 수 없는 행동입니다.")
        basis = case["attempts"][-1]
        if phase == "practice" and case["practice"][-1]["attempts"]:
            basis = case["practice"][-1]["attempts"][-1]
        case["decisions"].append({"event": event, "choice": choice, "at": now(), "basis": basis["event"]})
    else:
        raise ValueError("현재 최종 테스트 단계에서 적용할 수 없는 행동입니다.")
    final["version"] += 1
    plan["events"].append({"kind": "final-step", "final_event": event, "at": now(), "request": request})
    return True

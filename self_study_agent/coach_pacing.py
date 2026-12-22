"""Self-reported time for completed stages and consent-based workload changes."""

from copy import deepcopy

from .sources import now


def pacing_view(plan):
    completed = [e for e in plan["events"] if "assessment" in e and e["result"]["action"] == "advance"]
    reports = {e["stage"]: e for e in plan["events"] if e["kind"] == "report-time"}
    stages = []
    for stage, answer in enumerate(completed, 1):
        report = reports.get(stage)
        stages.append({"stage": stage, "completion": answer["id"],
                       "planned_minutes": plan["schedule"]["sessions"][stage - 1]["minutes"],
                       "actual_minutes": report["minutes"] if report else None,
                       "report_revision": report["revision"] if report else None})
    result = {"stages": stages, "proposal": None}
    if "design" in plan or not stages or 1 not in reports:
        return result
    first = stages[0]
    adjustment = next((e for e in reversed(plan["events"]) if e["kind"] == "apply-pacing"), None)
    if adjustment:
        result["last_change"] = {"reason": adjustment["reason"], "revision": adjustment["revision"]}
    if plan["status"] != "active" or len(stages) != 1:
        return result
    # The passing answer opened this card. Once a second-stage answer is graded its ID changes.
    if plan["task_id"] != completed[0]["result"]["card"]["task_id"]:
        return result
    accepted = next(e for e in plan["events"] if e["kind"] == "accept")
    original = accepted["schedule"]["sessions"][1]
    current = plan["schedule"]["sessions"][1]
    over = first["actual_minutes"] > first["planned_minutes"]
    activities = original["activities"][:1] if over else original["activities"]
    minutes = sum(a["minutes"] for a in activities)
    basis = f"1회차 예정 {first['planned_minutes']}분, 직접 기록 {first['actual_minutes']}분."
    if current["activities"] == activities:
        if over and len(original["activities"]) == 1:
            result["note"] = basis + " 둘째 회차에는 필수 활동만 있습니다."
        elif not over:
            result["note"] = basis + " 합의한 둘째 회차 분량을 유지합니다."
        return result
    extra = original["activities"][1]["activity"]
    reason = basis + (f" 둘째 회차에서 ‘{extra}’ 활동을 생략합니다." if over
                      else f" 둘째 회차에 ‘{extra}’ 활동을 다시 포함합니다.")
    result["proposal"] = {"from_minutes": current["minutes"], "minutes": minutes, "activities": activities,
                          "reason": reason, "report_revision": first["report_revision"]}
    return result


def change_pacing(plan, args):
    request = {"kind": args.command, "based_on": args.revision}
    if type(args.revision) is not int:
        raise ValueError("화면에 표시된 계획 버전이 필요합니다.")
    if args.command == "report-time":
        if type(args.stage) is not int or not 1 <= args.stage <= len(plan["schedule"]["sessions"]):
            raise ValueError("기록할 회차를 확인하세요.")
        if type(args.minutes) is not int or args.minutes < 1:
            raise ValueError("실제 소요 시간은 1분 이상의 정수로 입력하세요.")
        request.update(stage=args.stage, minutes=args.minutes)
    if any(all(e.get(k) == v for k, v in request.items()) for e in plan["events"]):
        return False
    if args.revision != plan["revision"]:
        raise ValueError("계획이 변경됐습니다. 새로고침해서 현재 기록을 확인하세요.")
    pacing = pacing_view(plan)
    revision = plan["revision"] + 1
    if args.command == "report-time":
        stage = next((s for s in pacing["stages"] if s["stage"] == args.stage), None)
        if stage is None:
            raise ValueError("통과한 회차만 시간을 기록할 수 있습니다.")
        if args.minutes == stage["actual_minutes"]:
            return False
        event = {**request, "completion": stage["completion"], "planned_minutes": stage["planned_minutes"]}
    else:
        proposal = pacing["proposal"]
        if not proposal:
            raise ValueError("현재 둘째 회차에 적용할 분량 제안이 없습니다.")
        schedule = deepcopy(plan["schedule"])
        second = schedule["sessions"][1]
        second.update(minutes=proposal["minutes"], activities=proposal["activities"])
        schedule["planned_minutes"] = sum(s["minutes"] for s in schedule["sessions"])
        accepted = next(e for e in plan["events"] if e["kind"] == "accept")
        schedule["basis"] = accepted["schedule"]["basis"] + " 이후 학습자가 둘째 회차 분량을 조정했습니다. " + proposal["reason"]
        card = {**plan["card"], "minutes": second["minutes"], "activities": second["activities"]}
        plan.update(schedule=schedule, card=card)
        event = {**request, "task_id": card["task_id"], "card": card, **proposal}
    plan["revision"] = revision
    plan["events"].append({**event, "revision": revision, "at": now()})
    return True

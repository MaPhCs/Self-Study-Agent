"""Learner-authored study entries and achievements supported by passed checkpoints."""

from datetime import date
import json

from .coach_checkins import korean_today
from .settings import identifier
from .sources import identity, now


ACTIVE_GOAL_LIMIT = 3


def saved_plans(state):
    for path in sorted((state / "learning-coach").glob("*/session.json")):
        yield json.loads(path.read_bytes())


def journal_rows(plan):
    latest = {e["entry"]: e for e in plan["events"] if e["kind"] == "study-log"}
    rows = [{"id": key, "version": e["version"], **e["values"]} for key, e in latest.items() if e["values"] is not None]
    return sorted(rows, key=lambda r: (r["day"], latest[r["id"]]["at"], r["id"]), reverse=True)


def journal_view(plan):
    rows = journal_rows(plan)
    return {"entries": rows, "minutes": sum(row["minutes"] for row in rows),
            "started": any(e["kind"] == "accept" for e in plan["events"]), "today": korean_today().isoformat()}


def write_entry(plan, args):
    key = identifier(args.entry)
    base = args.version
    if type(base) is not int or base < 0:
        raise ValueError("학습 로그 버전을 확인하세요.")
    values = None
    if args.command == "save-log":
        if type(args.stage) is not int or not 1 <= args.stage <= len(plan["schedule"]["sessions"]):
            raise ValueError("이 계획의 학습 단계를 선택하세요.")
        if type(args.minutes) is not int or not 1 <= args.minutes <= 1440:
            raise ValueError("실제로 공부한 시간을 1~1440분으로 입력하세요.")
        try:
            day = date.fromisoformat(args.day)
        except (TypeError, ValueError):
            raise ValueError("학습일을 날짜로 입력하세요.") from None
        if day > korean_today():
            raise ValueError("실제로 공부한 날짜는 오늘까지 입력할 수 있습니다.")
        if not isinstance(args.activity, str) or not 1 <= len(args.activity.strip()) <= 2000:
            raise ValueError("공부한 내용을 1~2000자로 적으세요.")
        if not isinstance(args.outcome, str) or len(args.outcome.strip()) > 2000:
            raise ValueError("결과물이나 관찰은 2000자 이내로 적으세요.")
        values = {"day": day.isoformat(), "minutes": args.minutes, "stage": args.stage,
                  "activity": args.activity.strip(), "outcome": args.outcome.strip()}
    prior = [e for e in plan["events"] if e["kind"] == "study-log" and e["entry"] == key]
    if any(e["version"] == base + 1 and e["values"] == values for e in prior):
        return False
    if not any(e["kind"] == "accept" for e in plan["events"]):
        raise ValueError("계획을 시작한 뒤 실제 학습 로그를 기록하세요.")
    if (prior and prior[-1]["values"] is None) or (not prior and values is None) or base != len(prior):
        raise ValueError("학습 로그가 변경되었거나 삭제되었습니다. 다시 불러오세요.")
    plan["events"].append({"kind": "study-log", "entry": key, "version": base + 1, "values": values, "at": now()})
    return True


def achievement_item(plan):
    if plan["status"] != "completed":
        return None
    passed = [e for e in plan["events"] if e["kind"] == "answer" and e.get("assessment")
              and e["result"]["action"] == "advance"]
    stages = len(plan["schedule"]["sessions"])
    final = plan.get("final")
    expected = "final" if final else "completed"
    if (not passed or len(passed) != stages or passed[-1]["result"].get("status") != expected
            or any(e["task_id"].split("-")[0] != str(stage) for stage, e in enumerate(passed, 1))):
        return None
    exam = None
    if final:
        rounds = final["rounds"]
        if not rounds or not rounds[-1]["attempts"]:
            return None
        exam = rounds[-1]["attempts"][-1]
        expected_criteria = [c["criterion"] for c in final["criteria"]]
        submissions = [row["answer"] for row in rounds[-1]["attempts"]]
        if (exam["result"] != "passed" or not expected_criteria
                or [c["criterion"] for c in exam["checks"]] != expected_criteria
                or not all(c["status"] == "met" and c["quote"].strip() and any(c["quote"] in a for a in submissions)
                           for c in exam["checks"])):
            return None
    goal = plan["goal"]
    # A legacy exploration plan uses the same generic goal for every subject.
    if plan.get("unit") == "question-exploration" and "design" not in plan:
        goal = plan["question"]
    label = f"{stages}단계 점검과 최종 테스트를 통과했다." if exam else f"{stages}단계 점검을 통과했다."
    return {"id": identity("whoami-achievement", plan["session"]), "category": "경험", "origin": "agent",
            "source": None, "status": "draft", "text": f"‘{goal[:450]}’ 목표의 {label}",
            "achievement": {"session": plan["session"], "goal": goal, "at": (exam or passed[-1])["at"],
                            **({"final_event": exam["event"]} if exam else {}),
                            "assessments": [e["id"] for e in passed]}}


def design_item(state, item):
    record = {k: item[k] for k in ("id", "category", "text")}
    if achievement := item.get("achievement"):
        session = identifier(achievement["session"])
        try:
            plan = json.loads((state / "learning-coach" / session / "session.json").read_bytes())
        except FileNotFoundError:
            return record
        rows = journal_rows(plan)
        if rows:
            outcome = next((r for r in rows if r["outcome"]), None)
            record["practice"] = {"session": session, "count": len(rows), "minutes": sum(r["minutes"] for r in rows),
                                  "outcome": {k: outcome[k] for k in ("id", "version", "day", "outcome")} if outcome else None}
    return record

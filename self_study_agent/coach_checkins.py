"""Process agreed study dates and retain one local check-in for an unanswered task."""

from datetime import date, datetime, timedelta, timezone
import json
import logging
from time import monotonic

from .__main__ import StateBusyError, state_lock
from .sources import atomic_write, encoded, now


KST = timezone(timedelta(hours=9))


def korean_today():
    return datetime.now(KST).date()


def issued_checkin(plan, task):
    return next((e for e in reversed(plan["events"]) if e["kind"] == "check-in"
                 and e["task_id"] == task and e["result"]["card"]), None)


def pending_checkin(plan, day):
    if plan["status"] != "active":
        return None
    card = plan["card"]
    task = card["task_id"]
    issued = issued_checkin(plan, task)
    if not issued or date.fromisoformat(issued["day"]) > day:
        return None
    if any(e["kind"] == "dismiss-check-in" and e["task_id"] == task for e in plan["events"]):
        return None
    return {"session": plan["session"], "task_id": task, "revision": issued["revision"],
            "stage": card["stage"], "scheduled_date": card["date"], "minutes": card["minutes"],
            "issued_on": issued["day"], "topic": plan["question"], "prompt": issued["result"]["card"]["question"],
            "reason": issued["result"]["reason"]}


def checkin_inbox(state, day):
    notices = []
    unavailable = 0
    for path in (state / "learning-coach").glob("*/session.json"):
        try:
            notice = pending_checkin(json.loads(path.read_bytes()), day)
        except (ValueError, KeyError, TypeError, OSError):
            unavailable += 1
            continue
        if notice:
            notices.append(notice)
    return {"notices": sorted(notices, key=lambda n: (n["scheduled_date"], n["session"])),
            "unavailable": unavailable}


def checkin_decision(plan, day):
    if plan["status"] != "active":
        reason = "진행 중인 계획이 없습니다."
    elif day < date.fromisoformat(plan["card"]["date"]):
        reason = "아직 합의한 학습일 전입니다."
    elif issued_checkin(plan, plan["task_id"]):
        reason = "이 과제는 이미 확인을 요청했고 새 답안이 없습니다."
    else:
        latest = next((e for e in reversed(plan["events"]) if "assessment" in e), None)
        if latest and datetime.fromisoformat(latest["at"]).astimezone(KST).date() >= day:
            reason = "이날 이미 답안을 점검하고 다음 행동을 안내했습니다."
        else:
            return {"action": "check-in", "reason": "합의한 학습일이 되었고 현재 과제에 제출된 답안이 없습니다.",
                    "card": {"task_id": plan["task_id"], "question": "예정한 연습을 해 보셨나요? 현재 과제의 답을 남겨 주세요."}}
    return {"action": "silent", "reason": reason, "card": None}


def check_in(plan, day, trigger="manual"):
    result = checkin_decision(plan, day)
    task = plan["task_id"]
    # Explicit CLI replays retain their silence decisions. Clock polls write only a new card.
    if (result["card"] or trigger == "manual") and not any(
            e["kind"] == "check-in" and e["task_id"] == task and e["day"] == day.isoformat()
            and e["result"] == result for e in plan["events"]):
        plan["events"].append({"kind": "check-in", "at": now(), "day": day.isoformat(), "task_id": task,
                               "revision": plan["revision"], "trigger": trigger, "result": result})
    return result


def dismiss_checkin(plan, task, day):
    if any(e["kind"] == "dismiss-check-in" and e["task_id"] == task for e in plan["events"]):
        return False
    notice = pending_checkin(plan, day)
    if not notice or notice["task_id"] != task:
        raise ValueError("현재 과제에 닫을 수 있는 점검이 없습니다.")
    plan["events"].append({"kind": "dismiss-check-in", "task_id": task, "at": now(), "revision": plan["revision"]})
    return True


def run_due(state, day, trigger="calendar-tick"):
    rows = []
    for path in sorted((state / "learning-coach").glob("*/session.json")):
        try:
            plan = json.loads(path.read_bytes())
            result = checkin_decision(plan, day)
            if result["card"]:
                # A submission or another clock may have won the race after the initial read.
                with state_lock(path.parent):
                    plan = json.loads(path.read_bytes())
                    result = check_in(plan, day, trigger)
                    if result["card"]:
                        atomic_write(path, encoded(plan))
        except StateBusyError:
            result = {"action": "busy", "reason": "학습 기록 변경 중입니다. 다음 점검 때 다시 확인합니다.", "card": None}
        except (ValueError, KeyError, TypeError, OSError):
            result = {"action": "error", "reason": "이 세션의 학습 기록을 확인할 수 없습니다.", "card": None}
        rows.append({"session": path.parent.name, **result})
    return {"day": day.isoformat(), "created": sum(r["action"] == "check-in" for r in rows), "sessions": rows}


class CheckinClock:
    def __init__(self, state, *, today=korean_today, interval=30, feedback=None):
        self.state = state
        self.today = today
        self.feedback = feedback
        self.interval = interval
        self.next_tick = 0

    def poll(self):
        tick = monotonic()
        if tick < self.next_tick:
            return
        self.next_tick = tick + self.interval
        day = self.today()
        result = run_due(self.state, day, "server-clock")
        if self.feedback:
            self.feedback.tick(day)
        for row in result["sessions"]:
            if row["action"] == "error":
                logging.warning("학습 일정 점검 실패 (%s)", row["session"])

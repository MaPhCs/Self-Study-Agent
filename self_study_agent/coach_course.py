"""Design a goal with the learner and distribute its checkpoints over available days."""

from datetime import date

from .coach_checkins import korean_today
from .coach_journal import design_item
from .coach_profile import profile_view, versions


LEVELS = {"기초": 2, "응용": 3, "심화": 4}


def planning_context(state):
    profile = profile_view(versions(state))
    return {"today": korean_today().isoformat(), "profile_revision": profile["revision"],
            "items": [design_item(state, item) for item in profile["items"]
                      if item["status"] == "confirmed"]}


def availability(values):
    start = values.get("start_date")
    if not isinstance(start, str):
        raise ValueError("계획 기준일을 입력하세요.")
    start = date.fromisoformat(start)
    minutes, days = values.get("daily_minutes"), values.get("weekdays")
    if type(minutes) is not int or not 1 <= minutes <= 1440:
        raise ValueError("학습일마다 확보할 수 있는 시간을 1~1440분으로 입력하세요.")
    if (not isinstance(days, list) or not days or any(type(d) is not int or not 0 <= d <= 6 for d in days)
            or len(set(days)) != len(days)):
        raise ValueError("공부할 요일을 하나 이상 선택하세요.")
    return {"start_date": start.isoformat(), "weekdays": sorted(days), "daily_minutes": minutes}


def course_schedule(stages, calendar):
    # Each stage is independently assessed. Reserve at most one stage per study day.
    cursor = date.fromisoformat(calendar["start_date"]).toordinal()
    sessions = []
    for stage in stages:
        remaining = stage["minutes"]
        dates = []
        while remaining:
            if cursor > date.max.toordinal():
                raise ValueError("해당 기준일로는 계획의 마지막 날짜를 계산할 수 없습니다.")
            day = date.fromordinal(cursor)
            cursor += 1
            if day.weekday() not in calendar["weekdays"]:
                continue
            portion = min(remaining, calendar["daily_minutes"])
            dates.append({"date": day.isoformat(), "minutes": portion})
            remaining -= portion
        sessions.append({**stage, "date": dates[-1]["date"], "study_days": dates,
                         "activities": [{"activity": stage["method"], "minutes": stage["minutes"]}]})
    first, last = sessions[0]["study_days"][0]["date"], sessions[-1]["date"]
    total = sum(s["minutes"] for s in sessions)
    count = sum(len(s["study_days"]) for s in sessions)
    return {"sessions": sessions, "planned_minutes": total, "study_day_count": count,
            "days": (date.fromisoformat(last) - date.fromisoformat(first)).days + 1,
            "basis": f"코치가 추정한 단계별 활동 시간 합계 {total}분을 학습일당 확보한 {calendar['daily_minutes']}분 이내로 나눴습니다. "
                     f"선택한 요일에 하루 한 단계씩 배치하여 {first}부터 {last}까지 실제 학습일은 {count}일입니다."}


def design_reason(design):
    titles = " → ".join(s["title"] for s in design["stages"])
    text = f"선택한 {design['difficulty']} 난이도에 따라 {titles} 순서로 진행합니다."
    if starting := design["answers"]["starting_point"]:
        text += f" 출발점은 직접 입력한 ‘{starting}’입니다."
    return text


def design_course(state, plan, profile, values, designer):
    if not isinstance(values, dict):
        raise ValueError("목표와 학습 조건을 확인하세요.")
    calendar = availability(values)
    difficulty = values.get("difficulty")
    if not isinstance(difficulty, str) or difficulty not in LEVELS:
        raise ValueError("목표 난이도를 선택하세요.")
    answers = {}
    for key in ("outcome", "success", "starting_point"):
        text = values.get(key, "")
        if not isinstance(text, str) or len(text.strip()) > 500 or (key != "starting_point" and not text.strip()):
            raise ValueError("원하는 결과물과 성공 기준을 각각 1~500자로 입력하세요.")
        answers[key] = text.strip()
    ids = values.get("profile_items")
    approved = {i["id"]: i for i in profile["items"] if i["status"] == "confirmed"}
    if (not isinstance(ids, list) or any(not isinstance(i, str) or i not in approved for i in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError("현재 WhoAmI에 포함된 항목만 선택하세요.")
    anchor = plan["source"].get("profile_item")
    if anchor and anchor not in ids:
        raise ValueError("추천 근거로 고른 WhoAmI 항목을 포함하세요.")
    items = [design_item(state, approved[i]) for i in ids]
    context = {"question": plan["question"], "source_text": plan["source"]["quote"],
               "suggested_goal": plan["goal"], "answers": answers, "difficulty": difficulty,
               "stage_count": LEVELS[difficulty], "calendar": calendar,
               "whoami": [{k: i[k] for k in ("category", "text", "practice") if k in i} for i in items]}
    result = designer(context)
    stages = result["stages"]
    if len(stages) != LEVELS[difficulty]:
        raise ValueError("설계한 단계 수가 선택한 난이도와 다릅니다. 다시 설계해 주세요.")
    if any(type(s["minutes"]) is not int or not 1 <= s["minutes"] <= 240 or not s["rubric"]
           or len(set(s["rubric"])) != len(s["rubric"]) for s in stages):
        raise ValueError("단계별 예상 시간이나 점검 기준을 확인하지 못했습니다.")
    # Keep the learner's exact acceptance condition in the last assessed checkpoint.
    if answers["success"] not in stages[-1]["rubric"]:
        stages[-1]["rubric"].append(answers["success"])
    plan.update(goal=result["goal"], schedule=course_schedule(stages, calendar),
                design={"answers": answers, "difficulty": difficulty, "calendar": calendar,
                        "profile_revision": profile["revision"], "profile_items": items,
                        "stages": stages,
                        "model": result["model"], "tools": result["tools"]})

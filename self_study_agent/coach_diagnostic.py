"""Ground an optional draft-plan recommendation in one short learner response."""

from copy import deepcopy
from dataclasses import dataclass

from .coach_units import ORDERS, UNITS
from .settings import identifier
from .sources import now


@dataclass(frozen=True)
class Probe:
    prompt: str
    rubric: tuple[str, str]
    reference: str
    application: str

    def exercise(self):
        return {"prompt": self.prompt, "rubric": list(self.rubric)}


PROBES = {
    "orders": Probe(
        "A점은 4건에 총 12개, B점은 2건에 총 10개를 팔았습니다. 주문당 판매량은 각각 몇 개이고, 왜 그렇게 나누나요?",
        ("두 매장의 주문당 수량을 각각 구한다.", "매장별 주문 건수를 분모로 쓰는 이유를 설명한다."),
        "A는 3개, B는 5개다. 각 매장의 총수량을 그 매장의 주문 건수로 나눠 한 건당 수량을 비교한다.",
        "표에는 주문 한 건마다 판매된 수량이 있습니다. 두 매장의 평균과 분모를 적고 어느 매장이 높은지 설명해 보세요."),
    "chart-choice": Probe(
        "세 음료의 판매 잔수를 비교하려 합니다. 어떤 차트를 쓰고 음료 이름과 잔수를 각각 어디에 표시할까요?",
        ("항목별 수량을 비교할 수 있는 차트를 고른다.", "이름과 수량을 차트의 서로 다른 요소에 대응시킨다."),
        "예를 들어 막대차트에서 이름은 범주 축, 수량은 공통 눈금 위의 막대 길이로 나타낸다.",
        "세 공원의 하루 방문자가 22명, 35명, 28명입니다. 차트와 필드 배치를 정하고, 차이를 어떻게 읽을지 설명해 보세요."),
    "english-word-order": Probe(
        "‘나는 음악을 좋아한다’를 영어로 쓰고, 그 영어 문장에서 동사와 목적어를 짚어 주세요.",
        ("원문의 의미에 맞는 주어·동사·목적어 순서의 영어 문장을 쓴다.", "자기가 쓴 문장의 동사와 목적어를 바르게 짚는다."),
        "예를 들어 I like music.에서 like는 동사, music은 목적어다. 동의 표현도 인정한다.",
        "‘그들은 영화를 본다’를 영어로 옮기고 세 성분을 짚으세요. 두 언어에서 동사와 목적어의 위치는 어떻게 다른가요?"),
    "stock-price-data": Probe(
        "월·화·수가 모두 거래일입니다. 한 종목의 종가 기록이 ‘수 52, 월 50, 수 52’라면 어떤 행이 중복이고 어떤 값이 빠졌나요?",
        ("날짜와 가격이 모두 같은 중복 행을 식별한다.", "가격이 확인되지 않은 거래일을 짚는다."),
        "수요일 52가 중복이고 화요일 종가는 누락이다.",
        "월·화·수·목이 연속 거래일입니다. 한 종목의 기록 ‘목 88, 화 80, 월 78, 화 80’을 정리하고 중복·누락 처리와 구할 수 없는 일간 수익률을 설명해 보세요."),
    "stock-price-returns": Probe(
        "배당·분할·수수료 없이 가상 주가가 80원에서 100원이 됐습니다. 가격 수익률은 몇 %이고 무엇을 기준 가격으로 삼았나요?",
        ("한 구간의 가격 수익률을 방향과 크기에 맞게 구한다.", "변화액을 나눌 기준 가격을 바르게 짚는다."),
        "가격이 25% 상승했다. 변화액 20원을 시작 가격 80원으로 나눈다.",
        "배당·분할·수수료가 없는 연속 세 종가가 50원, 60원, 54원입니다. 두 일별 수익률과 전체 수익률을 구하고 일별 퍼센트의 단순 합과 다른 이유를 설명해 보세요."),
    "question-exploration": Probe(
        "원래 질문을 공부한 뒤 손에 남길 결과물 하나와, 그 결과물에서 확인할 점 하나를 적어 주세요.",
        ("질문과 관련된 구체적인 결과물을 제시한다.", "그 결과물을 통해 관찰할 수 있는 확인 기준을 제시한다."),
        "학습자의 주제 지식은 평가하지 않는다. 결과물과 그것을 확인할 방법이 구체적으로 연결되는지만 평가한다.",
        "원래 질문을 알아볼 첫 시도를 설계하세요. 관심 대상과 남길 결과물을 정하고, 달성 여부를 눈으로 확인할 방법을 설명해 보세요."),
}

ROUTES = {
    "independent": ("두 기준 모두 답안에서 확인해 새 예제의 독립 적용을 제안합니다.", 10),
    "guided": ("답안에서 어긋난 기준을 확인해 첫 문제에 풀이 도움말을 붙입니다.", 20),
    "focus": ("일부 기준이 확인돼 빠진 기준부터 연습하도록 제안합니다.", 15),
    "baseline": ("출발 수준을 판단할 근거가 충분하지 않아 원래 첫 과제와 시간을 유지합니다.", None),
}


def recommended_schedule(schedule, unit, diagnosis):
    route = diagnosis["route"]
    result = deepcopy(schedule)
    if route == "baseline":
        return result
    first, last = result["sessions"]
    available = first["minutes"]
    target = ROUTES[route][1]
    minutes = min(available, target)
    if route == "independent":
        first["prompt"] = PROBES[unit.key].application
        if unit == ORDERS:
            first["orders"] = {"A": [3, 3, 6], "B": [5, 5]}
        activities = [{"activity": "새 예제를 도움말 없이 풀고 선택 이유 설명하기", "minutes": minutes}]
    else:
        if route == "guided":
            hint = unit.review
        else:
            missing = [c["criterion"] for c in diagnosis["checks"] if c["status"] == "missing"]
            hint = "진단에서 확인하지 못한 기준을 먼저 살펴보세요. " + " ".join(missing)
        first["prompt"] += "\n\n" + hint
        support = min(5, minutes // 2)
        activities = [{"activity": hint, "minutes": support}] if support else []
        activities.append({"activity": unit.activity, "minutes": minutes - support})
    first.update(minutes=minutes, activities=activities)
    result.update(planned_minutes=minutes + last["minutes"],
                  basis=f"첫 회차는 이 연습에 배정한 {target}분과 가용 시간 {available}분 중 짧은 시간으로 제안합니다. "
                        f"둘째 회차는 합의한 {last['minutes']}분입니다.")
    return result


def diagnose(plan, args, grader):
    from .coach_assessment import rubric_evidence

    event_id = identifier(args.event)
    answer = args.text.strip() if isinstance(args.text, str) else ""
    if not 0 < len(answer) <= 8000:
        raise ValueError("진단 답안을 1~8000자로 입력하세요.")
    for event in plan["events"]:
        if event["kind"] == "diagnose" and event["event_id"] == event_id:
            if event["diagnosis"]["answer"] == answer and event["input_revision"] == args.revision:
                return False
            raise ValueError("다른 진단에 사용한 이벤트 ID입니다.")
    if plan["status"] != "draft" or args.revision != plan["revision"]:
        raise ValueError("현재 초안의 버전을 확인한 뒤 진단을 제출하세요.")
    unit = UNITS[plan.get("unit", ORDERS.key)]
    probe = PROBES[unit.key]
    exercise = plan.get("diagnostic_exercise", probe.exercise())
    context = {"unit": unit.key, "phase": "diagnostic", "source": plan["source"], "goal": plan["goal"],
               "revision": args.revision, "exercise": exercise, "task": {"question": exercise["prompt"]},
               "reference": plan.get("diagnostic_reference", probe.reference), "answer": answer, "previous_answers": []}
    assessment = grader(context)
    checks = rubric_evidence(assessment, context)
    statuses = {c["status"] for c in checks}
    if "unverified" in statuses:
        route = "baseline"
    elif "contradicted" in statuses:
        route = "guided"
    elif statuses == {"met"}:
        route = "independent"
    elif "met" in statuses:
        route = "focus"
    else:
        route = "baseline"
    diagnosis = {"event": event_id, "exercise": exercise, "answer": answer, "checks": checks,
                 "route": route, "reason": ROUTES[route][0], "model": assessment["model"], "tools": assessment["tools"]}
    suggested = recommended_schedule(plan["schedule"], unit, diagnosis)
    plan.update(diagnosis=diagnosis, suggested_schedule=suggested, revision=args.revision + 1)
    plan["events"].append({"kind": "diagnose", "at": now(), "event_id": event_id, "input_revision": args.revision,
                           "revision": plan["revision"], "diagnosis": diagnosis, "suggested_schedule": suggested})
    return True

"""Replay two synthetic learner journeys from a ChatGPT export with the local Qwen coach."""

import argparse
import json
from pathlib import Path
from tempfile import mkdtemp

from self_study_agent.coach_backend import selected
from self_study_agent.coach_checkins import korean_today
from self_study_agent.coach_direction_view import rdf_directory
from self_study_agent.coach_profile import review_profile, update_profile
from self_study_agent.coach_review import attempts, read
from self_study_agent.examples.personal_ontology.rehearse import cli, export_fixture
from self_study_agent.graph_runtime import ROOT
from self_study_agent.learning_coach import grade_local, local_judgment, run_coach
from self_study_agent.settings import Config

ROUTES = ("recommended", "direct")
DIRECT_QUESTION = "영어 문장의 주어·동사·목적어 순서를 직접 설명하는 카드를 어떻게 만들까?"


def command(state, session, name, **fields):
    return run_coach(
        argparse.Namespace(command=name, session=session, state=state, **fields),
        grader=lambda context: grade_local(state, context),
    )


def learner_answer(state, question, criteria, earlier=()):
    # This actor sees exactly the exercise and feedback available to the synthetic learner.
    async def respond(model, material):
        result = await model.ainvoke(
            [
                (
                    "system",
                    (
                        "합성 시연의 학습자입니다. 제시된 자료와 모든 기준을 사용해 요청한 결과물 자체를 제출하세요. "
                        "간결하고 정확한 한국어로 답하고 요청한 영어 문장이나 표도 작성하세요. "
                        "도표를 요구하면 실제 텍스트 차트를 축·수치·범례와 함께 그리세요. 평가나 채점은 하지 마세요."
                    ),
                ),
                ("user", json.dumps(material, ensure_ascii=False)),
            ]
        )
        return result.text.strip()

    return local_judgment(
        state, respond, {"question": question, "criteria": criteria, "previous": list(earlier)}
    )


def capture_profile(state, edition):
    from self_study_agent.coach_profile_agent import draft_profile

    draft = update_profile(
        state,
        edition,
        {"action": "generate", "revision": 0},
        lambda pool: local_judgment(state, draft_profile, pool),
    )
    categories = {
        "public-visual-chart": ("학습 목표", "Tableau로 항목별 수량을 비교하는 차트를 설계하고 싶다."),
        "public-english-order": ("어려움", "영어 문장에서 주어·동사·목적어의 순서가 헷갈린다."),
    }
    # Match the model's cited learner sentence, keeping its archive pointer when editing.
    entries = []
    for item in draft["items"]:
        source = item["source"]["context"]
        cid = (
            "public-visual-chart"
            if "Tableau" in source
            else "public-english-order"
            if "영어 어순" in source
            else None
        )
        if not cid:
            raise ValueError("합성 대화에서 예상한 발언과 프로필 출처가 다릅니다.")
        category, text = categories.pop(cid)
        entries.append({"id": item["id"], "included": True, "category": category, "text": text})
    if categories:
        raise ValueError("두 대화 모두에서 출처가 있는 WhoAmI 초안이 필요합니다.")
    return update_profile(
        state, edition, {"action": "finalize", "revision": draft["revision"], "entries": entries}
    )


def create_plan(state, route, profile):
    chart = route == "recommended"
    unit = "chart-choice" if chart else "english-word-order"
    item = next(i for i in profile["items"] if ("Tableau" if chart else "영어") in i["text"])
    options = {"profile_item": item["id"]} if chart else {"question": DIRECT_QUESTION}
    day = korean_today().isoformat()
    return command(
        state,
        route,
        "plan",
        source=None,
        chosen_unit=unit,
        profile_revision=profile["revision"],
        design={
            "outcome": "항목·수량을 직접 표시한 가로 막대그래프 한 장"
            if chart
            else "한국어와 영어 어순을 비교하는 예문 카드",
            "success": "항목 이름, 수량, 공통 눈금을 표시하고 어떤 항목이 얼마나 큰지 설명한다."
            if chart
            else "영어 문장의 주어·동사·목적어를 표시하고 한국어와의 어순 차이를 설명한다.",
            "starting_point": "항목별 수량 표를 읽을 수 있다."
            if chart
            else "간단한 영어 단어를 읽을 수 있다.",
            "difficulty": "기초",
            "start_date": day,
            "weekdays": [0, 1, 2, 3, 4],
            "daily_minutes": 15,
            "profile_items": [item["id"]],
        },
        **options,
    )


def run_route(state, route, profile):
    def act(name, **fields):
        return command(state, route, name, **fields)

    draft = create_plan(state, route, profile)
    plan = act("accept", revision=draft["revision"])
    for attempt in range(1, 12):
        if plan["status"] != "active":
            break
        card = plan["card"]
        text = learner_answer(
            state,
            card["question"],
            card["rubric"],
            [
                a["answer"]
                for a in attempts(read(state / "learning-coach" / route / "session.json"))
                if a["exercise"]["stage"] == card["stage"]
            ],
        )
        act("answer", event=f"stage-{attempt}", task=card["task_id"], text=text)
        plan = act("show")
    if plan["status"] != "final":
        raise RuntimeError(f"{route} 단계 점검을 통과하지 못했습니다.")
    act(
        "save-log",
        entry="synthetic-log",
        version=0,
        day=korean_today().isoformat(),
        stage=1,
        minutes=12,
        activity="시연용 학습 기록 · 첫 단계의 결과물과 기준을 대조했다.",
        outcome="차트 비교 연습지" if route == "recommended" else "영어 어순 카드",
    )
    for _ in range(20):
        final = plan["final"]
        phase, version = final["phase"], final["version"]
        fields = {"event": f"final-{version + 1}", "version": version}
        case = final["rounds"][-1] if final["rounds"] else None
        if phase == "closed":
            return
        if phase == "ready":
            plan = act("open-final", **fields)
        elif phase in ("testing", "clarify", "review"):
            if phase != "testing" and case["number"] == 1:
                choice = "practice" if route == "recommended" else "direction"
                plan = act("final-choice", choice=choice, **fields)
            else:
                if case["number"] == 1:
                    answer = (
                        "항목 이름과 수량을 전부 생략하고 도형을 아무 위치에 두었다. 공통 눈금은 필요 없다."
                        if route == "recommended"
                        else "아직 이 문장의 순서를 설명하지 못했습니다."
                    )
                elif phase == "review":
                    raise RuntimeError("재시험 답안에서 보완이 필요합니다. 재생 기록을 확인하세요.")
                else:
                    answer = learner_answer(
                        state,
                        case["material"] + "\n" + case["prompt"],
                        [c["criterion"] for c in final["criteria"]],
                        [a["answer"] for a in case["attempts"]],
                    )
                plan = act("final-answer", text=answer, **fields)
        elif phase == "practice":
            practice = case["practice"][-1]
            exercise = plan["schedule"]["sessions"][practice["stage"] - 1]
            answer = learner_answer(
                state, exercise["prompt"], practice["criteria"], [a["answer"] for a in practice["attempts"]]
            )
            plan = act("final-answer", text=answer, **fields)
        elif phase == "passed":
            if route != "recommended" or len(final["rounds"]) < 2:
                raise RuntimeError("기대했던 합성 학습 분기와 실제 판정이 다릅니다.")
            plan = act("final-choice", choice="finish", **fields)
        else:
            raise ValueError(phase)
    raise RuntimeError("최종 선택에 도달하지 못했습니다.")


def rehearse(work):
    threads = json.loads(Path(__file__).with_name("direction_history.json").read_bytes())
    archive = work / "public.zip"
    export_fixture(threads[-1], archive, threads[:-1])
    state = work / "graph"
    settings = work / "server.toml"
    settings.write_text('device_id="public-journey"\nstate_dir="."\n')
    with selected().runtime(Config.read(settings)):
        (work / "extraction.jsonl").write_text(
            cli("self_study_agent.web_export_graph", archive, "--state", state)
        )
        cli("self_study_agent", "--config", state / "graph.toml", "rdf-export")
        edition = rdf_directory(state).name
        profile = capture_profile(state, edition)
        for route in ROUTES:
            print(route, flush=True)
            run_route(state, route, profile)
        current = review_profile(state)
        (claim,) = current["pending_achievements"]
        if claim["achievement"]["session"] != "recommended":
            raise ValueError("완료 경로의 달성 경험을 확인하지 못했습니다.")
        update_profile(
            state,
            edition,
            {
                "action": "finalize",
                "revision": current["revision"],
                "entries": [{"id": i["id"], "included": True} for i in [*current["items"], claim]],
            },
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--output-parent", type=Path, default=ROOT / "data")
    group.add_argument("--verify", type=Path, help="저장한 ZIP·판본·세션으로 검증과 시연 화면만 다시 생성")
    parser.add_argument("--snapshots", action="store_true", help="검증한 화면을 단계별 PNG·JSON으로 저장")
    args = parser.parse_args()
    if not args.verify:
        args.output_parent.mkdir(parents=True, exist_ok=True)
    work = (
        args.verify.resolve()
        if args.verify
        else Path(mkdtemp(prefix="coach-journey-", dir=args.output_parent)).resolve()
    )
    print(work, flush=True)
    if not args.verify:
        rehearse(work)
    from self_study_agent.coach_journey import build_report

    print(build_report(work, snapshots=args.snapshots), flush=True)
    if args.snapshots:
        from .capture_journey import capture

        print(capture(work), flush=True)


if __name__ == "__main__":
    main()

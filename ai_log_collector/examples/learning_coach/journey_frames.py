"""Build human-readable snapshots from the verified synthetic learner records."""

RESULT = {"passed": "통과", "review": "보완 필요", "clarify": "추가 근거 필요"}
CHECK = {"met": "충족", "missing": "근거 부족", "unverified": "인용 미확인", "contradicted": "오류"}


def entry(label, text, uri=None):
    return {"label": label, "text": text, **({"uri": uri} if uri else {})}


def journey_frames(report, knowledge):
    nodes = knowledge["nodes"]
    titles = {n["id"]: n["label"] for n in nodes if n["kind"] == "conversation"}
    thread_for = {
        e["source"]: titles[e["target"]] for e in knowledge["edges"] if e["predicate"] == "in_conversation"
    }
    frames = []

    def add(title, section, items, **extra):
        number = len(frames) + 1
        frames.append(
            {
                "number": number,
                "title": title,
                "section": section,
                "stem": f"{number:02d}_" + title.replace(" ", "_"),
                "records": items,
                **extra,
            }
        )

    rec, direct = report["routes"]
    both = [r["source"] for r in (rec, direct)]
    add(
        "ChatGPT 원문에서 학습 요청을 확인한다",
        "대화 수집",
        [
            entry(s["thread"] + " · 사용자 발언", s["message"] + "\n" + s["pointer"], s["message_uri"])
            for s in both
        ]
        + [
            entry(thread_for[n["id"]] + " · ChatGPT 발언", n["preview"])
            for n in nodes
            if n.get("role") == "assistant"
        ],
    )
    add(
        "지식그래프에서 추출 기록을 원문까지 따라간다",
        "지식그래프",
        [entry(s["thread"] + " · 원문 인용", s["quote"], s["span"]) for s in both],
        chains=[
            [
                entry("추출 기록", s["statement"], s["statement_uri"]),
                entry("근거 구간", s["quote"], s["span"]),
                entry("사용자 원문", s["message"], s["message_uri"]),
                entry("대화", s["thread"], s["conversation_uri"]),
            ]
            for s in both
        ],
    )
    add(
        "WhoAmI 초안과 학습자가 확인한 문장을 대조한다",
        "WhoAmI",
        [
            entry(
                s["thread"],
                f"초안 {s['draft_revision']}판 · {s['draft_text']}\n포함 {r['profile_revision']}판 · {s['profile_text']}\n근거 · {s['quote']}",
                s["profile_uri"],
            )
            for r, s in zip((rec, direct), both)
        ],
    )

    def plan_and_logs(r, section):
        add(
            section + "의 학습 계획과 성공 기준을 확인한다",
            section,
            [
                entry("학습 목표", r["goal"], r["plan_uri"]),
                entry("성공 기준", r["success"]),
                entry(
                    "일정 조건",
                    f"{r['difficulty']} · 학습일당 최소 {r['daily_minutes']}분 · WhoAmI {r['profile_revision']}판",
                ),
                *[
                    entry(f"{i}단계 · {s['title']}", f"{s['date']} 점검 · {s['minutes']}분")
                    for i, s in enumerate(r["stages"], 1)
                ],
            ],
        )
        add(
            section + "의 단계별 답안과 학습 로그를 확인한다",
            section,
            [
                *[entry(s["title"] + " · 통과 답안", s["answer"], s["uri"]) for s in r["stages"]],
                *[
                    entry(
                        f"합성 학습 로그 · {l['day']} · {l['minutes']}분",
                        l["activity"] + "\n" + l["outcome"],
                        f"{r['plan_uri']}/log/{l['id']}",
                    )
                    for l in r["logs"]
                ],
            ],
        )

    def result(r, case):
        row = case["attempts"][-1]

        def evidence(check):
            if not check["quote"]:
                return "확인된 답안 인용 없음"
            sources = [str(i) for i, a in enumerate(case["attempts"], 1) if check["quote"] in a["answer"]]
            return ", ".join(sources) + "번째 답안 인용 · " + check["quote"]

        return [
            entry("시험 자료", case["material"]),
            entry("제출 문제", case["prompt"]),
            entry(
                f"{len(case['attempts'])}번째 제출 답안",
                row["answer"],
                f"{r['plan_uri']}/final-answer/{row['event']}",
            ),
            entry(
                "판정 · " + RESULT[row["result"]],
                row["reason"],
                f"{r['plan_uri']}/final-review/{row['event']}",
            ),
            *[entry(CHECK[c["status"]] + " · " + c["criterion"], evidence(c)) for c in row["checks"]],
        ]

    add(
        "확인한 WhoAmI에서 추천 학습 목표를 선택한다",
        "추천 목표",
        [
            entry("추천에 사용한 문장", rec["chosen"], rec["source"]["profile_uri"]),
            entry("선택한 학습 질문", rec["question"], rec["plan_uri"]),
        ],
    )
    plan_and_logs(rec, "추천 목표")
    first, second = rec["rounds"]
    add("첫 최종 테스트에서 보완할 기준을 찾는다", "추천 목표", result(rec, first))
    repair = []
    for task in first["practice"]:
        row = task["attempts"][-1]
        repair.extend(
            [
                entry(f"{task['stage']}단계 보완 기준", "\n".join(task["criteria"])),
                entry("보완 답안", row["answer"]),
                entry(
                    "보완 판정 · " + RESULT[row["result"]],
                    row["reason"],
                    f"{rec['plan_uri']}/final-review/{row['event']}",
                ),
            ]
        )
    add(
        "미충족 기준을 선택해 해당 단계를 재학습한다",
        "추천 목표",
        [entry("학습자의 선택", "해당 단계 재학습", rec["decisions"][0]["uri"]), *repair],
    )
    if len(second["attempts"]) > 1:
        earlier = []
        for index, row in enumerate(second["attempts"][:-1], 1):
            earlier.append(
                entry(
                    f"재시험 {index}번째 답안",
                    row["answer"],
                    f"{rec['plan_uri']}/final-answer/{row['event']}",
                )
            )
            earlier.append(
                entry(
                    "판정 · " + RESULT[row["result"]],
                    row["reason"]
                    + "\n"
                    + "\n".join(
                        CHECK[c["status"]] + " · " + c["criterion"]
                        for c in row["checks"]
                        if c["status"] != "met"
                    ),
                    f"{rec['plan_uri']}/final-review/{row['event']}",
                )
            )
        add("재시험의 보충 답안과 남은 기준을 점검한다", "추천 목표", earlier)
    add(
        "새 자료로 재시험을 치르고 최종 검토를 마친다",
        "추천 목표",
        result(rec, second) + [entry("학습자의 선택", "검토 마침", rec["decisions"][-1]["uri"])],
    )
    add(
        "직접 입력한 질문으로 학습 방향을 정한다",
        "직접 질문",
        [
            entry("학습자가 입력한 질문", direct["chosen"], direct["plan_uri"]),
            entry(
                "설계에 선택한 WhoAmI 문장", direct["source"]["profile_text"], direct["source"]["profile_uri"]
            ),
        ],
    )
    plan_and_logs(direct, "직접 질문")
    add(
        "최종 답안의 근거 부족을 확인하고 다른 방향을 선택한다",
        "직접 질문",
        result(direct, direct["rounds"][0])
        + [entry("학습자의 선택", "다른 학습 방향", direct["decisions"][0]["uri"])],
    )
    add(
        "달성 경험을 WhoAmI에 포함하고 후속 추천을 확인한다",
        "WhoAmI 갱신",
        [
            entry(f"WhoAmI {rec['latest_profile']}판 · 포함한 경험", rec["claim"], rec["claim_uri"]),
            entry("이 경험으로 추천한 다음 질문", rec["next_goal"]),
            entry("달성의 근거", rec["goal"], rec["plan_uri"] + "/achievement"),
        ],
    )
    return frames

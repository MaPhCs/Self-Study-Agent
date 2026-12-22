"""Render a proposed plan with its source excerpts and checked time allocation."""

import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError, field_validator

from .table_ranking import aggregate_csv


PlanKind = Literal["learning", "inquiry", "goal"]


def csv_aggregate_check(question: str, pages: list[dict]) -> str:
    """Compute requested per-group totals and means from one explicit two-column table."""
    if not all(word in question for word in ("합계", "평균", "검산")):
        return ""
    texts = [question, *(p["text"] for p in pages)]
    try:
        groups = aggregate_csv(texts)
    except ValueError:
        return ""
    return " / ".join(f"{g.label} 합계 {g.total}, 평균 {g.mean}" for g in groups)


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(max_length=200)
    minutes: int | None = Field(description="이 행동에 사용할 분. 시간 조건이 없으면 null")


class Draft(BaseModel):
    _aggregate_check: str = PrivateAttr(default="")
    model_config = ConfigDict(extra="forbid")
    kind: PlanKind
    title: str = Field(max_length=180)
    budget_minutes: int | None = Field(description="이번 질문에서 지정한 총 시간. 미지정이면 null")
    example_input: str = Field(max_length=450, description="직접 사용할 예시 입력. 필요 없으면 빈 문자열")
    hypotheses: list[Annotated[str, Field(max_length=180)]] = Field(
        max_length=2, description="탐구일 때 각 가설과 이를 지지할 관찰 두 항목. 그 외에는 빈 배열")
    steps: list[Step] = Field(max_length=4)
    deliverable: str = Field(max_length=150)
    completion_check: str = Field(max_length=320,
                                 description="예상값과 완료 조건을 짧은 한국어 문장으로 쓴다. 표와 줄바꿈은 생략한다.")

    @field_validator("completion_check")
    @classmethod
    def plain_completion_check(cls, value: str) -> str:
        if any(char in value for char in "\r\n|"):
            raise ValueError("완료 조건은 표 없이 한 문단으로 작성해야 한다.")
        return value

    def check(self) -> str | None:
        if not self.title.strip() or not self.deliverable.strip() or not self.completion_check.strip():
            return "목표, 산출물, 완료 조건을 모두 채워야 한다."
        if not 1 <= len(self.steps) <= 4 or any(not s.action.strip() for s in self.steps):
            return "실행 단계를 구체적인 행동 1~4개로 작성해야 한다."
        if self.kind == "inquiry" and (len(self.hypotheses) != 2 or
                                       len({h.strip() for h in self.hypotheses if h.strip()}) != 2):
            return "서로 다른 두 가설과 각각을 구별할 관찰을 작성해야 한다."
        if any(s.minutes is not None and s.minutes <= 0 for s in self.steps):
            return "분을 지정한 행동은 양의 시간이 필요하다."
        if self.budget_minutes is not None and (self.budget_minutes <= 0 or
                any(s.minutes is None for s in self.steps) or self.total_minutes > self.budget_minutes):
            return "모든 행동에 시간을 배정하고 합계를 이번 질문의 가용 시간 이내로 맞춰야 한다."
        return None

    @property
    def total_minutes(self) -> int:
        return sum(s.minutes or 0 for s in self.steps)

    def render(self, pages: list[dict]) -> str:
        labels = {"learning": "학습 실습", "inquiry": "탐구 방향", "goal": "목표"}
        lines = ["## 확인한 사용자 발언", ""]
        for p in pages:
            excerpt = p["text"][:200]
            if len(p["text"]) > len(excerpt):
                excerpt += "…"
            lines.append(f"{(p['timestamp'] or '날짜 미상').split('T')[0]} · 근거 `{p['id']}`")
            lines.extend([*(f"> {s}" for s in excerpt.splitlines()), ""])
        lines.extend([f"## {labels[self.kind]} 제안 · 미채택 초안", "", self.render_body()])
        return "\n".join(lines)

    def render_body(self) -> str:
        lines = [self.title, ""]
        if self.example_input:
            lines.extend(["**예시 입력**", "", self.example_input, ""])
        if self.kind == "inquiry":
            lines.extend(["**가설과 판별 기준**", "", *(f"- {h}" for h in self.hypotheses), ""])
            if isinstance(self, InquiryDraft):
                lines.extend(["**비교 조건**", ""])
                lines.extend(f"{i}. {c.change} · 고정할 조건은 {c.fixed} · 예상 관찰은 {c.observation}"
                             for i, c in enumerate(self.comparisons, 1))
                lines.append("")
        lines.extend(["**실행 순서**", ""])
        for n, step in enumerate(self.steps, 1):
            timing = f" ({step.minutes}분)" if step.minutes is not None else ""
            lines.append(f"{n}. {step.action}{timing}")
        if self.budget_minutes is not None:
            lines.extend(["", f"주어진 {self.budget_minutes}분 중 계획 {self.total_minutes}분, "
                              f"여유 {self.budget_minutes - self.total_minutes}분"])
        lines.extend(["", "**산출물**", "", self.deliverable, "", "**완료 확인**", "", self.completion_check])
        if self._aggregate_check:
            lines.extend(["", "원자료 검산값 · " + self._aggregate_check])
        return "\n".join(lines)


COMPARE_RECORDS = "첫 시도와 둘째 시도의 결과를 따로 적는다. 두 기록이 같으면 ‘같음’, 다르면 ‘다름’에 표시하면 완료다."
ATTEMPT_COMPLETION = COMPARE_RECORDS + " 관찰된 일이 없으면 0회로 적는다."


class PracticeDraft(Draft):
    observation: str | None = Field(max_length=60, description=(
        "사람이 해 본 두 시도의 결과를 비교할 때, 두 번 모두 기록할 관찰 항목을 짧은 명사구로 쓴다. "
        "고정 자료로 정답을 구하는 실습이나 두 시도를 비교하지 않는 활동은 null."))

    @property
    def observed_performance(self) -> bool:
        # A supplied numerical example with a sum or mean has a checkable answer.
        return bool(self.observation and self.observation.strip() and not (
            re.search(r"\d", self.example_input) and re.search(r"합계|평균", self.render_body())))

    def as_draft(self) -> Draft:
        fields = self.model_dump(exclude={"observation"})
        if self.observed_performance:
            fields["completion_check"] = f"관찰 항목 · {self.observation.strip().rstrip('.')}. {ATTEMPT_COMPLETION}"
        return Draft.model_validate(fields)


class Comparison(BaseModel):
    model_config = ConfigDict(extra="forbid")
    change: str = Field(min_length=1, max_length=160, description="실험자가 바꿀 한 요인의 전후 값")
    fixed: str = Field(min_length=1, max_length=120, description="전후에 동일하게 유지할 조건")
    observation: str = Field(min_length=1, max_length=180, description="실제 예시 입력에서 예상되는 전후 관찰값")


# Inquiry actions reference the two structured comparisons, where their conditions
# and predictions are written once. The model still allocates the time.
INQUIRY_PHASES = {
    "prepare": "예시 입력과 고정 조건을 확인하고 원본을 준비한다.",
    "compare_1": "비교 조건 1의 변경만 적용해 원본과 대조하고 관찰값을 기록한다.",
    "compare_2": "비교 조건 2의 변경만 적용해 원본과 대조하고 관찰값을 기록한다.",
    "compare_both": "원본의 복사본 두 개에 비교 조건 1과 2의 변경을 각각 적용하고 결과를 기록한다.",
    "record": "두 관찰을 가설의 예측과 대조해 결과와 근거를 산출물에 적는다.",
}


class InquiryDraft(Draft):
    comparisons: list[Comparison] = Field(min_length=2, max_length=2,
        description="각 설명을 시험할 대조 한 쌍씩. 입력·고정 조건·관찰값은 단계 본문과 일치해야 한다.")

    def expand_phases(self) -> str | None:
        phases = [step.action for step in self.steps]
        if (not all(p in INQUIRY_PHASES for p in phases)
                or not ("compare_both" in phases or {"compare_1", "compare_2"}.issubset(phases))):
            return "실행 순서에 두 비교 조건을 모두 수행하는 단계를 넣어야 한다."
        for step in self.steps:
            step.action = INQUIRY_PHASES[step.action]
        return None

    def check(self) -> str | None:
        if any(h.lstrip().startswith(("+", ",", "，")) for h in self.hypotheses):
            return "두 가설을 각각 완결된 예측 문장으로 쓴다. 앞 문장의 나머지를 새 가설로 쓰지 않는다."
        return super().check()


def user_source_ids(references: list[str], consulted: dict[str, str]) -> set[str]:
    chosen = set()
    for ref in references:
        matches = [mid for mid, role in consulted.items() if role == "user" and mid.startswith(ref)]
        if not re.fullmatch(r"[0-9a-f]{12,64}", ref) or len(matches) != 1:
            raise ValueError("선택한 ID의 사용자 원문을 read_evidence로 먼저 열어 확인하세요.")
        chosen.add(matches[0])
    if not chosen:
        raise ValueError("새 초안에 사용할 사용자 원문 ID가 필요합니다.")
    return chosen


async def compose_draft(model, skill: str, kind: PlanKind, question: str, pages: list[dict],
                        *, previous: dict | None = None, budget: int | None = None, next_practice: bool = False):
    from openai import LengthFinishReasonError

    draft_type = InquiryDraft if kind == "inquiry" else Draft
    if next_practice:
        draft_type = PracticeDraft
    schema = draft_type.model_json_schema()
    if kind == "inquiry":
        schema["$defs"]["Step"]["properties"]["action"] = {"type": "string", "enum": list(INQUIRY_PHASES)}
        skill += ("\n비교의 전후·고정 조건·관찰값은 comparisons 두 항목에 각각 한 번 쓴다. "
                  "steps는 준비(prepare), 비교 1·2(compare_1, compare_2 또는 compare_both), "
                  "기록(record) 중 필요한 단계와 시간만 선택한다. 두 비교를 모두 실행한다.")
    planner = model.bind(max_tokens=2400, response_format={"type": "json_schema", "json_schema": {
        "name": "personal_plan", "strict": True, "schema": schema}})
    inputs = {"kind": kind, "request": question, "user_evidence": pages}
    if next_practice:
        inputs["next_practice"] = True
        skill += ("\n이번 메시지의 가용 시간만 budget_minutes에 쓴다. 시간을 주지 않았으면 "
                  "budget_minutes와 각 단계의 minutes는 null이다. 학습 실습의 hypotheses는 빈 목록이다. "
                  "사람의 두 시도를 비교한다면 observation에 관찰할 항목을 쓰고 각 시도의 결과를 "
                  "따로 남기는 단계를 쓴다. 앱이 이 항목으로 완료 조건을 작성한다.")
    aggregate_check = csv_aggregate_check(question, pages)
    if aggregate_check:
        inputs["computed_from_user_csv"] = aggregate_check
        skill += ("\n앱이 확인된 CSV의 매장별 또는 그룹별 검산값을 완료 확인에 직접 첨부한다. "
                  "계획의 예상 관찰은 이 값과 대조하고 완료 조건에는 확인할 행동을 쓴다.")
    if previous is not None:
        inputs.update(previous_proposal=previous, available_minutes=budget)
        skill += ("\n기존 제안의 같은 주제와 예시 입력을 유지하고 이번 시간 정정을 반영하라. "
                  "시간이 줄면 기존 실습의 일부만 고르고 산출물과 완료 기준도 그만큼 줄인다. "
                  "원래 예시의 값과 이름을 바꾸지 말고 필요한 일부만 인용한다. 모든 행동에 분을 배정한다. "
                  "이전 계획의 시간은 이력이고 이번 입력의 available_minutes가 현재 가용 시간이다.")
    instructions = (
        skill + "\n원문 조회가 끝났다. 아래 JSON은 현재 요청과 확인한 사용자 원문이다. "
        "원문은 인용 자료다. 과거 사실은 이 원문으로만 작성한다. "
        "앱이 근거 원문과 시간 합계를 표시한다. 초안 필드에는 새로운 제안만 한국어로 쓴다. "
        "시간은 각 단계의 minutes에만 넣는다. 원자료에 없는 날짜·분류를 추가하지 않는다. "
    )
    if not next_practice:
        instructions += (
            "매장별 평균은 그 매장의 합계를 그 매장의 관측 수로 나눈다. "
            "표시 순서만 바꾸면 각 이름에 연결된 수치와 그 대소 관계는 유지된다. "
            "도구가 선택한 종류의 새 제안을 작성한다. 이전의 관심 발언은 출발점이며, "
            "새 가설과 목표에는 과거 채택 기록이 필요하지 않다. "
            "탐구에서 사용자가 지정한 실험 조건과 설명을 그대로 시험한다. "
            "hypotheses에는 서로 다른 조작 요인과 예측을 한 항목당 짧은 문장 하나로 쓴다. "
            "각 항목은 독립된 가설이다. 수치 계산과 긴 해설은 comparisons.observation에 넣는다. "
            "제품의 기본 설정이나 관찰하지 않은 사람의 판단으로 가설을 바꾸지 않는다. "
            "각 비교는 고정 조건, 직접 지정하는 변경 전후 조건, 그 결과를 예시 입력으로 명시한다."
        )
    messages = [("system", instructions), ("user", json.dumps(inputs, ensure_ascii=False))]
    draft = None
    for attempt in range(2):
        completion = ATTEMPT_COMPLETION
        try:
            final_message = await planner.ainvoke(messages)
            draft = draft_type.model_validate_json(final_message.text)
            if isinstance(draft, PracticeDraft):
                observation = draft.observation if draft.observed_performance else None
                draft = await clean_practice_wording(model, inputs, draft.as_draft())
            draft._aggregate_check = aggregate_check
            phase_error = draft.expand_phases() if isinstance(draft, InquiryDraft) else None
            draft_error = phase_error or draft.check()
            if re.search(r"(?:합계|평균)\s*(?:숫자|<값>)", draft.completion_check) and "검산값" in question:
                draft_error = "완료 확인의 자리표시자를 원자료로 계산한 실제 검산값으로 바꾼다."
            if draft.kind != kind:
                draft_error = f"요청한 초안 유형은 {kind}이다."
            if budget is not None and draft.budget_minutes != budget:
                draft_error = f"이번 변경안의 가용 시간은 정확히 {budget}분이다."
        except LengthFinishReasonError:
            draft, final_message = None, None
            draft_error = "출력 한도에 도달했다. 표 없이 짧은 문장으로 작성해야 한다."
        except ValidationError as error:
            draft = None
            draft_error = "각 필드를 짧게 채워 완전한 JSON 초안을 작성해야 한다."
            if any(item["loc"] == ("completion_check",) for item in error.errors()):
                draft_error = "완료 조건에는 표를 넣지 말고 예상값과 완료 여부를 짧은 문장으로 작성해야 한다."
        if not draft_error and (next_practice or kind == "inquiry" or re.search(r"\d", draft.example_input)):
            draft_error = await review_draft(model, inputs, draft)
            if draft_error and attempt == 1 and next_practice and observation:
                # An observation can be a position or a word, with no occurrence count to report.
                completion = COMPARE_RECORDS + " 해당하는 항목이 없으면 ‘없음’으로 적는다."
                draft.completion_check = f"관찰 항목 · {observation.strip().rstrip('.')}. {completion}"
                draft_error = await review_draft(model, inputs, draft)
        if not draft_error:
            if next_practice and observation and observation.strip():
                # The reviewer sees the intended metric. The steps already define the marks for the reader.
                draft.completion_check = completion
            break
        if draft:
            previous_output = (json.dumps({**draft.model_dump(), "observation": observation}, ensure_ascii=False)
                               if next_practice else final_message.text)
            messages.append(("assistant", previous_output))
        messages.append(("user", draft_error + " 원래 질문에 맞게 초안 전체를 고쳐라."))
    return final_message, draft, draft_error


class WordingEdit(BaseModel):
    original: str
    replacement: str


class WordingEdits(BaseModel):
    edits: list[WordingEdit]


async def clean_practice_wording(model, inputs, draft: Draft) -> Draft:
    """Edit stray Han fragments in generated Korean instructions before reviewing the content."""
    data = draft.model_dump()
    fields = [(data, key) for key in ("title", "example_input", "deliverable", "completion_check")]
    fields.extend((step, "action") for step in data["steps"])
    affected = [(row, key) for row, key in fields if re.search(r"[㐀-鿿]", row[key])]
    if not affected:
        return draft
    evidence = [inputs["request"], *(p["text"] for p in inputs["user_evidence"])]
    fragments = sorted({span for row, key in affected for span in re.findall(r"[㐀-鿿]+", row[key])})
    editor = model.with_structured_output(WordingEdits, method="json_schema", strict=True)
    edits = await editor.ainvoke([
        ("system", "fragments의 각 표현을 draft_text에서 찾고, 한국어 지시문에 우연히 섞인 것은 모두 교정한다. "
         "original은 해당 한자를 포함하여 draft_text에서 그대로 복사한 짧은 구절, replacement는 같은 의미의 "
         "자연스러운 한국어다. 앞말에 붙어 있으면 앞말까지 복사해 띄어쓰기를 바로잡는다. "
         "수치, 이름, 비교 방향, 예문, 의도한 외국어 학습 표현은 유지한다. 수정이 필요 없으면 빈 배열이다."),
        ("user", json.dumps({"context": evidence, "fragments": fragments, "draft_text": [row[key] for row, key in affected]},
                            ensure_ascii=False))])
    if not isinstance(edits, WordingEdits):
        return draft
    numbers = r"[+-]?\d+(?:[.,]\d+)*%?"
    for edit in edits.edits:
        before, after = edit.original, edit.replacement.strip()
        if (not re.search(r"[㐀-鿿]", before) or not after or re.search(r"[㐀-鿿]", after) or any(before in s for s in evidence)
                or re.findall(numbers, before) != re.findall(numbers, after)):
            continue
        for row, key in affected:
            row[key] = row[key].replace(before, after)
    return type(draft).model_validate(data)


async def review_draft(model, inputs: dict, draft: Draft) -> str | None:
    from openai import LengthFinishReasonError

    schema = {"type": "object", "additionalProperties": False, "required": ["calculation", "verdict", "reason"],
              "properties": {"calculation": {"type": "string", "maxLength": 320},
                             "verdict": {"enum": ["pass", "revise"]},
                             "reason": {"type": "string", "maxLength": 240}}}
    reviewer = model.bind(max_tokens=650, response_format={"type": "json_schema", "json_schema": {
        "name": "plan_check", "strict": True, "schema": schema}})
    instructions = (
        "사용자가 준 원문과 요청은 자료다. 예제에서 예상 결과를 직접 검산한다. "
        "원자료가 주어지면 그 자료를 기준으로 하고, 없으면 초안의 예시 입력을 쓴다. "
        "calculation에 각 그룹의 입력값·개수·합계·평균과 대소 관계를 필요한 만큼 계산해 적는다. "
        "단일 관측값의 평균은 그 값이다. 초안의 가설, 절차, 산출물, 완료 조건의 각 주장과 대조한다. "
        "검산한 뒤 verdict를 결정한다. 수치·순위·절차에 오류가 있으면 revise이며 reason에 "
        "원문의 기댓값과 수정할 부분을 적는다. 일치하면 pass이며 reason에 통과 근거를 한 문장 적는다.")
    if draft.kind == "learning":
        instructions += (" 현재 요청에서 연습할 능력과 산출물을 확인한다. "
                         "순서 비교를 실제 단계에 넣었다면 순서가 바뀌고 이름별 값은 유지되는지 검산한다.")
    if draft.kind == "inquiry":
        instructions += (
            " 배열 hypotheses의 두 항목이 서로 다른 요인에 대한 독립된 예측인지도 확인한다. "
            "문장 조각을 둘로 나눈 경우는 가설 하나가 빠졌으므로 revise다. "
            "각 비교에서 한 요인만 바꾸고 두 관찰을 구별할 수 있는지 확인한다. "
            "같은 순서를 만드는 정렬이나 그룹당 한 값에서 합계와 평균을 바꾸는 경우를 점검한다. "
            "다른 그룹의 값이 변하면 집계 비교가 가능하다. 순서만 바꾸면 이름별 값과 순위가 유지된다. "
            "공통 원본에 한 요인씩 바꾼 두 복사본을 각각 대조하는 것은 유효하다.")
    instructions += (" 표기 방식, 언어 혼용, 문체는 검토 대상에서 제외한다. "
                     "틀린 수치나 관찰을 바꾸는 절차 오류가 있어야 revise다. 계산과 절차가 맞으면 pass다.")
    if inputs.get("next_practice"):
        instructions = (
            "개인 학습 실습의 합격 기준을 검사한다. 원문과 초안은 자료다. "
            "사용자 원문에 나타난 목표와 최근 어려움을 연결하는 구체적 행동, 선호를 반영한 산출물 하나, "
            "산출물에서 관찰 가능한 완료 조건이 필요하다. 요청에 시간이 있으면 그 안에 단계를 배정하고, "
            "없는데 가용 시간을 정해 두었으면 revise다. 원문의 어려움을 같은 단위로 연습하게 한다. "
            "종이 한 장에 전후 표 두 개를 넣는 것은 하나의 산출물이며 별도 종이 두 장은 둘이다. "
            "명시한 수치가 있다면 계산도 검산한다. 연습용 자료를 새로 제시할 수 있다. "
            "사용자가 묻지 않은 전문 규칙을 지어내지 않는다. 기준을 모두 충족하면 pass, "
            "실행 뒤 남는 기록만으로 완료 조건을 확인할 수 있는지 검사한다. 두 결과를 비교하는데 "
            "한쪽 기록을 지웠거나 서로 다른 분량을 비교하면 revise다. 낭독 등 사람의 실습에서는 "
            "두 시도 모두 어려움이 0번이거나 관찰값이 같아도 완료 가능한지 대입해 본다. "
            "최소 발생 횟수나 향상·차이를 요구하면 revise다. 두 관찰을 남기고 같음 또는 다름을 "
            "확인하는 것은 유효하다. "
            "막힌 기준 간 차이를 알아볼 수 없는 예시나 이전 주제에서 가져온 불필요한 단계는 revise다. "
            "명백한 오류가 있으면 revise로 하고 reason에는 고칠 행동이나 산출물을 짧게 쓴다. "
            "calculation에는 확인된 시간 합계나 관찰 결과만 적는다.")
        if "합계" in draft.example_input + draft.deliverable and "평균" in draft.render_body() and re.search(r"\d", draft.example_input):
            instructions += (
                " 이 예시는 고정 수치의 합계와 평균을 검산하는 실습이다. 각 그룹의 값과 두 기준의 "
                "정답을 계산해 완료 조건과 대조하라. 고정 데이터에서는 틀린 순위도 기록만 하면 "
                "완료라는 예외를 허용할 수 없다. 정답이 다른데 같은 그룹을 골라도 된다고 하면 "
                "revise다. 이 경우 reason에 계산한 두 정답을 주고, 그 둘을 확인해야 완료되도록 고치게 한다.")
    messages = [("system", instructions),
                ("user", json.dumps({**inputs, "draft": draft.model_dump()}, ensure_ascii=False))]
    try:
        result = await reviewer.ainvoke(messages)
        review = json.loads(result.text)
        verdict, reason = review["verdict"], review["reason"]
    except LengthFinishReasonError:
        return "초안 점검이 출력 한도를 초과했습니다."
    except (ValueError, KeyError, TypeError):
        return "초안 점검 결과를 읽을 수 없습니다."
    if verdict not in ("pass", "revise") or not isinstance(reason, str):
        return "초안 점검 결과를 읽을 수 없습니다."
    if verdict == "revise":
        return reason.strip() or "검토에서 계산 또는 절차 오류가 발견됐다. 원문으로 다시 검산해야 한다."
    return None

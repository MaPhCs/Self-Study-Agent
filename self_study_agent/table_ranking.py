"""Exact totals, means and first-place groups for explicit two-column user CSVs."""

import csv
from collections.abc import Iterable
from dataclasses import dataclass
from fractions import Fraction
from io import StringIO
import json
import re
from typing import Literal

from pydantic import BaseModel


CSV_START = re.compile(r"^ {0,3}```csv[ \t]*\r?$", re.I | re.M)
FENCE = re.compile(r"^ {0,3}```[ \t]*\r?$", re.M)
METRICS = {"sum": ("합계",), "mean": ("평균",), "both": ("합계", "평균")}


class RankingIntent(BaseModel):
    metric: Literal["sum", "mean", "both", "unrelated", "other"]
    leaders_only: bool


async def ranking_intent(model, question: str, excerpts: list[str]) -> RankingIntent:
    instruction = (
        "사용자가 표의 첫 열로 그룹을 묶어 둘째 열의 합계 또는 산술평균의 1위(최댓값)를 "
        "구해 달라는 경우에만 sum, mean, both 중 하나를 고르세요. 그룹별 동점도 포함합니다. "
        "특정 행 필터, 최솟값, 전체 순위 목록, 다른 산출물, 설명, 작성법, 계획, 인용, "
        "이미 계산한 결과를 회상하는 질문은 other입니다. 지시가 있는 질문과 근거 자료를 구별하세요. "
        "1위를 묻지만 확인한 자료가 요청한 대상과 명백하게 다르면 unrelated입니다. "
        "요청에서 1위와 값만, 한 문장 등 짧은 답을 명시한 경우에만 leaders_only=true입니다."
    )
    # Table cells are data. Only surrounding context is needed to identify the requested operation.
    prompt = {"question": re.sub(r'^```csv[^\n]*\n.*?^```[ \t]*$', '[CSV 표]', question,
                                 flags=re.I | re.M | re.S), "sources": excerpts}
    selector = model.with_structured_output(RankingIntent, method="json_schema", strict=True)
    return await selector.ainvoke([("system", instruction), ("user", json.dumps(prompt, ensure_ascii=False))])


@dataclass(frozen=True)
class GroupAggregate:
    label: str
    total: Fraction
    mean: Fraction


def aggregate_csv(texts: Iterable[str]) -> list[GroupAggregate]:
    """Read one distinct complete fenced table and reject partial or non-numeric data."""
    tables = set()
    for text in texts:
        start = 0
        while match := CSV_START.search(text, start):
            end = FENCE.search(text, match.end())
            if end is None or CSV_START.search(text, match.end(), end.start()):
                raise ValueError("CSV 표의 끝을 확인할 수 없습니다.")
            tables.add(text[match.end():end.start()].removeprefix("\n").replace("\r\n", "\n"))
            start = end.end()
    if len(tables) != 1:
        raise ValueError("서로 다른 CSV 표가 여러 개입니다. 사용할 표를 지정해 주세요." if tables
                         else "완전한 두 열 CSV 표를 확인할 수 없습니다.")
    reader = csv.reader(StringIO(tables.pop()), strict=True)
    groups = {}
    try:
        header = next(reader, [])
        if len(header) != 2:
            raise ValueError("그룹과 수치로 구성된 두 열이 필요합니다.")
        for row in reader:
            if len(row) == 1 and row[0].strip():
                row.append("")
            if len(row) != 2 or not row[0].strip():
                raise ValueError(f"CSV {reader.line_num}행의 그룹 또는 열 구성을 확인해 주세요.")
            label, number = (cell.strip() for cell in row)
            if not number:
                raise ValueError(f"CSV {reader.line_num}행의 {label} 수치가 누락되었습니다.")
            if not re.fullmatch(r"[+-]?\d{1,30}(?:\.\d{1,15})?", number):
                raise ValueError(f"CSV {reader.line_num}행의 {label} 값이 지원하는 숫자 형식이 아닙니다.")
            total, count = groups.get(label, (Fraction(), 0))
            groups[label] = (total + Fraction(number), count + 1)
    except csv.Error as exc:
        raise ValueError("CSV의 쉼표 또는 따옴표 구성을 확인해 주세요.") from exc
    if not groups:
        raise ValueError("CSV 표에 관측값이 없습니다.")
    return [GroupAggregate(label, total, total / count) for label, (total, count) in groups.items()]


def display_label(label: str) -> str:
    return re.sub(r"([\\|`*_<>\[\]])", r"\\\1", " ".join(label.splitlines()))


def render_ranking(metric: str, inputs: dict[str, str], *, leaders_only: bool = False) -> tuple[str, dict]:
    """The heading and group comparison are derived from the same exact values."""
    with_tables = {mid: t for mid, t in inputs.items() if CSV_START.search(t)}
    event = {"metrics": list(METRICS.get(metric, ())), "sources": list(with_tables)}
    try:
        if metric == "unrelated":
            raise ValueError("확인한 표가 질문에서 지정한 자료와 일치하지 않습니다.")
        groups = aggregate_csv(with_tables.values())
    except ValueError as error:
        event["status"] = "insufficient"
        return f"순위를 확정할 수 없습니다. {display_label(str(error))}", event
    columns = METRICS[metric]
    values = {name: [g.total if name == "합계" else g.mean for g in groups] for name in columns}
    lines = []
    for name, numbers in values.items():
        best = max(numbers)
        leaders = [display_label(g.label) for g, value in zip(groups, numbers) if value == best]
        rank = "공동 1위" if len(leaders) > 1 else "1위"
        lines.append(f"**{name} {rank}** · {', '.join(leaders)} ({best})")
    if not leaders_only:
        lines.extend(["", "| 그룹 | " + " | ".join(columns) + " |", "|---|" + "---:|" * len(columns)])
        for idx, group in enumerate(groups):
            cells = [display_label(group.label), *(str(numbers[idx]) for numbers in values.values())]
            lines.append("| " + " | ".join(cells) + " |")
    event["status"] = "computed"
    return "\n".join(lines), event

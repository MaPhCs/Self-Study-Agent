"""Resolve a single model choice for a named purpose using attributable project observations."""

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3

from .project_graph import VERSION, normalized, project_status


def supports_choice(quote, slot, model, relation, polarity, source, offset):
    """Require the role and model to be the arguments of one direct decision in the cited text."""
    role, name = re.escape(normalized(slot)), re.escape(normalized(model))
    verb = "보류" if relation == "보류" else "(?:채택|선택|확정|결정)"
    ending = (rf"(?:{verb}(?:했다|한다|했어|해요|합니다|하겠다|할게|함)?|정했다|정했어|쓰기로했다)"
              if polarity == "긍정" else rf"{verb}(?:하지않았다|하지않기로했다|안했다)")
    pair = (rf"(?:{role}(?:으로는|로는|으로|로|은|는|에){name}(?:으로|로|을|를)?|"
            rf"{name}(?:을|를|은|는){role}(?:으로|로))")
    # A model may extract only the affirmative substring of a question or reported statement.
    before = source[:offset].rstrip()
    tail = source[offset + len(quote):]
    after = tail.lstrip()
    if tail and quote[-1] not in ".!。" and tail[0] not in ".!。\n":
        return False
    if before.endswith(('"', "'", "“", "‘")) or re.match(r"""^[?？"'”’]|^(?:고|라고|라는|다면)""", after):
        return False
    if re.search(r"""["”’']\s*(?:라고|고|라는|라며)""", quote) or re.search(
            r"(?:동료|팀원|친구|담당자|다른 사람|조수|어시스턴트)(?:가|이|는|은)\s", quote):
        return False
    # The terminal form excludes a conditional, quotation or question about a decision.
    return bool(re.search(pair + ending + r"(?:[.!。]|$)", normalized(quote)))


def source_time(value):
    if not value:
        return None
    try:
        if re.fullmatch(r"-?\d+(?:\.\d+)?", value):
            return datetime.fromtimestamp(float(value), timezone.utc)
        time = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return time.astimezone(timezone.utc) if time.tzinfo else None
    except (ValueError, OverflowError, OSError):
        return None


def frontier(records):
    """All undated assertions and every assertion at the latest unambiguous instant."""
    dated = [(source_time(row["timestamp"]), row) for row in records]
    latest = max((stamp for stamp, _ in dated if stamp is not None), default=None)
    return [row for stamp, row in dated if stamp is None or stamp == latest]


def representatives(rows):
    kept = {}
    for row in rows:
        kept.setdefault((row["relation"], row["polarity"], normalized(row["model"])), row)
    return list(kept.values())


def resolve(records):
    candidates = [r for r in records if r["role"] == "user" and r["relation"] == "채택" and r["polarity"] == "긍정"]
    if not candidates:
        background = [r for r in records if r["polarity"] == "긍정"
                      and (r["relation"] == "실행" or (r["relation"] == "검토" and r["role"] == "user"))]
        withdrawals = [r for r in records if r["role"] == "user" and r["relation"] in ("보류", "채택")]
        return "unconfirmed", None, representatives(background + withdrawals)
    # When a primary choice is withdrawn, an older model does not automatically become primary again.
    newest = frontier(candidates)
    names = {normalized(r["model"]) for r in newest}
    active, uncertain, evidence = {}, False, []
    for name in sorted(names):
        choices = [r for r in newest if normalized(r["model"]) == name]
        withdrawn = [r for r in records if normalized(r["model"]) == name and r["role"] == "user"
                     and (r["relation"], r["polarity"]) in {("채택", "부정"), ("보류", "긍정")}]
        remaining = frontier(choices + withdrawn)
        positives = [r for r in remaining if r in choices]
        if positives:
            active[name] = positives[0]["model"]
            uncertain |= len(remaining) != len(positives)
        evidence.extend(representatives(remaining))
    if uncertain or len(active) > 1:
        return "conflict", None, evidence
    if active:
        return "confirmed", next(iter(active.values())), evidence
    return "unconfirmed", None, evidence


def project_choice(state: Path, project: str, slot: str) -> dict:
    if not project.strip() or not normalized(slot):
        raise ValueError("프로젝트와 한 가지 결정을 가리키는 용도명이 필요합니다.")
    result = {"project": project, "slot": slot, "graph_version": VERSION,
              "status": "unindexed", "selected": None, "evidence": []}
    path = state / "knowledge.sqlite3"
    if not path.is_file():
        return result
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='graph_observations'").fetchone():
            return result
        status = project_status(db, project)
        if not status["conversations"] or status["pending_messages"]:
            return result
        rows = db.execute("""
            SELECT f.id AS observation_id, o.name AS model, f.predicate AS relation, f.polarity,
                   f.quote, m.role, m.timestamp, f.message_id, instr(m.text, f.quote)-1 AS quote_offset,
                   m.text AS source
            FROM graph_observations f JOIN graph_entities o ON o.id=f.object AND o.project=f.project
            JOIN graph_entities s ON s.id=f.subject AND s.project=f.project
            JOIN messages m ON m.id=f.message_id JOIN graph_bindings b ON b.conversation=m.conversation
                AND b.project=f.project
            WHERE f.project=? AND f.version=? AND o.kind='모델'
              AND f.predicate IN ('검토','실행','채택','보류') AND instr(m.text,f.quote)>0
              AND (f.predicate IN ('검토','실행') OR (s.kind='프로젝트' AND s.norm=?))
            ORDER BY f.message_id,f.id""", (project, VERSION, normalized(project)))
        scope = normalized(slot)
        records = []
        for row in rows:
            quote = normalized(row["quote"])
            if scope not in quote or normalized(row["model"]) not in quote:
                continue
            if row["relation"] in ("채택", "보류") and not supports_choice(
                    row["quote"], slot, row["model"], row["relation"], row["polarity"], row["source"], row["quote_offset"]):
                continue
            records.append({key: row[key] for key in row.keys() if key != "source"})
    status, selected, evidence = resolve(records)
    return result | {"status": status, "selected": selected, "evidence": evidence}


def render_choice(result):
    status, slot = result["status"], result["slot"]
    if status == "confirmed":
        conclusion = f"현재 {slot}로 채택한 모델은 {result['selected']}입니다."
    elif status == "conflict":
        conclusion = f"{slot}에 대한 결정이 엇갈려 현재 선택을 보류합니다."
    elif status == "unconfirmed":
        conclusion = f"{slot}의 현재 채택을 확인할 수 없습니다."
    else:
        conclusion = "프로젝트 색인이 없거나 처리가 끝나지 않아 현재 선택을 확인할 수 없습니다."
    lines = [f"{result['project']} 프로젝트 · {conclusion}"]
    for row in result["evidence"]:
        speaker = "사용자" if row["role"] == "user" else "AI"
        relation = row["relation"] if row["polarity"] == "긍정" else row["relation"] + " 부정"
        lines.append(f"- {relation} · {speaker} · {row['timestamp'] or '원문 시각 미상'} · "
                     f"“{row['quote']}” (근거 {row['message_id']})")
    if status == "conflict":
        lines.extend(["", f"지금 {slot}로 사용할 모델은 무엇인가요?"])
    return "\n".join(lines)

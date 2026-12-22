"""Match supported learning activities to dated, user-authored evidence in a validated graph."""

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3

from .coach_units import SUBJECT_UNITS, UNITS


_INTEREST = re.compile(r"배우|배워|공부|학습|연습|궁금|헷갈|어려워|어렵|이해하고|알고\s*싶|비교하고\s*싶|알려\s*줘|설명해\s*줘|어떻게|준비할\s*(?:것|점)")
_STOP = re.compile(r"그만|중단|더\s*이상.{0,10}(?:않|안\s*할)|(?:배우|공부하|학습하|연습하)고\s*싶지\s*않|"
                   r"(?:배우|공부하|연습하)기\s*싫|이미\s*(?:배웠|익혔|해결|이해)|(?:해결|완료)했|"
                   r"(?:공부|학습|연습).{0,6}(?:안\s*할|하지\s*않)")


def source_time(value):
    try:
        dt = datetime.fromisoformat(value)
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def passage(unit, text, cue):
    # Bind the intent to a mention in the same clause, not to an unrelated goal in the chunk.
    for clause in re.finditer(r"[^.!?。;\n]+", text):
        sentence = clause[0]
        if re.search(r"(?:예시\s*문장|가상의\s*학습자|(?:친구|동료|학생)가.{0,85}(?:라고|다고)\s*(?:했|말))", sentence):
            continue
        for term in re.finditer(unit.subject, sentence, re.I):
            left = max(0, term.start() - 65)
            right = min(len(sentence), term.end() + 150)
            nearby = sentence[left:right]
            if not cue.search(nearby):
                continue
            start = max(0, clause.start() + term.start() - 70)
            quote = text[start:start + 260]
            if len(text) <= 260:
                start, quote = 0, text
            if unit.matches(nearby) or (unit.key == "english-word-order" and unit.matches(quote)
                                       and re.search(r"영어\s*(?:학습|공부|어순)", nearby)):
                return start, quote
    return None


def suggestions(state: Path):
    from .rdf_memory import query_records

    records = query_records(state, "user_intent", limit=None)
    uri = (state / "knowledge.sqlite3").resolve().as_uri() + "?mode=ro"
    candidates, stopped = [], {}
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("BEGIN")
        sources = set()
        for note in records["notes"]:
            if note.get("kind", "request") not in ("decision", "request"):
                continue
            for citation in note["evidence"]:
                if citation["role"] == "user":
                    sources.add((citation["message_id"], note["conversation_id"]))
        for mid, cid in sorted(sources):
            row = db.execute("SELECT timestamp, text FROM messages WHERE id=? AND conversation=? AND role='user'",
                             (mid, cid)).fetchone()
            if not row or not source_time(row[0]):
                continue
            timestamp, text = row
            for unit in SUBJECT_UNITS:
                hit = passage(unit, text, _INTEREST)
                if not hit:
                    continue
                start, quote = hit
                source = {"chunk_id": mid, "role": "user", "timestamp": timestamp, "quote": quote,
                          "offset": start, "conversation_id": cid, "edition": records["edition"]}
                keyword = re.search(unit.focus, quote, re.I).group()
                candidates.append({"unit": unit.key, "title": unit.title, "question": unit.question,
                                   "goal": unit.goal, "rubric": list(unit.rubric), "first_task": unit.prompts[0],
                                   **({"preparation": unit.preparation} if unit.preparation else {}),
                                   "reason": f"학습을 요청한 발언에서 ‘{keyword}’를 확인해 {unit.title} 과제를 제안합니다.",
                                   "source": source})
        units = {c["unit"] for c in candidates}
        if units:
            # A later cancellation or explicit resolution may not have become a request node.
            for timestamp, text in db.execute("SELECT timestamp, text FROM messages WHERE role='user'"):
                if not _STOP.search(text) or not (stamp := source_time(timestamp)):
                    continue
                for key in units:
                    if passage(UNITS[key], text, _STOP):
                        stopped[key] = max(stopped.get(key, stamp), stamp)
    picked, used_chunks, used_units = [], set(), set()
    for c in sorted(candidates, key=lambda c: (source_time(c["source"]["timestamp"]), c["source"]["chunk_id"]), reverse=True):
        key, source = c["unit"], c["source"]
        if key in used_units or source["chunk_id"] in used_chunks or (key in stopped and source_time(source["timestamp"]) <= stopped[key]):
            continue
        picked.append(c)
        used_units.add(key)
        used_chunks.add(source["chunk_id"])
        if len(picked) == 2:
            break
    return picked

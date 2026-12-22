"""Build a learner-reviewed WhoAmI from attributed evidence and retain its editions."""

from collections import Counter
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import re
import sqlite3

from .__main__ import state_lock
from .coach_journal import achievement_item, saved_plans
from .coach_units import EXPLORATION, option_for, question_options
from .sources import atomic_write, encoded, identity, now


CATEGORIES = ("관심사", "학습 목표", "어려움", "경험", "선호 방법", "시간 제약")
CUE = re.compile(r"배우|배워|공부|학습|연습|익히|익혀|궁금|헷갈|어려워|어렵|선호|하고\s*싶|알고\s*싶|관심|하루.{0,8}분|주\s*\d+회")
STORE = Path("learner-profile/versions.json")


def evidence_pool(state, edition):
    from .rdf_memory import query_records

    records = query_records(state, "user_intent", limit=None)
    if records["edition"] != edition:
        raise ValueError("그래프 판이 바뀌었습니다. 현재 판으로 코치를 다시 열어 주세요.")
    sources = {(c["message_id"], n["conversation_id"]): c for n in records["notes"]
               for c in n["evidence"] if c["role"] == "user"}
    candidates = []
    with closing(sqlite3.connect((state / "knowledge.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        for chunk, conversation in sorted(sources):
            row = db.execute("SELECT timestamp, text FROM messages WHERE id=? AND conversation=? AND role='user'",
                             (chunk, conversation)).fetchone()
            if not row or not (cue := CUE.search(row[1])):
                continue
            start = max(0, cue.start() - 140)
            meta = sources[chunk, conversation]
            candidates.append({**{key: meta[key] for key in ("source_pointer","role_inferred") if key in meta}, "chunk_id": chunk, "conversation_id": conversation, "timestamp": row[0],
                               "edition": edition, "role": "user", "offset": start, "context": row[1][start:start+480]})
    counts = Counter()
    selected = []
    for source in sorted(candidates, key=lambda s: (s["timestamp"] or "", s["chunk_id"]), reverse=True):
        cid = source["conversation_id"]
        if counts[cid] < 2:
            selected.append(source)
            counts[cid] += 1
        if len(selected) == 24:
            break
    return selected


def versions(state):
    try:
        return json.loads((state / STORE).read_bytes())
    except FileNotFoundError:
        return []


def recommendations(items):
    choices = []
    for item in items:
        if item["status"] != "confirmed":
            continue
        if achievement := item.get("achievement"):
            focus = item["text"] if item["origin"] == "user" else achievement["goal"]
            question = f"‘{focus}’에서 익힌 방법을 새로운 사례에 적용하면 어떤 결과가 나올까?"
            passed = "단계 점검과 최종 테스트" if achievement.get("final_event") else "단계 점검"
            choices.append({**option_for(EXPLORATION, []), "item": item["id"], "basis": item["text"],
                            "title": "달성한 목표를 새 사례에 적용하기", "question": question,
                            "goal": "새 사례의 결과물을 만들고 이전 결과물과 비교해 적용 조건을 설명한다.",
                            "reason": f"이전 목표에서 {len(achievement['assessments'])}{passed} 통과를 확인했습니다. 새로운 사례에서도 같은 방법이 통하는지 확인하는 후속 목표입니다."})
            continue
        if item["category"] not in ("관심사", "학습 목표", "어려움"):
            continue
        preview = question_options(item["text"])
        for option in preview["options"] or [preview["exploration"]]:
            choice = {**option, "item": item["id"], "basis": item["text"]}
            if not preview["options"]:
                choice.update(question=item["text"], title="직접 정한 주제 탐색")
            choice["reason"] = (f"확인한 {item['category']}의 ‘{' · '.join(option['matched'])}’ 표현과 연결됩니다."
                                if option["matched"] else "확인한 주제로 첫 결과물과 확인 방법을 정하는 탐색 연습입니다.")
            choices.append(choice)
    return choices


def profile_view(history, revision=None):
    latest = len(history)
    revision = latest if revision is None else revision
    if not 0 <= revision <= latest:
        raise ValueError("해당 WhoAmI 판을 찾을 수 없습니다.")
    snapshot = history[revision - 1] if revision else {"items": [], "edition": None, "generation": None}
    return {**{k: snapshot[k] for k in ("items", "edition", "generation")}, "revision": revision,
            "latest": latest, "finalized": snapshot.get("request", {}).get("action") == "finalize",
            "recommendations": recommendations(snapshot["items"])}


def offline_workspace(history):
    """Pack the learner's existing snapshots and the question catalog for file-mode editing."""
    from .coach_units import PRICE_DATA, PRICE_RETURNS, STOCK_INTRO, SUBJECT_UNITS
    return {
        "profiles": [profile_view(history, rev) for rev in range(1, len(history) + 1)]
                    or [profile_view([])],
        "units": [{"option": option_for(u, []), "direct": u.direct_terms,
                   "subject": u.subject, "focus": u.focus} for u in SUBJECT_UNITS],
        "exploration": option_for(EXPLORATION, []),
        "stockIntro": STOCK_INTRO.pattern,
        "stockUnits": [PRICE_DATA.key, PRICE_RETURNS.key],
    }


def pending_achievements(state, items):
    saved = {item["id"] for item in items}
    return [candidate for plan in saved_plans(state)
            if (candidate := achievement_item(plan)) and candidate["id"] not in saved]


def review_profile(state, revision=None):
    profile = profile_view(versions(state), revision)
    if revision is None:
        profile["pending_achievements"] = pending_achievements(state, profile["items"])
    return profile


def checked_items(result, pool):
    by_chunk = {s["chunk_id"]: s for s in pool}
    items = []
    used = set()
    for row in result["items"]:
        source = by_chunk.get(row["chunk_id"])
        quote, text = row["quote"].strip(), row["text"].strip()
        if (not source or row["category"] not in CATEGORIES or not 1 <= len(text) <= 500
                or not quote or quote not in source["context"] or row["chunk_id"] in used):
            raise ValueError("프로필 항목의 원문 인용 또는 출처를 검증하지 못했습니다. 다시 생성해 주세요.")
        used.add(row["chunk_id"])
        evidence = {**source, "quote": quote, "quote_offset": source["offset"] + source["context"].index(quote)}
        items.append({"id": identity("whoami", source["chunk_id"]), "category": row["category"],
                      "status": "draft", "text": text, "origin": "agent", "source": evidence})
    return items


def set_wording(item, entry):
    category, text = entry.get("category"), entry.get("text")
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 500 or category not in CATEGORIES:
        raise ValueError("분류와 1~500자의 문장을 입력하세요.")
    item.update(category=category, text=text.strip(), origin="user")


def finalize_items(items, entries, revision):
    """Apply inclusion and wording together, preserving the order and evidence of saved rows."""
    if not isinstance(entries, list) or not entries:
        raise ValueError("최종 확인할 항목이 필요합니다.")
    remaining = {item["id"]: item for item in items}
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or "id" not in entry or type(entry.get("included")) is not bool:
            raise ValueError("항목별 포함 여부를 확인하세요.")
        key = entry["id"]
        if key is None:
            item = {"id": identity("whoami-added", revision, index), "source": None}
            set_wording(item, entry)
            items.append(item)
        else:
            if not isinstance(key, str) or key not in remaining:
                raise ValueError("알 수 없거나 중복된 항목입니다.")
            item = remaining.pop(key)
            if "text" in entry or "category" in entry:
                set_wording(item, entry)
        item["status"] = "confirmed" if entry["included"] else "excluded"
    if remaining:
        raise ValueError("현재 판의 모든 항목에 포함 여부가 필요합니다.")


def update_profile(state, edition, body, generate=None):
    action, base = body.get("action"), body.get("revision")
    if type(base) is not int or base < 0:
        raise ValueError("화면에 표시된 WhoAmI 판을 확인하세요.")
    path = state / STORE
    with state_lock(path.parent):
        history = versions(state)
        current = profile_view(history)
        if action == "generate" and current["edition"] == edition and edition is not None:
            return current
        if base < len(history) and history[base]["request"] == body:
            return current
        if base != current["revision"]:
            raise ValueError("WhoAmI가 변경되었습니다. 최신 판을 다시 불러오세요.")
        items = deepcopy(current["items"])
        generation = current["generation"]
        scanned = current["edition"]
        if action == "generate":
            pool = evidence_pool(state, edition)
            known = {i["id"] for i in items}
            pool = [s for s in pool if identity("whoami", s["chunk_id"]) not in known]
            if pool:
                result = generate(pool)
                items.extend(checked_items(result, pool))
                generation = {"model": result["model"], "tools": result["tools"], "sources_read": len(pool)}
            else:
                generation = {"model": None, "tools": [], "sources_read": 0}
            scanned = edition
        elif action == "finalize":
            entries = body.get("entries")
            if isinstance(entries, list):
                requested = {e["id"] for e in entries if isinstance(e, dict) and isinstance(e.get("id"), str)}
                items.extend(i for i in pending_achievements(state, items) if i["id"] in requested)
            finalize_items(items, entries, base + 1)
            if current["finalized"] and items == current["items"]:
                return current
        elif action in ("add", "edit", "confirm", "exclude"):
            if action == "add":
                item = {"id": identity("whoami-user", str(base + 1)), "source": None}
                items.append(item)
            else:
                item = next((i for i in items if i["id"] == body.get("item")), None)
                if item is None:
                    raise ValueError("수정할 항목을 찾을 수 없습니다.")
            if action in ("add", "edit"):
                set_wording(item, body)
            item["status"] = "excluded" if action == "exclude" else "confirmed"
        else:
            raise ValueError("지원하지 않는 WhoAmI 변경입니다.")
        history.append({"at": now(), "request": body, "items": items, "edition": scanned, "generation": generation})
        atomic_write(path, encoded(history))
        return profile_view(history)

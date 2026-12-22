"""Read manually downloaded ChatGPT, Claude and Gemini files. No network I/O."""

from collections import Counter, defaultdict
from hashlib import file_digest, sha256
from html.parser import HTMLParser
import json
from pathlib import Path, PurePosixPath
import re
from urllib.parse import urlsplit
from zipfile import ZipFile

COMPANIES = {"chatgpt": "ChatGPT", "claude": "Claude", "gemini": "Gemini"}
CONVERSATIONS = re.compile(r"conversations(?:-\d+)?\.json", re.I)
GEMINI_NAMES = {"내활동.json", "내 활동.json", "myactivity.json", "my activity.json"}


def member_matches(name, company):
    p = PurePosixPath(name)
    if company != "gemini":
        return bool(CONVERSATIONS.fullmatch(p.name))
    return p.name.casefold() in GEMINI_NAMES and (
        len(p.parts) == 1 or any("gemini" in v.casefold() for v in p.parts[:-1])
    )


def input_files(path, company):
    if company not in COMPANIES:
        raise ValueError("Unknown source provider.")
    if path.is_file():
        if path.suffix.lower() not in {".zip", ".json"}:
            raise ValueError("Select a conversation JSON or ZIP.")
        return [path]
    if not path.is_dir():
        raise ValueError(f"입력 폴더에 내려받은 JSON 또는 ZIP을 직접 옮겨 주세요: {path}")
    files = sorted(f for f in path.rglob("*") if f.is_file() and not f.is_symlink())
    direct = [f for f in files if member_matches(f.relative_to(path).as_posix(), company)]
    zips = [
        f
        for f in files
        if f.suffix.lower() == ".zip"
        and (company != "claude" or re.fullmatch(r"conversations(?:-\d+)?\.zip", f.name, re.I))
    ]
    if direct and zips:
        raise ValueError("JSON과 ZIP이 함께 있습니다. setting.json의 source.file로 사용할 파일을 지정하세요.")
    if not (direct or zips):
        raise ValueError(f"{COMPANIES[company]}의 대화 JSON 또는 ZIP을 선택한 폴더에서 찾지 못했습니다.")
    return direct or zips


def signature(path, company):
    files = input_files(path, company)
    hashes = []
    for f in files:
        with f.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        if path.is_file():
            return digest
        hashes.append([f.relative_to(path).as_posix(), digest])
    return sha256(json.dumps(hashes, ensure_ascii=False).encode()).hexdigest()


def members(path, company):
    for f in input_files(path, company):
        name = f.name if path.is_file() else f.relative_to(path).as_posix()
        if f.suffix.lower() == ".zip":
            with ZipFile(f) as z:
                matches = [i for i in z.infolist() if member_matches(i.filename, company)]
                if not matches:
                    raise ValueError(f"{name}: 선택한 회사의 대화 JSON이 ZIP에 없습니다.")
                for i in sorted(matches, key=lambda i: i.filename):
                    with z.open(i) as src:
                        yield (i.filename if path.is_file() else name + "!/" + i.filename), json.load(src)
        else:
            with f.open(encoding="utf-8-sig") as src:
                yield name, json.load(src)


def claude_rows(rows, stats):
    if not isinstance(rows, list) or any(not isinstance(r, dict) or "uuid" not in r for r in rows):
        raise ValueError("Claude chat_messages must include message UUIDs.")
    ids = [r["uuid"] for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate Claude message UUID.")
    if not any("parent_message_uuid" in r for r in rows):
        return list(enumerate(rows)), "export_order"
    by_id = dict(zip(ids, enumerate(rows)))
    children = defaultdict(list)
    for r in rows:
        parent = r.get("parent_message_uuid")
        if parent in (None, "", "00000000-0000-0000-0000-000000000000"):
            parent = None
        elif parent not in by_id:
            raise ValueError("Claude conversation has an unknown parent.")
        children[parent].append(r["uuid"])
    pending = list(children[None])
    visited = set()
    while pending:
        uid = pending.pop()
        visited.add(uid)
        pending.extend(children[uid])
    if len(visited) != len(rows):
        raise ValueError("Claude conversation has a cyclic parent chain.")
    selected = []
    options = children[None]
    while len(options) == 1:
        uid = options[0]
        selected.append(by_id[uid])
        options = children[uid]
    stats["ambiguous_branch_messages"] += len(rows) - len(selected)
    return selected, "common_branch_prefix" if options else "single_branch"


class VisibleHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "template"}:
            self.hidden += 1
        if not self.hidden and tag in {"p", "div", "li", "br", "tr", "td", "pre", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "template"} and self.hidden:
            self.hidden -= 1
        elif not self.hidden and tag in {"p", "li", "div", "tr"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def gemini_threads(rows, name, stats):
    groups = {}
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or "title" not in row:
            raise ValueError("Expected a Gemini My Activity JSON array.")
        title = row["title"]
        if not isinstance(title, str):
            raise ValueError("Invalid activity title.")
        if title.endswith(" 항목을 검색함"):
            question = title.removesuffix(" 항목을 검색함").strip()
        elif title.startswith("Prompted "):
            question = title.removeprefix("Prompted ").strip()
        else:
            stats["non_prompt_activity"] += 1
            continue
        keys = set()
        for detail in row.get("details", []):
            url = urlsplit(detail.get("url", ""))
            match = re.fullmatch(r"/(?:u/\d+/)?app/([\w-]+)/?", url.path)
            if url.hostname == "gemini.google.com" and match:
                keys.add(match[1])
        if len(keys) != 1 or not question:
            stats["unlinked_or_empty_prompt"] += 1
            continue
        key = keys.pop()
        thread = groups.setdefault(
            key,
            {
                "conversation_id": key,
                "title": question[:80],
                "zip_member": name,
                "array_index": i,
                "history_mode": "activity_order",
                "messages": [],
            },
        )

        def add(role, content, pointer):
            uid = f"{name}#/{i}/{pointer}"
            thread["messages"].append(
                dict(
                    id=uid,
                    node_id=uid,
                    role=role,
                    timestamp=row.get("time"),
                    content=content,
                    source_parts=[0],
                    source_pointer=uid,
                    role_inferred=True,
                )
            )

        add("user", question, "title")
        html = row.get("safeHtmlItem") or []
        if len(html) == 1 and isinstance(html[0].get("html"), str):
            parser = VisibleHTML()
            parser.feed(html[0]["html"])
            parser.close()
            value = "\n".join(x.strip() for x in "".join(parser.parts).splitlines() if x.strip())
            if value:
                add("assistant", value, "safeHtmlItem/0/html")
        elif len(html) > 1:
            stats["ambiguous_html"] += 1
    for thread in groups.values():
        thread["messages"].sort(key=lambda m: m["timestamp"] or "")
        yield thread


def documents(path, company, stats):
    from .web_export_graph import visible_turns

    seen = set()
    found_records = False
    for name, rows in members(path, company):
        stats["members"].append(name)
        if not isinstance(rows, list):
            raise ValueError(
                f"{name}: 대화 배열이 필요합니다. manifest라면 conversations 파일을 내려받으세요."
            )
        if company == "gemini":
            batch = gemini_threads(rows, name, stats["skipped"])
        else:

            def chats():
                for i, row in enumerate(rows):
                    if not isinstance(row, dict):
                        raise ValueError("Expected a conversation object.")
                    if company == "chatgpt":
                        if "mapping" not in row or "current_node" not in row:
                            raise ValueError("Expected a ChatGPT mapping and current_node.")
                        uid = row.get("conversation_id") or row.get("id")
                        turns = list(visible_turns(row))
                        thread = dict(conversation_id=uid, title=row.get("title"), messages=turns)
                    else:
                        if "chat_messages" not in row or "uuid" not in row:
                            raise ValueError("Expected Claude uuid and chat_messages.")
                        selection, mode = claude_rows(row["chat_messages"], stats["skipped"])
                        turns = []
                        for j, msg in selection:
                            role = {"human": "user", "assistant": "assistant"}.get(msg.get("sender"))
                            parts = [
                                (k, v["text"])
                                for k, v in enumerate(msg.get("content") or [])
                                if isinstance(v, dict)
                                and v.get("type") == "text"
                                and isinstance(v.get("text"), str)
                                and v["text"].strip()
                            ]
                            if role and parts:
                                turns.append(
                                    dict(
                                        id=msg["uuid"],
                                        node_id=msg["uuid"],
                                        role=role,
                                        timestamp=msg.get("created_at"),
                                        content="\n".join(t for _, t in parts),
                                        source_parts=[k for k, _ in parts],
                                        source_pointer=f"{name}#/{i}/chat_messages/{j}/content",
                                    )
                                )
                        thread = dict(
                            conversation_id=row["uuid"],
                            title=row.get("name"),
                            messages=turns,
                            history_mode=mode,
                        )
                    yield thread | {"zip_member": name, "array_index": i}

            batch = chats()
        for thread in batch:
            cid = thread["conversation_id"]
            if not isinstance(cid, str) or not cid or cid in seen:
                raise ValueError("Missing or duplicate conversation ID in input.")
            seen.add(cid)
            if not thread["messages"]:
                stats["skipped"]["empty_conversations"] += 1
                continue
            found_records = True
            yield thread
    if not found_records:
        raise ValueError(
            "선택한 출처에서 읽을 수 있는 대화 본문이 없습니다. 회사·형식·활동 언어를 확인하세요."
        )


def parse_export(path, company, state=None):
    from .sources import Snapshot, encoded

    stats = {"conversations": 0, "visible_messages": Counter(), "members": [], "skipped": Counter()}
    for doc in documents(path, company, stats):
        stats["conversations"] += 1
        stats["visible_messages"].update(m["role"] for m in doc["messages"])
        if state is not None:
            Snapshot.capture(
                company + "-web",
                "web-export",
                "conversation_json",
                doc["conversation_id"] + ".json",
                encoded(doc),
            ).save(state / "archive")
    return stats

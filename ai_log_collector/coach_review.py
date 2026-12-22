"""Publish an offline review of one completed learning-coach replay."""

import argparse
from functools import partial
from hashlib import file_digest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from zipfile import ZipFile

from .graph_view import EXCERPT_CHARS, evidence_excerpts
from .settings import identifier
from .sources import atomic_write, digest, encoded
from .web_export_graph import visible_turns


BUNDLE = Path(__file__).resolve().parent / "frontend/dist"


def read(path):
    return json.loads(path.read_bytes())


def first_exercise(accept_event):
    first = accept_event["schedule"]["sessions"][0]
    return {"stage": 1, "question": first["prompt"], **first}


def attempts(session):
    """Pair each assessment with the exercise actually presented for that task."""
    exercises = {}
    answers = []
    for event in session["events"]:
        if event["kind"] == "accept":
            exercises["1-1"] = first_exercise(event)
        if event["kind"] == "apply-pacing":
            exercises[event["task_id"]] = event["card"]
        if "assessment" not in event:
            continue
        result = event["result"]
        answers.append({"session": session["session"], "id": event["id"], "task": event["task_id"],
                        "at": event["at"], "revision": event["revision"], "answer": event["answer"],
                        "assessment": event["assessment"], "exercise": exercises[event["task_id"]],
                        "result": result, "source": session["source"], "attempt": len(answers) + 1})
        if card := result["card"]:
            exercises[card["task_id"]] = card
    return answers


def add_message_previews(archive, graph):
    """Resolve whole-message nodes to visible turns in this replay's own export."""
    nodes = {n["id"]: n for n in graph["nodes"]}
    with archive.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != graph["source"]["sha256"]:
            raise ValueError("시연 ZIP과 그래프의 출처가 다릅니다.")
    with ZipFile(archive) as source:
        turns = {}
        members = {}
        for conv in nodes.values():
            if conv["kind"] != "conversation":
                continue
            name = conv["zip_member"]
            if name not in members:
                members[name] = json.loads(source.read(name))
            thread = members[name][conv["array_index"]]
            if (thread.get("conversation_id") or thread["id"]) != conv["native_id"]:
                raise ValueError("원문 대화 ID가 그래프와 다릅니다.")
            for turn in visible_turns(thread):
                turns[conv["id"], turn["node_id"]] = turn
    for edge in graph["edges"]:
        if edge["predicate"] == "in_conversation":
            node = nodes[edge["source"]]
            turn = turns[edge["target"], node["node_id"]]
            if (turn["id"], turn["role"]) != (node["native_id"], node["role"]):
                raise ValueError("원문 발화자 또는 발언 ID가 일치하지 않습니다.")
            node["preview"] = turn["content"][:EXCERPT_CHARS]
            node["length"] = len(turn["content"])


def review_data(run: Path):
    observed = read(run / "observed.json")
    if observed.get("verification", {}).get("passed") is not True:
        raise ValueError("검증이 완료된 학습 코치 재생 폴더를 지정하세요.")
    state = run / "graph"
    raw = (state / "knowledge_graph.json").read_bytes()
    graph = json.loads(raw)
    if (digest(raw) != observed["rdf"]["source_sha256"] or
            read(state / "rdf/latest.json")["edition"] != observed["rdf"]["edition"]):
        raise ValueError("실행 결과와 그래프의 RDF 판이 다릅니다.")
    add_message_previews(run / "public.zip", graph)
    ids = {identifier(value["session"]) for key, value in observed.items() if key.endswith("-plan")}
    sessions = [read(state / "learning-coach" / session / "session.json") for session in sorted(ids)]
    answers = [answer for session in sessions for answer in attempts(session)]
    if any(answer["result"] not in observed.values() for answer in answers):
        raise ValueError("세션에 시연 검증 이후의 답안이 포함돼 있습니다.")
    answers.sort(key=lambda a: (a["attempt"], a["at"], a["session"], a["id"]))
    rdf = observed["rdf"]
    return {
        "answers": answers, "recommendation": observed["recommendation"],
        "model": observed["verification"]["model"],
        "events": [{"key": key, **{field: value[field] for field in
                    ("action", "reason", "card", "status", "question", "source", "revision", "goal", "schedule")
                    if field in value}} for key, value in observed.items() if key not in ("rdf", "verification")],
        "graph": {"nodes": graph["nodes"], "edges": graph["edges"], "excerpts": evidence_excerpts(state, graph),
                  "edition": rdf["edition"], "conforms": rdf["conforms"], "violations": rdf["validation_results"]}
    }


def write_review(run: Path, bundle: Path = BUNDLE):
    return write_workspace(run / "review/index.html", review_data(run), bundle=bundle)


def write_workspace(target, payload, *, bundle=BUNDLE, local_actions=False, asset_prefix=None):
    if not all((bundle / file).is_file() for file in ("review.css", "review.js")):
        raise ValueError("frontend/에서 npm ci와 npm run build를 먼저 실행하세요.")
    data = encoded(payload).decode().replace("<", "\\u003c")
    if asset_prefix is None:
        script = (bundle / "review.js").read_text().replace("</script", "<\\/script")
        styles = "<style>" + (bundle / "review.css").read_text() + "</style>"
        scripts = "<script>" + script + "</script>"
        script_sources = "'unsafe-inline'"
        style_sources = "'unsafe-inline'"
    else:
        if asset_prefix not in ("assets/", "../assets/"):
            raise ValueError("Unknown offline UI asset location")
        styles = f'<link rel="stylesheet" href="{asset_prefix}review.css">'
        scripts = f'<script src="{asset_prefix}review.js"></script>'
        script_sources = "'self' file:"
        style_sources = "'self' file: 'unsafe-inline'"
    connect = "connect-src 'self';" if local_actions else ""
    html = f'''<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; {connect} style-src {style_sources}; script-src {script_sources}; img-src data:; font-src data:; base-uri 'none'; form-action 'none'">
<title>학습 코치</title>{styles}</head>
<body><div id="root" data-local-plans="disabled"></div><noscript>시연 기록을 열려면 자바스크립트를 활성화하세요.</noscript>
<script id="replay-data" type="application/json">{data}</script>{scripts}</body></html>'''
    atomic_write(target, html.encode())
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="observed.json이 있는 재생 폴더")
    parser.add_argument("--serve", type=int, metavar="PORT", help="이 리뷰만 로컬 주소에서 제공")
    args = parser.parse_args()
    try:
        target = write_review(args.run.resolve())
        print(target, flush=True)
        if args.serve is not None:
            handler = partial(SimpleHTTPRequestHandler, directory=target.parent)
            with ThreadingHTTPServer(("127.0.0.1", args.serve), handler) as server:
                print(f"http://127.0.0.1:{server.server_port}/", flush=True)
                server.serve_forever()
    except (ValueError, KeyError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()

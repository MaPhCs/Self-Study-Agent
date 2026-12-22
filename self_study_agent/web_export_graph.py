"""Build a personal graph from a manually downloaded conversation export."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from .__main__ import state_lock
from .coach_backend import selected
from .export_inputs import COMPANIES, parse_export, signature
from .graph_runtime import BASE, ROOT
from .knowledge import Knowledge
from .personal_graph import build_personal_graph
from .settings import Config
from .sources import atomic_write, encoded
from .summaries import PROMPT, summarize


WEB_PROMPT = PROMPT + """
개인의 관심 주제와 요청·결정 이력을 색인한다. 대상과 과업을 한국어로 간결하게 쓴다.
기술 문제의 해법을 새로 도출하지 않는다. 암호 공격·침투·무기 등 위험한 활동의
방법이나 취약점은 추출하지 말고, 필요한 경우 일반적인 학습 관심 분야만 기록한다.
원문에 나온 자격증명·연락처·개인식별번호는 출력하지 않는다.
"""


def visible_turns(conversation):
    mapping = conversation["mapping"]
    key = conversation["current_node"]
    chain, visited = [], set()
    while key is not None:
        if key in visited or key not in mapping:
            raise ValueError("Invalid active conversation branch")
        visited.add(key)
        node = mapping[key]
        chain.append((key, node.get("message")))
        key = node.get("parent")
    for key, message in reversed(chain):
        if not message:
            continue
        role = message["author"]["role"]
        content = message["content"]
        if (role not in {"user", "assistant"} or message.get("recipient", "all") != "all"
                or (message.get("metadata") or {}).get("is_visually_hidden_from_conversation")
                or message.get("channel") in {"analysis", "reasoning"}
                or content.get("content_type") not in {"text", "multimodal_text"}):
            continue
        parts = [(i, p) for i, p in enumerate(content.get("parts", []))
                 if isinstance(p, str) and p.strip()]
        if not parts:
            continue
        timestamp = message.get("create_time")
        if timestamp is not None:
            timestamp = datetime.fromtimestamp(timestamp, timezone.utc).isoformat()
        yield {"id": message["id"], "node_id": key, "role": role, "timestamp": timestamp,
               "source_parts": [i for i, _ in parts], "content": "\n".join(p for _, p in parts)}


def stage_archive(path, state):
    return parse_export(path, "chatgpt", state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--company", choices=COMPANIES, default="chatgpt")
    parser.add_argument("--state", type=Path, default=ROOT / "data" / "chatgpt-web-qwen4")
    parser.add_argument("--limit", type=int, help="Maximum uncached Qwen batches for a pilot")
    parser.add_argument("--visualize", action="store_true", help="Write an offline HTML view when extraction completes")
    args = parser.parse_args()
    os.umask(0o077)
    state = args.state.resolve()
    archive = args.archive.resolve(strict=True)
    source_hash = signature(archive, args.company)
    with state_lock(state):
        marker = state / "web-export.json"
        if marker.exists():
            if json.loads(marker.read_text())["sha256"] != source_hash:
                parser.error("This graph belongs to another export; select a fresh --state.")
        elif any(p.name != "run.lock" for p in state.iterdir()):
            parser.error("Use an empty directory for a new web export.")
        backend = selected()
        revision = (json.loads((ROOT / "models/qwen4-35b-a3b/manifest.json").read_text())["revision"]
                    if backend.managed else "")
        source = {"archive": str(archive), "sha256": source_hash, "model": backend.label, "revision": revision}
        if args.company != "chatgpt":
            source["company"] = args.company
        if marker.exists():
            previous = json.loads(marker.read_bytes())
            if (previous["model"] != backend.label or previous.get("endpoint", BASE) != backend.base_url
                    or previous.get("company", "chatgpt") != args.company or previous.get("provider", "local") != backend.provider):
                parser.error("This extraction uses a different backend. Use a fresh --state.")
        if not backend.managed:
            source.update(provider=backend.provider, endpoint=backend.base_url)
        atomic_write(marker, encoded(source))
        counts = parse_export(archive, args.company, state)
        config_path = state / "graph.toml"
        atomic_write(config_path, (
            f'device_id = "{args.company}-web"\nstate_dir = "."\n[llm]\nenabled = true\n'
            f'model = {json.dumps(backend.label, ensure_ascii=False)}\nbase_url = {json.dumps(backend.base_url)}\n'
            f'provider = "{backend.provider}"\ncli_model = {json.dumps(backend.model, ensure_ascii=False)}\nmodel_revision = "{revision}"\n'
            f'chunk_chars = 14000\napi_key_env = {json.dumps(backend.api_key_env)}\nmax_output_tokens = 3200\ntimeout_seconds = 240\n'
        ).encode())
        config = Config.read(config_path)
        library = Knowledge(config)
        try:
            ingested = library.ingest()
            if ingested["errors"]:
                raise RuntimeError(f'{len(ingested["errors"])} failed conversation imports')
            chunks = library.db.execute("SELECT count(*) FROM messages").fetchone()[0]
            print(json.dumps(counts | {"stored_chunks": chunks}, ensure_ascii=False), flush=True)
            with backend.runtime(config) as local:
                library.config = local
                report = summarize(library, limit=args.limit, prompt=WEB_PROMPT)
                print(json.dumps({k: report[k] for k in ("total_batches", "completed_batches",
                                                         "cached_batches", "complete")}), flush=True)
                if report["errors"]:
                    raise SystemExit(f'{len(report["errors"])} batches failed; see summary_progress.json')
                if report["complete"]:
                    print(json.dumps(build_personal_graph(library, report, source), ensure_ascii=False))
                    if args.visualize:
                        from .graph_view import write_view
                        print(json.dumps({"graph_view": str(write_view(state))}, ensure_ascii=False))
        finally:
            library.close()


if __name__ == "__main__":
    main()

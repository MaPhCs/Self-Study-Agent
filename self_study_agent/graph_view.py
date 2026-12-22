"""Write an offline, read-only explorer for one published personal graph."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from .personal_graph import FILENAME
from .sources import atomic_write, encoded


TEMPLATE = Path(__file__).with_name("graph_view.html")
EXCERPT_CHARS = 320


def evidence_excerpts(state: Path, graph: dict) -> dict:
    """Use the chunk ID on supported_by, not the graph's whole-message ID."""
    ids = sorted({e["chunk_id"] for e in graph["edges"] if e["predicate"] == "supported_by"})
    database = state / "knowledge.sqlite3"
    excerpts = {}
    if not database.is_file():
        return excerpts
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        for start in range(0, len(ids), 400):
            batch = ids[start:start + 400]
            placeholders = ",".join("?" for _ in batch)
            rows = db.execute(f"SELECT id, role, substr(text, 1, ?), length(text) FROM messages "
                              f"WHERE id IN ({placeholders})", [EXCERPT_CHARS, *batch])
            for chunk, role, excerpt, length in rows:
                excerpts[chunk] = {"role": role, "text": excerpt, "length": length}
    return excerpts


def write_view(state: Path) -> Path:
    graph = json.loads((state / FILENAME).read_bytes())
    if graph.get("schema") != "personal-web-graph-v1":
        raise ValueError("Expected a published personal-web-graph-v1 graph")
    payload = {"nodes": graph["nodes"], "edges": graph["edges"], "excerpts": evidence_excerpts(state, graph)}
    return write_graph_page(state / "knowledge_graph.html", payload)


def write_graph_page(target: Path, payload: dict) -> Path:
    atomic_write(target, graph_html(payload))
    return target


def graph_html(payload: dict) -> bytes:
    # A message may contain HTML or a literal closing script tag.
    data = encoded(payload).replace(b"<", b"\\u003c")
    return TEMPLATE.read_bytes().replace(b"__GRAPH_PAYLOAD__", data, 1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=Path(__file__).resolve().parent / "data/chatgpt-web-qwen4")
    print(write_view(parser.parse_args().state.resolve()))

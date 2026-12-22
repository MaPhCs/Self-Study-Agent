"""Read typed records and their source citations from the published RDF edition."""

from functools import lru_cache
import json
from pathlib import Path
import re
from threading import Lock
from typing import Literal as Choice

from rdflib import Graph, Literal, RDF, RDFS, SH
from rdflib.plugins.sparql import prepareQuery

from .personal_graph import USER_KINDS
from .semantic_graph import CATEGORIES, KG, NODE


RecordKind = Choice["all", "user_intent", "decision", "request", "constraint",
                    "proposal", "reported_result", "open_question"]
_parser_lock = Lock()


@lru_cache(maxsize=1)
def load_edition(directory: Path) -> Graph:
    summary = json.loads((directory / "summary.json").read_bytes())
    report = Graph().parse(directory / "validation.ttl", format="turtle")
    reports = list(report.subjects(RDF.type, SH.ValidationReport))
    if (summary["edition"] != directory.name or summary["conforms"] is not True
            or len(reports) != 1 or set(report.objects(reports[0], SH.conforms)) != {Literal(True)}
            or any(report.objects(reports[0], SH.result))):
        raise ValueError("선택한 RDF 판에서 SHACL 검증 통과를 확인할 수 없습니다.")
    graph = Graph().parse(directory / "data.ttl", format="turtle")
    graph.parse(directory / "inferred-types.ttl", format="turtle")
    return graph


def query_records(state: Path, kind: RecordKind, topic: str = "", conversation_id: str = "",
                  *, limit: int | None = 6) -> dict:
    root = state.resolve() / "rdf"
    edition = json.loads((root / "latest.json").read_bytes())["edition"]
    if not re.fullmatch(r"[0-9a-f]{64}", edition):
        raise ValueError("올바르지 않은 RDF 판 식별자입니다.")
    if kind == "all":
        kinds = list(CATEGORIES)
    elif kind == "user_intent":
        kinds = sorted(USER_KINDS)
    else:
        kinds = [kind]
    classes = " ".join(CATEGORIES[k].n3() for k in kinds)
    topic = topic.strip()
    bindings = {"scope": KG.UserIntentRecord if kind in USER_KINDS or kind == "user_intent" else KG.Statement}
    match_conversation = ""
    if conversation_id:
        bindings["thread"] = NODE[conversation_id]
        match_conversation = "FILTER EXISTS { ?record kg:supported_by/kg:in_conversation ?thread }"
    match_topic = ""
    if topic:
        bindings["needle"] = Literal(topic.lower())
        match_topic = """
          OPTIONAL { ?record kg:detail ?detail }
          FILTER(CONTAINS(LCASE(STR(?label)), ?needle) ||
                 CONTAINS(LCASE(STR(COALESCE(?detail, ""))), ?needle) ||
                 EXISTS { ?record (kg:mentions_topic|kg:mentions_concept)/rdfs:label ?term .
                          FILTER(CONTAINS(LCASE(STR(?term)), ?needle)) })
        """
    query = f"""
        PREFIX kg: <urn:personal-kg:vocab:>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        SELECT ?record ?category ?label ?date WHERE {{
          VALUES ?category {{ {classes} }}
          ?record a ?category, ?scope ; rdfs:label ?label .
          OPTIONAL {{ ?record kg:date ?date }}
          {match_topic}
          {match_conversation}
        }} ORDER BY DESC(?date) ?record
    """
    # Concurrent MCP calls share RDFLib's SPARQL grammar. Each evaluation uses
    # its own compiled query and bindings after leaving the parser lock.
    with _parser_lock:
        graph = load_edition(root / edition)
        compiled = prepareQuery(query)
    records = list(graph.query(compiled, initBindings=bindings))
    names = {cls: k for k, cls in CATEGORIES.items()}
    notes = []
    for row in records[:limit]:
        category = names[row.category]
        evidence = []
        first_message = next(graph.objects(row.record, KG.supported_by))
        thread = graph.value(first_message, KG.in_conversation)
        for span in graph.objects(row.record, KG.cites):
            message = graph.value(span, KG.source_message)
            actor = graph.value(message, KG.authored_by)
            if category in USER_KINDS and actor != NODE.user:
                continue
            metadata = {k: str(v) for k in ("source_pointer", "history_mode") if (v := graph.value(message, KG[k])) is not None}
            if graph.value(message, KG.role_inferred):
                metadata["role_inferred"] = True
            evidence.append({**metadata, "message_id": str(graph.value(span, KG.chunk_id)),
                             "role": str(graph.value(message, KG.role))})
        notes.append({"kind": category, "date": str(row.date) if row.date else None,
                      "conversation_id": str(thread).removeprefix(str(NODE)),
                      "conversation_title": str(graph.value(thread, RDFS.label) or ""),
                      "draft": str(row.label), "evidence": sorted(evidence, key=lambda e: e["message_id"])})
    return {"edition": edition, "kind": kind, "topic": topic, "conversation_id": conversation_id,
            "matches": len(records), "notes": notes}

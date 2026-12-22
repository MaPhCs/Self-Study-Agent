"""Materialize and search the personal ontology extracted from a ChatGPT web export."""

from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from .sources import atomic_write, encoded, identity
from .web_concepts import shared_concepts, terms


FILENAME = "knowledge_graph.json"
# The last three predicates describe records in a conversation. Their evidence
# can have several speakers, so they don't attribute an intention to the user.
PREDICATES = {
    "request": "requested", "decision": "decided", "constraint": "specified_constraint",
    "proposal": "records_proposal", "reported_result": "records_result",
    "open_question": "records_open_question",
}
USER_KINDS = {"request", "decision", "constraint"}
ONTOLOGY = {
    "classes": ["actor", "conversation", "message", "topic", "concept", "statement"],
    "properties": {
        "authored_by": {"domain": "message", "range": "actor"},
        "in_conversation": {"domain": "message", "range": "conversation"},
        "discusses_topic": {"domain": "conversation", "range": "topic"},
        "mentions_topic": {"domain": "statement", "range": "topic"},
        "names_concept": {"domain": "topic", "range": "concept"},
        "mentions_concept": {"domain": "statement", "range": "concept"},
        "supported_by": {"domain": "statement", "range": "message"},
        **{p: {"domain": "actor" if kind in USER_KINDS else "conversation",
               "range": "statement", "category": kind} for kind, p in PREDICATES.items()},
    },
}


def build_personal_graph(library, report: dict, source: dict) -> dict:
    if not report["complete"] or report["errors"]:
        raise ValueError("A complete extraction is required to publish a personal graph")
    tree = json.loads(Path(report["export"]["graph"]).read_bytes())
    nodes, edges, chunks = {}, {}, {}
    concepts = shared_concepts(library.config, tree, report["extractor"])
    concept_ids = {key: identity("shared-concept", key) for key in concepts}

    def link(subject, predicate, obj, **properties):
        key = (subject, predicate, obj, properties.get("chunk_id", ""))
        edges[key] = {"source": subject, "predicate": predicate, "target": obj, **properties}

    from .export_inputs import COMPANIES
    company = source.get("company", "chatgpt")
    for role, label in (("user", "사용자"), ("assistant", COMPANIES[company])):
        nodes[role] = {"id": role, "kind": "actor", "label": label}
    for key, concept_id in concept_ids.items():
        nodes[concept_id] = {"id": concept_id, "kind": "concept", "label": concepts[key], "status": "draft"}
    for snapshot in library.db.execute("SELECT * FROM snapshots ORDER BY id"):
        doc = json.loads(Path(snapshot["path"]).read_bytes())
        cid = identity(snapshot["device"], snapshot["source"], snapshot["kind"], doc["conversation_id"])
        nodes[cid] = {"id": cid, "kind": "conversation", "label": doc["title"],
                      "native_id": doc["conversation_id"], "zip_member": doc["zip_member"],
                      "array_index": doc["array_index"]}
        if "history_mode" in doc:
            nodes[cid]["history_mode"] = doc["history_mode"]
        message_ids = []
        for turn in doc["messages"]:
            mid = identity("web-message", cid, turn["node_id"])
            message_ids.append(mid)
            nodes[mid] = {"id": mid, "kind": "message", "role": turn["role"],
                          "timestamp": turn["timestamp"], "native_id": turn["id"],
                          "node_id": turn["node_id"], "part_indexes": turn["source_parts"]}
            for key in ("source_pointer", "role_inferred"):
                if key in turn:
                    nodes[mid][key] = turn[key]
            link(mid, "authored_by", turn["role"])
            link(mid, "in_conversation", cid)
        for row in library.db.execute("""
                SELECT o.locator,m.* FROM origins o JOIN messages m ON m.id=o.message_id
                WHERE o.snapshot_id=? AND o.parser=?""", (snapshot["id"], snapshot["parser"])):
            match = re.fullmatch(r"/messages/(\d+)/content;text=(\d+):(\d+)", row["locator"])
            if not match:
                raise ValueError("Invalid web message locator")
            i, start, end = map(int, match.groups())
            turn = doc["messages"][i]
            if (cid != row["conversation"] or turn["role"] != row["role"] or
                    turn["content"][start:end] != row["text"]):
                raise ValueError("Evidence does not match its source")
            chunks[row["id"]] = (cid, message_ids[i], start, end)

    topic_days = defaultdict(list)
    for node in tree["nodes"]:
        if node["kind"] == "topic":
            nodes[node["id"]] = node
            for key in terms(node["label"]).keys() & concepts.keys():
                link(node["id"], "names_concept", concept_ids[key])
    for edge in tree["edges"]:
        if edge["kind"] == "shared_topic_candidate":
            topic_days[edge["target"]].append(edge["source"])
    for day in tree["nodes"]:
        if day["kind"] != "conversation_day":
            continue
        cid = day["conversation"]
        if nodes.get(cid, {}).get("kind") != "conversation":
            raise ValueError("Missing source conversation")
        for tid in topic_days[day["id"]]:
            link(cid, "discusses_topic", tid)
        for item in day["items"]:
            kind = item["kind"]
            sid = identity("statement", cid, kind, item["text"], sorted(e["message_id"] for e in item["evidence"]))
            nodes[sid] = {"id": sid, "kind": "statement", "category": kind, "label": item["text"],
                          "detail": item["detail"], "date": day["date"], "status": "draft"}
            source_roles = set()
            for evidence in item["evidence"]:
                chunk_id = evidence["message_id"]
                source_cid, mid, start, end = chunks[chunk_id]
                if source_cid != cid:
                    raise ValueError("Cross-conversation evidence")
                source_roles.add(nodes[mid]["role"])
                link(sid, "supported_by", mid, chunk_id=chunk_id, text_range=[start, end])
            if not source_roles or (kind in USER_KINDS and "user" not in source_roles):
                raise ValueError("Missing speaker evidence for a statement")
            subject = "user" if kind in USER_KINDS else cid
            link(subject, PREDICATES[kind], sid)
            text = (item["text"] + " " + item["detail"]).casefold()
            for key in terms(text).keys() & concepts.keys():
                link(sid, "mentions_concept", concept_ids[key])
            for tid in topic_days[day["id"]]:
                if nodes[tid]["label"].casefold() in text:
                    link(sid, "mentions_topic", tid)

    counts = {"nodes": len(nodes), "edges": len(edges),
              "node_types": dict(Counter(n["kind"] for n in nodes.values())),
              "statement_types": dict(Counter(n["category"] for n in nodes.values() if n["kind"] == "statement")),
              "predicates": dict(Counter(e["predicate"] for e in edges.values()))}
    extractor_name = "Qwen" if source.get("model", "").startswith("Qwen") else "Model"
    graph = {"schema": "personal-web-graph-v1", "ontology": ONTOLOGY, "source": source,
             "scope": {"branch": {"chatgpt":"current_node ancestry","claude":"see conversation history_mode","gemini":"activity order; roles inferred"}[company], "roles": ["user", "assistant"],
                       "topics": f"{extractor_name} draft labels merged by case-insensitive exact spelling",
                       "concepts": f"{extractor_name}-selected terms occurring in topic labels in at least two conversations",
                       "statements": "historical drafts linked to supporting messages",
                       "text_range": "Unicode characters, half-open, in newline-joined part_indexes"},
             "extraction": {k: report[k] for k in ("model", "model_revision", "extractor",
                                                   "total_batches", "completed_batches")},
             "counts": counts, "nodes": sorted(nodes.values(), key=lambda n: n["id"]),
             "edges": [edges[k] for k in sorted(edges)]}
    atomic_write(library.config.state / FILENAME, encoded(graph))
    return counts


def search_personal_graph(state: Path, query: str, limit: int = 6) -> dict | None:
    path = state / FILENAME
    if not path.exists():
        return None
    graph = json.loads(path.read_bytes())
    nodes = {node["id"]: node for node in graph["nodes"]}
    evidence, related = defaultdict(list), set()
    query = query.strip().casefold()
    concept_topics, topic_conversations = set(), defaultdict(set)
    for edge in graph["edges"]:
        if edge["predicate"] == "supported_by":
            evidence[edge["source"]].append(edge["chunk_id"])
        elif edge["predicate"] in {"mentions_topic", "mentions_concept"} and query in nodes[edge["target"]]["label"].casefold():
            related.add(edge["source"])
        elif edge["predicate"] == "names_concept" and query == nodes[edge["target"]]["label"].casefold():
            concept_topics.add(edge["source"])
        elif edge["predicate"] == "discusses_topic":
            topic_conversations[edge["target"]].add(edge["source"])
    hits = []
    for node in nodes.values():
        if node["kind"] != "statement" or not query:
            continue
        label_match = query in node["label"].casefold()
        if label_match or node["id"] in related or query in node["detail"].casefold():
            note = {"date": node["date"], "kind": node["category"], "draft": node["label"],
                    "evidence_ids": [i[:12] for i in evidence[node["id"]]]}
            hits.append((label_match, node["date"] != "unknown-date", node["date"], note))
    hits.sort(key=lambda h: h[:3], reverse=True)
    result = {"matches": len(hits), "notes": [h[3] for h in hits[:limit]]}
    if concept_topics:
        cids = sorted({cid for tid in concept_topics for cid in topic_conversations[tid]})
        result["related_conversation_count"] = len(cids)
        result["related_conversations"] = [{"id": cid, "title": nodes[cid]["label"]} for cid in cids[:limit]]
    return result

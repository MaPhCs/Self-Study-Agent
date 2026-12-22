"""Explore the published RDF data, inferred types and ontology in an offline graph."""

from collections import defaultdict
from functools import lru_cache
import json
from threading import Lock
from urllib.parse import quote

from rdflib import BNode, Graph, Literal, PROV, RDF, RDFS
from rdflib.compare import to_canonical_graph

from .coach_profile import STORE
from .coach_session_rdf import COACH, STUDY, learning_graph
from .graph_view import graph_html, write_graph_page
from .rdf_memory import load_edition
from .semantic_graph import KG, NODE, SCHEMAS, SPAN, new_graph
from .sources import encoded


def rdf_payload(directory, choices, learning=None, *, archive_label=None):
    records = load_edition(directory)
    if archive_label is not None:
        for source in set(records.subjects(KG.archive, None)):
            records.set((source, KG.archive, Literal(archive_label)))
    inferred = Graph().parse(directory / "inferred-types.ttl", format="turtle")
    schema = Graph().parse(directory / "ontology.ttl", format="turtle")
    if learning:
        schema.parse(SCHEMAS / "coach.ttl", format="turtle")
    ontology = to_canonical_graph(schema)
    terms = new_graph()
    terms.bind("coach", COACH)
    terms.bind("study", STUDY)
    prefixes = terms.namespace_manager

    def term(value):
        return value.n3(namespace_manager=prefixes)

    def key(value):
        return value.n3() if isinstance(value, BNode) else str(value)

    resources = set()
    attributes = defaultdict(list)
    edges = []
    counts = {"asserted": 0, "inferred": 0, "ontology": 0}

    def add(triple, layer):
        subject, predicate, obj = triple
        counts[layer] += 1
        resources.add(subject)
        if isinstance(obj, Literal):
            attributes[subject].append({"predicate": term(predicate), "value": term(obj), "layer": layer})
        else:
            resources.add(obj)
            edges.append({"source": key(subject), "target": key(obj), "predicate": term(predicate), "layer": layer})

    for triple in records:
        add(triple, "inferred" if triple in inferred else "asserted")
    for triple in ontology:
        add(triple, "ontology")

    if learning is not None:
        counts["learning"] = 0
        for triple in learning:
            add(triple, "learning")

    excerpts = {}
    if learning:
        for item in learning.subjects(RDF.type, COACH.ProfileItem):
            span = learning.value(item, PROV.wasDerivedFrom)
            citation = learning.value(item, COACH.evidenceText)
            if span is None:
                span = learning.value(item, COACH.originalDraftSource)
                citation = learning.value(item, COACH.draftExcerpt)
            if span is not None and citation is not None:
                excerpts[span] = str(citation)
    start = None
    for choice in choices:
        source = choice["source"]
        span = SPAN[quote(source["chunk_id"], safe="")]
        if span not in resources or source["edition"] != directory.name:
            raise ValueError("추천 구간이 선택한 RDF 판과 일치하지 않습니다.")
        excerpts.setdefault(span, source["quote"])
        if start is None:
            start = next((s for s in sorted(records.subjects(KG.cites, span))
                          if (s, RDF.type, KG.UserIntentRecord) in records), span)

    nodes = []
    for resource in sorted(resources, key=key):
        explicit = [t for t in records.objects(resource, RDF.type) if (resource, RDF.type, t) not in inferred]
        if learning and not explicit:
            explicit = list(learning.objects(resource, RDF.type))
        kind = term(sorted(explicit)[0]) if explicit else "온톨로지 자원"
        label = records.value(resource, RDFS.label) or ontology.value(resource, RDFS.label)
        if label is None and learning:
            label = learning.value(resource, RDFS.label)
        if label is None and kind == "kg:Message":
            role = records.value(resource, KG.role)
            label = f"{'사용자' if str(role) == 'user' else 'ChatGPT'} 발언 · {str(records.value(resource, KG.timestamp) or '')[:10]}"
        if label is None and isinstance(resource, BNode):
            label = "익명 온톨로지 노드"
        node = {"id": key(resource), "term": term(resource), "kind": kind, "label": str(label or term(resource)),
                "attributes": sorted(attributes[resource], key=lambda a: (a["predicate"], a["value"], a["layer"]))}
        if resource in excerpts:
            node["excerpt"] = excerpts[resource]
        nodes.append(node)
    metadata = {"counts": counts, "edition": directory.name,
                "start": key(start) if start is not None else str(NODE.user)}
    if learning:
        decisions = [(str(learning.value(answer, COACH.recordedAt)), str(decision))
                     for decision, answer in learning.subject_objects(COACH.evaluatedAnswer)]
        if decisions:
            metadata["lastAssessment"] = max(decisions)[1]
    return {"rdf": metadata, "nodes": nodes, "edges": sorted(edges, key=lambda e: (e["source"], e["predicate"], e["target"], e["layer"]))}


def write_rdf_view(target, directory, choices):
    return write_graph_page(target, rdf_payload(directory, choices))

# Each response is built from the same set of atomically saved session files.
# The archive RDF edition stays pinned to the recommendation page currently served.
_publication_lock = Lock()


def rdf_documents(state, directory, choices):
    with _publication_lock:
        snapshots = tuple((p.parent.name, p.read_bytes()) for p in sorted((state / "learning-coach").glob("*/session.json")))
        profile = state / STORE
        return _documents(directory, encoded(choices), snapshots, profile.read_bytes() if profile.exists() else b"[]")


@lru_cache(maxsize=1)
def _documents(directory, choices, snapshots, profile=b"[]"):
    plans = []
    for session, raw in snapshots:
        plan = json.loads(raw)
        if plan["session"] != session:
            raise ValueError("학습 기록의 세션 ID가 저장 경로와 다릅니다.")
        plans.append(plan)
    graph = learning_graph(plans, directory.name, load_edition(directory), json.loads(profile))
    payload = rdf_payload(directory, json.loads(choices), graph)
    return graph_html(payload), graph.serialize(format="turtle", encoding="utf-8")

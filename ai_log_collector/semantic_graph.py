"""Publish a local RDF edition of a Qwen personal graph with OWL and SHACL."""

from collections import Counter
from importlib.metadata import version
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

from rdflib import Graph, Literal, Namespace, OWL, RDF, RDFS, SH, URIRef, XSD

from .personal_graph import FILENAME, ONTOLOGY
from .sources import atomic_write, digest, encoded, identity


KG = Namespace("urn:personal-kg:vocab:")
NODE = Namespace("urn:personal-kg:node:")
SPAN = Namespace("urn:personal-kg:span:")
SCHEMAS = Path(__file__).with_name("ontology")
CATEGORIES = {"request": KG.Request, "decision": KG.Decision, "constraint": KG.Constraint,
              "proposal": KG.Proposal, "open_question": KG.OpenQuestion, "reported_result": KG.ReportedResult}
ACTORS = {"user": KG.UserActor, "assistant": KG.AssistantActor}


def new_graph() -> Graph:
    graph = Graph()
    for prefix, ns in (("kg", KG), ("node", NODE), ("span", SPAN)):
        graph.bind(prefix, ns)
    return graph


def rdf_data(source: dict) -> Graph:
    if source["schema"] != "personal-web-graph-v1" or source["ontology"] != ONTOLOGY:
        raise ValueError("Unsupported personal graph schema")
    graph = new_graph()
    metadata = source["source"]
    export = URIRef("urn:personal-kg:export:" + metadata["sha256"])
    graph.add((export, RDF.type, KG.Export))
    for key in ("sha256", "archive", "model"):
        graph.add((export, KG[key], Literal(metadata[key])))
    if "company" in metadata:
        graph.add((export, KG.company, Literal(metadata["company"])))
    for key in ("model_revision", "extractor"):
        graph.add((export, KG[key], Literal(source["extraction"][key])))

    resources = {n["id"]: NODE[quote(n["id"], safe="")] for n in source["nodes"]}
    if len(resources) != len(source["nodes"]):
        raise ValueError("Duplicate source node ID")
    for n in source["nodes"]:
        subject = resources[n["id"]]
        kind = n["kind"]
        if kind == "actor":
            cls = ACTORS[n["id"]]
        elif kind == "statement":
            cls = CATEGORIES[n["category"]]
        elif kind in {"message", "conversation", "topic", "concept"}:
            cls = KG[kind.capitalize()]
        else:
            raise ValueError(f"Unknown source node kind {kind}")
        graph.add((subject, RDF.type, cls))
        if n.get("label") is not None:
            graph.add((subject, RDFS.label, Literal(n["label"])))
        for key in ("status", "detail", "native_id", "node_id", "zip_member", "array_index", "role", "source_pointer", "role_inferred", "history_mode"):
            if key in n:
                graph.add((subject, KG[key], Literal(n[key])))
        if n.get("timestamp"):
            graph.add((subject, KG.timestamp, Literal(n["timestamp"], datatype=XSD.dateTime)))
        if n.get("date") and n["date"] != "unknown-date":
            graph.add((subject, KG.date, Literal(n["date"], datatype=XSD.date)))
        if kind == "message":
            graph.add((subject, KG.part_indexes, Literal(json.dumps(n["part_indexes"], separators=(",", ":")))))
        if kind == "conversation":
            graph.add((subject, KG.from_export, export))

    for edge in source["edges"]:
        pred = edge["predicate"]
        if pred not in ONTOLOGY["properties"]:
            raise ValueError(f"Unknown source predicate {pred}")
        subject, obj = resources[edge["source"]], resources[edge["target"]]
        graph.add((subject, KG[pred], obj))
        if pred == "supported_by":
            chunk = edge["chunk_id"]
            start, end = edge["text_range"]
            span = SPAN[quote(chunk, safe="")]
            graph.add((subject, KG.cites, span))
            graph.add((span, RDF.type, KG.EvidenceSpan))
            graph.add((span, KG.source_message, obj))
            graph.add((span, KG.chunk_id, Literal(chunk)))
            graph.add((span, KG.start, Literal(start)))
            graph.add((span, KG.end, Literal(end)))
    return graph


def inferred_types(data: Graph, ontology: Graph) -> Graph:
    from owlrl import DeductiveClosure, OWLRL_Semantics

    closure = ontology + data
    DeductiveClosure(OWLRL_Semantics).expand(closure)
    inferred = new_graph()
    instances = set(data.subjects(RDF.type))
    for cls in ontology.subjects(RDF.type, OWL.Class):
        for subject in closure.subjects(RDF.type, cls):
            triple = (subject, RDF.type, cls)
            if subject in instances and triple not in data:
                inferred.add(triple)
    return inferred


def publish(state: Path) -> dict:
    from pyshacl import validate

    raw = (state / FILENAME).read_bytes()
    ontology_bytes = (SCHEMAS / "personal.ttl").read_bytes()
    shapes_bytes = (SCHEMAS / "shapes.ttl").read_bytes()
    packages = {name: version(name) for name in ("rdflib", "owlrl", "pyshacl")}
    edition = identity("personal-rdf-v1", digest(raw), digest(ontology_bytes), digest(shapes_bytes), packages)
    root = state / "rdf"
    root.mkdir(mode=0o700, exist_ok=True)
    dest = root / edition
    if not dest.exists():
        source = json.loads(raw)
        data = rdf_data(source)
        ontology = Graph().parse(data=ontology_bytes, format="turtle")
        shapes = Graph().parse(data=shapes_bytes, format="turtle")
        conforms, report, _ = validate(data, shacl_graph=shapes, ont_graph=ontology, inference="none")
        if not isinstance(report, Graph):
            raise RuntimeError(f"SHACL validator failed: {report}")
        report_bytes = report.serialize(format="turtle", encoding="utf-8")
        if not conforms:
            failed = root / f"failed-{edition}.ttl"
            atomic_write(failed, report_bytes)
            raise ValueError(f"SHACL constraints failed. Report: {failed}")
        inferred = inferred_types(data, ontology)
        stats = {
            "edition": edition, "source_sha256": digest(raw), "packages": packages,
            "conforms": bool(conforms), "validation_results": len(set(report.objects(None, SH.result))),
            "source_nodes": len(source["nodes"]), "source_edges": len(source["edges"]),
            "asserted_triples": len(data), "inferred_type_triples": len(inferred),
            "inferred_types": dict(Counter(str(cls).removeprefix(str(KG)) for cls in inferred.objects(None, RDF.type))),
            "evidence_links": sum(1 for _ in data.triples((None, KG.cites, None))),
            "evidence_spans": len(set(data.subjects(RDF.type, KG.EvidenceSpan))),
        }
        with TemporaryDirectory(dir=root) as temp:
            bundle = Path(temp) / "edition"
            atomic_write(bundle / "ontology.ttl", ontology_bytes)
            atomic_write(bundle / "shapes.ttl", shapes_bytes)
            atomic_write(bundle / "data.ttl", data.serialize(format="turtle", encoding="utf-8"))
            atomic_write(bundle / "inferred-types.ttl", inferred.serialize(format="turtle", encoding="utf-8"))
            atomic_write(bundle / "validation.ttl", report_bytes)
            atomic_write(bundle / "summary.json", encoded(stats))
            bundle.rename(dest)
    stats = json.loads((dest / "summary.json").read_bytes())
    atomic_write(root / "latest.json", encoded({"edition": edition, "directory": str(dest.resolve())}))
    return stats | {"directory": str(dest.resolve())}

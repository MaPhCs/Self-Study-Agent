"""Project a revision history into a graph linked to the archived evidence spans."""

from urllib.parse import quote

from rdflib import Literal, Namespace, PROV, RDF, RDFS, URIRef, XSD

from .semantic_graph import NODE, SPAN, new_graph


PLAN = Namespace("urn:personal-kg:plan-vocab:")
ACTION_TYPES = {"budget": PLAN.TimeCorrection, "adopted": PLAN.Approval, "rejected": PLAN.Rejection}


def revision_graph(plan: dict):
    graph = new_graph()
    graph.bind("plan", PLAN)
    graph.bind("prov", PROV)
    root = URIRef("urn:personal-kg:plan:" + plan["id"])

    def revision(version):
        return URIRef(f"{root}/v{version}")

    def evidence(eid):
        return URIRef(f"{root}/event/{quote(eid, safe='')}")

    graph.add((root, RDF.type, PLAN.SavedPlan))
    graph.add((root, PLAN.kind, Literal(plan["kind"])))
    graph.add((root, PLAN.currentRevision, revision(plan["version"])))
    for mid in plan["sources"]:
        if plan["edition"]:
            graph.add((revision(1), PROV.wasDerivedFrom, SPAN[mid]))
        else:
            graph.add((revision(1), PLAN.sourceMessageId, Literal(mid)))
    if plan["edition"]:
        graph.add((root, PLAN.sourceEdition, Literal(plan["edition"])))
    for row in plan["revisions"]:
        ver = row["version"]
        subject = revision(ver)
        graph.add((subject, RDF.type, PLAN.Revision))
        graph.add((subject, PLAN.version, Literal(ver)))
        graph.add((subject, PLAN.status, Literal(row["status"])))
        graph.add((subject, RDFS.label, Literal(row["body"].splitlines()[0])))
        if row["budget"] is not None:
            graph.add((subject, PLAN.availableMinutes, Literal(row["budget"])))
        if row["cause_event"]:
            graph.add((subject, PROV.wasRevisionOf, revision(ver - 1)))
            graph.add((subject, PLAN.constraintEvidence, evidence(row["cause_event"])))
        if row["decision_event"]:
            graph.add((subject, PLAN.decisionEvidence, evidence(row["decision_event"])))
    for row in plan["events"]:
        subject = evidence(row["id"])
        graph.add((subject, RDF.type, ACTION_TYPES[row["action"]]))
        graph.add((subject, PROV.wasAttributedTo, NODE.user))
        graph.add((subject, PROV.value, Literal(row["text"])))
        graph.add((subject, PLAN.targetRevision, revision(row["target"])))
        graph.add((subject, PLAN.resultRevision, revision(row["result_version"])))
        graph.add((subject, PLAN.changed, Literal(bool(row["changed"]))))
        graph.add((subject, PLAN.recordedAt, Literal(row["recorded_at"], datatype=XSD.dateTime)))
    return graph

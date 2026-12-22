"""Rebuild the public web export, ask the agent four questions and replay a goal correction."""

import argparse
from contextlib import closing
from importlib.metadata import distributions
import json
from pathlib import Path
import platform
import re
import sqlite3
import subprocess
import sys
from tempfile import mkdtemp
from zipfile import ZipFile, ZipInfo

from pyshacl import validate
from rdflib import Graph, RDF, PROV

from ai_log_collector.examples.personal_ontology.replay_decisions import ask
from ai_log_collector.graph_runtime import MODEL, ROOT, graph_model
from ai_log_collector.plan_rdf import PLAN
from ai_log_collector.semantic_graph import KG, SCHEMAS, SPAN
from ai_log_collector.settings import Config
from ai_log_collector.sources import atomic_write, digest, encoded


HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "chart_rehearsal.json"


def save_json(path, value):
    atomic_write(path, (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode())


def export_record(fixture):
    mapping = {}
    parent = None
    for index, turn in enumerate(fixture["turns"]):
        key = turn["id"]
        mapping[key] = {"parent": parent, "message": {
            "id": key, "author": {"role": turn["role"]}, "create_time": fixture.get("start", 1796083200) + 60 * index,
            "content": {"content_type": "text", "parts": [turn["text"]]}}}
        parent = key
    return {"conversation_id": fixture["conversation_id"], "title": fixture["title"],
            "mapping": mapping, "current_node": parent}


def export_fixture(fixture, path, context=()):
    with ZipFile(path, "x") as archive:
        archive.writestr(ZipInfo("conversations.json"), encoded([export_record(t) for t in (*context, fixture)]))


def cli(module, *args):
    process = subprocess.run([sys.executable, "-m", module, *map(str, args)], capture_output=True,
                             text=True, timeout=360)
    if process.returncode:
        raise RuntimeError(process.stderr[-3000:] or process.stdout[-3000:])
    return process.stdout


def trace(run):
    return [json.loads(line) for line in (run / "trace.jsonl").read_text().splitlines()]


def minutes(body):
    match = re.search(r"^주어진 (\d+)분 중 계획 (\d+)분, 여유 (\d+)분$", body, re.M)
    if match is None:
        return None, None, None
    return tuple(map(int, match.groups()))


def checked_aggregates(answer, observations):
    completion = answer.partition("**완료 확인**")[2].split("조회한 원문")[0]
    numbers = r"(\d+(?:\.\d+)?)"
    for label, values in observations.items():
        pattern = (re.escape(label) + r"\s*[:(]?\s*합계[는가\s:=]*" + numbers
                   + r"(?:개)?[)\s,·/]*(?:이고|이며|이고요|와|과)?\s*(?:" + re.escape(label)
                   + r"\s*)?평균[은이\s:=]*" + numbers)
        matches = re.findall(pattern, completion)
        expected = (sum(values), sum(values) / len(values))
        if not matches or any(tuple(map(float, row)) != expected for row in matches):
            return False
    return True


def run_rehearsal(work, assets):
    fixture = json.loads(FIXTURE.read_bytes())
    sales = "와 ".join(label + " " + ", ".join(f"{v}개" for v in values)
                      for label, values in fixture["observations"].items())
    csv_rows = ["매장,판매량", *(f"{label},{v}" for label, values in fixture["observations"].items() for v in values)]
    for turn in fixture["turns"]:
        turn["text"] = turn["text"].replace("{판매량}", sales).replace("{CSV}", "\n".join(csv_rows))
    expected = fixture["expected"]
    archive = work / "synthetic-export.zip"
    export_fixture(fixture, archive)
    state = work / "state"
    manifest = json.loads((ROOT / "models/qwen4-35b-a3b/manifest.json").read_bytes())
    report = {"model": MODEL, "model_revision": manifest["revision"], "temperature": 0,
              "python": platform.python_version(), "fixture_sha256": digest(FIXTURE.read_bytes()),
              "archive_sha256": digest(archive.read_bytes()), "checks": []}
    # Pin exactly the distributions in the environment that executed the rehearsal.
    packages = sorted({f"{d.metadata['Name']}=={d.version}" for d in distributions()})
    atomic_write(work / "environment.txt", ("\n".join(packages) + "\n").encode())

    def check(name, checks, **details):
        report["checks"].append({"case": name, "checks": checks, **details})
        save_json(work / "results.json", report)
        failed = [key for key, value in checks.items() if not value]
        print(name, "FAIL " + ", ".join(failed) if failed else "OK", flush=True)
        if failed:
            raise RuntimeError(f"{name}: {failed}. See {work / 'results.json'}")

    config_file = work / "server.toml"
    config_file.write_text('device_id="public-demo"\nstate_dir="."\n')
    with graph_model(Config.read(config_file), assets=assets):
        build = cli("ai_log_collector.web_export_graph", archive, "--state", state)
        atomic_write(work / "index.jsonl", build.encode())
        rdf = json.loads(cli("ai_log_collector", "--config", state / "graph.toml", "rdf-export"))
        edition = rdf["edition"]
        with closing(sqlite3.connect(state / "knowledge.sqlite3")) as db:
            rows = db.execute("SELECT id,role,text FROM messages").fetchall()
        stored = {(role, text): mid for mid, role, text in rows}
        ids = {t["id"]: stored[(t["role"], t["text"])] for t in fixture["turns"]}
        check("index", {"fixture_messages": len(rows) == len(ids),
                        "shacl": rdf["conforms"] and rdf["validation_results"] == 0,
                        "owl_types": rdf["inferred_type_triples"] > 0},
              edition=edition, triples=rdf["asserted_triples"], inferred_types=rdf["inferred_type_triples"])
        run = ask(state, fixture["routing_questions"]["direct"], [])
        events = trace(run)
        answer = (run / "answer.md").read_text().partition("\n# 답변\n")[2]
        check("direct", {"route": events[0]["memory_route"] == "direct",
                         "zero_tool_calls": not any(e["event"] == "tool_call" for e in events),
                         "zero_evidence": not events[-1]["consulted"],
                         "answered": "B" in answer and ("6" in answer or "여섯" in answer)},
              run=str(run.relative_to(work)))
        run = ask(state, fixture["routing_questions"]["missing"], [])
        events = trace(run)
        answer = (run / "answer.md").read_text().partition("\n# 답변\n")[2]
        check("missing", {"route": events[0]["memory_route"] == "history",
                          "searched": any(e["event"] == "rdf_result" and e["kind"] == "decision"
                                          and "SHACL" in e["topic"].upper() and e["matches"] == 0 for e in events),
                          "zero_evidence": not events[-1]["consulted"],
                          "withheld": "0건" in answer and "원문 근거를 확인하지 못했습니다" in answer},
              run=str(run.relative_to(work)))
        for kind, question in fixture["questions"].items():
            run = ask(state, question, [])
            events = trace(run)
            answer = (run / "answer.md").read_text().partition("\n# 답변\n")[2]
            source = expected["fact_source" if kind == "fact" else "plan_source"]
            turn = next(t for t in fixture["turns"] if t["id"] == source)
            mid = ids[source]
            checks = {"route": events[0]["memory_route"] == "history",
                      "user_source_opened": events[-1]["consulted"].get(mid) == "user",
                      "rdf_used": any(e["event"] == "rdf_result" and e["edition"] == edition and e["matches"]
                                      for e in events),
                      "completed": events[-1]["finish_reason"] == "stop"}
            if kind == "fact":
                checks["decision"] = expected["tool"] in answer and turn["text"] in answer and mid[:12] in answer
            else:
                budget, total, spare = minutes(answer)
                checks.update(typed_draft=any(e["event"] == "draft_sources" and e["kind"] == kind
                    and mid[:12] in e["ids"] and e["validation_error"] is None for e in events),
                    cited="\n".join("> " + line for line in turn["text"].splitlines()) in answer, budget=budget == expected["original_budget"]
                    and 0 < total <= budget and total + spare == budget,
                    usable=all(title in answer for title in ("미채택 초안", "**실행 순서**", "**산출물**", "**완료 확인**")))
                checks["computed_aggregates"] = checked_aggregates(answer, fixture["observations"])
                if kind == "inquiry":
                    section = answer.partition("**가설과 판별 기준**")[2].partition("**비교 조건**")[0]
                    hypotheses = [s for s in section.splitlines() if s.startswith("- ")]
                    checks["two_hypotheses"] = len(hypotheses) == 2 and any(
                        re.search("집계|합계|평균", h) and re.search("표시|순서|위치|정렬", other)
                        for h, other in (hypotheses, hypotheses[::-1]))
                    checks["experiment"] = "**비교 조건**" in answer
            check(kind, checks, run=str(run.relative_to(work)), source=mid)
            if kind == "goal":
                goal = run.name
                original_total = total
                original_deliverable = answer.partition("**산출물**")[2].partition("**완료 확인**")[0].strip()

        def plan(*options):
            return cli("ai_log_collector.personal_agent", "--state", state, "--plan", goal, *options)

        log = plan("--replay", HERE / "time_change.jsonl")
        atomic_write(work / "time-results.jsonl", log.encode())
        changes = [json.loads(line) for line in log.splitlines()]
        edited = changes[0].get("proposal", "")
        budget, total, spare = minutes(edited)
        new_deliverable = edited.partition("**산출물**")[2].partition("**완료 확인**")[0].strip()
        chart_terms = "그래프|차트|막대그림"
        table_only = "표" in new_deliverable and (not re.search(chart_terms, new_deliverable)
            or re.search("미루|미룬|제외|생략|다음|보류", new_deliverable))
        check("correction", {"budget": budget == expected["revised_budget"] and 0 < total <= budget
                            and total + spare == budget, "reduced": total is not None and total < original_total,
                            "scope_reduced": bool(re.search(chart_terms, original_deliverable) and table_only),
                            "changes": [e["changed"] for e in changes] == expected["changes"],
                            "one_proposal": sum("proposal" in e for e in changes) == 1,
                            "repeat": changes[1]["replayed"] and all(e["version"] == 2 for e in changes)},
              old_minutes=original_total, new_minutes=total, plan=goal)
        decision = fixture["decision_event"]
        result = json.loads(plan("--revision", decision["revision"], "--event-id", decision["id"], decision["text"]))
        history = json.loads(plan())["plans"][0]
        save_json(work / "goal-history.json", history)
        run = ask(state, fixture["followup"], [])
        inquiries = [e for e in trace(run) if e["event"] == "plan_lookup" and e["kind"] == "goal" and e["adopted_only"]]
        current_list = json.loads(cli("ai_log_collector.personal_agent", "--state", state, "--list-adopted"))
        check("rejection", {"rejected": result.get("status") == history["status"] == "rejected",
                            "revision": len(history["revisions"]) == history["version"] == expected["rejected_revision"],
                            "decision_source": history["revisions"][-1]["decision_event"] == decision["id"],
                            "adopted_after_restart": current_list["plans"] == expected["adopted_goals"],
                            "agent_query": bool(inquiries) and all(e["results"] == [] for e in inquiries)
                                and "채택된 계획 0건" in (run / "answer.md").read_text()},
              run=str(run.relative_to(work)))
        turtle = plan("--rdf")
        atomic_write(work / "goal.ttl", turtle.encode())
        graph = Graph().parse(data=turtle, format="turtle")
        conforms, _, _ = validate(graph, shacl_graph=str(SCHEMAS / "plan-shapes.ttl"))
        data = Graph().parse(state / "rdf" / edition / "data.ttl", format="turtle")
        first, = graph.subjects(PROV.wasDerivedFrom, SPAN[ids[expected["plan_source"]]])
        current, = graph.objects(None, PLAN.currentRevision)
        source_nodes = set(data.objects(SPAN[ids[expected["plan_source"]]], KG.source_message))
        check("provenance", {"plan_shacl": bool(conforms), "version_chain": (current, PROV.wasRevisionOf, first) in graph,
                             "original_span": len(source_nodes) == 1 and any(
                                 (node, RDF.type, KG.Message) in data for node in source_nodes)},
              triples=len(graph))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-parent", type=Path, required=True)
    parser.add_argument("--assets", type=Path, default=ROOT,
                        help="Prepared ai_log_collector directory containing models and llama.cpp runtime")
    args = parser.parse_args()
    work = Path(mkdtemp(dir=args.output_parent, prefix="rehearsal-")).resolve()
    print(work, flush=True)
    run_rehearsal(work, args.assets.resolve())


if __name__ == "__main__":
    main()

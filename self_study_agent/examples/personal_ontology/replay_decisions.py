"""Replay public project decisions through the local collector and Deep Agents."""

from collections import defaultdict
from contextlib import closing
import argparse
from importlib.metadata import version
from pathlib import Path
import json
import subprocess
import sys
from tempfile import mkdtemp

from self_study_agent.graph_runtime import MODEL, ROOT, graph_model
from self_study_agent.knowledge import Knowledge
from self_study_agent.project_graph import VERSION, bind, index_bound, prepare
from self_study_agent.settings import Config
from self_study_agent.sources import Snapshot, atomic_write, digest, encoded, normalize
from self_study_agent.summaries import summarize


FIXTURE = Path(__file__).with_name("model_decisions.json")


def ingest_stage(library, messages):
    groups = defaultdict(list)
    for message in messages:
        groups[message["project"], message["conversation"]].append(message)
    bindings, ids = [], {}
    for (project, conversation), rows in groups.items():
        records = [{k: row[k] for k in ("id", "role", "timestamp", "content")} for row in rows]
        data = {"conversation_id": conversation, "messages": records}
        snapshot = Snapshot.capture("demo-pc", "public", "conversation_json", conversation + ".json", encoded(data))
        snapshot.save(library.config.state / "archive")
        for row, message in zip(rows, normalize(snapshot), strict=True):
            ids[row["id"]] = message.id
            bindings.append((project, message.conversation))
    report = library.ingest()
    if report["errors"]:
        raise RuntimeError(report)
    for project, conversation in set(bindings):
        bind(library.db, project, conversation)
    return ids


def ask(state, question, options):
    cmd = [sys.executable, "-m", "self_study_agent.personal_agent", "--state", str(state),
           "--model", MODEL, "--port", "8035", "--save-run", *options, question]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode:
        raise RuntimeError(result.stderr[-2000:])
    return Path(next(line.removeprefix("실행 기록 ") for line in result.stderr.splitlines()
                     if line.startswith("실행 기록 "))).resolve()


def assess(path, case, method):
    events = [json.loads(line) for line in (path / "trace.jsonl").read_text().splitlines()]
    completed = events[-1]
    expected = set(case["expected_sources"])
    opened = expected.intersection(completed["consulted"])
    result = {"required_opened": len(opened), "required_total": len(expected)}
    if method == "graph":
        decision, = [e for e in events if e["event"] == "project_decision"]
        answer = (path / "answer.md").read_text().split("# 답변\n", 1)[1]
        evidence = {r["message_id"] for r in decision["evidence"]}
        checks = {
            "state": (decision["status"], decision["selected"]) == (case["expected_status"], case["expected_selected"]),
            "project": decision["project"] == case["project"],
            "evidence": expected == evidence == opened,
            "quoted": all(r["quote"] in answer and r["message_id"] in answer for r in decision["evidence"]),
            "clarification": decision["status"] != "conflict" or answer.rstrip().endswith("?"),
            "finished": completed["finish_reason"] == "stop",
        }
        result.update(status=decision["status"], selected=decision["selected"],
                      checks=checks, passed=all(checks.values()))
    return result


def write_results(state, report):
    atomic_write(state / "results.json", (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode())
    lines = ["# 프로젝트별 모델 선택 재생 결과", "",
             f"로컬 모델 `{MODEL}`로 합성 대화를 색인하고 같은 질문을 두 경로로 실행했다. "
             "원문 수는 각 질문에서 사전에 지정한 근거 중 실제로 연 건수다.", "",
             "| 사례 | 프로젝트 | 그래프 판정 | 그래프 원문 | 요약 원문 | 실제 답변 |",
             "|---|---|---|---|---|---|"]
    for row in report["results"]:
        g, s = row["graph"], row["summary"]
        links = f"[그래프]({g['run']}/answer.md) · [요약]({s['run']}/answer.md)"
        lines.append(f"| {row['stage']} | {row['project']} | {g['status']} · {g['selected'] or '미확정'} | "
                     f"{g['required_opened']}/{g['required_total']} | {s['required_opened']}/{s['required_total']} | {links} |")
    lines.extend(["", "각 답변 폴더의 `trace.jsonl`에 도구 호출과 원문 조회가 있다. "
                  "[자동 검사 항목과 모델·입력 버전](results.json)"])
    atomic_write(state / "results.md", ("\n".join(lines) + "\n").encode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_parent", type=Path, nargs="?", help="Parent directory for a fresh replay")
    state = Path(mkdtemp(prefix="personal-decisions-", dir=parser.parse_args().output_parent)).resolve()
    print(state, flush=True)
    fixture = json.loads(FIXTURE.read_text())
    settings = state / "graph.toml"
    settings.write_text('device_id = "demo-pc"\nstate_dir = "."\n[llm]\nenabled = true\nmodel = "' + MODEL + '"\n')
    config = Config.read(settings)
    manifest = ROOT / "models/qwen4-35b-a3b/manifest.json"
    report = {"model": MODEL, "temperature": 0, "graph_version": VERSION, "slot": fixture["slot"],
              "local_model_manifest": json.loads(manifest.read_text()) if manifest.is_file() else None,
              "packages": {p: version(p) for p in ("deepagents", "langchain", "langchain-openai", "fastmcp")},
              "fixture_sha256": digest(FIXTURE.read_bytes()), "results": []}
    ids = {}
    with graph_model(config) as local, closing(Knowledge(local)) as library:
        prepare(library.db)
        for stage in fixture["stages"]:
            ids.update(ingest_stage(library, stage["messages"]))
            indexed = index_bound(library)
            summary = summarize(library)
            if indexed["errors"] or summary["errors"]:
                raise RuntimeError({"graph": indexed["errors"], "summary": summary["errors"]})
            for case in stage["checks"]:
                project = case["project"]
                question = f"{project} 프로젝트에서 " + fixture["question"].removeprefix("이 프로젝트의 ")
                row = {"stage": stage["name"], "project": project, "question": question,
                       "expected_status": case["status"], "expected_selected": case["selected"],
                       "expected_sources": [ids[k] for k in case["sources"]]}
                for method, options in [("graph", ["--project", project, "--decision-slot", fixture["slot"]]),
                                        ("summary", [])]:
                    path = ask(state, question, options)
                    row[method] = {"run": str(path.relative_to(state)), **assess(path, row, method)}
                report["results"].append(row)
                print(stage["name"], project, flush=True)
                write_results(state, report)
    if not all(row["graph"]["passed"] for row in report["results"]):
        raise SystemExit(f"합격 조건과 다른 결과가 있습니다. {state / 'results.md'}")
    return state


if __name__ == "__main__":
    main()

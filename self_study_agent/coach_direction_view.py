"""Local viewer for the learning questions supported by the learner's own graph."""

from argparse import Namespace
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sqlite3
from threading import Lock
from urllib.parse import quote

from .coach_api_feedback import make_feedback
from .coach_checkins import CheckinClock, checkin_inbox, korean_today
from .coach_review import attempts, read, write_workspace
from .coach_units import question_options
from .coach_course import planning_context
from .coach_journal import ACTIVE_GOAL_LIMIT, saved_plans
from .coach_profile import offline_workspace, review_profile, update_profile, versions
from .learning_coach import grade_local, local_judgment, run_coach, suggestions, view
from .settings import identifier
from .sources import atomic_write, digest, encoded


def rdf_directory(state):
    root = state / "rdf"
    edition = read(root / "latest.json")["edition"]
    if not re.fullmatch("[0-9a-f]{64}", edition):
        raise ValueError("올바르지 않은 RDF 판입니다.")
    return root / edition


def publish(state: Path, choices, *, directory=None, has_journey=False, api_feedback=False):
    directory = directory or rdf_directory(state)
    edition = directory.name
    info = read(directory / "summary.json")
    raw = (state / "knowledge_graph.json").read_bytes()
    if (info["source_sha256"] != digest(raw) or info["edition"] != edition or not info["conforms"] or
            any(c["source"]["edition"] != edition for c in choices)):
        raise ValueError("추천과 그래프의 판이 다릅니다. RDF를 다시 발행한 뒤 실행하세요.")
    graph = json.loads(raw)
    rows = {c["source"]["chunk_id"]: c["source"] for c in choices}
    evidence = [e for e in graph["edges"] if e.get("chunk_id") in rows and e["predicate"] == "supported_by"]
    if set(rows) != {e["chunk_id"] for e in evidence}:
        raise ValueError("원문 구간이 그래프와 연결되지 않았습니다.")
    statements = {e["source"] for e in evidence}
    messages = {e["target"] for e in evidence}
    edges = evidence + [e for e in graph["edges"] if
                        (e["source"] in messages and e["predicate"] in ("in_conversation", "authored_by"))
                        or (e["source"] in statements and e["predicate"] in ("mentions_topic", "mentions_concept"))
                        or (e["target"] in statements and e["predicate"] in ("requested", "decided"))]
    ids = {e[k] for e in edges for k in ("source", "target")}
    nodes = [n for n in graph["nodes"] if n["id"] in ids]
    excerpts = {mid: {"text": s["quote"], "role": s["role"], "length": len(s["quote"])} for mid, s in rows.items()}
    payload = {"apiFeedback": api_feedback, "offline": offline_workspace(versions(state)), "directions": choices, "model": graph["source"]["model"],
               "graph": {"nodes": nodes, "edges": edges, "excerpts": excerpts, "edition": edition,
                         "conforms": info["conforms"], "violations": info["validation_results"]}}
    from .coach_rdf_view import rdf_documents
    html, turtle = rdf_documents(state, directory, choices)
    atomic_write(state / "coach-directions/learning.ttl", turtle)
    atomic_write(state / "coach-directions/rdf.html", html)
    if has_journey:
        payload["hasJourney"] = True
    payload["graph"]["rdfExplorer"] = True
    return write_workspace(state / "coach-directions/index.html", payload, local_actions=True)


PLAN_PATH = re.compile(r"/plans/([a-zA-Z0-9_-]{1,80})(?:/(accept|revise|reject|diagnose|answer|dismiss-check-in|report-time|apply-pacing|save-log|delete-log|open-final|final-answer|final-choice))?")
PROFILE_PATH = re.compile(r"/whoami(?:/([1-9][0-9]{0,8}))?")
model_lock = Lock()


def plan_detail(state, session):
    plan = read(state / "learning-coach" / identifier(session) / "session.json")
    result = {**view(plan), "history": attempts(plan)}
    if plan["status"] == "draft":
        result["capacity"] = {"active": sum(p["status"] in ("active", "final") for p in saved_plans(state)), "limit": ACTIVE_GOAL_LIMIT}
    return result


def plan_summaries(state):
    rows = []
    for plan in saved_plans(state):
        rows.append({"session": plan["session"], "question": plan["question"], "status": plan["status"],
                     "title": plan["goal"] if plan.get("design") else plan["question"], "updated": plan["events"][-1]["at"]})
    return sorted(rows, key=lambda row: (row["updated"], row["session"]), reverse=True)


def schedule_fields(body):
    days = body.get("days")
    if not isinstance(days, list) or len(days) != 2 or not all(isinstance(day, str) for day in days):
        raise ValueError("두 학습일이 필요합니다.")
    if type(body.get("minutes")) is not int or not 1 <= body["minutes"] <= 1440:
        raise ValueError("회당 가능한 시간을 1~1440분으로 정하세요.")
    return {"days": days, "minutes": body["minutes"]}


class GradingUnavailable(RuntimeError):
    pass


class CoachHTTPServer(ThreadingHTTPServer):
    def __init__(self, address, handler, clock):
        self.clock = clock
        super().__init__(address, handler)

    def service_actions(self):
        super().service_actions()
        self.clock.poll()


class DirectionHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, state, page, choices, directory=None, journey_pages=None, feedback=None, **kwargs):
        self.journey_pages = journey_pages or {}
        self.feedback = feedback
        self.directory = directory
        self.state, self.page, self.choices = state, page, choices
        super().__init__(*args, **kwargs)

    def reply(self, status, body, kind="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", kind if kind in ("image/png","application/zip") else kind + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if not self.allowed_host():
            return self.reply(403, b"{}")
        if self.path in self.journey_pages:
            body, kind = self.journey_pages[self.path]
            return self.reply(200, body, kind)
        if self.path in ("/", "/index.html"):
            return self.reply(200, self.page.read_bytes().replace(b'data-local-plans="disabled"', b'data-local-plans="enabled"', 1), "text/html")
        if self.path in ("/rdf.html", "/learning.ttl") and self.directory is not None:
            from .coach_rdf_view import rdf_documents
            try:
                html, turtle = rdf_documents(self.state, self.directory, self.choices)
            except (ValueError, KeyError, OSError) as error:
                return self.reply(503, encoded({"error": str(error)}))
            if self.path == "/rdf.html":
                return self.reply(200, html, "text/html")
            return self.reply(200, turtle, "text/turtle")
        path = PLAN_PATH.fullmatch(self.path)
        profile_path = PROFILE_PATH.fullmatch(self.path)
        if not profile_path and self.path not in ("/plans", "/study-overview", "/check-ins", "/planning-context", "/api-feedback") and (not path or path[2]):
            return self.reply(404, b"{}")
        if self.headers.get("X-Coach-View") != "personal":
            return self.reply(403, b"{}")
        try:
            if self.path == "/api-feedback":
                if not self.feedback:
                    return self.reply(404, b"{}")
                return self.reply(200, encoded({"cadence": self.feedback.backend.cadence, "rows": self.feedback.recent()}))
            if profile_path:
                result = review_profile(self.state, int(profile_path[1]) if profile_path[1] else None)
            elif self.path == "/planning-context":
                result = planning_context(self.state)
            elif self.path == "/check-ins":
                result = checkin_inbox(self.state, korean_today())
            elif self.path in ("/plans", "/study-overview"):
                rows = plan_summaries(self.state)
                result = rows if self.path == "/plans" else {"plans": rows, "limit": ACTIVE_GOAL_LIMIT}
            else:
                result = plan_detail(self.state, path[1])
            self.reply(200, encoded(result))
        except ValueError as error:
            self.reply(400, encoded({"error": str(error)}))
        except sqlite3.Error:
            self.reply(503, encoded({"error": "저장 기록을 일시적으로 읽지 못했습니다."}))
        except FileNotFoundError:
            self.reply(404, encoded({"error": "이 학습 계획을 찾을 수 없습니다."}))

    def grade(self, context):
        try:
            with model_lock:
                return grade_local(self.state, context)
        except Exception as error:
            raise GradingUnavailable("선택한 모델의 판정을 마치지 못했습니다. 같은 답안으로 다시 제출할 수 있습니다.") from error

    def draft_profile(self, pool):
        from .coach_profile_agent import draft_profile
        try:
            with model_lock:
                return local_judgment(self.state, draft_profile, pool)
        except Exception as error:
            raise GradingUnavailable("선택한 모델이 원문을 확인한 초안을 완성하지 못했습니다. 다시 시도해 주세요.") from error

    def design(self, context):
        from .coach_course_agent import draft_course
        try:
            with model_lock:
                return local_judgment(self.state, draft_course, context)
        except Exception as error:
            raise GradingUnavailable("코치가 학습 설계를 마치지 못했습니다. 같은 조건으로 다시 시도해 주세요.") from error

    def exam(self, context):
        from .coach_course_agent import draft_final
        try:
            with model_lock:
                return local_judgment(self.state, draft_final, context)
        except Exception as error:
            raise GradingUnavailable("최종 테스트의 새 사례를 준비하지 못했습니다. 다시 시도할 수 있습니다.") from error

    def do_POST(self):
        path = PLAN_PATH.fullmatch(self.path)
        if self.path not in ("/plans", "/question-options", "/whoami", "/api-feedback") and (not path or not path[2]):
            return self.reply(404, b"{}")
        if not self.allowed_host() or self.headers.get("Origin") != f"http://127.0.0.1:{self.server.server_port}":
            return self.reply(403, b"{}")
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536 or self.headers.get_content_type() != "application/json":
                raise ValueError("학습 화면에서 입력한 JSON이 필요합니다.")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError("올바른 학습 입력이 필요합니다.")
            if self.path == "/api-feedback":
                if not self.feedback:
                    return self.reply(404, b"{}")
                event = identifier(body["event"])
                result = self.feedback.request(korean_today(), event=event, question=body["question"])
                return self.reply(200, encoded(result))
            if self.path == "/whoami":
                if body.get("action") == "generate" and self.directory is None:
                    raise ValueError("프로필을 만들 그래프 판이 필요합니다.")
                update_profile(self.state, self.directory.name if self.directory else None, body, self.draft_profile)
                result = review_profile(self.state)
                return self.reply(200, encoded(result))
            if self.path == "/question-options":
                result = question_options(body.get("question"))
                result["profile_revision"] = len(versions(self.state))
                return self.reply(200, encoded(result))
            if self.path == "/plans":
                if "profile_item" in body:
                    if any(k in body for k in ("question", "source", "edition")) or type(body.get("profile_revision")) is not int:
                        raise ValueError("방향을 선택한 WhoAmI의 항목과 판을 확인하세요.")
                    fields = {"source": None, "chosen_unit": body["unit"], "profile_item": identifier(body["profile_item"])}
                elif "question" in body:
                    if "source" in body or "edition" in body or not isinstance(body.get("unit"), str):
                        raise ValueError("직접 입력한 질문과 선택한 단원을 확인해 주세요.")
                    fields = {"source": None, "question": body["question"], "chosen_unit": body["unit"]}
                else:
                    choice = next((c for c in self.choices if c["source"]["chunk_id"] == body.get("source")
                                   and c["unit"] == body.get("unit") and c["source"]["edition"] == body.get("edition")), None)
                    if not choice:
                        raise ValueError("표시된 추천과 요청의 근거가 일치하지 않습니다.")
                    fields = {"source": body["source"], "expected_choice": choice}
                if "profile_revision" in body:
                    fields["profile_revision"] = body["profile_revision"]
                if "design" in body:
                    if not isinstance(body["design"], dict) or "days" in body or "minutes" in body:
                        raise ValueError("목표와 학습 조건을 확인하세요.")
                    fields["design"] = body["design"]
                else:
                    fields.update(schedule_fields(body))
                args = Namespace(command="plan", state=self.state, session=body["session"], **fields)
                return self.reply(201, encoded(run_coach(args, designer=self.design)))
            session, command = path.groups()
            if command in ("open-final", "final-answer", "final-choice"):
                fields = {"event": identifier(body["event"]), "version": body["version"]}
                if command == "final-answer":
                    fields["text"] = body["text"]
                if command == "final-choice":
                    fields["choice"] = body["choice"]
            elif command in ("save-log", "delete-log"):
                fields = {"entry": body["entry"], "version": body["version"]}
                if command == "save-log":
                    fields.update({key: body[key] for key in ("day", "stage", "minutes", "activity")})
                    fields["outcome"] = body.get("outcome", "")
            elif command == "dismiss-check-in":
                fields = {"task": identifier(body["task"])}
            elif command in ("answer", "diagnose"):
                if not isinstance(body.get("text"), str) or not 0 < len(body["text"].strip()) <= 8000:
                    raise ValueError("답안은 1~8000자로 입력하세요.")
                fields = {"event": identifier(body["event"]), "text": body["text"]}
                if command == "answer":
                    fields["task"] = identifier(body["task"])
                elif type(body.get("revision")) is int:
                    fields["revision"] = body["revision"]
                else:
                    raise ValueError("진단에 사용한 초안 버전이 필요합니다.")
            else:
                if type(body.get("revision")) is not int:
                    raise ValueError("화면에 표시된 계획 버전이 필요합니다.")
                fields = {"revision": body["revision"]}
                if command == "report-time":
                    fields.update(stage=body["stage"], minutes=body["minutes"])
                if command == "accept":
                    if type(body.get("use_diagnosis", False)) is not bool:
                        raise ValueError("채택할 권장안을 확인하세요.")
                    fields["use_diagnosis"] = body.get("use_diagnosis", False)
                if command == "revise":
                    if "calendar" in body:
                        if not isinstance(body["calendar"], dict) or not plan_detail(self.state, session).get("design"):
                            raise ValueError("목표 기반 계획의 일정 정보를 확인하세요.")
                        fields["calendar"] = body["calendar"]
                    else:
                        fields.update(schedule_fields(body))
            result = run_coach(Namespace(command=command, state=self.state, session=session, **fields), grader=self.grade, examiner=self.exam)
            detail = plan_detail(self.state, session)
            if result.get("action") == "silent":
                detail["notice"] = result["reason"]
            self.reply(200, encoded(detail))
        except GradingUnavailable as error:
            self.reply(503, encoded({"error": str(error)}))
        except RuntimeError:
            self.reply(409, encoded({"error": "다른 변경을 처리하고 있습니다. 잠시 후 다시 확인하세요."}))
        except (ValueError, TypeError, KeyError, OSError, sqlite3.Error) as error:
            self.reply(400, encoded({"error": str(error)}))


def journey_files(directory):
    files = {"index.html":"text/html","rdf.html":"text/html","learning.ttl":"text/turtle"}
    report = read(directory/"report.json")
    if report.get("hasSnapshots"):
        files.update({"snapshots/index.html":"text/html","snapshots/스냅샷_모음.zip":"application/zip"})
        for frame in report["frames"]:
            stem = frame["stem"]
            if not re.fullmatch(r"[0-9]{2}_[가-힣A-Za-z0-9_]+", stem):
                raise ValueError("시연 스냅샷 파일명을 확인하세요.")
            files[f"snapshots/{stem}.png"] = "image/png"
            files[f"snapshots/{stem}.json"] = "application/json"
    pages = {"/journey/" + quote(name): ((directory / name).read_bytes(), kind) for name, kind in files.items()}
    pages["/journey/"] = pages["/journey/index.html"]
    return pages


def open_directions(state, port, journey=None):
    pages = journey_files(journey) if journey else {}
    choices = suggestions(state)
    directory = rdf_directory(state)
    feedback = make_feedback(state) if port is not None else None
    target = publish(state, choices, directory=directory, has_journey=bool(pages), api_feedback=bool(feedback))
    print(target, flush=True)
    if port is not None:
        handler = partial(DirectionHandler, state=state, page=target, choices=choices, directory=directory, journey_pages=pages, feedback=feedback)
        with CoachHTTPServer(("127.0.0.1", port), handler, CheckinClock(state, feedback=feedback)) as server:
            server.service_actions()
            print(f"http://127.0.0.1:{server.server_port}/", flush=True)
            server.serve_forever()

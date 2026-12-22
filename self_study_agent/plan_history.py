"""Version saved personal plans and keep explicit user decisions with their evidence."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sqlite3

from .sources import now


RUN_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}")
LABELS = {"learning": "학습 실습", "goal": "목표", "inquiry": "탐구 방향"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, sources TEXT NOT NULL, edition TEXT);
CREATE TABLE IF NOT EXISTS revisions (
    plan_id TEXT NOT NULL REFERENCES plans(id), version INTEGER NOT NULL,
    budget INTEGER, body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'proposed',
    cause_event TEXT, decision_event TEXT, model TEXT, PRIMARY KEY(plan_id,version));
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES plans(id), target INTEGER NOT NULL,
    text TEXT NOT NULL, action TEXT NOT NULL, result_version INTEGER NOT NULL,
    changed INTEGER NOT NULL, recorded_at TEXT NOT NULL);
"""


@dataclass(frozen=True)
class PlanEvent:
    id: str
    revision: int
    text: str
    role: str = "user"

    def interpret(self) -> tuple[str, int | None]:
        if self.role != "user" or type(self.revision) is not int or self.revision < 1:
            raise ValueError("사용자 발언과 양의 정수인 대상 판 번호가 필요합니다.")
        if not isinstance(self.id, str) or not self.id.strip() or not isinstance(self.text, str):
            raise ValueError("이벤트 ID와 사용자 원문이 필요합니다.")
        statement = " ".join(self.text.strip().rstrip(".!。").split())
        budget = re.fullmatch(
            r"(?:(?:오늘은?|지금은?|이번에는|이번엔)\s*)?"
            r"(?:(?:쓸 수 있는 시간은|가용 시간은|가능한 시간은)\s*)?"
            r"([1-9][0-9]*)\s*분(?:밖에\s*안\s*돼요?|(?:만)?\s*(?:가능해요?|가능합니다|가능하다|가능해졌어|"
            r"할 수 있어요?|돼요?|이야|이에요|입니다))", statement)
        if budget:
            minutes = int(budget[1])
            if minutes > 1440:
                raise ValueError("하루 가용 시간은 1440분 이내로 입력하세요.")
            return "budget", minutes
        for action, verb in (("adopted", "승인|채택"), ("rejected", "거절")):
            if re.fullmatch(r"(?:(?:이|그|이번)\s*)?(?:(?:수정안|변경안|계획|목표|초안)(?:을|를|은|는)?\s*)?"
                            rf"(?:{verb})(?:해|해요|할게|할게요|합니다|한다|하겠습니다)?", statement):
                return action, None
        raise ValueError("시간 정정 또는 승인·거절이 명확하지 않습니다. 예: 오늘은 15분만 가능해 / 이 변경안을 승인해 / 거절")

    @classmethod
    def from_record(cls, state: Path, message_id: str, revision: int):
        if not re.fullmatch(r"[0-9a-f]{12,64}", message_id):
            raise ValueError("수집된 사용자 원문의 전체 ID 또는 12자 이상의 접두어가 필요합니다.")
        uri = (state / "knowledge.sqlite3").resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            rows = db.execute("SELECT id, text, role FROM messages WHERE id GLOB ? LIMIT 2",
                              (message_id + "*",)).fetchall()
        if len(rows) != 1:
            raise ValueError("한 건의 원문을 식별하지 못했습니다.")
        mid, text, role = rows[0]
        return cls(mid, revision, text, role)


def database(state: Path) -> Path:
    return state / "plan-history" / "plans.sqlite3"


@contextmanager
def connection(state: Path, *, write=False):
    path = database(state)
    if write:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    uri = path.resolve().as_uri() + ("?mode=rwc" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        if write:
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
        else:
            db.execute("BEGIN")
        yield db


def saved_plan(state: Path, run: str) -> dict:
    if not RUN_ID.fullmatch(run):
        raise ValueError("agent-runs에 저장된 실행 ID가 필요합니다.")
    path = state / "agent-runs" / run
    try:
        events = [json.loads(line) for line in (path / "trace.jsonl").read_text().splitlines()]
        answer = (path / "answer.md").read_text().partition("\n# 답변\n")[2]
    except FileNotFoundError as error:
        raise ValueError("대상 계획의 저장된 실행을 찾지 못했습니다.") from error
    sources = next((e for e in events if e["event"] == "draft_sources"), {})
    kind = sources.get("kind")
    if kind not in LABELS or sources.get("validation_error", True) is not None:
        raise ValueError("검증을 통과한 학습·탐구·목표 초안만 연결할 수 있습니다.")
    if not events or events[-1].get("event") != "completed":
        raise ValueError("완료된 실행이 필요합니다.")
    consulted = events[-1]["consulted"]
    ids = []
    for prefix in sources["ids"]:
        matches = [key for key, role in consulted.items() if key.startswith(prefix) and role == "user"]
        if len(matches) != 1:
            raise ValueError("초안의 사용자 근거를 확인할 수 없습니다.")
        ids.extend(matches)
    if not ids:
        raise ValueError("사용자 원문 근거가 없는 초안입니다.")
    heading = f"## {LABELS[kind]} 제안 · 미채택 초안\n"
    _, found, content = answer.rpartition("\n" + heading)
    if not found:
        raise ValueError("저장된 초안 본문을 확인할 수 없습니다.")
    body = content.rsplit("\n조회한 원문\n", 1)[0].strip()
    budget = re.search(r"^주어진 (\d+)분 중 계획 \d+분, 여유 \d+분$", body, re.M)
    return {"kind": kind, "sources": ids, "budget": int(budget[1]) if budget else None,
            "edition": next((e["edition"] for e in events if e["event"] == "rdf_result"), None),
            "model": next((e["model"] for e in events if e["event"] == "run"), None), "body": body}


def register(state: Path, run: str) -> None:
    with connection(state, write=True) as db:
        if db.execute("SELECT 1 FROM plans WHERE id=?", (run,)).fetchone():
            return
        plan = saved_plan(state, run)
        db.execute("INSERT INTO plans VALUES(?,?,?,?)",
                   (run, plan["kind"], json.dumps(plan["sources"]), plan["edition"]))
        db.execute("INSERT INTO revisions(plan_id,version,budget,body,model) VALUES(?,1,?,?,?)",
                   (run, plan["budget"], plan["body"], plan["model"]))


def query_plans(state: Path, plan_id: str = "", adopted_only: bool = False) -> dict:
    if not database(state).is_file():
        return {"plans": []}
    with connection(state) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='events'").fetchone():
            return {"plans": []}
        if plan_id:
            root = db.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
            if not root:
                return {"plans": []}
            revisions = [dict(r) for r in db.execute(
                "SELECT * FROM revisions WHERE plan_id=? ORDER BY version", (plan_id,))]
            latest = revisions[-1]
            if adopted_only and latest["status"] != "adopted":
                return {"plans": []}
            events = [dict(r) for r in db.execute("SELECT * FROM events WHERE plan_id=? ORDER BY rowid", (plan_id,))]
            return {"plans": [{**dict(root), "sources": json.loads(root["sources"]), "version": latest["version"],
                               "status": latest["status"], "revisions": revisions, "events": events}]}
        rows = db.execute("""
            SELECT p.id, p.kind, r.version, r.status, r.budget, r.decision_event, r.cause_event,
                   substr(r.body,1,instr(r.body || char(10),char(10))-1) AS title
            FROM plans p JOIN revisions r ON r.plan_id=p.id
            WHERE r.version=(SELECT MAX(version) FROM revisions WHERE plan_id=p.id)
              AND (?=0 OR r.status='adopted') ORDER BY p.id""", (adopted_only,))
        return {"plans": [dict(row) for row in rows]}


def transition(db, run, event, action, budget, replacement=None, model=None):
    prior = db.execute("SELECT * FROM events WHERE id=?", (event.id,)).fetchone()
    if prior:
        if (prior["plan_id"], prior["target"], prior["text"]) != (run, event.revision, event.text):
            raise ValueError("이미 다른 발언에 사용된 이벤트 ID입니다.")
        return {"version": prior["result_version"], "changed": False, "replayed": True}
    current = db.execute("SELECT * FROM revisions WHERE plan_id=? ORDER BY version DESC LIMIT 1", (run,)).fetchone()
    version = current["version"]
    if event.revision > version:
        raise ValueError("존재하지 않는 판을 지정했습니다.")
    same_budget = action == "budget" and current["budget"] == budget
    if event.revision != version and not same_budget:
        raise ValueError(f"이 발언의 대상은 이전 판입니다. 현재 판은 {version}입니다.")
    changed = False
    if action == "budget" and not same_budget:
        if current["status"] == "rejected":
            raise ValueError("거절된 계획입니다. 새 목표 초안을 선택하세요.")
        if replacement is None:
            return {"needs_revision": True, "current": dict(current)}
        version += 1
        db.execute("INSERT INTO revisions(plan_id,version,budget,body,cause_event,model) VALUES(?,?,?,?,?,?)",
                   (run, version, budget, replacement, event.id, model))
        changed = True
    elif action != "budget" and current["status"] != action:
        if current["status"] != "proposed":
            raise ValueError("이 판에는 이미 확정된 승인·거절 기록이 있습니다.")
        db.execute("UPDATE revisions SET status=?, decision_event=? WHERE plan_id=? AND version=?",
                   (action, event.id, run, version))
        changed = True
    db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?)",
               (event.id, run, event.revision, event.text, action, version, int(changed), now()))
    result = {"version": version, "changed": changed, "replayed": False}
    if changed:
        if action == "budget":
            result.update(status="proposed", budget=budget, proposal=replacement)
        else:
            result.update(status=action, budget=current["budget"])
    return result


async def apply_event(state: Path, run: str, event: PlanEvent, revise, model: str) -> dict:
    action, budget = event.interpret()
    register(state, run)
    with connection(state, write=True) as db:
        result = transition(db, run, event, action, budget)
    if result.get("needs_revision"):
        parent = result["current"]
        with connection(state) as db:
            root = db.execute("SELECT kind FROM plans WHERE id=?", (run,)).fetchone()
        draft = await revise(root["kind"], parent, event.text, budget)
        if draft.kind != root["kind"] or draft.check() or draft.budget_minutes != budget:
            raise ValueError("변경안의 유형 또는 시간 배분이 새 조건과 맞지 않습니다.")
        with connection(state, write=True) as db:
            result = transition(db, run, event, action, budget, draft.render_body(), model)
    return {"plan_id": run, "event_id": event.id, **result}

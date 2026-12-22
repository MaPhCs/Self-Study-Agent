import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile

from .settings import Config, KINDS, identifier


PARSER_VERSION = "messages-v1"
MESSAGE_CHARS = 8000


def encoded(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def identity(*parts: object) -> str:
    return digest(encoded(parts))


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


@dataclass(frozen=True)
class Snapshot:
    id: str
    device: str
    source: str
    kind: str
    relative_path: str
    captured_at: str
    raw: bytes

    @classmethod
    def capture(cls, device: str, source: str, kind: str, relative: str, raw: bytes) -> "Snapshot":
        return cls(identity(device, source, kind, relative, digest(raw)), device, source,
                   kind, relative, now(), raw)

    def encode(self) -> bytes:
        return encoded({"schema": 1, "snapshot_id": self.id, "device": self.device,
                        "source": self.source, "kind": self.kind,
                        "relative_path": self.relative_path, "captured_at": self.captured_at,
                        "sha256": digest(self.raw), "raw_base64": base64.b64encode(self.raw).decode()})

    @classmethod
    def decode(cls, wire: bytes, max_bytes: int) -> "Snapshot":
        if len(wire) > max_bytes * 4 // 3 + 16384:
            raise ValueError("Snapshot envelope exceeds size limit")
        obj = json.loads(wire)
        if obj.get("schema") != 1 or obj.get("kind") not in KINDS:
            raise ValueError("Unsupported snapshot schema or source kind")
        device, source = identifier(obj["device"]), identifier(obj["source"])
        relative = obj["relative_path"]
        if not isinstance(relative, str) or not 1 <= len(relative) <= 4096:
            raise ValueError("Invalid original path metadata")
        captured = obj["captured_at"]
        if not isinstance(captured, str) or datetime.fromisoformat(captured).tzinfo is None:
            raise ValueError("Snapshot capture time needs a timezone")
        raw = base64.b64decode(obj["raw_base64"], validate=True)
        if len(raw) > max_bytes or digest(raw) != obj["sha256"]:
            raise ValueError("Snapshot content exceeds size limit or checksum differs")
        result = cls.capture(device, source, obj["kind"], relative, raw)
        if result.id != obj["snapshot_id"]:
            raise ValueError("Snapshot identity differs from its contents")
        return cls(result.id, device, source, result.kind, relative, captured, raw)

    def save(self, root: Path) -> Path:
        path = root / self.device / self.kind / (self.id + ".json")
        if not path.exists():
            atomic_write(path, self.encode())
        return path


def read_snapshot(path: Path, max_bytes: int) -> Snapshot:
    limit = max_bytes * 4 // 3 + 16384
    with path.open("rb") as stream:
        return Snapshot.decode(stream.read(limit + 1), max_bytes)


def collect(config: Config) -> dict:
    report = {"captured": 0, "unchanged": 0, "errors": []}
    for source in config.sources:
        if not source.root.is_dir():
            report["errors"].append(f"{source.name}: source directory is missing")
            continue
        for path in sorted(source.root.glob(source.pattern)):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                path.resolve().relative_to(source.root)
                before = path.stat()
                if before.st_size > config.max_bytes:
                    raise ValueError("source exceeds max_file_mb")
                with path.open("rb") as stream:
                    raw = stream.read(config.max_bytes + 1)
                after = path.stat()
                if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    raise ValueError("source changed while reading; retry next run")
                if len(raw) > config.max_bytes:
                    raise ValueError("source exceeds max_file_mb")
                snapshot = Snapshot.capture(config.device, source.name, source.kind,
                                            path.relative_to(source.root).as_posix(), raw)
                destination = config.state / "outbox" / snapshot.device / snapshot.kind / (snapshot.id + ".json")
                exists = destination.exists()
                snapshot.save(config.state / "outbox")
                report["unchanged" if exists else "captured"] += 1
            except (OSError, ValueError) as error:
                report["errors"].append(f"{source.name}: {type(error).__name__}: {error}")
    return report


@dataclass(frozen=True)
class Message:
    id: str
    conversation: str
    role: str
    timestamp: str | None
    text: str
    locator: str


def _text(content: object) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(block["text"] for block in content if isinstance(block, dict)
                     and block.get("type") in {"text", "input_text", "output_text"}
                     and isinstance(block.get("text"), str))


def normalize(snapshot: Snapshot) -> tuple[Message, ...]:
    messages = []
    session = snapshot.relative_path

    def add(native: object, role: str, text: str, timestamp: object, locator: str) -> None:
        if role not in {"user", "assistant"} or not text.strip():
            return
        if timestamp is not None and not isinstance(timestamp, (str, int, float)):
            raise ValueError("Invalid source timestamp")
        conversation = identity(snapshot.device, snapshot.source, snapshot.kind, session)
        for start in range(0, len(text), MESSAGE_CHARS):
            part = text[start:start + MESSAGE_CHARS]
            key = identity(PARSER_VERSION, conversation, native, role, timestamp, start, part)
            messages.append(Message(key, conversation, role, str(timestamp) if timestamp is not None else None,
                                    part, f"{locator};text={start}:{start + len(part)}"))

    if snapshot.kind == "conversation_json":
        obj = json.loads(snapshot.raw)
        if not isinstance(obj, dict) or not isinstance(obj.get("messages"), list):
            raise ValueError("Web import requires an object containing a messages list")
        session = str(obj.get("conversation_id", snapshot.relative_path))
        for i, msg in enumerate(obj["messages"]):
            if not isinstance(msg, dict) or msg.get("role") not in {"user", "assistant"}:
                raise ValueError("Web messages require user or assistant role")
            if not isinstance(msg.get("content"), str):
                raise ValueError("Web message content must be text")
            add(msg.get("id", i), msg["role"], msg["content"], msg.get("timestamp"), f"/messages/{i}/content")
    else:
        for i, line in enumerate(snapshot.raw.splitlines(keepends=True), 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                if not line.endswith(b"\n"):
                    break  # A writer may still be appending the last JSONL record.
                raise ValueError(f"Invalid complete JSONL record at line {i}") from None
            if not isinstance(obj, dict):
                raise ValueError(f"JSONL record at line {i} must be an object")
            if snapshot.kind == "codex":
                payload = obj.get("payload", {})
                if not isinstance(payload, dict):
                    continue
                if obj.get("type") == "session_meta":
                    session = str(payload.get("id") or payload.get("session_id") or session)
                if obj.get("type") != "response_item" or payload.get("type") != "message":
                    continue
                add(payload.get("id") or obj.get("ordinal") or i, payload.get("role"),
                    _text(payload.get("content")), obj.get("timestamp"), f"line:{i}/payload/content")
            elif obj.get("type") in {"user", "assistant"}:
                payload = obj.get("message")
                if not isinstance(payload, dict):
                    continue
                if obj.get("isMeta"):
                    continue
                session = str(obj.get("sessionId") or session)
                add(obj.get("uuid") or i, payload.get("role"), _text(payload.get("content")),
                    obj.get("timestamp"), f"line:{i}/message/content")
    return tuple(messages)

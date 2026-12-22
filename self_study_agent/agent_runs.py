"""Persist a completed local agent response and its retrieval trace."""

import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .sources import atomic_write


def save_run(state: Path, question: str, answer: str, events: list[dict]) -> Path:
    root = state / "agent-runs"
    root.mkdir(exist_ok=True, parents=True, mode=0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = root / f"{stamp}-{uuid4().hex[:12]}"
    with TemporaryDirectory(dir=root) as temp:
        bundle = Path(temp) / "run"
        bundle.mkdir(mode=0o700)
        atomic_write(bundle / "answer.md", f"# 질문\n\n{question}\n\n# 답변\n\n{answer}\n".encode())
        trace = "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events)
        atomic_write(bundle / "trace.jsonl", trace.encode())
        bundle.rename(target)
    return target

from dataclasses import dataclass
from pathlib import Path
import re
import tomllib
from urllib.parse import urlparse


KINDS = {"codex", "claude_code", "conversation_json"}


def chat_parameters(model: str, endpoint: str, output_limit: int) -> dict:
    # OpenAI Luna's Chat Completions tool calls require reasoning to be disabled.
    if urlparse(endpoint).hostname == "api.openai.com" and re.fullmatch(r"gpt-6-luna(?:-\d{4}-\d{2}-\d{2})?", model):
        return {"max_completion_tokens": output_limit, "reasoning_effort": "none"}
    return {"max_tokens": output_limit, "temperature": 0}


def validate_llm_url(endpoint: str) -> None:
    if any(c.isspace() or not c.isprintable() for c in endpoint):
        raise ValueError("Invalid whitespace in LLM endpoint")
    url = urlparse(endpoint)
    if url.username is not None or url.password is not None or url.query or url.fragment or not url.hostname:
        raise ValueError("LLM base_url must not contain credentials, query or fragment")
    if url.scheme != "https" and not (
        url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise ValueError("Use HTTPS for a remote LLM, or HTTP on loopback")
    _ = url.port  # Reject an invalid port before asking for consent.


def identifier(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", value):
        raise ValueError("Identifiers must use 1–80 letters, digits, underscores or hyphens")
    return value


@dataclass(frozen=True)
class Source:
    name: str
    kind: str
    root: Path
    pattern: str


@dataclass(frozen=True)
class Config:
    path: Path
    device: str
    state: Path
    max_bytes: int
    folder_id: str
    credentials: Path
    token: Path
    scope: str
    sources: tuple[Source, ...]
    llm: dict

    @classmethod
    def read(cls, path: Path) -> "Config":
        path = path.resolve()
        data = tomllib.loads(path.read_text(encoding="utf-8"))

        def local(value: str) -> Path:
            p = Path(value).expanduser()
            return (path.parent / p).resolve() if not p.is_absolute() else p.resolve()

        sources = []
        for item in data.get("sources", []):
            kind = item["kind"]
            if kind not in KINDS:
                raise ValueError("Unsupported source kind")
            pattern = item.get("pattern", "**/*.jsonl")
            if Path(pattern).is_absolute() or ".." in Path(pattern).parts:
                raise ValueError("Source patterns must stay inside their root")
            sources.append(Source(identifier(item["name"]), kind, local(item["root"]), pattern))
        if len({s.name for s in sources}) != len(sources):
            raise ValueError("Source names must be unique on each device")
        max_mb = data.get("max_file_mb", 32)
        if type(max_mb) is not int or not 1 <= max_mb <= 512:
            raise ValueError("max_file_mb must be an integer from 1 to 512")
        drive = data.get("drive", {})
        scope = drive.get("scope", "https://www.googleapis.com/auth/drive.file")
        if scope not in {"https://www.googleapis.com/auth/drive.file",
                         "https://www.googleapis.com/auth/drive",
                         "https://www.googleapis.com/auth/drive.readonly"}:
            raise ValueError("Use drive.file, drive.readonly, or explicitly configured drive scope")
        llm = {
            "enabled": False, "base_url": "http://127.0.0.1:11434/v1", "model": "",
            "api_key_env": "AI_LOG_LLM_API_KEY", "chunk_chars": 24000,
            "max_output_tokens": 3000, "timeout_seconds": 120, "prompt_style": "system", "model_revision": "",
        } | data.get("llm", {})
        validate_llm_url(llm["base_url"])
        if type(llm["chunk_chars"]) is not int or not 8000 <= llm["chunk_chars"] <= 100000:
            raise ValueError("llm.chunk_chars must be between 8000 and 100000")
        if type(llm["enabled"]) is not bool:
            raise ValueError("llm.enabled must be a boolean")
        if llm["enabled"] and not llm["model"]:
            raise ValueError("Set llm.model before enabling analysis")
        if llm["prompt_style"] not in {"system", "single_user"}:
            raise ValueError("llm.prompt_style must be system or single_user")
        if not isinstance(llm["model_revision"], str) or len(llm["model_revision"]) > 256:
            raise ValueError("llm.model_revision must be a bounded string")
        for key, maximum in (("max_output_tokens", 32000), ("timeout_seconds", 600)):
            if type(llm[key]) is not int or not 1 <= llm[key] <= maximum:
                raise ValueError(f"llm.{key} must be an integer from 1 to {maximum}")
        return cls(path, identifier(data["device_id"]), local(data.get("state_dir", "data")),
                   max_mb * 1024 * 1024, drive.get("folder_id", ""),
                   local(drive.get("credentials", "credentials.json")),
                   local(drive.get("token", "secrets/token.json")), scope, tuple(sources), llm)

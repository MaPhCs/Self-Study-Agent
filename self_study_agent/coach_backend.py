"""Select the inference engine used by the Self-Study Agent."""

import argparse
import json
import os
import re
import shutil
import subprocess
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .graph_runtime import BASE, MODEL, ROOT, graph_model
from .settings import validate_llm_url
from .sources import atomic_write

PROGRAMS = {"claude-code": "claude", "codex": "codex", "antigravity": "agy"}
PROVIDERS = ("local", "api", *PROGRAMS)


@dataclass(frozen=True)
class Backend:
    provider: str = "local"
    model: str = ""
    base_url: str = BASE
    api_key_env: str = ""
    cadence: str = "on_request"

    def __post_init__(self):
        if self.cadence not in ("daily_and_on_request", "on_request"):
            raise ValueError("API cadence must be daily_and_on_request or on_request.")
        if self.provider not in PROVIDERS:
            raise ValueError("Choose local, api, claude-code, codex or antigravity.")
        if (
            not isinstance(self.model, str)
            or len(self.model) > 200
            or any(not c.isprintable() for c in self.model)
        ):
            raise ValueError("Invalid model name.")
        validate_llm_url(self.base_url)
        if self.provider == "api":
            if not self.model or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", self.api_key_env):
                raise ValueError("API mode requires model and api_key_env (environment variable name).")
        elif urlsplit(self.base_url).hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("The local LLM endpoint must use a loopback address.")
        if self.provider not in {"local", "api"} and self.base_url != BASE:
            raise ValueError("--base-url applies to local inference only.")

    @property
    def label(self):
        if self.provider in {"local", "api"}:
            return self.model or MODEL
        return self.provider + "/" + (self.model or "default")

    @property
    def managed(self):
        return self.provider == "local" and self.label == MODEL and self.base_url == BASE

    def key(self):
        if self.provider != "api":
            return "local"
        value = os.environ.get(self.api_key_env)
        if not value:
            raise ValueError(f"Set the environment variable {self.api_key_env} before calling the API.")
        return value

    @contextmanager
    def runtime(self, config):
        if self.provider == "api":
            self.key()
        if self.managed:
            with graph_model(config) as active:
                yield active
        else:
            yield replace(
                config,
                llm=config.llm
                | {
                    "provider": self.provider,
                    "cli_model": self.model,
                    "model": self.label,
                    "base_url": self.base_url,
                    "api_key_env": self.api_key_env,
                },
            )


def config_path():
    if "SELF_STUDY_CONFIG" in os.environ:
        return Path(os.environ["SELF_STUDY_CONFIG"]).expanduser().resolve()
    project = ROOT if (ROOT / "study.py").exists() else ROOT.parent
    return project / "setting.json" if (project / "setting.json").is_file() else ROOT / "self-study.toml"


def selected():
    path = config_path()
    if not path.exists() and "SELF_STUDY_CONFIG" not in os.environ:
        return Backend()
    if path.suffix.lower() == ".json":
        settings = json.loads(path.read_text(encoding="utf-8"))["inference"]
        mode = settings["mode"]
        if mode == "code-agent":
            spec = settings[mode]
            if spec["provider"] not in PROGRAMS:
                raise ValueError("Choose claude-code, codex or antigravity for code-agent.")
            return Backend(spec["provider"], spec.get("model", ""))
        if mode not in {"local", "api"}:
            raise ValueError("inference.mode must be local, code-agent or api.")
        return Backend(mode, **settings[mode])
    return Backend(**tomllib.loads(path.read_text(encoding="utf-8"))["inference"])


def run_cli(provider, model, messages, schema=None, timeout=240):
    """Send only this request to a fresh CLI process and return its final answer."""
    program = shutil.which(PROGRAMS[provider])
    if not program:
        raise RuntimeError(f"{PROGRAMS[provider]} is missing from PATH. Install and sign in to {provider}.")
    instruction = "Answer using only the supplied messages. Do not access files, commands, network tools or other agents."
    if schema:
        instruction += " Return one JSON value conforming to the supplied JSON Schema. No Markdown."
    prompt = instruction + "\n" + json.dumps({"messages": messages, "schema": schema}, ensure_ascii=False)
    with TemporaryDirectory(prefix="self-study-") as folder:
        if provider == "codex":
            args = [
                "exec",
                "--ignore-user-config",
                "--ephemeral",
                "--skip-git-repo-check",
                "--sandbox",
                "read-only",
                "--disable",
                "shell_tool",
                "--disable",
                "apps",
                "--disable",
                "plugins",
                "-c",
                'web_search="disabled"',
            ]
        elif provider == "claude-code":
            args = [
                "--print",
                "--output-format",
                "text",
                "--tools",
                "",
                "--strict-mcp-config",
                "--no-session-persistence",
                "--setting-sources",
                "",
                "--disable-slash-commands",
            ]
        else:
            args = [
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--mode",
                "default",
                "--sandbox",
                "--disable-slash-commands",
                "--settings",
                '{"toolPermission":"strict","allowNonWorkspaceAccess":false}',
            ]
            prompt = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"
        if model:
            args += ["--model", model]
        if provider == "codex":
            args += ["-"]
        try:
            result = subprocess.run(
                [program, *args],
                check=False,
                input=prompt,
                text=True,
                encoding="utf-8",
                capture_output=True,
                cwd=folder,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"{provider} timed out after {timeout}s.") from None
        if result.returncode:
            raise RuntimeError(
                f"{provider} exited with status {result.returncode}. Check its sign-in and CLI version."
            )
        answer = result.stdout.strip()
        if provider == "antigravity":
            events = [json.loads(line) for line in answer.splitlines() if line.strip()]
            finals = [event["result"] for event in events if event.get("event") == "result"]
            if len(finals) != 1 or finals[0].get("status") != "SUCCESS":
                raise ValueError("Antigravity did not finish a single successful turn.")
            answer = finals[0]["response"]
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError(f"{provider} returned an empty answer.")
        if schema:
            import jsonschema

            try:
                value = json.loads(answer)
                jsonschema.validate(value, schema)
            except (ValueError, jsonschema.ValidationError):
                raise ValueError(f"{provider} returned an invalid structured response.") from None
        return answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="command", required=True)
    actions.add_parser("status")
    select = actions.add_parser("set")
    select.add_argument("provider", choices=PROVIDERS)
    select.add_argument("--model", default="")
    select.add_argument("--base-url", default=BASE)
    select.add_argument("--api-key-env", default="")
    args = parser.parse_args()
    if args.command == "set":
        choice = Backend(args.provider, args.model, args.base_url, args.api_key_env)
        body = "[inference]\n" + "".join(
            f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in vars(choice).items()
        )
        path = config_path()
        if path.suffix.lower() == ".json":
            conf = json.loads(path.read_text(encoding="utf-8"))
            mode = "code-agent" if choice.provider in PROGRAMS else choice.provider
            conf["inference"]["mode"] = mode
            spec = (
                {"provider": choice.provider, "model": choice.model}
                if mode == "code-agent"
                else {"base_url": choice.base_url, "model": choice.model}
            )
            if mode == "api":
                spec["api_key_env"] = choice.api_key_env
            conf["inference"][mode] = spec
            body = json.dumps(conf, ensure_ascii=False, indent=2) + "\n"
        atomic_write(path, body.encode())
    choice = selected()
    print(
        json.dumps(
            {
                "provider": choice.provider,
                "model": choice.label,
                "config": str(config_path()),
                "local_endpoint": choice.base_url if choice.provider == "local" else None,
                "installed_cli": {name: bool(shutil.which(cmd)) for name, cmd in PROGRAMS.items()},
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

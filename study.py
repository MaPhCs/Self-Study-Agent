"""Portable entry point. Run python study.py init to create a private workspace."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
PACKAGE = ROOT / "self_study_agent" if (ROOT / "self_study_agent").is_dir() else ROOT
sys.path.insert(0, str(PACKAGE.parent))
from self_study_agent.coach_backend import PROGRAMS, selected
from self_study_agent.export_inputs import COMPANIES, parse_export


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--settings", type=Path, default=ROOT / "setting.json")
    p.add_argument("command", choices=["init", "status", "parse", "build", "serve", "demo"])
    p.add_argument("--snapshots", action="store_true", help="capture PNGs when running demo")
    args = p.parse_args()
    cfg = args.settings.expanduser().resolve()
    if args.command == "init" and not cfg.exists():
        cfg.parent.mkdir(parents=True, exist_ok=True)
        with cfg.open("x", encoding="utf-8") as output:
            output.write((ROOT / "setting.example.json").read_text(encoding="utf-8"))
    if not cfg.is_file():
        p.error("Run python study.py init first.")
    os.environ["SELF_STUDY_CONFIG"] = str(cfg)
    settings = json.loads(cfg.read_text(encoding="utf-8"))
    source = settings["source"]
    provider = source["provider"]
    if provider not in COMPANIES:
        p.error("source.provider must be chatgpt, claude or gemini.")
    chat = cfg.parent / Path(source["chat_log"]).expanduser()
    file = Path(source.get("file") or ".")
    if file.is_absolute() or ".." in file.parts:
        p.error("source.file is relative to the selected provider folder.")
    path = chat / provider / file
    state = (cfg.parent / Path(settings["state_dir"]).expanduser() / provider).resolve()
    if state.is_relative_to(chat.resolve()) or chat.resolve().is_relative_to(state):
        p.error("Keep state_dir and chat_log in separate folders.")
    port = settings["server"]["port"]
    if type(port) is not int or not 1 <= port <= 65535:
        p.error("Invalid server port.")
    backend = selected()
    if args.command == "init":
        for name in COMPANIES:
            (chat / name).mkdir(parents=True, exist_ok=True)
    if args.command in {"status", "init"}:
        print(
            json.dumps(
                {
                    "settings": str(cfg),
                    "source_provider": provider,
                    "input": str(path),
                    "state": str(state),
                    "mode": settings["inference"]["mode"],
                    "backend": backend.provider,
                    "cli_installed": bool(shutil.which(PROGRAMS[backend.provider])) if backend.provider in PROGRAMS else None,
                    "model": backend.label,
                    "endpoint": backend.base_url if backend.provider in {"local", "api"} else None,
                    "api_coaching_cadence": backend.cadence if backend.provider == "api" else None,
                    "api_key_present": bool(os.environ.get(backend.api_key_env))
                    if backend.provider == "api"
                    else None,
                    "port": port,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    if args.command == "parse":
        print(json.dumps(parse_export(path, provider), ensure_ascii=False, indent=2))
        return
    uv = shutil.which("uv")
    prefix = (
        [
            uv,
            "run",
            "--no-project",
            "--python",
            "3.12",
            "--with-requirements",
            str(PACKAGE / "examples/personal_ontology/rehearsal-requirements.txt"),
            "--with-requirements",
            str(PACKAGE / "requirements.txt"),
            "python",
        ]
        if uv
        else [sys.executable]
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PACKAGE.parent) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONUTF8"] = "1"

    def run(module, *options):
        subprocess.run([*prefix, "-m", module, *map(str, options)], env=env, check=True)

    if args.command == "build":
        run("self_study_agent.web_export_graph", path, "--company", provider, "--state", state, "--visualize")
        run("self_study_agent", "--config", state / "graph.toml", "rdf-export")
    elif args.command == "serve":
        if not (state / "rdf/latest.json").is_file():
            p.error("Run build before serve.")
        run("self_study_agent.learning_coach", "--state", state, "directions", "--serve", port)
    else:
        run(
            "self_study_agent.examples.learning_coach.replay_journey",
            "--output-parent",
            state.parent,
            *(["--snapshots"] if args.snapshots else []),
        )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))

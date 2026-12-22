import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys

from .drive import Drive, local_exchange
from .knowledge import Knowledge
from .settings import Config
from .sources import atomic_write, collect, encoded, now


class StateBusyError(RuntimeError):
    """The state directory is locked by another writer."""


@contextmanager
def state_lock(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "run.lock"
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.write(b"0")
            stream.flush()
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise StateBusyError("Another collector command is using this state directory") from None
        else:
            import fcntl
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise StateBusyError("Another collector command is using this state directory") from None
        try:
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def doctor(config: Config) -> dict:
    credential_status = "missing"
    if config.credentials.exists():
        try:
            data = json.loads(config.credentials.read_text(encoding="utf-8"))
            credential_status = "desktop_client" if isinstance(data, dict) and "installed" in data else "not_desktop_client"
        except ValueError:
            credential_status = "empty_or_invalid_json"
    return {"device": config.device, "credentials": credential_status,
            "token_present": config.token.is_file(), "folder_configured": bool(config.folder_id),
            "sources": [{"name": s.name, "kind": s.kind, "directory_exists": s.root.is_dir()} for s in config.sources],
            "llm_enabled": config.llm["enabled"]}


def render_timer(config: Config, output: Path, *, client: bool = False, minutes: int = 15) -> dict:
    if os.name != "posix":
        raise ValueError("systemd timer files are for Linux hosts")

    def quote(value: str) -> str:
        if "\n" in value or "\r" in value:
            raise ValueError("Scheduler paths cannot contain newlines")
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'

    root = Path(__file__).resolve().parent.parent
    unit = "ai-log-client" if client else "ai-log-collector"
    service = "\n".join([
        "[Unit]", "Description=Collect conversation logs and update draft knowledge graph",
        "Wants=network-online.target", "After=network-online.target", "", "[Service]", "Type=oneshot",
        "UMask=0077", f"WorkingDirectory={str(root).replace('%', '%%')}",
        f"EnvironmentFile=-{str(config.path.parent / 'secrets' / 'llm.env').replace('%', '%%')}",
        f"ExecStart={quote(sys.executable)} -m ai_log_collector --config {quote(str(config.path))} {'push' if client else 'run'}",
        "TimeoutStartSec=4h", "",
    ])
    timing = (["OnBootSec=2min", f"OnUnitInactiveSec={minutes}min"] if client else
              ["OnCalendar=*-*-* 22:00:00 Asia/Seoul", "Persistent=true"])
    timer = "\n".join(["[Unit]", "Description=Scheduled conversation collection", "", "[Timer]",
                        *timing, f"Unit={unit}.service", "", "[Install]", "WantedBy=timers.target", ""])
    atomic_write(output / f"{unit}.service", service.encode())
    atomic_write(output / f"{unit}.timer", timer.encode())
    return {"written_to": str(output.resolve()),
            "schedule": f"every {minutes} minutes" if client else "22:00 Asia/Seoul", "activated": False}


def execute(config: Config, args: argparse.Namespace) -> dict:
    command = args.command
    if command == "rdf-export":
        try:
            from .semantic_graph import publish
            return publish(config.state)
        except ModuleNotFoundError as error:
            if error.name not in {"rdflib", "pyshacl", "owlrl"}:
                raise
            raise RuntimeError("Install ai_log_collector/rdf_requirements.txt to use rdf-export") from None
    if command == "doctor":
        return doctor(config)
    if command == "render-timer":
        return render_timer(config, args.output)
    if command == "auth":
        Drive(config, interactive=True, pick_folders=args.pick_folders)
        return {"authenticated": True, "token_file": str(config.token)}
    if command == "create-folder":
        return {"folder_id": Drive(config).create_folder(args.name), "next": "Set drive.folder_id in config.toml"}
    if command == "check-drive":
        folder = Drive(config).folder()
        return {"folder_accessible": True, "folder_id": folder["id"], "name": folder["name"],
                "parent_ids": folder.get("parents", []),
                "can_upload": folder.get("capabilities", {}).get("canAddChildren", False)}
    if command == "collect":
        return collect(config)
    if command == "push":
        started = now()
        capture = collect(config)
        try:
            transfer = (local_exchange(config, args.exchange.resolve(), upload=True) if args.exchange
                        else Drive(config).push())
        except Exception as error:
            transfer = {"errors": [f"{type(error).__name__}: upload failed; check OAuth, folder access and network"]}
        report = {"started_at": started, "finished_at": now(), "collect": capture, "transfer": transfer}
        report["success"] = not failed(report)
        atomic_write(config.state / "last_push.json", encoded(report))
        return report
    if command == "pull":
        return (local_exchange(config, args.exchange.resolve(), upload=False) if args.exchange
                else Drive(config).pull())
    library = Knowledge(config)
    try:
        if command.startswith("graph-"):
            from . import project_graph as pg
            pg.prepare(library.db)
            if command == "graph-list":
                return {"conversations": [dict(r) for r in library.db.execute("""
                    SELECT m.conversation, min(m.timestamp) first_timestamp, max(m.timestamp) last_timestamp,
                    count(*) messages, (SELECT group_concat(project) FROM graph_bindings b
                    WHERE b.conversation=m.conversation) projects FROM messages m GROUP BY conversation
                    ORDER BY last_timestamp DESC""")]}
            if command == "graph-status":
                return pg.project_status(library.db, args.project)
            if command == "graph-index":
                if args.conversation:
                    if not args.project:
                        raise ValueError("A conversation binding needs --project")
                    pg.bind(library.db, args.project, args.conversation)
                if args.project and not library.db.execute("SELECT 1 FROM graph_bindings WHERE project=?",
                                                           (args.project,)).fetchone():
                    raise ValueError("Bind a conversation to this project first")
                return pg.index_bound(library, project=args.project, limit=args.limit, since=args.since)
            if command == "graph-ask":
                from .graph_query import ask
                return ask(library, args.project, args.query)
            if command == "graph-entity":
                from .graph_query import entity_history
                return entity_history(library.db, args.project, args.name)
        if command == "ingest":
            return library.ingest()
        if command == "analyze":
            return library.analyze()
        if command == "summarize":
            from .summaries import summarize
            return summarize(library, limit=args.limit)
        if command == "export":
            from .personal_graph import FILENAME
            personal = config.state / FILENAME
            if personal.is_file():
                data = personal.read_bytes()
                target = args.output or personal
                if target.resolve() != personal.resolve():
                    atomic_write(target, data)
                return {"path": str(target), "counts": json.loads(data)["counts"]}
            return library.export(args.output or config.state / "graph.json")
        if command == "search":
            if args.project:
                from .project_graph import prepare
                from .graph_query import ask
                prepare(library.db)
                return ask(library, args.project, args.query)
            from .summaries import search_notes
            from .personal_graph import search_personal_graph
            personal = search_personal_graph(config.state, args.query)
            if personal is not None:
                return personal
            notes = search_notes(config.state, args.query)
            return notes if notes is not None else library.graph(args.query)
        if command == "run":
            report = {}
            try:
                report["transfer"] = (local_exchange(config, args.exchange.resolve(), upload=False) if args.exchange
                                      else Drive(config).pull())
            except Exception as error:
                report["transfer"] = {"errors": [f"{type(error).__name__}: remote sync failed; archived work will continue"]}
            report["ingest"] = library.ingest()
            from .summaries import summarize
            report["analysis"] = summarize(library)
            report["export"] = (report["analysis"]["export"] if config.llm["enabled"]
                                else library.export(config.state / "graph.json"))
            if not args.defer_project_graph:
                from .project_graph import index_bound, prepare
                prepare(library.db)
                report["project_graph"] = index_bound(library)
            atomic_write(config.state / "last_run.json", encoded(report))
            return report
        raise ValueError("Unknown command")
    finally:
        library.close()


def failed(result: dict) -> bool:
    return bool(result.get("errors")) or any(failed(v) for v in result.values() if isinstance(v, dict))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PC log upload, central collection, and evidence-backed draft graphs")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("config.toml"))
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("doctor", "check-drive", "collect", "ingest", "analyze"):
        sub.add_parser(name)
    sub.add_parser("summarize").add_argument("--limit", type=int,
        help="Process at most this many uncached batches for a pilot; omit for all conversations")
    sub.add_parser("auth").add_argument("--pick-folders", action="store_true",
                                      help="Select existing Drive folders through Google's browser Picker (drive.file)")
    for name in ("push", "pull", "run"):
        parser_cmd = sub.add_parser(name)
        parser_cmd.add_argument("--exchange", type=Path, help="Local exchange directory for offline validation")
        if name == "run":
            parser_cmd.add_argument("--defer-project-graph", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("graph-list", help="List ingested conversation IDs and project bindings")
    sub.add_parser("graph-status", help="Show project coverage and withheld evidence IDs").add_argument("--project", required=True)
    index = sub.add_parser("graph-index", help="Incrementally index bound project conversations")
    index.add_argument("--project")
    index.add_argument("--conversation", help="Bind this ingested conversation to the project")
    index.add_argument("--since", help="Process messages from this Korean calendar date onward")
    index.add_argument("--limit", type=int, help="Maximum pending batches to process")
    ask = sub.add_parser("graph-ask", help="Ask an evidence-backed project graph question")
    ask.add_argument("--project", required=True)
    ask.add_argument("query")
    entity = sub.add_parser("graph-entity", help="Read an entity's dated observations and raw sources")
    entity.add_argument("--project", required=True)
    entity.add_argument("name")
    sub.add_parser("create-folder").add_argument("--name", default="AI Conversation Inbox")
    sub.add_parser("export").add_argument("--output", type=Path)
    sub.add_parser("rdf-export", help="Publish and validate the personal graph as RDF with OWL and SHACL")
    search = sub.add_parser("search")
    search.add_argument("query")
    search.add_argument("--project", help="Use semantic project graph search")
    sub.add_parser("render-timer").add_argument("--output", type=Path, default=Path("ai_log_collector/deploy"))
    args = parser.parse_args(argv)
    try:
        config = Config.read(args.config)
        with state_lock(config.state):
            result = execute(config, args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if failed(result) else 0
    except (ValueError, RuntimeError, OSError, KeyError) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 2
    except Exception as error:
        print(f"{type(error).__name__}: operation failed; check credentials, permissions and configuration", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

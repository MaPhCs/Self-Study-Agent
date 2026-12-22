import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ai_log_collector.coach_backend import Backend, run_cli, selected
from ai_log_collector.coach_profile_agent import draft_profile
from ai_log_collector.knowledge import extract
from ai_log_collector.learning_coach import local_judgment
from ai_log_collector.settings import Config, chat_parameters


class BackendTests(TestCase):
    def test_cloud_luna_uses_its_chat_completion_and_tool_call_parameters(self):
        cloud = chat_parameters("gpt-6-luna", "https://api.openai.com/v1", 1200)
        self.assertEqual(cloud, {"max_completion_tokens": 1200, "reasoning_effort": "none"})
        local = chat_parameters("gpt-6-luna", "http://127.0.0.1:8035/v1", 1200)
        self.assertEqual(local, {"max_tokens": 1200, "temperature": 0})

    def test_provider_selection_is_explicit(self):
        with self.assertRaises(ValueError):
            Backend("other")
        with self.assertRaises(ValueError):
            Backend("local", base_url="https://example.org/v1")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "choice.toml"
            with patch.dict("os.environ", SELF_STUDY_CONFIG=str(path)):
                with self.assertRaises(FileNotFoundError):
                    selected()
                path.write_text('[inference]\nprovider="codex"\nmodel="sample"')
                self.assertEqual(selected().label, "codex/sample")

    def test_cli_transports_validate_structured_output(self):
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
        for provider in ("claude-code", "codex", "antigravity"):
            for valid in (True, False):
                value = json.dumps({"ok": valid if valid else "invalid"})
                output = (
                    json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": value}})
                    if provider == "antigravity"
                    else value
                )
                with (
                    self.subTest(provider=provider, valid=valid),
                    patch("shutil.which", return_value="/fake"),
                    patch("subprocess.run", return_value=CompletedProcess([], 0, output, "")) as run,
                ):
                    if valid:
                        self.assertEqual(
                            json.loads(run_cli(provider, "demo", [{"content": "fixture"}], schema)),
                            {"ok": True},
                        )
                    else:
                        with self.assertRaisesRegex(ValueError, "invalid structured"):
                            run_cli(provider, "demo", [{"content": "fixture"}], schema)
                    self.assertIn("fixture", run.call_args.kwargs["input"])
                    self.assertNotIn("fixture", str(run.call_args.args[0]))
                    self.assertIn("--model", run.call_args.args[0])

    def test_extraction_and_deep_agent_use_same_cli_and_real_mcp(self):
        with TemporaryDirectory() as tmp:
            state = Path(tmp)
            config = state / "graph.toml"
            config.write_text('device_id="demo"\nstate_dir="."\n')
            backend = Backend("codex", "sample")
            with (
                backend.runtime(Config.read(config)) as runtime,
                patch("ai_log_collector.coach_backend.run_cli", return_value='{"term_ids":[]}') as run,
            ):
                schema = {"type": "object"}
                self.assertEqual(extract(runtime, [], schema=schema), {"term_ids": []})
                self.assertEqual(run.call_args.args[:2], ("codex", "sample"))
                self.assertEqual(run.call_args.args[3], schema)
            quote = "수채화를 공부하고 싶어요."
            result = {"items": [{"chunk_id": "p1", "quote": quote, "text": quote, "category": "학습 목표"}]}
            with (
                patch("ai_log_collector.coach_backend.selected", return_value=backend),
                patch("ai_log_collector.coach_cli_model.run_cli", return_value=json.dumps(result)) as run,
            ):
                draft = local_judgment(
                    state, draft_profile, [{"chunk_id": "source-1", "context": quote, "timestamp": None}]
                )
            run.assert_called_once()
            self.assertIn(quote, str(run.call_args.args[2]))
            self.assertEqual(draft["model"], "codex/sample")
            self.assertEqual(draft["tools"], ["read_profile_evidence"])
            self.assertEqual(draft["items"][0]["chunk_id"], "source-1")

    def test_cli_failure_does_not_disclose_prompt_or_fall_back(self):
        with (
            patch("shutil.which", return_value=None),
            self.assertRaisesRegex(RuntimeError, "missing from PATH"),
        ):
            run_cli("antigravity", "", [])
        with (
            patch("shutil.which", return_value="/fake"),
            patch("subprocess.run", return_value=CompletedProcess([], 1, "", "private input")),
            self.assertRaisesRegex(RuntimeError, "exited with status 1") as error,
        ):
            run_cli("claude-code", "", [])
        self.assertNotIn("private input", str(error.exception))

"""Local inference used by the project graph. The Drive clients do not need these models."""

import json
import os
import subprocess
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from .settings import Config

ROOT = Path(__file__).resolve().parent
MODEL = "Qwen4-35B-A3B-Q4_K_M"
BASE = "http://127.0.0.1:8035/v1"
EMBED_REV = "multilingual-e5-small-761b726d-onnx-int8-v1"


@contextmanager
def graph_model(config: Config, *, assets: Path = ROOT):
    def active():
        try:
            with urlopen(BASE + "/models", timeout=3) as response:
                return [row["id"] for row in json.load(response)["data"]]
        except HTTPError as error:
            if error.code == 503:
                return []
            raise
        except (URLError, TimeoutError):
            return None

    server = None
    config.state.mkdir(parents=True, exist_ok=True)
    log_path = config.state / "project-graph-server.log"
    with os.fdopen(os.open(log_path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600), "ab") as log:
        log_path.chmod(0o600)
        try:
            models = active()
            if models is None:
                runtime = assets / "runtime/llama-b13075/llama-b13075"
                weights = assets / "models/qwen4-35b-a3b/Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf"
                if not weights.is_file() or not (runtime / "llama-server").is_file():
                    raise RuntimeError(
                        "Install the Qwen4 GGUF and llama-b13075 runtime, or start the local Qwen4 endpoint on 8035"
                    )
                env = os.environ.copy()
                env["LD_LIBRARY_PATH"] = f"{runtime}:/usr/local/cuda/lib64:" + env.get("LD_LIBRARY_PATH", "")
                server = subprocess.Popen(
                    [
                        str(runtime / "llama-server"),
                        "-m",
                        str(weights),
                        "--host",
                        "127.0.0.1",
                        "--port",
                        "8035",
                        "--alias",
                        MODEL,
                        "-c",
                        "16384",
                        "-np",
                        "1",
                        "-b",
                        "256",
                        "-ub",
                        "128",
                        "-t",
                        "12",
                        "--fit",
                        "on",
                        "--fit-target",
                        "1536",
                        "--lazy-mode",
                        "on",
                        "--reasoning",
                        "off",
                        "--chat-template-kwargs",
                        '{"reasoning_effort":"off"}',
                        "--no-mmproj",
                        "--no-ui",
                    ],
                    stdout=log,
                    stderr=log,
                    env=env,
                )
            deadline = time.monotonic() + 120
            while not models and time.monotonic() < deadline and (server is None or server.poll() is None):
                time.sleep(0.5)
                models = active()
            if not models or MODEL not in models:
                raise RuntimeError("Qwen4 is unavailable on port 8035; see project-graph-server.log")
            yield replace(
                config,
                llm=config.llm
                | {
                    "base_url": BASE,
                    "model": MODEL,
                    "api_key_env": "",
                    "prompt_style": "system",
                    "max_output_tokens": 3200,
                    "timeout_seconds": 240,
                },
            )
        finally:
            if server is not None and server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


class Embeddings:
    def __init__(self):
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as error:
            raise RuntimeError("Install graph_requirements.txt in the collector environment") from error
        folder = ROOT / "models/multilingual-e5-small"
        if not all((folder / f).is_file() for f in ("tokenizer.json", "model_quantized.onnx")):
            raise RuntimeError("Run bash ai_log_collector/setup-graph-models.sh")
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 3
        self.session = ort.InferenceSession(
            str(folder / "model_quantized.onnx"), opts, providers=["CPUExecutionProvider"]
        )

    def encode(self, texts):
        import numpy as np

        results = []
        for i in range(0, len(texts), 16):
            tokens = self.tokenizer.encode_batch(texts[i : i + 16])
            ids = np.asarray([t.ids for t in tokens], dtype=np.int64)
            mask = np.asarray([t.attention_mask for t in tokens], dtype=np.int64)
            inputs = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
            hidden = self.session.run(None, {k.name: inputs[k.name] for k in self.session.get_inputs()})[0]
            vectors = (hidden * mask[:, :, None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
            results.extend((vectors / np.linalg.norm(vectors, axis=1, keepdims=True)).astype("<f4"))
        return results

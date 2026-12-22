"""Capture each verified replay step as a full-page PNG and a matching JSON snapshot."""

import argparse
import base64
import json
import os
import shutil
import subprocess
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import quote
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

from self_study_agent.sources import atomic_write
from websockets.sync.client import connect


def wait_for(check, message):
    deadline = monotonic() + 20
    while monotonic() < deadline:
        value = check()
        if value:
            return value
        sleep(0.08)
    raise RuntimeError(message)


def capture(work, output=None):
    review = work / "review"
    report = json.loads((review / "report.json").read_bytes())
    output = output or review / "snapshots"
    candidates = [os.environ.get("SELF_STUDY_CHROME"), *(shutil.which(n) for n in
                  ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge")),
                  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  "/Applications/Chromium.app/Contents/MacOS/Chromium"]
    for directory in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if base := os.environ.get(directory):
            candidates += [Path(base)/"Google/Chrome/Application/chrome.exe", Path(base)/"Microsoft/Edge/Application/msedge.exe"]
    chrome = next((str(path) for path in candidates if path and Path(path).is_file()), None)
    if not chrome:
        raise RuntimeError("PNG 저장에는 Chrome/Chromium이 필요합니다. SELF_STUDY_CHROME에 실행 파일 경로를 지정할 수 있습니다.")
    with TemporaryDirectory(prefix="coach-journey-chrome-") as tmp:
        userdir = Path(tmp) / "profile"
        proc = subprocess.Popen(
            [
                chrome,
                "--headless=new",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-extensions",
                "--disable-background-networking",
                "--no-first-run",
                "--remote-debugging-port=0",
                f"--user-data-dir={userdir}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            portfile = userdir / "DevToolsActivePort"
            port = wait_for(
                lambda: portfile.read_text().splitlines() if portfile.exists() else [], "브라우저 시작 실패"
            )[0]
            with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as response:
                page = next(t for t in json.load(response) if t["type"] == "page")
            with connect(page["webSocketDebuggerUrl"], max_size=32 * 1024 * 1024) as ws:
                serial = 0

                def send(method, **params):
                    nonlocal serial
                    serial += 1
                    ws.send(json.dumps({"id": serial, "method": method, "params": params}))
                    while True:
                        result = json.loads(ws.recv(timeout=25))
                        if result.get("method") == "Runtime.exceptionThrown":
                            raise RuntimeError("시연 화면에 자바스크립트 오류가 발생했습니다.")
                        if result.get("id") == serial:
                            if "error" in result:
                                raise RuntimeError(str(result["error"]))
                            return result.get("result", {})

                def js(expression):
                    result = send(
                        "Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True
                    )
                    if "exceptionDetails" in result:
                        raise RuntimeError(str(result["exceptionDetails"]["text"]))
                    return result["result"].get("value")

                send("Runtime.enable")
                send("Page.enable")
                send(
                    "Emulation.setDeviceMetricsOverride",
                    width=1280,
                    height=900,
                    deviceScaleFactor=1,
                    mobile=False,
                )
                for frame in report["frames"]:
                    num = frame["number"]
                    send("Page.navigate", url=(review / "index.html").resolve().as_uri() + f"#/journey/{num}")
                    wait_for(
                        lambda num=num: js(f"document.querySelector('.journey')?.dataset.frame === '{num}'"),
                        f"{num}단계 화면 확인 실패",
                    )
                    js(
                        "document.fonts.ready.then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true)))))"
                    )
                    if js("document.querySelector('.journey h2').textContent") != frame["title"]:
                        raise ValueError("스냅샷 제목과 화면이 다릅니다.")
                    if js(
                        "[...document.querySelectorAll('.journey-records article p')].map(p=>p.textContent)"
                    ) != [r["text"] for r in frame["records"]]:
                        raise ValueError("스냅샷 근거와 화면 본문이 다릅니다.")
                    bounds = send("Page.getLayoutMetrics")["cssContentSize"]
                    shot = send(
                        "Page.captureScreenshot",
                        format="png",
                        captureBeyondViewport=True,
                        clip={
                            "x": 0,
                            "y": 0,
                            "width": bounds["width"],
                            "height": bounds["height"],
                            "scale": 1,
                        },
                    )
                    name = frame["stem"]
                    atomic_write(output / (name + ".png"), base64.b64decode(shot["data"]))
                    snapshot = {
                        "archive_sha256": report["archive_sha256"],
                        "edition": report["edition"],
                        "model": report["model"],
                        **frame,
                    }
                    atomic_write(
                        output / (name + ".json"),
                        (json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n").encode(),
                    )
        finally:
            proc.terminate()
            proc.wait(timeout=12)
    lines = [
        "# 전체 학습 시연 스냅샷",
        "",
        (
            "합성 ChatGPT 대화와 합성 학습자의 저장 기록을 단계별 화면으로 재생했다. "
            "각 JSON에는 화면에 표시한 문장과 해당 RDF 근거 주소가 들어 있다."
        ),
        "",
        "| 순서 | 경로 | 단계 | 화면 | 근거 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for f in report["frames"]:
        basename = quote(f["stem"])
        lines.append(
            f"| {f['number']} | {f['section']} | {f['title']} | [PNG]({basename}.png) | [JSON]({basename}.json) |"
        )
    atomic_write(output / "스냅샷_목록.md", ("\n".join(lines) + "\n").encode())
    cards = []
    for f in report["frames"]:
        base = quote(f["stem"])
        cards.append(
            f'<article><a href="{base}.png"><img loading="lazy" src="{base}.png" alt="{escape(f["title"])} 단계 화면"></a>'
            f"<h2>{f['number']:02d} · {escape(f['title'])}</h2><p>{escape(f['section'])} · "
            f'<a href="{base}.png">전체 화면 PNG</a> · <a href="{base}.json">근거 JSON</a></p></article>'
        )
    page = (
        """<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>전체 학습 시연 스냅샷</title><style>
*{box-sizing:border-box}body{font:1rem/1.55 system-ui,sans-serif;background:#f4f6f6;color:#172529;margin:auto;
max-width:1200px;padding:24px}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:16px}
article{background:white;border:1px solid #cdd5d5;border-radius:10px;padding:12px}img{width:100%;height:160px;object-fit:cover;object-position:top;border:1px solid #ddd}
h2{font-size:1rem}a{color:#175d60}header{margin:0 0 20px}</style><header><h1>전체 학습 시연 스냅샷</h1>
<p>합성 대화와 학습 답안을 저장 기록으로 재생한 화면입니다. 이미지를 누르면 원래 크기로 열립니다.</p>
<a href="스냅샷_모음.zip" download>전체 PNG·JSON 내려받기</a></header><main>"""
        + "".join(cards)
        + "</main></html>"
    )
    atomic_write(output / "index.html", page.encode())
    names = [f["stem"] + suffix for f in report["frames"] for suffix in (".png", ".json")]
    with TemporaryDirectory(dir=output) as stage:
        bundle = Path(stage) / "스냅샷_모음.zip"
        with ZipFile(bundle, "w", compression=ZIP_DEFLATED) as archive:
            for name in [*names, "스냅샷_목록.md"]:
                archive.write(output / name, name)
            archive.writestr(
                "index.html",
                page.replace(
                    '<a href="스냅샷_모음.zip" download>전체 PNG·JSON 내려받기</a>',
                    '<a href="스냅샷_목록.md">파일 목록</a>',
                ),
            )
        bundle.replace(output / bundle.name)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    print(capture(parser.parse_args().work))

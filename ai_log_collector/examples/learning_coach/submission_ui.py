"""Publish the coach, answer review and linked RDF from two verified synthetic rehearsals."""

import argparse
from pathlib import Path
from shutil import copy2
from zipfile import ZipFile
import json

from ai_log_collector.examples.personal_ontology.rehearse import export_record

from ai_log_collector.coach_journey import build_report
from ai_log_collector.coach_review import BUNDLE, review_data, write_workspace


def publish(journey: Path, answers: Path, output: Path):
    # build_report verifies the exact public fixture before collecting evidence.
    fixture = json.loads(Path(__file__).with_name("order_history.json").read_bytes())
    with ZipFile(answers / "public.zip") as archive:
        if json.loads(archive.read("conversations.json")) != [export_record(fixture)]:
            raise ValueError("답안별 결과는 지정한 공개 주문 예제에서만 만들 수 있습니다.")
    build_report(journey, handout=output)
    replay = review_data(answers)
    (output / "assets").mkdir(parents=True, exist_ok=True)
    for name in ("review.css", "review.js"):
        copy2(BUNDLE / name, output / "assets" / name)
    write_workspace(output / "answers/index.html", {**replay, "handout": True}, asset_prefix="../assets/")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("journey", "answers", "output"):
        parser.add_argument(argument, type=Path)
    args = parser.parse_args()
    publish(args.journey, args.answers, args.output)

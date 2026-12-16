"""The demo video's edit: its chapters fit the recording, and the edit joins every part in order."""

import shutil
import subprocess
from pathlib import Path

from scripts.generate import demo_edit

ROOT = Path(__file__).resolve().parent.parent


def test_the_chapters_are_in_order_within_the_recording() -> None:
    plan = demo_edit.load()
    chapters = plan["chapters"]
    assert len(chapters) == 5
    assert [c["role"] for c in chapters] == [
        "Maintenance planner",
        "Reliability engineer",
        "Maintenance planner",
        "Maintenance manager",
        "Auditor",
    ]
    # CI has no ffmpeg, and the scaffold check runs without the assets.
    if demo_edit.RECORDING.is_file() and shutil.which("ffprobe"):
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                str(demo_edit.RECORDING),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode == 0:
            assert plan["end"][1] <= float(probe.stdout) + 0.05


def test_the_edit_opens_each_chapter_with_its_card_and_lays_its_overlay_over_it() -> None:
    chapters = demo_edit.load()["chapters"]
    chain = demo_edit.edit_filter(chapters)
    parts = len(chapters) * 2 + 2  # the title, a card and a stretch a chapter, the end
    assert chain.endswith(f"concat=n={parts}:v=1:a=0[out]")
    order = chain.rsplit(";", 1)[1]
    assert order.startswith("[title][card0][part0][card1][part1]") and "[part4][end]" in order
    for index, chapter in enumerate(chapters):
        assert f"trim=start={chapter['start']:.3f}:end={chapter['end']:.3f}" in chain
        assert f"[raw{index}][{3 + 2 * index}:v]overlay" in chain


def test_every_card_and_overlay_names_its_step() -> None:
    chapters = demo_edit.load()["chapters"]
    for index, chapter in enumerate(chapters):
        assert f"Step {index + 1} of 5" in demo_edit.chapter_card(chapters, index).html()
        assert f"Step {index + 1}/5" in demo_edit.overlay(chapters, index).html()
        assert chapter["role"] in demo_edit.overlay(chapters, index).html()

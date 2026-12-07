#!/usr/bin/env python3
"""Record the README's demo video, then cut it and make its cover picture.

    make readme-video

It seeds what `make readme-screens` seeds, and removes it afterwards in the same way, then records
one gearbox fault in a real browser, each part as the role that does it
(frontend/video/demo.spec.ts). Each role's browser is recorded whole. The recording says which
stretches to keep, and this cuts them out and joins them with ffmpeg, so the sign-ins and the wait
for the agents are left out. The investigation is rehearsed, so nothing reaches Claude.

It writes docs/assets/demo-video.mp4, and docs/assets/demo-video.png, the frame the README shows
with a play button, which links to the video. Run `make services` and the seeds first, with the
cluster running, and have ffmpeg installed.
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TypedDict

from PIL import Image, ImageDraw

from scripts.generate.console_screens import (
    FRONTEND,
    REPOSITORY,
    browser_env,
    prepare_browser,
    staged,
)

VIDEO = REPOSITORY / "docs" / "assets" / "demo-video.mp4"
COVER = REPOSITORY / "docs" / "assets" / "demo-video.png"
FPS = 25
# The planner's opening stretches, before the engineer's: the title, the fleet, a turbine, alarms.
PLANNER_OPENING = 4


class Cut(TypedDict):
    """One stretch to keep: a recording, and its start and end in seconds."""

    video: str
    keep: list[float]


def trim_filter(cuts: list[Cut], inputs: list[str]) -> str:
    """An ffmpeg filter that keeps each stretch, in order, at one size and rate, and joins them."""
    parts = []
    for number, cut in enumerate(cuts):
        source = inputs.index(cut["video"])
        start, end = cut["keep"]
        parts.append(
            f"[{source}:v]trim=start={start:.3f}:end={end:.3f},setpts=PTS-STARTPTS,"
            f"fps={FPS},scale=1280:720,format=yuv420p[v{number}]"
        )
    joined = "".join(f"[v{n}]" for n in range(len(cuts)))
    return ";".join([*parts, f"{joined}concat=n={len(cuts)}:v=1:a=0[out]"])


def cut(cuts: list[Cut], into: Path) -> None:
    inputs = list(dict.fromkeys(c["video"] for c in cuts))
    command = ["ffmpeg", "-y", "-loglevel", "error"]
    for source in inputs:
        command += ["-i", source]
    command += [
        "-filter_complex", trim_filter(cuts, inputs), "-map", "[out]",
        "-c:v", "libx264", "-preset", "slow", "-crf", "26", "-movflags", "+faststart",
        str(into),
    ]  # fmt: skip
    subprocess.run(command, check=True)


def frame_at(video: Path, seconds: float, into: Path) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{seconds:.2f}", "-i", str(video),
                    "-frames:v", "1", str(into)], check=True)  # fmt: skip


def cover(frame: Path, into: Path) -> None:
    """The frame, dimmed a little, with a play button in the middle."""
    picture = Image.open(frame).convert("RGB")
    shade = Image.new("RGB", picture.size, (11, 29, 51))
    picture = Image.blend(picture, shade, 0.35)
    draw = ImageDraw.Draw(picture)
    x, y, r = picture.width // 2, picture.height // 2, 62
    draw.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255))
    draw.polygon([(x - 20, y - 34), (x - 20, y + 34), (x + 38, y)], fill=(18, 57, 94))
    picture.save(into, optimize=True)


def findings_stretch(cuts: list[Cut]) -> int:
    """The cover shows the agents' findings: the engineer's last stretch but one, before the
    evidence."""
    engineer = cuts[PLANNER_OPENING]["video"]
    return [n for n, c in enumerate(cuts) if c["video"] == engineer][-2]


def duration(cuts: list[Cut], until: int) -> float:
    return sum(c["keep"][1] - c["keep"][0] for c in cuts[:until])


def record(password: str, work_order: str, into: Path) -> None:
    env = {**browser_env(password, work_order), "VIDEO_DIR": str(into)}
    subprocess.run(["npx", "playwright", "test", "-c", "playwright.video.config.ts"],
                   cwd=FRONTEND, env=env, check=True)  # fmt: skip


def main() -> int:
    if not shutil.which("ffmpeg"):
        print("Install ffmpeg first: brew install ffmpeg", file=sys.stderr)
        return 1
    prepare_browser()
    with tempfile.TemporaryDirectory() as folder:
        recorded = Path(folder)
        if staged(lambda password, work_order: record(password, work_order, recorded)):
            return 1
        cuts = json.loads((recorded / "cuts.json").read_text())
        cut(cuts, VIDEO)
        frame = recorded / "frame.png"
        frame_at(VIDEO, duration(cuts, findings_stretch(cuts)) + 2.0, frame)
        cover(frame, COVER)
    print(f"Recorded {VIDEO.relative_to(REPOSITORY)} and {COVER.relative_to(REPOSITORY)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

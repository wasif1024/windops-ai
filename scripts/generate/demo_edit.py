#!/usr/bin/env python3
"""Edit the README's demo video from its recording: chapters, a step bar, and title and end cards.

    make readme-demo

The recording, docs/assets/demo/recording.mp4, is what `make readme-video` captured from the
running platform. scripts/generate/demo_chapters.json says where in it each part of the story starts
and ends, and who acts in it. This replaces the recording's own title and end cards with new ones,
opens each chapter with a short card naming its step and role, and shows the step, the role and a
five-part progress bar over the console throughout. Nothing in the console footage is changed.

It writes docs/assets/demo-video.mp4, and docs/assets/demo-video.gif, which the README plays. The
cards are drawn like the README's other pictures (readme_art.py), so ffmpeg and the frontend's
Playwright are all it needs: no cluster.
"""

import html
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from scripts.generate.console_video import gif_filter
from scripts.generate.readme_art import Page, render

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "docs" / "assets" / "demo"
RECORDING = DEMO / "recording.mp4"
CHAPTERS = Path(__file__).with_name("demo_chapters.json")
VIDEO = ROOT / "docs" / "assets" / "demo-video.mp4"
ANIMATION = ROOT / "docs" / "assets" / "demo-video.gif"
WIDTH, HEIGHT, FPS = 1280, 720, 25
GIF_WIDTH = 960
TITLE_SECONDS, CHAPTER_SECONDS, END_SECONDS, FADE = 5.0, 2.4, 5.0, 0.35

CARD_STYLE = """
#canvas { background: linear-gradient(150deg, #16304f 0%, #0f172a 55%, #0b1220 100%); color: #fff; }
.kicker { position: absolute; left: 96px; font-size: 18px; font-weight: 700; letter-spacing: .14em;
  text-transform: uppercase; color: #fbbf24; }
.big { position: absolute; left: 96px; right: 96px; font-weight: 800; letter-spacing: -0.02em;
  line-height: 1.08; }
.line { position: absolute; left: 96px; right: 140px; font-size: 24px; line-height: 1.45;
  color: #cbd5e1; }
.role { position: absolute; left: 96px; font-size: 18px; font-weight: 700; padding: 6px 16px;
  border-radius: 999px; background: #fbbf24; color: #0f172a; }
.steps { position: absolute; left: 96px; right: 96px; bottom: 92px; display: flex; gap: 14px; }
.steps div { flex: 1; border-top: 4px solid #334155; padding-top: 12px; font-size: 15px;
  color: #64748b; font-weight: 600; }
.steps div.done { border-color: #94a3b8; color: #94a3b8; }
.steps div.now { border-color: #fbbf24; color: #fff; }
.note { position: absolute; left: 96px; right: 96px; bottom: 34px; font-size: 16px;
  color: #94a3b8; }
.stats { position: absolute; left: 96px; right: 96px; top: 400px; display: flex; gap: 22px; }
.stats div { flex: 1; border: 1px solid #334155; border-radius: 14px; padding: 18px 20px;
  background: rgba(15, 23, 42, .6); }
.stats b { display: block; font-size: 34px; color: #fbbf24; }
.stats span { font-size: 16px; color: #cbd5e1; }
"""

OVERLAY_STYLE = """
body, #canvas { background: transparent !important; }
.badge { position: absolute; top: 15px; left: 290px; display: flex;
  align-items: center; gap: 10px; padding: 4px 6px 4px 14px; border-radius: 999px;
  background: rgba(15, 23, 42, .92); color: #fff; font-size: 14px; font-weight: 650;
  box-shadow: 0 4px 14px rgba(15, 23, 42, .3); white-space: nowrap; }
.badge b { color: #fbbf24; }
.badge span { padding: 2px 10px; border-radius: 999px; background: #fbbf24; color: #0f172a;
  font-weight: 750; }
.bar { position: absolute; left: 0; right: 0; bottom: 0; height: 6px; display: flex; gap: 3px; }
.bar div { flex: 1; background: rgba(15, 23, 42, .25); }
.bar div.done { background: #94a3b8; }
.bar div.now { background: #fbbf24; }
"""


def load() -> dict[str, Any]:
    plan: dict[str, Any] = json.loads(CHAPTERS.read_text())
    chapters = plan["chapters"]
    times = [plan["title"][1]] + [t for c in chapters for t in (c["start"], c["end"])]
    if times != sorted(times) or chapters[-1]["end"] > plan["end"][0]:
        raise ValueError(f"{CHAPTERS.name}: the title, chapters and end card must be in order")
    return plan


def steps(chapters: list[dict[str, Any]], now: int) -> str:
    cells = []
    for index, chapter in enumerate(chapters):
        state = "now" if index == now else "done" if index < now else ""
        cells.append(f'<div class="{state}">{index + 1}. {html.escape(chapter["heading"])}</div>')
    return "".join(cells)


def title_card(chapters: list[dict[str, Any]]) -> Page:
    page = Page(WIDTH, HEIGHT)
    page.style = CARD_STYLE
    page.add('<div class="kicker" style="top:150px">WindOps AI · a demo</div>')
    page.add(
        '<div class="big" style="top:192px;font-size:64px">One gearbox fault,<br>'
        "from the alarm to a decision</div>"
    )
    page.add(
        '<div class="line" style="top:360px">Rules detect it, AI agents investigate and draft '
        "the work, and people decide. Recorded in a real browser against the running "
        "platform.</div>"
    )
    page.add(f'<div class="steps">{steps(chapters, -1)}</div>')
    page.add(
        '<div class="note">Synthetic data from the turbine simulator. The agents run rehearsed: '
        "the real team on a scripted model.</div>"
    )
    return page


def chapter_card(chapters: list[dict[str, Any]], index: int) -> Page:
    chapter = chapters[index]
    page = Page(WIDTH, HEIGHT)
    page.style = CARD_STYLE
    page.add(f'<div class="kicker" style="top:170px">Step {index + 1} of {len(chapters)}</div>')
    page.add(
        f'<div class="big" style="top:210px;font-size:72px">{html.escape(chapter["heading"])}</div>'
    )
    page.add(f'<div class="role" style="top:320px">{html.escape(chapter["role"])}</div>')
    page.add(f'<div class="line" style="top:380px">{html.escape(chapter["line"])}</div>')
    page.add(f'<div class="steps">{steps(chapters, index)}</div>')
    return page


def end_card() -> Page:
    page = Page(WIDTH, HEIGHT)
    page.style = CARD_STYLE
    page.add('<div class="kicker" style="top:150px">What you saw</div>')
    page.add(
        '<div class="big" style="top:190px;font-size:64px">Agents recommend.<br>People decide.'
        "</div>"
    )
    stats = (
        ("6", "AI agents, each with allowlisted tools"),
        ("5", "layers that refuse an agent's approval"),
        ("23", "microservices on Kubernetes, locally and on AKS"),
    )
    cells = "".join(f"<div><b>{n}</b><span>{text}</span></div>" for n, text in stats)
    page.add(f'<div class="stats">{cells}</div>')
    page.add('<div class="note">github.com/wasif1024/windops-ai · Apache 2.0</div>')
    return page


def overlay(chapters: list[dict[str, Any]], index: int) -> Page:
    chapter = chapters[index]
    page = Page(WIDTH, HEIGHT)
    page.style = OVERLAY_STYLE
    page.add(
        f'<div class="badge"><b>Step {index + 1}/{len(chapters)}</b>'
        f"{html.escape(chapter['heading'])}<span>{html.escape(chapter['role'])}</span></div>"
    )
    bar = "".join(
        f'<div class="{"now" if i == index else "done" if i < index else ""}"></div>'
        for i in range(len(chapters))
    )
    page.add(f'<div class="bar">{bar}</div>')
    return page


def card_input(image: Path, seconds: float) -> list[str]:
    return ["-loop", "1", "-framerate", str(FPS), "-t", f"{seconds:.3f}", "-i", str(image)]


def edit_filter(chapters: list[dict[str, Any]]) -> str:
    """Inputs: 0 the recording; then the title card, each chapter's card and overlay, the end card.

    Each card fades in and out; each chapter is its stretch of the recording with its overlay."""
    fade = f"fade=t=in:st=0:d={FADE},fade=t=out:st={{out}}:d={FADE}"
    parts, order = [], []
    norm = f"fps={FPS},scale={WIDTH}:{HEIGHT},format=yuv420p,setsar=1"
    parts.append(f"[1:v]{norm},{fade.format(out=TITLE_SECONDS - FADE)}[title]")
    order.append("[title]")
    for index, chapter in enumerate(chapters):
        card, layer = 2 + 2 * index, 3 + 2 * index
        parts.append(f"[{card}:v]{norm},{fade.format(out=CHAPTER_SECONDS - FADE)}[card{index}]")
        parts.append(
            f"[0:v]trim=start={chapter['start']:.3f}:end={chapter['end']:.3f},setpts=PTS-STARTPTS,"
            f"{norm}[raw{index}];[raw{index}][{layer}:v]overlay=0:0:shortest=1,format=yuv420p"
            f"[part{index}]"
        )
        order += [f"[card{index}]", f"[part{index}]"]
    end = 2 + 2 * len(chapters)
    parts.append(f"[{end}:v]{norm},{fade.format(out=END_SECONDS - FADE)}[end]")
    order.append("[end]")
    return ";".join([*parts, f"{''.join(order)}concat=n={len(order)}:v=1:a=0[out]"])


def main() -> int:
    if not shutil.which("ffmpeg"):
        print("Install ffmpeg first: brew install ffmpeg", file=sys.stderr)
        return 1
    plan = load()
    chapters = plan["chapters"]
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        pages: list[tuple[str, Page, bool]] = [("title", title_card(chapters), False)]
        for index in range(len(chapters)):
            pages.append((f"card{index}", chapter_card(chapters, index), False))
            pages.append((f"layer{index}", overlay(chapters, index), True))
        pages.append(("end", end_card(), False))
        jobs: list[dict[str, object]] = []
        for name, page, transparent in pages:
            source = folder / f"{name}.html"
            source.write_text(page.html())
            jobs.append(
                {
                    "html": str(source),
                    "out": str(folder / f"{name}.png"),
                    "width": WIDTH,
                    "scale": 1,
                    "transparent": transparent,
                }
            )
        render(jobs, folder)
        command = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(RECORDING)]
        command += card_input(folder / "title.png", TITLE_SECONDS)
        for index in range(len(chapters)):
            command += card_input(folder / f"card{index}.png", CHAPTER_SECONDS)
            command += [
                "-loop",
                "1",
                "-framerate",
                str(FPS),
                "-i",
                str(folder / f"layer{index}.png"),
            ]
        command += card_input(folder / "end.png", END_SECONDS)
        command += [
            "-filter_complex",
            edit_filter(chapters),
            "-map",
            "[out]",
            "-c:v",
            "libx264",
            "-preset",
            "slow",
            "-crf",
            "24",
            "-movflags",
            "+faststart",
            str(VIDEO),
        ]
        subprocess.run(command, check=True)
    # The README shows it at most about 900 pixels wide, so the GIF is drawn at 960.
    small = f"scale={GIF_WIDTH}:-1:flags=lanczos,{gif_filter()}"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(VIDEO),
            "-vf",
            small,
            "-loop",
            "0",
            str(ANIMATION),
        ],
        check=True,
    )
    for path in (VIDEO, ANIMATION):
        print(f"Wrote {path.relative_to(ROOT)} ({path.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

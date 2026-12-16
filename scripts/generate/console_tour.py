#!/usr/bin/env python3
"""Compose the README's console screenshots into one picture, docs/assets/readme/console.png.

Eight desktop screens in order, from a turbine running hot to the audit trail of a person's
decision, two to a row, each in a browser frame with its address, its step, the role it was
captured as, and a caption, in the style of the README's other pictures (readme_art.py). The
screens around them (AROUND) are linked from the README's table instead. The screenshots come from
`make readme-screens` (console_screens.py), which captures them from the running platform. Run
this alone to compose them again:

    uv run python -m scripts.generate.console_tour
"""

import tempfile
from dataclasses import dataclass
from pathlib import Path

from scripts.generate.readme_art import KINDS, Page, render

ASSETS = Path(__file__).resolve().parents[2] / "docs" / "assets"
SCREENS_DIR = ASSETS / "screens"
OUT = ASSETS / "readme" / "console.png"


@dataclass(frozen=True)
class Screen:
    file: str
    path: str
    title: str
    caption: str
    role: str


# From a fault to an audited decision, in order.
JOURNEY = (
    Screen(
        "turbine-detail",
        "screens/fleet?turbine=dogger-east-t01",
        "A turbine runs hot",
        "Live readings and charts, suspect values marked",
        "Planner",
    ),
    Screen(
        "alarm-console",
        "screens/alarms",
        "Alarm console",
        "Most severe first; severity from the controller or catalogue",
        "Planner",
    ),
    Screen(
        "investigation-live",
        "screens/investigations?case=…",
        "Agents investigate",
        "The agent team's progress, followed live",
        "Engineer",
    ),
    Screen(
        "investigation",
        "screens/investigations?case=…",
        "Findings to review",
        "Each finding cited, for a person to accept or challenge",
        "Engineer",
    ),
    Screen(
        "evidence",
        "screens/investigations?case=…&evidence",
        "Frozen evidence",
        "The snapshot the run rested on, its hashes checked again",
        "Engineer",
    ),
    Screen(
        "work-order",
        "screens/maintenance?work_order=…",
        "An agent's draft",
        "Validated against parts, turbine and policy; only a person submits",
        "Planner",
    ),
    Screen(
        "approval",
        "screens/approvals?approval=…",
        "A person decides",
        "The plan, its validation and history, to approve or reject",
        "Manager",
    ),
    Screen(
        "audit-explorer",
        "screens/audit",
        "The audit trail",
        "Every decision recorded, the hash chain checked intact",
        "Auditor",
    ),
)
# The console around it.
AROUND = (
    Screen(
        "fleet-overview",
        "screens/fleet",
        "Fleet overview",
        "Every wind farm and turbine, live power, wind and freshness",
        "Planner",
    ),
    Screen(
        "maintenance-planner",
        "screens/maintenance",
        "Maintenance planner",
        "Work orders by status; an agent's draft is marked",
        "Planner",
    ),
    Screen(
        "knowledge-library",
        "screens/knowledge",
        "Knowledge library",
        "Manuals and procedures, searched with citations",
        "Engineer",
    ),
    Screen(
        "administration",
        "screens/admin",
        "Administration",
        "Each role's permissions; approval changes need a second admin",
        "Administrator",
    ),
)
SCREENS = JOURNEY + AROUND
PHONE = "phone-investigation"

WIDTH, MARGIN, GAP = 1800, 44, 40
CARD_W = (WIDTH - 2 * MARGIN - GAP) // 2
BAR, CAPTION = 34, 74
SHOT_H = CARD_W * 900 // 1440
ROW_H = BAR + SHOT_H + CAPTION + 30
TOP = 140

STYLE = """
.card { position: absolute; border-radius: 14px; overflow: hidden; border: 1px solid #d6dde8;
  box-shadow: 0 10px 30px rgba(15, 23, 42, .10); background: #fff; }
.bar { height: 34px; background: #eef2f7; display: flex; align-items: center; gap: 7px;
  padding: 0 14px; border-bottom: 1px solid #d6dde8; }
.bar i { width: 11px; height: 11px; border-radius: 50%; display: inline-block; }
.bar span { margin-left: 12px; flex: 1; background: #fff; border-radius: 7px; height: 22px;
  font: 12px/22px "SF Mono", Menlo, monospace; color: #64748b; padding: 0 10px; }
.card img { display: block; width: 100%; }
.step { position: absolute; display: flex; align-items: center; gap: 12px; }
.step b { width: 32px; height: 32px; border-radius: 50%; background: #0f172a; color: #fbbf24;
  display: inline-flex; align-items: center; justify-content: center; font-size: 15px; }
.step .h { font-size: 19px; font-weight: 750; }
.cap { position: absolute; font-size: 14px; color: #5b6678; }
"""


def build() -> None:
    rows = (len(JOURNEY) + 1) // 2
    page = Page(WIDTH, TOP + rows * ROW_H + 70)
    page.style = STYLE
    page.heading(
        "The operations console",
        "From a fault to an audited decision, captured from the running platform as the "
        "role that does each step. Synthetic demo fleet; nothing here is a mock-up.",
    )
    for index, screen in enumerate(JOURNEY):
        x = MARGIN + (index % 2) * (CARD_W + GAP)
        y = TOP + (index // 2) * ROW_H
        image = (SCREENS_DIR / f"{screen.file}.png").resolve().as_uri()
        page.add(
            f'<div class="card" style="left:{x}px;top:{y}px;width:{CARD_W}px">'
            '<div class="bar"><i style="background:#f87171"></i><i style="background:#fbbf24"></i>'
            f'<i style="background:#34d399"></i><span>windops.example/{screen.path}</span></div>'
            f'<img src="{image}" alt=""></div>'
        )
        below = y + BAR + SHOT_H + 16
        page.add(
            f'<div class="step" style="left:{x}px;top:{below}px"><b>{index + 1}</b>'
            f'<span class="h">{screen.title}</span></div>'
        )
        ink, fill = KINDS["human"][:2]  # every screen is a person's
        page.add(
            f'<div class="chip" style="right:{WIDTH - x - CARD_W}px;top:{below + 4}px;'
            f'color:{ink};border-color:{ink};background:{fill}">{screen.role}</div>'
        )
        page.add(
            f'<div class="cap" style="left:{x + 44}px;top:{below + 38}px">{screen.caption}</div>'
        )
    page.footer(
        "Agents recommend and draft.<b>·</b>Deterministic services and authorized people decide."
    )
    with tempfile.TemporaryDirectory() as temp:
        source = Path(temp) / "console.html"
        source.write_text(page.html())
        OUT.parent.mkdir(parents=True, exist_ok=True)
        render([{"html": str(source), "out": str(OUT), "width": WIDTH}], Path(temp))


if __name__ == "__main__":
    build()

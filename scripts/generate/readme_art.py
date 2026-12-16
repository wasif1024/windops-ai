#!/usr/bin/env python3
"""Draw the README's pictures: how the platform works, at a glance and in detail.

    make readme-art

Each picture is an HTML page laid out here, drawn by Chromium (frontend/scripts/render-art.mjs)
at twice its size, so text stays sharp. The animation is the same page captured frame by frame,
joined into a GIF with ffmpeg. What the pictures name comes from the repository where it can: the
agents and their tools from agents/*/agent.yaml, the services from the platform diagram's groups,
the pods from the Azure overlay, and the pipeline's stages from its definition.

It writes, into docs/assets/readme/:

- overview.png: from an alarm to an approved fix, step by step, and who does each step;
- investigation.gif: one investigation, animated;
- architecture.png: the platform, namespace by namespace;
- trust.png: the five layers that keep an agent from deciding;
- azure.png: the platform on Azure, and the pipeline that deploys it.

The demo video and the console tour are captured from the running platform instead
(`make readme-video`, `make readme-screens`).
"""

import html
import itertools
import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from scripts.generate import readme_visuals as platform

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "assets" / "readme"
FRONTEND = ROOT / "frontend"
GIF_FPS = 10
STEP_FRAMES = 32  # 3.2 seconds a step

# Who does what: the three kinds of actor, and the platform's plain parts.
KINDS = {
    "rule": ("#0f766e", "#e6f6f3", "Deterministic rule"),
    "agent": ("#6d28d9", "#f1ebff", "AI agent"),
    "human": ("#b45309", "#fff4e0", "Person"),
    "service": ("#334155", "#f4f6f9", "Service"),
    "azure": ("#0062ad", "#e7f1fb", "Azure"),
    "external": ("#1d4ed8", "#eef3ff", "External API"),
    "data": ("#166534", "#ecf8ef", "Data"),
}

AGENT_TITLES = {
    "supervisor": "Supervisor",
    "scada-analyst": "SCADA Analyst",
    "reliability-engineer": "Reliability Engineer",
    "safety-researcher": "Safety Researcher",
    "production-impact": "Production Impact",
    "maintenance-planner": "Maintenance Planner",
}


@dataclass(frozen=True)
class Agent:
    name: str
    title: str
    description: str
    tools: tuple[str, ...]


def agents() -> dict[str, Agent]:
    found = {}
    for path in sorted((ROOT / "agents").glob("*/agent.yaml")):
        spec = yaml.safe_load(path.read_text())
        found[spec["name"]] = Agent(
            spec["name"], AGENT_TITLES[spec["name"]], spec["description"], tuple(spec["tools"])
        )
    return found


def mcp_servers() -> tuple[str, ...]:
    """The servers the agents' tools are on, in the order they first appear."""
    servers = []
    for agent in agents().values():
        for tool in agent.tools:
            prefix, server, *_ = tool.split(".")
            if prefix == "mcp" and server not in servers:
                servers.append(server)
    return tuple(servers)


# Icons, drawn as simple strokes on a 24-unit grid.
ICONS = {
    "people": '<circle cx="9" cy="8" r="3.2"/><path d="M3 20c0-3.6 2.7-6 6-6s6 2.4 6 6"/>'
    '<circle cx="17" cy="9" r="2.6"/><path d="M15.5 14.2c2.9.1 5.5 2.2 5.5 5.8"/>',
    "person": '<circle cx="12" cy="8" r="3.6"/><path d="M5 20.5c0-4 3.1-6.5 7-6.5s7 2.5 7 6.5"/>',
    "turbine": '<path d="M12 11v10M9 21h6"/><circle cx="12" cy="9" r="1.6"/>'
    '<path d="M12 7.4 13 2.5M13.4 9.8l4.6 2.6M10.6 9.8 6 12.4"/>',
    "shield": '<path d="M12 3 4.5 6v6c0 4.4 3.2 7.8 7.5 9 4.3-1.2 7.5-4.6 7.5-9V6z"/>'
    '<path d="m9 12 2.2 2.2L15.5 10"/>',
    "gateway": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 12h10m-3-3 3 3-3 3"/>',
    "key": '<circle cx="8" cy="12" r="3.5"/><path d="M11.5 12H21m-3 0v3m-3-3v2"/>',
    "screen": '<rect x="3" y="4" width="18" height="12" rx="1.6"/><path d="M8 20h8m-4-4v4"/>',
    "server": '<rect x="4" y="4" width="16" height="7" rx="1.5"/><rect x="4" y="13" width="16" '
    'height="7" rx="1.5"/><path d="M8 7.5h.01M8 16.5h.01"/>',
    "database": '<ellipse cx="12" cy="5.5" rx="7" ry="2.6"/><path d="M5 5.5v13c0 1.4 3.1 2.6 7 '
    '2.6s7-1.2 7-2.6v-13M5 12c0 1.4 3.1 2.6 7 2.6s7-1.2 7-2.6"/>',
    "queue": '<rect x="3" y="7" width="18" height="10" rx="2"/><path d="M7 7v10M11 7v10M15 7v10"/>',
    "spark": '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/>'
    '<path d="M18.5 16l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z"/>',
    "tool": '<path d="M14.5 6.5a4 4 0 0 0-5.3 5.1L3.5 17.3l3.2 3.2 5.7-5.7a4 4 0 0 0 5.1-5.3l-2.4 '
    '2.4-2.4-.8-.8-2.4z"/>',
    "cloud": '<path d="M7 18h10a4 4 0 0 0 .6-8 5.5 5.5 0 0 0-10.6 1.2A3.4 3.4 0 0 0 7 18z"/>',
    "chart": '<path d="M4 20V4m0 16h16"/><path d="m7 15 4-4 3 3 5-6"/>',
    "check": '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="m8.5 12 2.5 2.5 4.5-5"/>',
    "lock": '<rect x="5" y="10.5" width="14" height="10" rx="2"/>'
    '<path d="M8 10.5V8a4 4 0 0 1 8 0v2.5"/>',
    "doc": '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4M9 12h6M9 16h6"/>',
    "scale": '<path d="M12 4v16M7 20h10M5 8h14"/><path d="m5 8-2.5 6h5zM19 8l-2.5 6h5z"/>',
    "clipboard": '<rect x="5" y="5" width="14" height="16" rx="2"/>'
    '<path d="M9 3.5h6V7H9zM9 12h6M9 16h4"/>',
    "audit": '<path d="M7 4h10v16H7z"/><path d="M10 8h4M10 12h4M10 16h2"/>'
    '<circle cx="18" cy="18" r="3"/><path d="m20.2 20.2 1.8 1.8"/>',
    "pipeline": '<circle cx="5" cy="12" r="2.2"/><circle cx="12" cy="12" r="2.2"/>'
    '<circle cx="19" cy="12" r="2.2"/><path d="M7.2 12h2.6m4.4 0h2.6"/>',
    "container": '<path d="M12 3 20 7.5v9L12 21l-8-4.5v-9z"/>'
    '<path d="m4 7.5 8 4.5 8-4.5M12 12v9"/>',
    "bell": '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/>',
    "search": '<circle cx="11" cy="11" r="6"/><path d="m20 20-4.5-4.5"/>',
    "weather": '<circle cx="8" cy="8" r="3"/><path d="M8 2v1.5M2 8h1.5M3.8 3.8l1 1M12.2 3.8l-1 1"/>'
    '<path d="M9 19h9a3 3 0 0 0 .3-6 4.2 4.2 0 0 0-8 .9A2.6 2.6 0 0 0 9 19z"/>',
    "id": '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="11" r="2.2"/>'
    '<path d="M5.8 16c.5-1.6 1.7-2.4 3.2-2.4s2.7.8 3.2 2.4M14.5 10h4M14.5 13.5h3"/>',
}


def icon(name: str, color: str, size: int = 22) -> str:
    return (
        f'<svg class="icon" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
        f"{ICONS[name]}</svg>"
    )


STYLE = """
* { box-sizing: border-box; margin: 0; }
body { background: #ffffff; font-family: "Inter", system-ui, -apple-system, "Segoe UI", Helvetica,
  Arial, sans-serif; color: #0f172a; -webkit-font-smoothing: antialiased; }
#canvas { position: relative; background: #ffffff; overflow: hidden; }
.title { position: absolute; left: 44px; top: 34px; font-size: 30px; font-weight: 750;
  letter-spacing: -0.02em; }
.subtitle { position: absolute; left: 44px; top: 80px; font-size: 16px; color: #5b6678; }
.box { position: absolute; border-radius: 12px; border: 1.5px solid; padding: 10px 12px;
  display: flex; gap: 10px; align-items: flex-start; background: #fff; }
.box.center { align-items: center; justify-content: center; text-align: center;
  flex-direction: column;
  gap: 4px; }
.box .t { font-size: 15px; font-weight: 650; line-height: 1.25; }
.box .s { font-size: 12.5px; color: #5b6678; line-height: 1.35; margin-top: 2px; }
.box .icon { flex: none; margin-top: 1px; }
.zone { position: absolute; border-radius: 16px; border: 1.5px dashed #c5cede;
  background: #fafbfd; }
.zone .label { position: absolute; left: 16px; top: -11px; background: #fff; padding: 0 8px;
  font-size: 13px; font-weight: 700; color: #475569; letter-spacing: 0.01em; border-radius: 6px; }
.zone .label code { font-family: "SF Mono", Menlo, Consolas, monospace; font-size: 12.5px;
  color: #0062ad; }
.zone.solid { border-style: solid; background: #fff; }
.chip { position: absolute; font-size: 12.5px; font-weight: 600; padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid; background: #fff; white-space: nowrap; }
.note { position: absolute; font-size: 12.5px; color: #5b6678; line-height: 1.4; }
.lane-label { position: absolute; font-size: 13px; font-weight: 750; letter-spacing: 0.06em;
  text-transform: uppercase; }
.legend { position: absolute; display: flex; gap: 18px; font-size: 13px; color: #475569;
  align-items: center; }
.legend span { white-space: nowrap; display: inline-flex; align-items: center; gap: 7px; }
.legend i { width: 14px; height: 14px; border-radius: 4px; border: 1.5px solid;
  display: inline-block; }
.footer { position: absolute; left: 0; right: 0; bottom: 0; height: 54px; background: #0f172a;
  color: #fff; display: flex; align-items: center; justify-content: center; font-size: 15px;
  font-weight: 650; letter-spacing: 0.01em; }
.footer b { color: #fbbf24; font-weight: 700; margin: 0 6px; }
svg.wires { position: absolute; left: 0; top: 0; pointer-events: none; overflow: visible; }
.wire-label { font-size: 12px; fill: #475569; font-weight: 600; }
"""


@dataclass
class Page:
    """One picture: boxes placed by hand, with wires drawn between them."""

    width: int
    height: int
    parts: list[str] = field(default_factory=list)
    wires: list[str] = field(default_factory=list)
    style: str = ""
    script: str = ""

    def add(self, markup: str) -> None:
        self.parts.append(markup)

    def heading(self, title: str, subtitle: str) -> None:
        self.add(f'<div class="title">{title}</div><div class="subtitle">{subtitle}</div>')

    def box(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        kind: str,
        title: str,
        sub: str = "",
        glyph: str = "",
        center: bool = False,
        ident: str = "",
        extra: str = "",
    ) -> None:
        ink, fill = KINDS[kind][:2]
        attrs = f' id="{ident}"' if ident else ""
        cls = "box center" if center else "box"
        mark = icon(glyph, ink) if glyph else ""
        text = f'<div><div class="t">{title}</div>' + (f'<div class="s">{sub}</div>' if sub else "")
        self.add(
            f'<div class="{cls} {extra}"{attrs} '
            f'style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;'
            f'border-color:{ink};background:{fill}">{mark}{text}</div></div>'
        )

    def zone(self, x: float, y: float, w: float, h: float, label: str, solid: bool = False) -> None:
        cls = "zone solid" if solid else "zone"
        self.add(
            f'<div class="{cls}" style="left:{x}px;top:{y}px;width:{w}px;height:{h}px">'
            f'<div class="label">{label}</div></div>'
        )

    def chip(self, x: float, y: float, kind: str, text: str, ident: str = "") -> None:
        ink, fill = KINDS[kind][:2]
        attrs = f' id="{ident}"' if ident else ""
        self.add(
            f'<div class="chip"{attrs} style="left:{x}px;top:{y}px;color:{ink};border-color:{ink};'
            f'background:{fill}">{text}</div>'
        )

    def note(self, x: float, y: float, w: float, text: str, align: str = "left") -> None:
        self.add(
            f'<div class="note" style="left:{x}px;top:{y}px;width:{w}px;text-align:{align}">'
            f"{text}</div>"
        )

    def wire(
        self,
        points: list[tuple[float, float]],
        color: str = "#64748b",
        dashed: bool = False,
        label: str = "",
        at: tuple[float, float] | None = None,
        ident: str = "",
        both: bool = False,
    ) -> None:
        path = "M" + " L".join(f"{x},{y}" for x, y in points)
        dash = ' stroke-dasharray="6 5"' if dashed else ""
        marker = color.lstrip("#")
        ends = f' marker-end="url(#a{marker})"' + (
            f' marker-start="url(#s{marker})"' if both else ""
        )
        attrs = f' id="{ident}"' if ident else ""
        self.wires.append(
            f'<path{attrs} d="{path}" fill="none" stroke="{color}" stroke-width="1.8"{dash}{ends}/>'
        )
        if label and at:
            x, y = at
            width = len(label) * 6.6 + 12
            self.wires.append(
                f'<rect x="{x - width / 2}" y="{y - 10}" width="{width}" height="20" rx="5" '
                f'fill="#ffffff"/><text class="wire-label" x="{x}" y="{y + 4}" '
                f'text-anchor="middle">{html.escape(label)}</text>'
            )

    def legend(self, x: float, y: float, kinds: tuple[str, ...], wires: bool = True) -> None:
        items = []
        for kind in kinds:
            ink, fill, name = KINDS[kind]
            items.append(f'<span><i style="border-color:{ink};background:{fill}"></i>{name}</span>')
        if wires:
            items.append(
                '<span><svg width="30" height="10"><path d="M1 5h24" stroke="#64748b" '
                'stroke-width="1.8"/><path d="M22 1l5 4-5 4" fill="none" stroke="#64748b" '
                'stroke-width="1.8"/></svg>call</span>'
            )
            items.append(
                '<span><svg width="30" height="10"><path d="M1 5h24" stroke="#7c3aed" '
                'stroke-width="1.8" stroke-dasharray="5 4"/></svg>event</span>'
            )
        self.add(f'<div class="legend" style="left:{x}px;top:{y}px">{"".join(items)}</div>')

    def footer(self, markup: str) -> None:
        self.add(f'<div class="footer">{markup}</div>')

    def html(self) -> str:
        colors = {ink for ink, _, _ in KINDS.values()} | {
            "#64748b",
            "#7c3aed",
            "#94a3b8",
            "#f59e0b",
        }
        markers = "".join(
            f'<marker id="a{c.lstrip("#")}" viewBox="0 0 10 10" refX="8.5" refY="5" '
            f'markerWidth="7" '
            f'markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" '
            f'fill="{c}"/></marker>'
            f'<marker id="s{c.lstrip("#")}" viewBox="0 0 10 10" refX="8.5" refY="5" '
            f'markerWidth="7" '
            f'markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" '
            f'fill="{c}"/></marker>'
            for c in sorted(colors)
        )
        svg = (
            f'<svg class="wires" width="{self.width}" height="{self.height}"><defs>{markers}</defs>'
            f"{''.join(self.wires)}</svg>"
        )
        return (
            "<!doctype html><html><head><meta charset='utf-8'>"
            f"<style>{STYLE}{self.style}</style></head><body>"
            f'<div id="canvas" style="width:{self.width}px;height:{self.height}px">'
            f"{''.join(self.parts)}{svg}</div><script>{self.script}</script></body></html>"
        )


# 1. From an alarm to an approved fix: the steps, in three lanes by who does them.

OVERVIEW_STEPS = (
    ("rule", "turbine", "Detect", "Versioned rules spot a gearbox running hot in live telemetry"),
    ("rule", "lock", "Open a case", "One case per fault, its evidence frozen and hashed"),
    (
        "agent",
        "spark",
        "Investigate",
        "A Supervisor and five specialists, through allowlisted tools",
    ),
    ("rule", "scale", "Check", "Policy, production impact and weather rules judge the proposal"),
    ("agent", "clipboard", "Draft", "The planner agent drafts a work order, checked against stock"),
    ("human", "person", "Review", "An engineer weighs the cited findings; a planner submits"),
    ("human", "check", "Approve", "An eligible manager with no hand in it approves or rejects"),
    ("rule", "chart", "Verify", "The fault rules confirm the fix, then a person closes the case"),
)
LANES = (("rule", "Deterministic rules"), ("agent", "AI agents"), ("human", "People"))


def overview() -> Page:
    page = Page(1800, 800)
    page.heading(
        "From a turbine alarm to an approved repair",
        "Rules detect and decide what can be computed. Agents investigate and draft. People "
        "decide.",
    )
    left, top, lane_h, col_w, gap = 230, 140, 168, 178, 16
    for row, (kind, name) in enumerate(LANES):
        ink, fill, _ = KINDS[kind]
        y = top + row * lane_h
        page.add(
            f'<div style="position:absolute;left:24px;top:{y}px;width:{1800 - 48}px;'
            f'height:{lane_h - 12}px;border-radius:14px;background:{fill};opacity:.55"></div>'
        )
        page.add(
            f'<div class="lane-label" style="left:44px;top:{y + lane_h / 2 - 20}px;color:{ink};'
            f'width:170px">{name}</div>'
        )
    centers = []
    for index, (kind, glyph, title, sub) in enumerate(OVERVIEW_STEPS):
        row = [k for k, _ in LANES].index(kind)
        x = left + index * (col_w + gap)
        y = top + row * lane_h + 14
        ink = KINDS[kind][0]
        page.box(x, y, col_w, lane_h - 40, kind, f"{index + 1}. {title}", sub, glyph)
        centers.append((x, y, ink))
    for (x0, y0, _), (x1, y1, ink) in itertools.pairwise(centers):
        h = lane_h - 40
        if y0 == y1:
            page.wire([(x0 + col_w, y0 + h / 2), (x1 - 2, y1 + h / 2)], ink)
        else:
            mid = x0 + col_w + gap / 2
            page.wire(
                [
                    (x0 + col_w, y0 + h / 2),
                    (mid, y0 + h / 2),
                    (mid, y1 + h / 2),
                    (x1 - 2, y1 + h / 2),
                ],
                ink,
            )
    audit_y = top + 3 * lane_h + 8
    page.box(
        left,
        audit_y,
        8 * col_w + 7 * gap,
        58,
        "service",
        "Every step is recorded in a hash-chained, append-only audit trail",
        "By a person, a service or an agent, with one correlation ID from the alarm to the closure",
        "audit",
    )
    page.note(44, audit_y + 8, 170, "<b>Audit</b><br>every step")
    page.footer(
        "Agents recommend.<b>·</b>Deterministic services and authorized people decide."
        "<b>·</b>Nothing ever commands a turbine."
    )
    return page


# 2. One investigation, animated: what moves where, step by step.

ANIMATION_STEPS = (
    (
        "A rule detects the fault",
        "Telemetry from DE-T01 breaks a versioned gearbox rule. "
        "A case opens with its evidence frozen and hashed.",
        ["telemetry", "detect", "case"],
        ["w-tel", "w-case"],
    ),
    (
        "The Supervisor plans",
        "The Agent Runtime claims the run under a lease. The Supervisor reads "
        "the case and plans a bounded investigation.",
        ["case", "supervisor", "m-windops"],
        ["w-sup", "t-supervisor"],
    ),
    (
        "Specialists investigate",
        "Four specialists work in parallel, each with only its own tools and "
        "a token minted for that one call.",
        [
            "supervisor",
            "scada",
            "reliability",
            "safety",
            "impact",
            "m-windops",
            "m-documentation",
            "m-tavily",
            "m-weather",
        ],
        [
            "w-scada",
            "w-reliability",
            "w-safety",
            "w-impact",
            "t-scada-windops",
            "t-reliability-documentation",
            "t-safety-tavily",
            "t-safety-weather",
            "t-impact-windops",
            "t-reliability-windops",
            "t-safety-documentation",
        ],
    ),
    (
        "Every claim is cited",
        "Findings come back to the Supervisor. A claim that cites nothing a tool "
        "returned is repaired or rejected.",
        ["supervisor", "scada", "reliability", "safety", "impact", "findings"],
        ["w-scada", "w-reliability", "w-safety", "w-impact", "w-findings"],
    ),
    (
        "Policy decides, not the model",
        "The Policy Service judges the proposal with versioned rules, "
        "and escalates critical cases whatever the model says.",
        ["findings", "policy"],
        ["w-policy"],
    ),
    (
        "An agent drafts the work",
        "The Maintenance Planner drafts a work order through WindOps MCP. "
        "It is checked against the turbine, parts and stock.",
        ["supervisor", "planner", "m-windops", "draft"],
        ["w-planner", "t-planner-windops", "w-draft"],
    ),
    (
        "A person decides",
        "A planner submits it. An eligible manager, who had no hand in it, approves "
        "on the evidence they saw.",
        ["draft", "people", "approved"],
        ["w-people", "w-approved"],
    ),
    (
        "Everything is on the record",
        "Every step, by a person, a service or an agent, is in the "
        "hash-chained audit trail, joined to its trace.",
        ["audit", "case", "supervisor", "policy", "draft", "approved"],
        ["w-audit"],
    ),
)

ANIMATION_STYLE = """
.box { transition: none; opacity: .38; }
.box.on { opacity: 1; box-shadow: 0 0 0 4px rgba(15,23,42,.06), 0 8px 22px rgba(15,23,42,.12); }
.box.done { opacity: .78; }
svg.wires path { opacity: .22; }
svg.wires path.on { opacity: 1; stroke-width: 2.6; }
.dot { position: absolute; width: 12px; height: 12px; margin: -6px 0 0 -6px; border-radius: 50%;
  background: #f59e0b; box-shadow: 0 0 0 4px rgba(245,158,11,.25); display: none; }
.caption { position: absolute; left: 24px; right: 24px; bottom: 22px; height: 96px;
  border-radius: 14px; background: #0f172a; color: #fff; display: flex; align-items: center;
  gap: 22px; padding: 0 26px; }
.caption .n { font-size: 34px; font-weight: 800; color: #fbbf24; width: 70px; }
.caption .h { font-size: 21px; font-weight: 750; }
.caption .d { font-size: 15px; color: #cbd5e1; margin-top: 4px; line-height: 1.4; }
.progress { position: absolute; left: 24px; right: 24px; bottom: 10px; height: 5px;
  border-radius: 3px;
  background: #e2e8f0; }
.progress div { height: 100%; border-radius: 3px; background: #f59e0b; width: 0; }
"""


def investigation() -> tuple[Page, int]:
    page = Page(1600, 900)
    page.style = ANIMATION_STYLE
    page.heading("One investigation, end to end", "A gearbox running hot on turbine DE-T01")
    team = agents()
    # The fault and its case, on the left.
    page.box(
        40,
        150,
        200,
        92,
        "service",
        "Telemetry",
        "13 turbines, every sample labelled for quality",
        "turbine",
        ident="telemetry",
    )
    page.box(
        40,
        272,
        200,
        92,
        "rule",
        "Fault Detection",
        "versioned rules, tested on ground truth",
        "scale",
        ident="detect",
    )
    page.box(
        40,
        394,
        200,
        96,
        "service",
        "Case DE-T01",
        "gearbox oil high, evidence snapshot frozen and hashed",
        "lock",
        ident="case",
    )
    page.wire([(140, 242), (140, 270)], ident="w-tel")
    page.wire([(140, 364), (140, 392)], ident="w-case")
    # The team, in the middle.
    page.zone(290, 140, 760, 470, "Agent Runtime <code>windops-application</code>")
    supervisor = team["supervisor"]
    page.box(
        545,
        170,
        250,
        74,
        "agent",
        supervisor.title,
        "plans, delegates, synthesizes",
        "spark",
        ident="supervisor",
    )
    page.wire([(240, 442), (265, 442), (265, 207), (543, 207)], ident="w-sup")
    specialists = (
        ("scada", "scada-analyst"),
        ("reliability", "reliability-engineer"),
        ("safety", "safety-researcher"),
        ("impact", "production-impact"),
        ("planner", "maintenance-planner"),
    )
    for index, (key, name) in enumerate(specialists):
        x = 304 + index * 150
        agent = team[name]
        page.box(
            x, 320, 144, 96, "agent", agent.title, f"{len(agent.tools)} tools", "spark", ident=key
        )
        page.wire([(670, 244), (670, 280), (x + 72, 280), (x + 72, 318)], ident=f"w-{key}")
    page.box(
        400,
        470,
        540,
        64,
        "agent",
        "Structured, cited findings",
        "every claim must cite evidence a tool returned",
        "doc",
        ident="findings",
    )
    page.wire([(670, 418), (670, 468)], ident="w-findings")
    # The tools, on the right.
    page.zone(1090, 140, 470, 470, "MCP servers <code>windops-mcp</code>")
    titles = {
        "windops": ("WindOps MCP", "cases, telemetry, parts, drafts"),
        "documentation": ("Documentation MCP", "manuals and procedures"),
        "tavily": ("Tavily MCP", "web research, redacted"),
        "weather": ("Weather MCP", "forecasts for work at height"),
    }
    glyphs = {"windops": "tool", "documentation": "doc", "tavily": "search", "weather": "weather"}
    for index, server in enumerate(mcp_servers()):
        y = 170 + index * 104
        title, sub = titles[server]
        page.box(1180, y, 350, 76, "service", title, sub, glyphs[server], ident=f"m-{server}")
    servers = mcp_servers()
    server_y = {server: 208 + index * 104 for index, server in enumerate(servers)}
    page.wire([(795, 200), (1178, 200)], ident="t-supervisor")
    # Each specialist's calls, from its own allowlist: down, along a lane per server, then across.
    for index, (key, name) in enumerate(specialists):
        used = [
            s for s in servers if any(tool.startswith(f"mcp.{s}.") for tool in team[name].tools)
        ]
        for server in used:
            k = servers.index(server)
            x = 304 + index * 150 + 30 + k * 24
            lane, rise = 428 + k * 9, 1058 + k * 9
            page.wire(
                [
                    (x, 416),
                    (x, lane),
                    (rise, lane),
                    (rise, server_y[server] + 8),
                    (1178, server_y[server] + 8),
                ],
                ident=f"t-{key}-{server}",
            )
    # The decision, along the bottom.
    page.box(
        310,
        640,
        230,
        74,
        "rule",
        "Policy Service",
        "versioned rules; escalates critical cases",
        "scale",
        ident="policy",
    )
    page.wire([(500, 536), (500, 600), (425, 600), (425, 638)], ident="w-policy")
    page.box(
        580,
        640,
        250,
        74,
        "agent",
        "Draft work order",
        "validated: turbine, parts, stock, policy",
        "clipboard",
        ident="draft",
    )
    page.wire([(1030, 416), (1030, 600), (705, 600), (705, 638)], ident="w-draft")
    page.box(
        870,
        640,
        260,
        74,
        "human",
        "Engineer, planner, manager",
        "review, submit, approve",
        "people",
        ident="people",
    )
    page.wire([(830, 677), (868, 677)], ident="w-people")
    page.box(
        1170,
        640,
        180,
        74,
        "human",
        "Approved",
        "the run resumes from its checkpoint",
        "check",
        ident="approved",
    )
    page.wire([(1130, 677), (1168, 677)], ident="w-approved")
    page.box(
        1380,
        640,
        180,
        74,
        "service",
        "Audit trail",
        "hash-chained, append-only",
        "audit",
        ident="audit",
    )
    page.wire([(1350, 677), (1378, 677)], ident="w-audit")
    page.add(
        '<div class="dot" id="dot0"></div><div class="dot" id="dot1"></div>'
        '<div class="dot" id="dot2"></div><div class="dot" id="dot3"></div>'
        + '<div class="dot"></div>'
        * 6
        + '<div class="dot" id="dot4"></div><div class="dot" id="dot5"></div>'
        '<div class="caption"><div class="n" id="cap-n"></div><div><div class="h" id="cap-h">'
        '</div><div class="d" id="cap-d"></div></div></div>'
        '<div class="progress"><div id="bar"></div></div>'
    )
    steps = [{"h": h, "d": d, "nodes": n, "wires": w} for h, d, n, w in ANIMATION_STEPS]
    page.script = f"""
const STEPS = {json.dumps(steps)};
const PER = {STEP_FRAMES};
window.frame = (i) => {{
  const step = Math.min(STEPS.length - 1, Math.floor(i / PER));
  const t = (i % PER) / (PER * 0.7);
  const seen = new Set(STEPS.slice(0, step).flatMap(s => s.nodes));
  document.querySelectorAll('.box[id]').forEach(b => {{
    b.classList.toggle('on', STEPS[step].nodes.includes(b.id));
    b.classList.toggle('done', !STEPS[step].nodes.includes(b.id) && seen.has(b.id));
  }});
  document.querySelectorAll('svg.wires path[id]').forEach(p =>
    p.classList.toggle('on', STEPS[step].wires.includes(p.id)));
  const dots = [...document.querySelectorAll('.dot')];
  dots.forEach(d => d.style.display = 'none');
  STEPS[step].wires.slice(0, dots.length).forEach((id, k) => {{
    const p = document.getElementById(id);
    if (!p || t > 1) return;
    const pt = p.getPointAtLength(p.getTotalLength() * t);
    dots[k].style.display = 'block';
    dots[k].style.left = pt.x + 'px';
    dots[k].style.top = pt.y + 'px';
  }});
  document.getElementById('cap-n').textContent = (step + 1) + '/' + STEPS.length;
  document.getElementById('cap-h').textContent = STEPS[step].h;
  document.getElementById('cap-d').textContent = STEPS[step].d;
  document.getElementById('bar').style.width = ((i + 1) / (PER * STEPS.length) * 100) + '%';
}};
"""
    return page, STEP_FRAMES * len(ANIMATION_STEPS)


# 3. The architecture, namespace by namespace.


def architecture() -> Page:
    page = Page(1800, 1240)
    page.heading(
        "Architecture",
        "23 services, 6 agents and 4 MCP servers on Kubernetes: Minikube on a laptop, AKS on Azure",
    )
    page.legend(860, 44, ("agent", "rule", "human", "service", "data", "external"))
    # Who comes in.
    page.box(40, 170, 180, 70, "human", "Operators", "8 roles, MFA", "people")
    page.box(40, 262, 180, 70, "service", "Turbines", "a credential each", "turbine")
    page.box(252, 196, 162, 110, "azure", "WAF", "Application Gateway, on Azure only", "shield")
    page.wire([(220, 205), (234, 205), (234, 240), (250, 240)])
    page.wire([(220, 297), (234, 297), (234, 262), (250, 262)])
    # windops-system: the way in.
    page.zone(440, 150, 1320, 170, "<code>windops-system</code> &nbsp;the only way in")
    page.box(
        464, 190, 196, 100, "service", "APISIX gateway", "TLS, token checks, rate limits", "gateway"
    )
    page.wire([(414, 251), (462, 251)])
    page.box(686, 190, 170, 100, "service", "Keycloak", "OIDC sign-in, MFA", "key")
    page.box(882, 190, 170, 100, "service", "React console", "desktop and phone", "screen")
    page.box(1078, 190, 170, 100, "service", "Web BFF", "REST and SSE", "server")
    for name, x in (("Identity", 1290), ("Authorization", 1440), ("Tenant", 1590)):
        page.box(x, 205, 140, 70, "service", name, "", "id", center=True)
    page.wire([(1248, 240), (1288, 240)], label="gRPC", at=(1268, 222))
    # windops-application: the agents.
    page.zone(
        40,
        362,
        860,
        270,
        "<code>windops-application</code> &nbsp;Agent Runtime: leased, checkpointed runs",
    )
    page.box(330, 392, 280, 70, "agent", "Supervisor", "plans, delegates, synthesizes", "spark")
    team = [a for a in agents().values() if a.name != "supervisor"]
    for index, agent in enumerate(team):
        x = 60 + index * 166
        page.box(
            x, 504, 154, 100, "agent", agent.title, f"{len(agent.tools)} allowlisted tools", "spark"
        )
        page.wire([(470, 462), (470, 482), (x + 77, 482), (x + 77, 502)], "#6d28d9")
    # windops-mcp: an agent's only way to the platform.
    page.zone(950, 362, 420, 270, "<code>windops-mcp</code> &nbsp;tools, a token per call")
    titles = {
        "windops": "WindOps MCP",
        "documentation": "Documentation MCP",
        "tavily": "Tavily MCP",
        "weather": "Weather MCP",
    }
    for index, server in enumerate(mcp_servers()):
        x, y = 972 + (index % 2) * 194, 400 + (index // 2) * 110
        page.box(x, y, 180, 86, "service", titles[server], "", "tool", center=True)
    page.wire([(900, 497), (948, 497)], "#6d28d9")
    # Outside the cluster.
    page.zone(1410, 362, 350, 270, "External, each through a breaker", solid=True)
    for index, (name, sub) in enumerate(
        (
            ("Claude", "the agents' model"),
            ("OpenAI", "embeddings"),
            ("Tavily", "web research"),
            ("Open-Meteo", "forecasts"),
            ("LangSmith", "traces, evals, Sandbox"),
            ("Email", "notifications"),
        )
    ):
        x, y = 1428 + (index % 2) * 162, 392 + (index // 2) * 78
        page.box(x, y, 152, 64, "external", name, sub, center=True)
    page.wire(
        [(820, 632), (820, 654), (1390, 654), (1390, 424), (1426, 424)], "#1d4ed8", dashed=True
    )
    # windops-application: the domain services.
    page.zone(
        40,
        676,
        1720,
        268,
        "<code>windops-application</code> &nbsp;domain services: a database, gRPC "
        "contracts and mutual TLS each",
    )
    group_w = (1720 - 24 - 5 * 14) // 6
    for index, (group, _kind, members) in enumerate(platform.APPLICATION_GROUPS):
        x = 52 + index * (group_w + 14)
        page.add(
            f'<div class="note" style="left:{x}px;top:{700}px;width:{group_w}px;text-align:center;'
            f'font-weight:700;color:#334155">{group}</div>'
        )
        for row, (name, kind) in enumerate(members):
            page.box(x + 8, 726 + row * 42, group_w - 16, 36, kind, name, "", center=True)
    page.wire(
        [(1163, 290), (1163, 330), (925, 330), (925, 674)],
        label="gRPC, mTLS, signed identity",
        at=(1010, 330),
    )
    page.wire([(1300, 632), (1300, 674)])
    # Events and data.
    page.box(
        40,
        984,
        1720,
        64,
        "service",
        "Events: NATS JetStream locally, Azure Service Bus on Azure",
        "a transactional outbox in every service, so the sender never waits; dead letters kept",
        "queue",
    )
    page.wire([(500, 944), (500, 982)], "#7c3aed", dashed=True)
    page.wire([(1300, 982), (1300, 946)], "#7c3aed", dashed=True)
    page.zone(
        40,
        1088,
        1060,
        96,
        "<code>windops-data</code> &nbsp;reached only by the services that own it",
    )
    for index, (name, sub, glyph) in enumerate(
        (
            ("PostgreSQL", "a database and login per service, row-level security", "database"),
            ("Redis", "cache and rate limits", "database"),
            ("Qdrant", "vector search", "database"),
        )
    ):
        widths = (440, 250, 250)
        x = 60 + sum(widths[:index]) + index * 20
        page.box(x, 1110, widths[index], 60, "data", name, sub, glyph)
    page.zone(1140, 1088, 620, 96, "Observability: one trace ID across every workload")
    page.box(
        1160,
        1110,
        580,
        60,
        "service",
        "OpenTelemetry → Prometheus, Loki, Tempo, Grafana",
        "Azure Monitor, managed Prometheus and Managed Grafana on Azure",
        "chart",
    )
    return page


# 4. Trust: why an agent can never decide.

LAYERS = (
    (
        "Allowlists",
        "No agent holds a tool that submits, approves, reserves or changes stock, and no MCP "
        "server offers one",
        "tool",
    ),
    (
        "Identity Service",
        "Mints a token only for a tool in the agent's own allowlist, for one call",
        "id",
    ),
    (
        "WindOps MCP",
        "A token for one tool calls no other; outside content comes back wrapped as untrusted",
        "server",
    ),
    (
        "Authorization",
        "Holds every agent to reading and drafting, whatever the person behind it may do",
        "key",
    ),
    (
        "The services",
        "Maintenance and Inventory refuse an agent before they even ask Authorization",
        "lock",
    ),
)
GUARDRAILS = (
    ("Pinned runs", "each run pins its graph, prompts, model and tool versions"),
    ("Budgets", "limits on tool calls, retries, tokens and cost, per run and tenant"),
    ("Cited claims", "a claim with no evidence a tool returned is repaired or rejected"),
    ("Redacted traces", "secrets and personal data removed before LangSmith sees them"),
    ("Evaluated", "130 versioned scenarios, prompt injection among them"),
)


def trust() -> Page:
    page = Page(1720, 700)
    page.heading(
        "Agents recommend. People decide.",
        "An agent's attempt to submit or approve is refused at five independent layers, and "
        "audited",
    )
    page.box(
        44, 160, 230, 100, "agent", "An agent tries", "approve_work_order, reserve_parts", "spark"
    )
    for index, (title, sub, glyph) in enumerate(LAYERS):
        y = 150 + index * 96
        page.box(330, y, 640, 80, "rule", f"{index + 1}. {title}", sub, glyph)
        page.chip(990, y + 26, "human", "refused, audited")
    page.wire([(274, 210), (300, 210), (300, 190), (328, 190)], "#6d28d9")
    for index in range(1, 5):
        page.wire([(300, 190), (300, 190 + index * 96), (328, 190 + index * 96)], "#6d28d9")
    page.note(
        44,
        290,
        240,
        "Proved on the cluster by <code>make agent-denial-check</code>: every "
        "attempt refused, nothing changed, every refusal in the audit trail.",
    )
    page.box(
        44,
        400,
        230,
        120,
        "human",
        "What a person does",
        "submits the draft; an eligible manager "
        "with no hand in the work approves, on the evidence version they saw",
        "check",
    )
    page.zone(1160, 150, 516, 470, "Guardrails on every run", solid=True)
    for index, (title, sub) in enumerate(GUARDRAILS):
        page.box(1180, 178 + index * 86, 476, 72, "service", title, sub, "shield")
    page.footer("Advisory only<b>·</b>the platform never sends a command to a turbine")
    return page


# 5. On Azure, and the pipeline that puts it there.


def azure() -> Page:
    page = Page(1800, 1130)
    page.heading(
        "On Azure",
        "Sweden Central. One approved pipeline run deploys it, proves it and removes the compute",
    )
    page.box(40, 180, 170, 74, "human", "Users", "the console and API", "people")
    page.box(40, 290, 170, 74, "service", "Turbines", "device route", "turbine")
    page.zone(250, 140, 1100, 760, "Compute group: created on each run, removed after")
    page.box(
        272, 220, 180, 100, "azure", "Application Gateway", "WAF v2, Prevention mode", "shield"
    )
    page.wire([(210, 217), (230, 217), (230, 260), (270, 260)], "#0062ad")
    page.wire([(210, 327), (230, 327), (230, 285), (270, 285)], "#0062ad")
    page.zone(480, 170, 846, 710, "AKS &nbsp;<code>Azure CNI Overlay, powered by Cilium</code>")
    y = 200
    for namespace, workloads in platform.aks_namespaces():
        names = [name for name, _, _ in workloads]
        rows = (len(names) + 4) // 5
        height = 44 + rows * 34
        pods = f"{len(names)} pod" + ("s" if len(names) > 1 else "")
        page.add(
            f'<div class="zone solid" style="left:500px;top:{y}px;width:806px;height:{height}px">'
            f'<div class="label"><code>{namespace}</code> · {pods}</div></div>'
        )
        for index, name in enumerate(names):
            page.chip(516 + (index % 5) * 158, y + 18 + (index // 5) * 34, "service", name)
        y += height + 18
    page.wire([(452, 270), (498, 270)], "#0062ad")
    page.zone(1380, 140, 380, 760, "Data group: kept between runs, about $20 a month", solid=True)
    for index, (name, sub, glyph) in enumerate(
        (
            ("PostgreSQL Flexible Server", "Entra sign-in, private subnet", "database"),
            ("Service Bus", "topics, subscriptions, dead letters", "queue"),
            ("Key Vault", "secrets by Workload ID, the signing key", "key"),
            ("Container Registry", "signed images only", "container"),
            ("Azure Monitor", "logs, Prometheus, Grafana, alerts", "chart"),
            ("Entra ID", "an identity per workload, no stored password", "id"),
        )
    ):
        page.box(1400, 176 + index * 120, 340, 92, "azure", name, sub, glyph)
    page.wire([(1306, 400), (1398, 400)], "#0062ad")
    # The pipeline.
    page.zone(40, 940, 1720, 150, "Azure Pipelines: each run, in order", solid=True)
    stages = platform.PIPELINE_STAGES
    width = (1720 - 40 - (len(stages) - 1) * 26) / len(stages)
    for index, (name, sub, kind) in enumerate(stages):
        x = 60 + index * (width + 26)
        page.box(x, 980, width, 80, kind, name, sub, center=True)
        if index:
            page.wire([(x - 24, 1020), (x - 3, 1020)])
    return page


PICTURES = {
    "overview.png": (overview, 1800),
    "architecture.png": (architecture, 1800),
    "trust.png": (trust, 1720),
    "azure.png": (azure, 1800),
}


def render(jobs: list[dict[str, object]], folder: Path) -> None:
    listing = folder / "jobs.json"
    listing.write_text(json.dumps(jobs))
    subprocess.run(["node", "scripts/render-art.mjs", str(listing)], cwd=FRONTEND, check=True)


def main() -> int:
    if not shutil.which("ffmpeg"):
        print("Install ffmpeg first: brew install ffmpeg", file=sys.stderr)
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    only = set(sys.argv[1:])
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        jobs: list[dict[str, object]] = []
        for name, (build, width) in PICTURES.items():
            if only and name not in only:
                continue
            source = folder / f"{name}.html"
            source.write_text(build().html())
            jobs.append({"html": str(source), "out": str(OUT / name), "width": width})
        animate = not only or "investigation.gif" in only
        if animate:
            page, frames = investigation()
            source = folder / "investigation.html"
            source.write_text(page.html())
            (folder / "frames").mkdir()
            jobs.append(
                {
                    "html": str(source),
                    "dir": str(folder / "frames"),
                    "width": page.width,
                    "frames": frames,
                    "scale": 1,
                }
            )
        render(jobs, folder)
        if animate:
            palette = (
                f"fps={GIF_FPS},split[a][b];[a]palettegen=max_colors=96:stats_mode=diff[p];"
                "[b][p]paletteuse=dither=none:diff_mode=rectangle"
            )
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-loglevel",
                    "error",
                    "-framerate",
                    str(GIF_FPS),
                    "-i",
                    str(folder / "frames" / "%05d.png"),
                    "-vf",
                    palette,
                    "-loop",
                    "0",
                    str(OUT / "investigation.gif"),
                ],
                check=True,
            )
    for path in sorted(OUT.iterdir()):
        print(f"Wrote {path.relative_to(ROOT)} ({path.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

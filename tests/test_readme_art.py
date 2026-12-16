"""The README's pictures name what the repository holds, so they cannot quietly go stale."""

from pathlib import Path

import yaml

from scripts.generate import console_tour, readme_art

ROOT = Path(__file__).resolve().parent.parent


def test_the_pictures_draw_every_agent_with_its_own_tools() -> None:
    agents = readme_art.agents()
    assert sorted(agents) == sorted(p.parent.name for p in (ROOT / "agents").glob("*/agent.yaml"))
    for path in (ROOT / "agents").glob("*/agent.yaml"):
        spec = yaml.safe_load(path.read_text())
        assert agents[spec["name"]].tools == tuple(spec["tools"])
    assert set(readme_art.AGENT_TITLES) == set(agents)


def test_the_mcp_servers_drawn_are_those_the_agents_call() -> None:
    servers = readme_art.mcp_servers()
    assert set(servers) == {"windops", "documentation", "tavily", "weather"}
    for server in servers:
        assert (ROOT / "mcp-servers" / f"{server}-mcp" / "deploy" / "deployment.yaml").is_file()


def test_the_animation_lights_only_what_the_page_draws() -> None:
    page, frames = readme_art.investigation()
    markup = page.html()
    assert frames == readme_art.STEP_FRAMES * len(readme_art.ANIMATION_STEPS)
    for heading, _, nodes, wires in readme_art.ANIMATION_STEPS:
        for ident in [*nodes, *wires]:
            assert f'id="{ident}"' in markup, f"{heading}: {ident}"


def test_each_specialist_reaches_only_the_servers_on_its_allowlist() -> None:
    markup = readme_art.investigation()[0].html()
    for key, name in (("scada", "scada-analyst"), ("reliability", "reliability-engineer"),
                      ("safety", "safety-researcher"), ("impact", "production-impact"),
                      ("planner", "maintenance-planner")):  # fmt: skip
        tools = readme_art.agents()[name].tools
        for server in readme_art.mcp_servers():
            drawn = f'id="t-{key}-{server}"' in markup
            assert drawn == any(tool.startswith(f"mcp.{server}.") for tool in tools), (key, server)


def test_every_still_builds() -> None:
    for build, width in readme_art.PICTURES.values():
        page = build()
        assert page.width == width and "<title" not in page.html()


def test_the_console_picture_shows_the_journey_screens() -> None:
    for screen in console_tour.JOURNEY:
        assert screen.title and screen.caption and screen.role
        if (ROOT / "docs/assets").is_dir():
            assert (console_tour.SCREENS_DIR / f"{screen.file}.png").is_file(), screen.file

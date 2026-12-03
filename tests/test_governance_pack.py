"""The AI governance pack is complete, consistent and its evidence real (M14.6)."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
PACK = ROOT / "docs" / "governance"
POLICY = (PACK / "ai-policy.md").read_text()
SOA = (PACK / "statement-of-applicability.md").read_text()
RISKS = (PACK / "risk-register.md").read_text()
CARDS = (PACK / "system-cards.md").read_text()
ASSESSMENTS = (PACK / "impact-assessments.md").read_text()
INCIDENTS = ROOT / "docs" / "runbooks" / "ai-incidents.md"
DOCUMENTS = [*sorted(PACK.glob("*.md")), INCIDENTS]
TARGETS = set(re.findall(r"^([a-z][a-z0-9-]*):", (ROOT / "Makefile").read_text(), re.MULTILINE))
CLAUDE_POLICY = yaml.safe_load(
    (ROOT / "shared/claude/src/windops_claude/claude-policy.yaml").read_text()
)
RULES = yaml.safe_load((ROOT / "infrastructure/monitoring/prometheus/rules.yml").read_text())

# ISO/IEC 42001:2023 Annex A: 38 controls in nine areas.
ANNEX_A = [
    "A.2.2",
    "A.2.3",
    "A.2.4",
    "A.3.2",
    "A.3.3",
    "A.4.2",
    "A.4.3",
    "A.4.4",
    "A.4.5",
    "A.4.6",
    "A.5.2",
    "A.5.3",
    "A.5.4",
    "A.5.5",
    "A.6.1.2",
    "A.6.1.3",
    "A.6.2.2",
    "A.6.2.3",
    "A.6.2.4",
    "A.6.2.5",
    "A.6.2.6",
    "A.6.2.7",
    "A.6.2.8",
    "A.7.2",
    "A.7.3",
    "A.7.4",
    "A.7.5",
    "A.7.6",
    "A.8.2",
    "A.8.3",
    "A.8.4",
    "A.8.5",
    "A.9.2",
    "A.9.3",
    "A.9.4",
    "A.10.2",
    "A.10.3",
    "A.10.4",
]
STATUSES = ("Implemented", "Partly", "Planned")
# Which capability each Claude policy role serves. A new role fails until it is placed here, and
# in the pack's documents, or recorded as reserved and unused.
ROLE_CAPABILITY = {
    "supervisor": "AIC-1",
    "reliability-engineer": "AIC-1",
    "safety-researcher": "AIC-1",
    "scada-analyst": "AIC-1",
    "production-impact": "AIC-1",
    "maintenance-planner": "AIC-2",
    "evaluator": "AIC-4",
    "metadata-extraction": "reserved",
}


def rows(text: str, first: str) -> list[list[str]]:
    """The cells of each table row whose first cell matches."""
    found = []
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and re.fullmatch(first, cells[0]):
            found.append(cells)
    return found


def capabilities() -> list[str]:
    return [cells[0] for cells in rows(POLICY, r"AIC-\d+")]


def owners() -> set[str]:
    section = POLICY.split("## Roles and named owners")[1].split("\n## ")[0]
    return {cells[0] for cells in rows(section, r"[A-Za-z][A-Za-z ]+") if cells[0] != "Role"}


def anchor(heading: str) -> str:
    return re.sub(r"[^a-z0-9 -]", "", heading.lower()).replace(" ", "-")


def test_the_soa_lists_every_annex_a_control_once_and_completely() -> None:
    entries = rows(SOA, r"A\.\d+(\.\d+)+")
    assert [cells[0] for cells in entries] == ANNEX_A
    for control, title, applies, why, status, evidence in entries:
        assert title and why, control
        assert applies.startswith("Yes") or applies.startswith("No"), control
        assert status.startswith(STATUSES), control
        assert evidence, control
        if status.startswith(("Partly", "Planned")):
            assert ": " in status, f"{control} does not say what remains"


def test_every_capability_has_an_assessment_and_a_card() -> None:
    assert capabilities() == ["AIC-1", "AIC-2", "AIC-3", "AIC-4"]
    for capability in capabilities():
        assert re.search(rf"^## {capability} ", ASSESSMENTS, re.MULTILINE), capability
        assert re.search(rf"^## {capability} ", CARDS, re.MULTILINE), capability
    for text in (ASSESSMENTS, CARDS, RISKS):
        assert set(re.findall(r"AIC-\d+", text)) <= set(capabilities())


def test_every_claude_role_serves_a_capability_in_scope() -> None:
    assert set(CLAUDE_POLICY["roles"]) == set(ROLE_CAPABILITY)
    for capability in set(ROLE_CAPABILITY.values()) - {"reserved"}:
        assert capability in capabilities()
    assert "reserves a document metadata extraction role" in POLICY


def test_every_risk_is_owned_treated_and_controlled() -> None:
    risks = rows(RISKS.split("## Accepted residual risks")[0], r"R-\d+")
    assert len(risks) >= 10
    controls = {cells[0] for cells in rows(SOA, r"A\.\d+(\.\d+)+")}
    for risk, _, capability, inherent, held, residual, owner, treatment in risks:
        assert owner in owners(), (risk, owner)
        assert re.match(r"\**(Reduce|Accept|Accepted)\b", treatment), risk
        for score in (inherent, residual):
            assert re.match(r"[123]\u00d7[123] (low|medium|high)", score), (risk, score)
        cited = set(re.findall(r"A\.\d+(?:\.\d+)+", held))
        assert cited, f"{risk} cites no control"
        assert cited <= controls, risk
        assert capability.startswith("AIC-"), risk


def test_a_high_residual_risk_is_accepted_on_record() -> None:
    accepted = {cells[0] for cells in rows(RISKS.split("## Accepted residual risks")[1], r"R-\d+")}
    for risk, *_, residual, _, _ in rows(RISKS.split("## Accepted residual risks")[0], r"R-\d+"):
        if residual.endswith("high"):
            assert risk in accepted, risk


def test_every_alert_owner_is_an_owner_in_the_policy() -> None:
    routed = {r["labels"]["owner"] for g in RULES["groups"] for r in g["rules"] if "alert" in r}
    assert routed <= owners()


def test_the_incident_runbook_sets_severities_and_who_is_told() -> None:
    text = INCIDENTS.read_text()
    assert [cells[0] for cells in rows(text, r"\d")] == ["1", "2", "3", "4"]
    assert "## Who is told" in text and "WINDOPS_INVESTIGATION_AGENTS=off" in text


@pytest.mark.parametrize("page", DOCUMENTS, ids=lambda p: p.name)
def test_every_link_resolves(page: Path) -> None:
    for target in re.findall(r"\]\(([^)\s]+)\)", page.read_text()):
        if target.startswith("http"):
            continue
        path, _, fragment = target.partition("#")
        linked = (page.parent / path).resolve() if path else page
        assert linked.exists(), target
        if fragment and linked.suffix == ".md":
            headings = re.findall(r"^#{1,4} (.+)$", linked.read_text(), re.MULTILINE)
            assert fragment in {anchor(h) for h in headings}, target


@pytest.mark.parametrize("page", DOCUMENTS, ids=lambda p: p.name)
def test_every_make_target_named_exists(page: Path) -> None:
    assert set(re.findall(r"`make ([a-z][a-z0-9-]*)", page.read_text())) <= TARGETS

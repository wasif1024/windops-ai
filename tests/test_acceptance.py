"""Final acceptance runs a check for every SRS 13.1 criterion, word for word (M14.7)."""

import re
from pathlib import Path

from scripts.checks.gates.acceptance import CRITERIA, SECTION_13, expected_workloads

ROOT = Path(__file__).resolve().parent.parent
SRS = (ROOT / "docs" / "srs.md").read_text()
TARGETS = set(re.findall(r"^([a-z][a-z0-9-]*):", (ROOT / "Makefile").read_text(), re.MULTILINE))
RECORD = ROOT / "docs" / "phases" / "final-acceptance.md"


def srs_criteria() -> list[str]:
    section = SRS[SRS.index("### 13.1 Acceptance criteria") : SRS.index("### 13.2")]
    return re.findall(r"^- \[[ x]\] (.+)$", section, re.MULTILINE)


def test_each_srs_criterion_is_in_the_runner_word_for_word() -> None:
    assert [c.text for c in CRITERIA] == srs_criteria()
    assert [c.number for c in CRITERIA] == list(range(1, len(CRITERIA) + 1))


def test_each_criterion_is_proved_by_something_that_exists() -> None:
    for criterion in CRITERIA:
        assert criterion.checks or criterion.tests, criterion.number
        for target in (*criterion.checks, *SECTION_13):
            assert target[0] in TARGETS, target
        for path in criterion.tests:
            assert (ROOT / path).exists(), path


def test_the_workloads_are_the_srs_services_the_frontend_and_every_mcp_server() -> None:
    workloads = expected_workloads()
    assert len(workloads) == 23 + 1 + 6
    assert "windops-sample-caller" not in workloads


def test_the_record_answers_each_criterion() -> None:
    record = RECORD.read_text()
    for criterion in CRITERIA:
        assert criterion.text in record, criterion.number

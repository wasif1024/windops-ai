"""The findings register: no critical finding unresolved, and its tally matches its rows (M14.8).

SRS 10.7 and the Phase 14 gate: 0 unresolved critical findings before release.
"""

import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTER = (ROOT / "docs" / "security" / "findings.md").read_text()
ROW = re.compile(r"^\| (F-\d+) \| ([^|]+) \| [^|]+ \| \*\*(\w+)\.?\*\*", re.MULTILINE)
SEVERITIES = ("Critical", "High", "Medium", "Low")


def findings() -> list[tuple[str, str, str]]:
    return [(i, severity.strip(), status.lower()) for i, severity, status in ROW.findall(REGISTER)]


def test_every_finding_has_a_known_severity_and_status() -> None:
    found = findings()
    assert [i for i, _, _ in found] == [f"F-{n:02d}" for n in range(1, len(found) + 1)]
    for finding, severity, status in found:
        assert severity in (*SEVERITIES, "—"), finding
        assert status in ("resolved", "accepted", "open"), finding


def test_no_critical_finding_remains() -> None:
    assert not [i for i, severity, status in findings()
                if severity == "Critical" and status != "resolved"]  # fmt: skip


def test_the_tally_matches_the_rows() -> None:
    header = REGISTER[REGISTER.index("| Critical |") :].splitlines()[2]
    cells = [c.strip() for c in header.strip("|").split("|")]
    counts = Counter(severity for _, severity, _ in findings())
    for severity, cell in zip(SEVERITIES, cells, strict=False):
        assert int(re.match(r"\d+", cell)[0]) == counts[severity], severity  # type: ignore[index]
        for status in ("resolved", "accepted"):
            stated = re.search(rf"(\d+) {status}", cell)
            if stated:
                actual = sum(1 for _, s, st in findings() if s == severity and st == status)
                assert int(stated[1]) == actual, (severity, status)
    assert int(re.match(r"\d+", cells[4])[0]) == sum(  # type: ignore[index]
        1 for _, _, status in findings() if status == "open"
    )

"""The Python dependency audit's exception rules, the same as the frontend's."""

import datetime
import json

from scripts.checks import audit

ORJSON = {"package": "orjson", "version": "3.13.0", "fix": ""}
TODAY = datetime.date(2026, 12, 16)


def exception(**changes: str) -> dict[str, str]:
    entry = {"package": "orjson", "vulnerable_through": "3.13.0", "review_by": "2027-01-31",
             "reason": "No fix yet."}  # fmt: skip
    return entry | changes


def test_an_excepted_advisory_with_no_fix_passes() -> None:
    assert (
        audit.failures({"PYSEC-1": ORJSON}, {"PYSEC-1": exception()}, TODAY, lambda _: "3.13.0")
        == []
    )


def test_an_advisory_not_excepted_fails() -> None:
    failed = audit.failures({"PYSEC-1": ORJSON | {"fix": "3.13.1"}}, {}, TODAY, lambda _: "3.13.1")
    assert failed == ["orjson 3.13.0: PYSEC-1, fixed in 3.13.1"]


def test_an_exception_fails_once_a_fix_is_published() -> None:
    failed = audit.failures(
        {"PYSEC-1": ORJSON}, {"PYSEC-1": exception()}, TODAY, lambda _: "3.13.1"
    )
    assert len(failed) == 1 and "take it" in failed[0]


def test_an_exception_fails_after_its_review_date_or_without_a_reason() -> None:
    late = audit.failures({"PYSEC-1": ORJSON}, {"PYSEC-1": exception(review_by="2026-12-01")},
                          TODAY, lambda _: "3.13.0")  # fmt: skip
    assert len(late) == 1 and "reviewed by" in late[0]
    silent = audit.failures({"PYSEC-1": ORJSON}, {"PYSEC-1": exception(reason="")},
                            TODAY, lambda _: "3.13.0")  # fmt: skip
    assert silent == ["PYSEC-1's exception gives no reason"]


def test_a_stale_exception_fails() -> None:
    failed = audit.failures({}, {"PYSEC-1": exception()}, TODAY, lambda _: "3.13.0")
    assert len(failed) == 1 and "no longer reported" in failed[0]


def test_every_exception_in_the_repository_is_complete() -> None:
    for id_, entry in json.loads(audit.EXCEPTIONS.read_text()).items():
        assert set(entry) == {"package", "vulnerable_through", "review_by", "reason"}, id_
        datetime.date.fromisoformat(entry["review_by"])
        assert len(entry["reason"]) > 40, id_

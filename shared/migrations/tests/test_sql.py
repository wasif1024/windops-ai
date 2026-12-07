import io

import pytest
from sqlalchemy import Engine, create_engine, text
from windops_migrations import __main__ as command
from windops_migrations import sql


def engine_with_rows() -> Engine:
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE cases (case_id TEXT, status TEXT, note TEXT)"))
        connection.execute(text("INSERT INTO cases VALUES ('c-1', 'pending_review', NULL)"))
    return engine


def test_a_query_comes_back_as_psql_prints_it_without_alignment() -> None:
    rows = sql.run(engine_with_rows(), "SELECT case_id, status, note FROM cases")
    assert sql.rows_text(rows) == "c-1|pending_review|"


def test_a_write_returns_no_rows_and_is_committed() -> None:
    engine = engine_with_rows()
    assert sql.run(engine, "UPDATE cases SET status = 'closed'", tenant="north-sea") == []
    assert sql.run(engine, "SELECT status FROM cases") == [("closed",)]


def test_several_statements_run_in_one_transaction_and_print_the_last() -> None:
    engine = engine_with_rows()
    rows = sql.run(engine, "UPDATE cases SET status = 'closed'; SELECT status FROM cases;\n")
    assert rows == [("closed",)]


def test_a_failing_statement_undoes_the_ones_before_it() -> None:
    engine = engine_with_rows()
    with pytest.raises(Exception, match="no_such_table"):
        sql.run(engine, "DELETE FROM cases; DELETE FROM no_such_table")
    assert sql.run(engine, "SELECT case_id FROM cases") == [("c-1",)]


def test_nothing_on_standard_input_is_refused() -> None:
    with pytest.raises(ValueError, match="No SQL"):
        sql.main("  \n", "north-sea")


def test_the_command_asks_for_a_tenant_or_every_tenant_on_purpose(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        command.main(["sql"])
    assert "--tenant" in capsys.readouterr().err


def test_the_command_runs_the_statement_from_standard_input(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[tuple[str, str]] = []

    def main(statement: str, tenant: str) -> str:
        seen.append((statement, tenant))
        return "c-1|pending_review"

    monkeypatch.setattr(sql, "main", main)
    monkeypatch.setattr("sys.stdin", io.StringIO("SELECT 1"))
    assert command.main(["sql", "--all-tenants"]) == 0
    assert seen == [("SELECT 1", "")]
    assert capsys.readouterr().out == "c-1|pending_review\n"

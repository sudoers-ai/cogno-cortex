"""The guard in front of the Postgres leg's DROP, over connection strings. Nothing here connects."""

import ast
import sys
from pathlib import Path

import pytest

from tests.pg_guard import TEST_DATABASES, refusal

_USER = "postgresql://u:s3cret@nowhere:5432"


@pytest.mark.parametrize("dsn", [
    f"{_USER}/cortex_test",
    f"{_USER}/cortex_test?sslmode=disable",
    f"{_USER}/cortex%5Ftest",
    f"{_USER}/app?dbname=cortex_test",
    "host=nowhere user=u password=s3cret dbname=cortex_test",
    "dbname=app host=nowhere dbname='cortex_test'",
], ids=["path", "with options", "escaped path", "the parameter wins", "keywords", "the last one wins"])
def test_a_test_database_is_accepted_however_it_is_written(dsn):
    assert refusal(dsn) is None


_ANOTHER = "the DSN opens a database that is not one of ['cortex_test']"


@pytest.mark.parametrize("dsn", [
    f"{_USER}/cortex_test?dbname=app",
    f"{_USER}/cortex_test?sslmode=disable&dbname=app",
    f"{_USER}/cortex_test?dbname=cortex_test&dbname=app",
    f"{_USER}/cortex_test?%64bname=app",
    "host=nowhere dbname=cortex_test dbname=app",
    "dbname=app application_name=/cortex_test",
], ids=["parameter over path", "after another option", "the last parameter", "escaped keyword",
        "the last keyword", "a path in another keyword"])
def test_the_database_that_would_be_OPENED_is_the_one_that_counts(dsn):
    """Every string here has the allowed name in it, and libpq opens another database."""
    assert "cortex_test" in dsn
    assert refusal(dsn) == _ANOTHER


@pytest.mark.parametrize("dsn", [
    "postgresql://u:s3/cret@nowhere:5432/cortex_test", "postgresql://u:/s3cret@nowhere/cortex_test",
    f"{_USER}/s3cret", "host=nowhere password=x dbname='s3cret cortex_test'",
], ids=["a slash in the password", "a password that starts with one", "a name", "a quoted name"])
def test_the_reason_quotes_nothing_of_the_DSN(dsn):
    """A password with a ``/`` in it is read as the beginning of the database's name."""
    said = refusal(dsn)
    assert said == _ANOTHER or said == "the DSN could not be read (OperationalError)"
    assert not any(part in said for part in ("s3", "cret", "nowhere", "@"))


@pytest.mark.parametrize("name", ["latest", "app_latest", "contest", "test", "cortex_test2",
                                  "my_cortex_test", "CORTEX_TEST", "cortex_test%20", "cortex_test/x"])
def test_a_name_that_only_CONTAINS_the_word_is_refused(name):
    assert refusal(f"{_USER}/{name}") is not None


@pytest.mark.parametrize("dsn", [_USER, f"{_USER}/", "host=nowhere user=cortex_test", "",
                                 "service=cortex_test"],
                         ids=["no path", "empty path", "keywords", "empty", "service"])
def test_a_string_that_names_no_database_is_refused(dsn, monkeypatch):
    """libpq would take the environment's, and an allowed one there changes nothing: it is not what
    the DSN says."""
    monkeypatch.setenv("PGDATABASE", "cortex_test")
    assert refusal(dsn) == "the DSN names no database, and libpq would choose one"


@pytest.mark.parametrize("dsn", ["cortex_test s3cret", "postgresql://u:s3cret@[::1/cortex_test",
                                 f"{_USER}/cortex_test?nosuchoption=s3cret"],
                         ids=["not a DSN", "a broken host", "an unknown option"])
def test_what_cannot_be_read_is_refused_and_is_not_quoted(dsn):
    said = refusal(dsn)
    assert said == "the DSN could not be read (OperationalError)"
    assert "s3cret" not in said


def test_without_the_parser_nothing_is_accepted(monkeypatch):
    monkeypatch.setitem(sys.modules, "psycopg", None)
    assert refusal(f"{_USER}/cortex_test") == "the DSN could not be read (ModuleNotFoundError)"


def test_the_ci_job_and_the_guard_name_the_same_database():
    ci = (Path(__file__).parents[2] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert [f"POSTGRES_DB: {name}" in ci for name in TEST_DATABASES] == [True]


def test_every_module_that_drops_a_table_asks_the_guard_first():
    """Derived from the files: the guard's call comes before the first connection, in each one."""
    dropping = []
    for path in sorted((Path(__file__).parents[1] / "integration").glob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "DROP " not in source:
            continue
        dropping.append(path.name)
        calls = sorted((n.lineno, ast.unparse(n.func)) for n in ast.walk(ast.parse(source))
                       if isinstance(n, ast.Call))
        asked = [line for line, f in calls if f == "refusal"]
        opened = [line for line, f in calls if f.endswith((".connect", "PostgresDocumentStore"))]
        assert asked and opened and min(asked) < min(opened), f"{path.name}: {asked} / {opened}"
    assert dropping == ["test_consult_documents_postgres.py"]

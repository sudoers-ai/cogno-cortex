"""Which database a destructive test may open: the ones named here, as libpq itself reads the DSN.

The Postgres leg DROPs and recreates tables, so what decides is the database libpq will CONNECT to,
not the one the DSN seems to name. They differ: ``?dbname=`` in a URI replaces the path, the last
``dbname`` of a keyword string wins, and a string that names none falls back to the environment, a
service file or the user's own name. ``psycopg.pq.Conninfo.parse`` is libpq's parser, the one the
connection goes through, so there is no second reading to keep equal to it.
"""

from __future__ import annotations

from typing import Optional

#: Exact names, compared as libpq compares them (case included). The CI job creates this one.
TEST_DATABASES = frozenset({"cortex_test"})


def refusal(dsn: str) -> Optional[str]:
    """``None`` when ``dsn`` opens a database of :data:`TEST_DATABASES`; otherwise why it does not.

    Whatever cannot be read is refused. The reason quotes nothing of the DSN: it carries a password,
    the parser's own error repeats the string it could not read, and a password with a ``/`` in it is
    parsed as part of the database's name."""
    try:
        from psycopg import pq
        named = [o.val for o in pq.Conninfo.parse(dsn.encode()) if o.keyword == b"dbname"]
        name = named[0].decode() if named and named[0] is not None else None
    except Exception as exc:  # noqa: BLE001 — no parser, or not a DSN: nothing says it is safe
        return f"the DSN could not be read ({type(exc).__name__})"
    if name is None:
        return "the DSN names no database, and libpq would choose one"
    if name not in TEST_DATABASES:
        return f"the DSN opens a database that is not one of {sorted(TEST_DATABASES)}"
    return None

"""Schema versioning for the SQLite ledger.

The database records its schema version in PRAGMA user_version. Steps are (version, sql)
pairs in ascending order from 1. A step runs once, and the version is recorded only after
the step succeeds. Steps use IF NOT EXISTS, so a step that crashed part-way can be re-run.
"""


class SchemaError(RuntimeError):
    """The database cannot be opened by this code without manual action."""


def migrate(db, steps, *, legacy_check=None):
    """Bring the database up to the latest step. Returns the resulting version."""
    if not steps:
        raise ValueError("No migration steps given")
    versions = [version for version, _ in steps]
    if versions[0] != 1 or versions != sorted(set(versions)):
        raise ValueError("Steps must start at 1 and be strictly ascending")
    latest = versions[-1]
    current = db.execute("PRAGMA user_version").fetchone()[0]
    if current > latest:
        raise SchemaError(
            f"Database is at schema version {current}; this code supports up to {latest}"
        )
    if current == 0 and legacy_check is not None:
        legacy_check(db)
    for version, sql in steps:
        if version <= current:
            continue
        db.executescript(sql)
        db.execute(f"PRAGMA user_version = {int(version)}")
        current = version
    return current

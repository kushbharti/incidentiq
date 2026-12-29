"""Utility script to truncate all IncidentIQ PostgreSQL tables (including checkpoints)."""

from __future__ import annotations

from incidentiq.core.config import get_settings
from incidentiq.db.session import DatabaseManager


def main() -> None:
    settings = get_settings()
    db = DatabaseManager(settings.database_url)
    try:
        db.ensure_pgvector()
        truncated = db.truncate_all(include_checkpoints=True)
        print(f"Truncated PostgreSQL tables ({len(truncated)}): {', '.join(truncated) or 'none'}")
    finally:
        db.dispose()


if __name__ == "__main__":
    main()

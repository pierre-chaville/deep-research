import psycopg

from .database import database_url, migrate


def main() -> None:
    url = database_url()
    if not url:
        raise SystemExit("Set DATABASE_URL in the environment or repository .env first.")
    try:
        migrate(url)
    except psycopg.Error as error:
        detail = error.diag.message_primary
        if detail:
            raise SystemExit(f"Migration failed: {detail}") from None
        raise SystemExit(
            "Migration failed. Check DATABASE_URL and PostgreSQL availability."
        ) from None
    print("Database schema is ready.")


if __name__ == "__main__":
    main()

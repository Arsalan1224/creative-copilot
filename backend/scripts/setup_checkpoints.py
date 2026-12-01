"""Creates LangGraph's own tables for the agent's memory. Safe to repeat."""

from langgraph.checkpoint.postgres import PostgresSaver

from app.config import get_settings


def main() -> None:
    with PostgresSaver.from_conn_string(get_settings().psycopg_url) as saver:
        saver.setup()


if __name__ == "__main__":
    main()

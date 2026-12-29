"""Persistent opt-ins shared by the Telegram worker and cron jobs."""

import sqlite3
from contextlib import closing, contextmanager


@contextmanager
def database(path):
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE IF NOT EXISTS subscribers (chat_id TEXT PRIMARY KEY)")
        yield connection


def set_subscription(path, chat_id, subscribed):
    with database(path) as connection:
        if subscribed:
            connection.execute("INSERT OR IGNORE INTO subscribers VALUES (?)", (chat_id,))
        else:
            connection.execute("DELETE FROM subscribers WHERE chat_id = ?", (chat_id,))


def subscriber_ids(path):
    with database(path) as connection:
        return [row[0] for row in connection.execute("SELECT chat_id FROM subscribers ORDER BY chat_id")]

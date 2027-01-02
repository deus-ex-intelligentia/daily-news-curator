"""Send Telegram alerts for new original posts from selected X accounts."""

import fcntl
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta

import requests
import yaml

import curator as c
from subscribers import subscriber_ids
from teapawt import post_excerpt, recent_posts
from updates import GROUPS, sources

LOG = logging.getLogger("curator.x_alerts")


def check_account(web, token, directory, handle, name, now):
    path = directory / f"x-alert-{handle.lower()}.json"
    posts = recent_posts(web.html(f"https://teapawt.org/{handle}"), handle, now, window=None)
    state = json.loads(path.read_text()) if path.exists() else None
    if state is None or state.get("paused"):
        c.save_state(path, {"since": now.isoformat(), "seen": []})
        return True
    since = datetime.fromisoformat(state["since"])
    # Keep IDs for posts still on the profile or in the preceding seven days.
    retained = {p.post_id for p in posts}
    cutoff = (now - timedelta(days=7)).isoformat()
    state["seen"] = [entry for entry in state["seen"] if entry[0] in retained or entry[1] >= cutoff]
    seen = {entry[0] for entry in state["seen"]}
    progress = state.setdefault("progress", {})
    for post in posts:
        if post.published <= since or post.post_id in seen:
            continue
        delivered = progress.setdefault(post.post_id, [])
        failed = False
        for chat_id in subscriber_ids(directory / "subscribers.sqlite3"):
            if chat_id in delivered:
                continue
            text = (f"🔔 New X post · {name}\n{post.published:%Y-%m-%d %H:%M} KST\n\n"
                    f"{post_excerpt(post.text)}\nhttps://x.com/{handle}/status/{post.post_id}")
            try:
                c.telegram(token, "sendMessage", {
                    "chat_id": chat_id, "text": text,
                    "link_preview_options": {"is_disabled": True},
                })
            except c.TelegramForbidden:
                continue
            except RuntimeError:
                failed = True
                continue
            delivered.append(chat_id)
            c.save_state(path, state)
            time.sleep(1)
        if failed:
            return False
        state["seen"].append([post.post_id, post.published.isoformat()])
        progress.pop(post.post_id)
        c.save_state(path, state)
    return True


def main():
    c.load_dotenv(c.ROOT / ".env")
    logging.basicConfig(level=logging.INFO)
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in .env.")
    try:
        config = yaml.safe_load((c.ROOT / "x-alerts.yaml").read_text())
        watchlist = config.get("accounts") if isinstance(config, dict) else None
        if not isinstance(watchlist, dict) or any(
                not isinstance(handle, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle)
                or not isinstance(enabled, bool) for handle, enabled in watchlist.items()):
            raise ValueError("Invalid watchlist")
        tracked = sources(c.ROOT / "sources.yaml")
    except (ValueError, OSError, yaml.YAMLError):
        LOG.error("Check x-alerts.yaml and sources.yaml.")
        return 1
    labels = {handle.lower(): name for group in GROUPS for handle, name in tracked[group].items()}
    directory = c.ROOT / ".state"
    directory.mkdir(mode=0o700, exist_ok=True)
    failed = False
    with (directory / "x-alerts.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        web = c.Web()
        now = datetime.now(c.KST)
        for handle, enabled in watchlist.items():
            if not enabled:
                c.save_state(directory / f"x-alert-{handle.lower()}.json", {"paused": True})
                continue
            try:
                if not check_account(web, token, directory, handle, labels.get(handle.lower(), handle), now):
                    LOG.warning("Some @%s alerts failed and will be retried.", handle)
                    failed = True
            except (requests.RequestException, OSError, ValueError) as error:
                reason = type(error).__name__
                if isinstance(error, requests.HTTPError) and error.response is not None:
                    reason = f"HTTP {error.response.status_code}"
                LOG.warning("Could not check @%s (%s).", handle, reason)
                failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())

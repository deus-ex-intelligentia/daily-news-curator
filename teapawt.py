"""Read the author's own text and timestamps from a public Teapawt timeline."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

KST = ZoneInfo("Asia/Seoul")


def post_excerpt(text: str) -> str:
    text = " ".join(text.split())
    limit = 140
    if len(text) <= limit:
        return text
    prefix = text[:limit - 1]
    if text[len(prefix)] != " ":
        whole_words, separator, _ = prefix.rpartition(" ")
        if separator:
            prefix = whole_words
    return prefix.rstrip() + "…"


@dataclass(frozen=True)
class Post:
    post_id: str
    published: datetime
    text: str


def recent_posts(html: str, handle: str, now: datetime, *, include_replies: bool = False,
                 window: timedelta | None = timedelta(hours=24)) -> list[Post]:
    doc = BeautifulSoup(html, "html.parser")
    matches = {}
    rows = [row for row in doc.select(".timeline-item[data-username]")
            if row["data-username"].casefold() == handle.casefold()]
    if not rows:
        raise ValueError("Teapawt profile unavailable or layout changed")
    for row in rows:
        if row.select_one(".retweet-header") or (not include_replies and row.select_one(".replying-to")):
            continue
        stamp = row.select_one(".tweet-header .tweet-date a[title]")
        body = row.select_one(".tweet-body > .tweet-content")
        link = stamp.get("href", "") if stamp else ""
        status = re.fullmatch(rf"/{re.escape(handle)}/status/([0-9]+)(?:#m)?", link, re.I)
        if not status or body is None:
            raise ValueError("Teapawt post structure changed")
        published = datetime.strptime(stamp["title"], "%b %d, %Y · %I:%M %p UTC")
        published = published.replace(tzinfo=timezone.utc).astimezone(KST)
        if published <= now and (window is None or now - window < published):
            text = " ".join(body.get_text(" ").split())
            if text:
                matches[status[1]] = Post(status[1], published, text)
    return sorted(matches.values(), key=lambda post: post.published)

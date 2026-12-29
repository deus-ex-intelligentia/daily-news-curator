"""Detect likely usage-limit reset announcements on Tibo's public Teapawt profile."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from teapawt import KST, Post, recent_posts

PROFILE = "https://teapawt.org/thsottiaux"
PACIFIC = ZoneInfo("America/Los_Angeles")


def is_reset(text: str) -> bool:
    """Match announcement language, including short posts without a product name."""
    if re.search(r"\b(?:no|never|won't|not|can't) (?:be |a |going to )*reset\b", text, re.I):
        return False
    return bool(re.search(
        r"\b(?:resets?|resetting)\b.{0,75}\b(?:limits?|usage|quotas?|tokens?|codex|chatgpt|"
        r"landing|coming|will land|today|tomorrow|everyone|paid users?)\b"
        r"|\breset\b.{0,35}\bin\s+\d+\s+(?:hours?|minutes?)\b"
        r"|\b(?:limits?|usage|quotas?|banked|codex|chatgpt|tokens?)\b.{0,75}\bresets?\b",
        text, re.I))


def pacific_time(text: str, published: datetime) -> datetime | None:
    """Interpret an explicit today/tomorrow and a Pacific clock time."""
    match = re.search(
        r"\b(today|tomorrow)\s+(?:(?:by|at)\s+)?(1[0-2]|0?[1-9])(?::([0-5]\d))?"
        r"\s*([ap])m\s+(p[sd]?t)\b", text, re.I)
    if not match:
        return None
    day, hour, minute, meridiem, zone = match.groups()
    local = published.astimezone(PACIFIC) + timedelta(days=day.lower() == "tomorrow")
    local = local.replace(hour=int(hour) % 12 + (12 if meridiem.lower() == "p" else 0),
                          minute=int(minute or 0), second=0, microsecond=0)
    if zone.upper() not in ("PT", local.tzname()):
        return None
    return local.astimezone(KST)


def reset_timing(text: str, published: datetime) -> str:
    when = pacific_time(text, published)
    if when:
        qualifier = "by " if re.search(r"\b(?:today|tomorrow)\s+by\b", text, re.I) else ""
        return f"Reset time mentioned: {qualifier}{when:%Y-%m-%d %H:%M} KST"
    relative = re.search(r"\breset\b.{0,35}?\bin\s+(\d{1,3})\s+(hours?|minutes?)\b", text, re.I)
    if relative:
        count, unit = relative.groups()
        delay = timedelta(minutes=int(count) * (60 if unit.lower().startswith("hour") else 1))
        return f"Estimated reset time: {published + delay:%Y-%m-%d %H:%M} KST"
    return "Next reset time: no exact time announced in this post."


@dataclass(frozen=True)
class Reset(Post):
    def message(self) -> str:
        lines = [f"Possible usage reset · @thsottiaux · {self.published:%Y-%m-%d %H:%M} KST"]
        lines.append(reset_timing(self.text, self.published))
        lines.append(self.text if len(self.text) <= 1500 else self.text[:1499] + "…")
        lines.append(f"https://x.com/thsottiaux/status/{self.post_id}")
        return "\n".join(lines)


def recent_resets(html: str, now: datetime) -> list[Reset]:
    posts = recent_posts(html, "thsottiaux", now, include_replies=True)
    return [Reset(post.post_id, post.published, post.text) for post in posts if is_reset(post.text)]

"""Select recent AI and technology security headlines from The Hacker News."""

import re
import xml.etree.ElementTree as ET
from datetime import timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup

FEED = "https://feeds.feedburner.com/TheHackersNews"
TECH = re.compile(
    r"\b(?:AI|LLMs?|Gemini|Claude|ChatGPT|OpenAI|Anthropic|DeepMind|Copilot|DeepSeek|"
    r"Google|Microsoft|Apple|Amazon|AWS|Meta|Nvidia|GitHub|Cloudflare|"
    r"model weights|AI agents?|cloud infrastructure)\b", re.I,
)
INCIDENT = re.compile(
    r"\b(?:breach(?:es|ed)?|cyberattacks?|hack(?:ed|ers?|ing)?|"
    r"st[oe]l(?:e|en)|theft|leak(?:s|ed)?|exfiltrat\w*|"
    r"vulnerabilit(?:y|ies)|security (?:flaws?|advisories|advisory)|"
    r"prompt injection|supply.chain attack)\b", re.I,
)
MIGRATION = re.compile(r"\b(?:post.quantum|quantum.safe|PQC)\b", re.I)


def security_headlines(xml, now):
    channel = ET.fromstring(xml).find("channel")
    if channel is None:
        raise ValueError("Missing security RSS channel")
    matches = {}
    for item in channel.findall("item"):
        try:
            stamp = parsedate_to_datetime(item.findtext("pubDate") or "")
        except (ValueError, TypeError, OverflowError):
            continue
        if stamp.tzinfo is None or not now - timedelta(hours=24) < stamp <= now:
            continue
        title = " ".join((item.findtext("title") or "").split())
        summary = BeautifulSoup(item.findtext("description") or "", "html.parser").get_text(" ", strip=True)
        if not title or not (MIGRATION.search(title) or (INCIDENT.search(title) and TECH.search(title + " " + summary))):
            continue
        link = item.findtext("{http://rssnamespace.org/feedburner/ext/1.0}origLink") or item.findtext("link") or ""
        url = urlsplit(link.strip())
        if url.scheme not in ("https", "http") or url.hostname not in (
            "thehackernews.com", "www.thehackernews.com", "feedproxy.google.com", "feeds.feedburner.com"
        ):
            continue
        canonical = urlunsplit((url.scheme, url.netloc, url.path, "", ""))
        if canonical not in matches or stamp > matches[canonical][0]:
            matches[canonical] = (stamp, title)
    ranked = sorted(matches.items(), key=lambda row: row[1][0], reverse=True)
    return [(title, url) for url, (_, title) in ranked[:3]]

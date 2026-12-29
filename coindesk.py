"""CoinDesk's published popularity list and chronological RSS fallback."""

import re
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from updates import rss_items

PAGE = "https://www.coindesk.com/latest-crypto-news"
FEED = "https://www.coindesk.com/arc/outboundfeeds/rss/"


def most_read(html):
    doc = BeautifulSoup(html, "html.parser")
    for heading in doc.find_all(string=re.compile(r"^\s*Most Read\s*$", re.I)):
        for container in heading.parents:
            if container.name in ("body", "html", "[document]"):
                break
            text = container.get_text(" ", strip=True)
            if not all(re.search(rf"\b0{rank}\.(?=\s|$)", text) for rank in range(1, 6)):
                continue
            items = {}
            for anchor in container.select("a[href]"):
                url = urljoin(PAGE, anchor["href"])
                path = urlsplit(url)
                title = anchor.get_text(" ", strip=True)
                if (path.hostname == "www.coindesk.com" and title
                        and re.search(r"/\d{4}/\d{2}/\d{2}/[^/]+", path.path)):
                    items[url] = title
            if len(items) == 5:
                return [(title, url) for url, title in items.items()]
            if len(items) > 5:
                break
    raise ValueError("CoinDesk Most Read list unavailable")


def latest(web):
    items = [(stamp, " ".join(title.split()), url) for stamp, title, url in rss_items(web.html(FEED))
             if stamp.tzinfo is not None and title.strip() and urlsplit(url).hostname == "www.coindesk.com"]
    if not items:
        raise ValueError("CoinDesk RSS has no usable headlines")
    return sorted(items, reverse=True)


def headlines(web):
    try:
        return most_read(web.html(PAGE)), "Most Read"
    except (requests.RequestException, ValueError):
        return [(title, url) for _, title, url in latest(web)[:5]], "Latest via RSS · Most Read unavailable"

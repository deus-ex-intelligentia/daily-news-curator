"""Select the most upvoted papers in Hugging Face's current daily edition."""

import re

FEED = "https://huggingface.co/api/daily_papers"


def daily_paper_headlines(web):
    rows = web.get(FEED).json()
    if not isinstance(rows, list):
        raise ValueError("Unexpected Daily Papers response")
    papers = {}
    for row in rows:
        item = row.get("paper", {}) if isinstance(row, dict) else {}
        if not isinstance(item, dict):
            continue
        paper_id, title = item.get("id"), item.get("title")
        if (not isinstance(paper_id, str) or not re.fullmatch(r"\d{4}\.\d{4,5}", paper_id)
                or not isinstance(title, str) or not title.strip()):
            continue
        votes = item.get("upvotes")
        papers.setdefault(paper_id, (votes if type(votes) is int else 0, " ".join(title.split())))
    if rows and not papers:
        raise ValueError("No recognizable Daily Papers entries")
    ranked = sorted(papers.items(), key=lambda entry: entry[1][0], reverse=True)
    return [(title, f"https://huggingface.co/papers/{paper_id}")
            for paper_id, (_, title) in ranked[:3]]

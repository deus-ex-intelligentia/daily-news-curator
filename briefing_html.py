"""Render a standalone daily briefing for static hosting."""

from html import escape
from urllib.parse import urlsplit


def render_briefing(day, digest, reminders):
    title = f"Daily briefing · {day} · KST"
    blocks = digest.split("\n\n")
    if blocks and blocks[0].startswith("Daily briefing ·"):
        blocks.pop(0)
    if reminders:
        blocks = reminders.split("\n\n") + blocks

    paragraphs = []
    for block in blocks:
        lines = []
        for line in block.splitlines():
            safe = escape(line)
            if line.startswith(("https://", "http://")) and not any(c.isspace() for c in line):
                safe = f'<a href="{safe}" rel="noreferrer">Open source</a>'
            lines.append(safe)
        paragraphs.append("<p>" + "<br>\n".join(lines) + "</p>")
    body = "\n".join(paragraphs)
    return f"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>
body {{ margin: 0; background: #f5f6f8; color: #172033; font: 1rem/1.6 system-ui, sans-serif; }}
main {{ max-width: 48rem; padding: 2rem 1rem; margin: auto; }}
h1 {{ line-height: 1.2; }}
p {{ background: white; padding: .85rem 1rem; border-radius: .5rem; overflow-wrap: anywhere; }}
a {{ color: #174db5; }}
</style>
<main>
<h1>{escape(title)}</h1>
{body}
</main>
</html>
"""


def briefing_url(base, filename):
    url = urlsplit(base)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.query or url.fragment or any(c.isspace() for c in base)):
        raise ValueError("Set BRIEFING_BASE_URL to the HTTPS address of the briefing directory")
    return base.rstrip("/") + "/" + filename

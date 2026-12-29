"""Fetch a private, on-demand snapshot of industry benchmarks."""

import csv
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from urllib.parse import quote

import requests

ORNN = "https://api.ornnai.com/api"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv"
GSCPI = ("https://www.newyorkfed.org/medialibrary/research/interactives/"
         "data/gscpi/gscpi_interactive_data.csv")
GPUS = ("H100 SXM", "H200", "B200", "B300")
LABS = {"anthropic": "Anthropic", "openai": "OpenAI", "google": "Google", "deepseek": "DeepSeek"}
CLASSES = {"closed": "Closed source", "open": "Open source"}
LOG = logging.getLogger("curator.industry_indices")


def observation(stamp, value):
    day = date.fromisoformat(stamp[:10])
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite observation")
    return day, number


def fred_latest(web, symbol):
    rows = csv.DictReader(web.html(
        FRED, params={"id": symbol}, headers={"User-Agent": requests.utils.default_user_agent()}
    ).splitlines())
    return max(observation(row["observation_date"], row[symbol]) for row in rows
               if row[symbol] not in ("", ".", None))


def supply_chain_latest(web):
    rows = csv.reader(web.html(GSCPI).splitlines())
    header = next(rows, [])
    if len(header) < 2 or header[0].strip().lstrip("\ufeff") != "Date":
        raise ValueError("Unexpected GSCPI CSV")
    column = max(range(1, len(header)), key=lambda index: datetime.strptime(header[index], "%m/%d/%Y"))
    return max(observation(datetime.strptime(row[0], "%d-%b-%y").date().isoformat(), row[column])
               for row in rows if len(row) > column and row[column].strip() not in ("", "."))


def gpu_latest(web, model):
    data = web.get(f"{ORNN}/gpu/{quote(model, safe='')}").json()["data"]
    return observation(data["last_updated"], data["index_value"])


def token_latest(web, route, field):
    rows = web.get(f"{ORNN}/{route}").json()["data"]
    return {row[field]: observation(row["date"], row["indexPerMtok"]) for row in rows
            if row.get("indexPerMtok") is not None}


def industry_report(web_factory):
    jobs = {
        **{model: (gpu_latest, model) for model in GPUS},
        "labs": (token_latest, "otpi", "lab"),
        "classes": (token_latest, "otpi/weight-class", "class"),
        **{symbol: (fred_latest, symbol) for symbol in ("NASDAQSOX", "IPG3344S", "DHHNGSP")},
        "GSCPI": (supply_chain_latest,),
    }

    def fetch(job):
        method, *arguments = job
        return method(web_factory(), *arguments)

    values = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        pending = {key: pool.submit(fetch, job) for key, job in jobs.items()}
        for key, future in pending.items():
            try:
                values[key] = future.result()
            except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError, IndexError):
                LOG.warning("Industry index source unavailable: %s", key)

    def row(name, result, digits=2):
        if result is None:
            return f"{name} · unavailable"
        day, number = result
        return f"{name}  {number:,.{digits}f} · {day:%Y-%m-%d}"

    tokens = {**values.get("labs", {}), **values.get("classes", {})}
    sections = [
        ["📈 Industry indices"],
        ["Chip equities & production",
         row("PHLX Semiconductor (pts)", values.get("NASDAQSOX")),
         row("US semiconductor production (index)", values.get("IPG3344S"))],
        ["Ornn GPU rentals · USD/GPU-hour",
         *(row(model, values.get(model)) for model in GPUS)],
        ["Ornn token prices · USD/million tokens",
         *(row(name, tokens.get(key), 3) for key, name in (LABS | CLASSES).items())],
        ["Energy & supply chains",
         row("Henry Hub (USD/MMBtu)", values.get("DHHNGSP")),
         row("NY Fed GSCPI (standard deviations)", values.get("GSCPI"))],
    ]
    return "\n\n".join("\n".join(section) for section in sections)

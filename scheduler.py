"""Run the curator's scheduled jobs alongside the Telegram command worker."""

import logging
import os
import re
import subprocess
import sys
import time
from datetime import datetime, time as clock_time

from teapawt import KST

LOG = logging.getLogger("curator.scheduler")


def briefing_time():
    value = os.getenv("BRIEFING_TIME_KST", "09:00")
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        raise ValueError("Set BRIEFING_TIME_KST to a valid HH:MM time, such as 07:00.")
    return clock_time.fromisoformat(value)


def scheduled_jobs(now, daily_time):
    day, hour, minute = now.date(), now.hour, now.minute
    jobs = {
        "X alerts": ((day, hour, minute // 5), ["x_alerts.py"]),
        "Tibo reset alerts": ((day, hour // 4), ["curator.py", "--check-resets"]),
    }
    if (hour, minute) == (daily_time.hour, daily_time.minute):
        jobs["Daily briefing"] = (day, ["curator.py"])
    return jobs


def run_scheduler(root, daily_time):
    last_slots = {}
    running = {}
    while True:
        for name, process in list(running.items()):
            code = process.poll()
            if code is not None:
                del running[name]
                if code:
                    LOG.warning("%s exited with status %d.", name, code)
        for name, (slot, command) in scheduled_jobs(datetime.now(KST), daily_time).items():
            if name in running or last_slots.get(name) == slot:
                continue
            try:
                running[name] = subprocess.Popen(
                    [sys.executable, str(root / command[0]), *command[1:]], cwd=root
                )
            except OSError:
                LOG.exception("Could not start %s.", name)
            else:
                last_slots[name] = slot
                LOG.info("Started %s.", name)
        time.sleep(5)

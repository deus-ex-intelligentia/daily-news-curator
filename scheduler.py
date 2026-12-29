"""Run the curator's scheduled jobs alongside the Telegram command worker."""

import logging
import subprocess
import sys
import time
from datetime import datetime

from teapawt import KST

LOG = logging.getLogger("curator.scheduler")


def scheduled_jobs(now):
    day, hour, minute = now.date(), now.hour, now.minute
    jobs = {
        "X alerts": ((day, hour, minute // 5), ["x_alerts.py"]),
        "Tibo reset alerts": ((day, hour // 4), ["curator.py", "--check-resets"]),
    }
    if hour == 9 and minute == 0:
        jobs["Daily briefing"] = (day, ["curator.py"])
    return jobs


def run_scheduler(root):
    last_slots = {}
    running = {}
    while True:
        for name, process in list(running.items()):
            code = process.poll()
            if code is not None:
                del running[name]
                if code:
                    LOG.warning("%s exited with status %d.", name, code)
        for name, (slot, command) in scheduled_jobs(datetime.now(KST)).items():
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

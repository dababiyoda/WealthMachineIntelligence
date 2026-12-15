"""Client factories for supervisor subprocess tests (scripted; no network, no spend).

Configured by environment so a real child process can be crashed and restarted:

    UAT_FIXTURE_LOG          append one line per model call (role) to this file
    UAT_FIXTURE_CRASH_AT     hard-exit the process (os._exit) on this call number ...
    UAT_FIXTURE_CRASH_MARK   ... only if this marker file does not exist yet (created on crash)
    UAT_FIXTURE_SLEEP        seconds to sleep inside every call (to deliver SIGTERM mid-cycle)
"""
import os
import time

from src.swarm import ScriptedClient
from tests.test_swarm_runtime import script


def scripted():
    base = script(dead=("Dead Idea",))
    log = os.environ.get("UAT_FIXTURE_LOG")
    crash_at = int(os.environ.get("UAT_FIXTURE_CRASH_AT", "0"))
    mark = os.environ.get("UAT_FIXTURE_CRASH_MARK", "")
    pause = float(os.environ.get("UAT_FIXTURE_SLEEP", "0"))
    count = {"n": 0}

    def respond(system, task):
        count["n"] += 1
        role = system.split("ROLE: ", 1)[1].split(" ", 1)[0]
        if crash_at and count["n"] == crash_at and mark and not os.path.exists(mark):
            open(mark, "w").close()
            os._exit(9)                                  # a real, unclean process death
        if pause:
            time.sleep(pause)
        if log:
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(f"{role}\n")
        return base(system, task)

    return [ScriptedClient("local", respond)]

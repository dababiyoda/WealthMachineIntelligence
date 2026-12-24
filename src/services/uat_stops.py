"""Stops: read from outside, honoured everywhere, never set or cleared here.

A stop is a file that exists. What is in it does not matter, and a dangling link counts, so
a stop that was written badly still stops. It is looked up again before every model call
and every ledger write: it reaches a process that is already running, and no model has to
agree. Two places are read:

  * the Kernel's home, `$GREG_HOME` or `~/.uniimente/greg`: `STOP`, `PAUSE`, or a heartbeat
    that reports itself paused, held or stopped. A home that is configured and cannot be
    read counts as stopped. With none configured and none found, WMI is not connected to
    the Kernel's stops, and says so.
  * `stops/` beside the ledger, for one person at this machine:

        touch runs/uat/stops/portfolio              everything: observation only
        touch runs/uat/stops/spending               any call that costs money
        touch runs/uat/stops/publication            contact, sending and publishing
        touch runs/uat/stops/venture/<venture-id>   one venture; `venture/all` for every one
        touch runs/uat/stops/department/<group>     one mission group, as named in GROUPS
        touch runs/uat/stops/agent/<agent-or-role>  one agent, or everyone in one role
        touch runs/uat/stops/tool/<tool-or-lineage> one tool, or one model lineage

These local files only narrow what WMI does. They are not the Kernel's kill switches,
which also stop credentials, networks and payments, and which WMI cannot reach.
`UAT_SWARM_PAUSED=1` still works, for a process that has not started yet.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .uat_missions import GROUPS
from .uat_refusal import Refusal

HALTED = ("PAUSED", "HELD", "NO_LEASE", "STOPPED")
ENV = "UAT_SWARM_PAUSED"


class Stopped(Refusal):
    """A stop is set. Work ends here and keeps its place. `whole` says whether anything else may go on."""

    def __init__(self, message: str, whole: bool = True) -> None:
        super().__init__("venture_or_portfolio_kill_switch_active", message)
        self.whole = whole


def _present(path: Path) -> bool:
    """True when anything is there, or when it cannot be told."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return True
    return True


def _name(part: str) -> str:
    """An id as a file name. It never leaves its directory."""
    return part.replace("/", "_").replace("\0", "_").strip(".") or "_"


def kernel_stop(env=os.environ) -> tuple[str, bool]:
    """(why the Kernel's own stop applies here or "", whether one is connected at all)."""
    configured = env.get("GREG_HOME", "").strip()
    home = Path(configured or Path(env.get("HOME") or "/nonexistent") / ".uniimente" / "greg")
    try:
        os.listdir(home)
    except OSError as exc:
        if configured or not isinstance(exc, FileNotFoundError):
            return f"the Kernel's home cannot be read ({type(exc).__name__})", True
        return "", False
    for name in ("STOP", "PAUSE"):
        if _present(home / name):
            return f"the Kernel's {name} is set", True
    try:
        beat = json.loads((home / "heartbeat.json").read_text(encoding="utf-8"))
        state = str(beat["state"]).upper()
    except FileNotFoundError:
        return "", True
    except (OSError, ValueError, KeyError, TypeError):
        return "the Kernel's heartbeat cannot be read", True
    return (f"the Kernel reports itself {state.lower()}" if state in HALTED else ""), True


class Stops:
    def __init__(self, directory: str) -> None:
        self.dir = Path(directory)

    def _find(self, *, venture: str = "", agents: tuple = (), tool: str = "", spends: bool = False,
              publishes: bool = False) -> tuple[str, bool]:
        if os.environ.get(ENV, "").strip() not in ("", "0", "false"):
            return f"{ENV} is set", True
        found = kernel_stop()[0]
        if found:
            return found, True
        if _present(self.dir) and not self.dir.is_dir():
            return f"{self.dir.name} is not a directory, so what it stops cannot be read", True
        whole = ["portfolio"] + ["spending"] * spends
        asked = whole + ["publication"] * publishes
        asked += ["venture/all", f"venture/{_name(venture)}"] if venture else []
        asked += [f"tool/{_name(tool)}"] if tool else []
        for agent in filter(None, agents):
            asked.append(f"agent/{_name(agent)}")
            asked += [f"department/{_name(g)}" for g, (_, members) in GROUPS.items() if agent in members]
        return next(((f"stopped: {a}", a in whole) for a in asked if _present(self.dir / a)), ("", False))

    def why(self, **scope) -> str:
        """Why this may not go ahead, or ""."""
        return self._find(**scope)[0]

    def check(self, **scope) -> None:
        why, whole = self._find(**scope)
        if why:
            raise Stopped(f"{why}; nothing further is done, and nothing is lost", whole)

    def report(self) -> dict:
        """What is set now, for a person who asks."""
        why, connected = kernel_stop()
        local = sorted(str(p.relative_to(self.dir)) for p in self.dir.rglob("*") if not p.is_dir()) \
            if self.dir.is_dir() else []
        return {"kernel": why or ("no stop set" if connected else "not connected: no Kernel home on this machine"),
                "local": local, "everything": self.why()}

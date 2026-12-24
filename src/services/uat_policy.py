"""One policy source for UAT: action classes and venture limits.

Every action UAT can name is classified here, once, with the Kernel's
`organ-manifest` vocabulary: read_only < internal_write < external_contact
< financial < irreversible. An action that is not listed is refused: the
default is deny, never allow.

Classification is policy admissibility, not authorization. Authority to
act outside UAT comes only from the Kernel's ConsequenceGate, which this
repository does not hold.

`Policy` holds the numeric venture limits. The governor, the runtime and the
income-loop workflow all take their defaults from it (audit C15). A dossier may
ask to be judged more strictly than the limits in force, never less: agents
write dossiers, and an agent does not set its own cap. Only the operator who
calls the governor can pass wider limits.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields

from .uat_refusal import Refusal

POLICY_VERSION = "uat-policy/1"

CLASSES = ("read_only", "internal_write", "external_contact", "financial", "irreversible")

ACTION_CLASS = {
    # inside the institution: research, drafts, records
    "read": "read_only", "research": "read_only", "analyze": "read_only",
    "draft": "internal_write", "save_artifact": "internal_write", "note": "internal_write",
    "rehearse": "internal_write", "simulate": "internal_write",
    # reaching a person or the public
    "contact": "external_contact", "send": "external_contact", "publish": "external_contact",
    "deploy": "external_contact", "change_permissions": "external_contact",
    # money
    "spend": "financial", "collect_payment": "financial", "refund": "financial",
    # cannot be taken back
    "transfer_funds": "irreversible",          # R4 / Kernel reserved: capital movement
    "sign": "irreversible", "delete": "irreversible", "form_entity": "irreversible",
    "raise_capital": "irreversible", "issue_equity": "irreversible", "hire": "irreversible",
    "file_legal_document": "irreversible",
}

assert set(ACTION_CLASS.values()) <= set(CLASSES)


class UnknownAction(ValueError):
    """An action with no classification. Refused by default."""


def usd(value, what: str, *, zero: bool = False) -> float:
    """An amount of money: a real number of whole cents, above zero unless `zero` is allowed.
    Every comparison with NaN is false, so an unchecked one passes any cap."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise Refusal("malformed", f"{what} must be a finite number of dollars")
    if value < 0 or value == 0 and not zero:
        raise Refusal("malformed", f"{what} must be a positive amount{' or zero' if zero else ''}, "
                                   f"not {'negative' if value < 0 else 'zero'}")
    if abs(value * 100 - round(value * 100)) > 1e-6 * max(1.0, abs(value)):
        raise Refusal("malformed", f"{what} must be whole cents")
    return float(value)


def classify(action: str) -> str:
    try:
        return ACTION_CLASS[action]
    except KeyError:
        raise UnknownAction(f"unclassified action {action!r} is refused by default") from None


def at_least(action: str, cls: str) -> bool:
    return CLASSES.index(classify(action)) >= CLASSES.index(cls)


# Actions that need a grant: everything from external contact up.
GRANTED_ACTIONS = frozenset(a for a in ACTION_CLASS if at_least(a, "external_contact"))


@dataclass
class Policy:
    """Limits every venture proposal is judged against. The defaults are the
    founder's standing grant (no new spending) and the stricter margin floor."""

    loss_cap_usd: float = 0.0              # worst-case cash loss per experiment
    timebox_days: int = 30                 # first paid delivery inside this window
    min_gross_margin: float = 0.60
    min_sources: int = 2                   # independent publishers required, not addresses

    def validate(self) -> list[str]:
        problems = [f"{f.name} must be a finite number" for f in fields(self)
                    if not isinstance(v := getattr(self, f.name), (int, float))
                    or isinstance(v, bool) or not math.isfinite(v)]
        if problems:
            return problems
        if self.loss_cap_usd < 0:
            problems.append("loss cap may not be negative")
        if self.timebox_days <= 0:
            problems.append("time box must be positive")
        if not 0.0 <= self.min_gross_margin < 1.0:
            problems.append(f"min_gross_margin out of [0,1): {self.min_gross_margin}")
        if self.min_sources < 1:
            problems.append("at least one evidence source is always required")
        return problems

    def looser_than(self, limits: Policy) -> list[str]:
        """The limits this policy would relax."""
        wider = ("loss_cap_usd", "timebox_days")
        return [f.name for f in fields(self) if (a := getattr(self, f.name)) != (b := getattr(limits, f.name))
                and (a > b) == (f.name in wider)]

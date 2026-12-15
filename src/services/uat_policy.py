"""One action policy for UAT, in the Kernel's consequence classes.

Every action UAT can name is classified here, once, with the Kernel's
`organ-manifest` vocabulary: read_only < internal_write < external_contact
< financial < irreversible. An action that is not listed is refused: the
default is deny, never allow.

Classification is policy admissibility, not authorization. Authority to
act outside UAT comes only from the Kernel's ConsequenceGate, which this
repository does not hold.
"""

from __future__ import annotations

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
    "transfer_funds": "financial",
    # cannot be taken back
    "sign": "irreversible", "delete": "irreversible", "form_entity": "irreversible",
    "raise_capital": "irreversible", "issue_equity": "irreversible", "hire": "irreversible",
    "file_legal_document": "irreversible",
}

assert set(ACTION_CLASS.values()) <= set(CLASSES)


class UnknownAction(ValueError):
    """An action with no classification. Refused by default."""


def classify(action: str) -> str:
    try:
        return ACTION_CLASS[action]
    except KeyError:
        raise UnknownAction(f"unclassified action {action!r} is refused by default") from None


def at_least(action: str, cls: str) -> bool:
    return CLASSES.index(classify(action)) >= CLASSES.index(cls)


# Actions that need a grant: everything from external contact up.
GRANTED_ACTIONS = frozenset(a for a in ACTION_CLASS if at_least(a, "external_contact"))

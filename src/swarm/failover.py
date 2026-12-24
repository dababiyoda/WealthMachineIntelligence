"""Model failover for the UAT swarm: keep working when one model server is down.

`FailoverClient` implements the same ModelClient protocol as LocalClient and
ClaudeClient (`lineage`, `complete(system, task, schema, web) -> Completion`)
and tries an explicit, ordered chain of clients:

  * Unavailability (server down, connection refused/reset, timeout, 5xx,
    overload, rate limit) moves to the next client in the chain and counts
    against that client's circuit breaker.
  * A refusal, truncation or invalid output is a *quality* failure, not an
    outage. It is re-raised at once (the runtime blocks that mission) unless
    `failover_on_invalid=True` is set explicitly.
  * When every client is unavailable a ModelError whose message contains
    "unavailable" is raised, so the runtime BLOCKS the mission instead of
    crashing, and a nested FailoverClient treats it as an outage too.

Founder rules kept as properties of the code, not habits:

  * No paid provider is ever selected because a key exists. The chain is
    exactly the clients passed in; nothing is constructed here from the
    environment. A paid client (any client whose `paid` attribute is true,
    or, without that attribute, whose lineage is not "local") is refused
    unless the caller passes `allow_paid=True`. `chain_from_spec` sets that
    only when an `anthropic:` entry is written into the spec by hand.
  * A local failure therefore never falls back to a hosted provider unless
    that provider was explicitly placed in the chain.

Lineage semantics (read before mixing lineages):

  `SwarmRuntime` reads `client.lineage` once, at construction, to key its
  client table and to name agents (`<slot>-<lineage>`); it routes red-team
  stages to a client of a *different* lineage than the producer, and the
  swarm ledger grants independent-grade credit only across lineages. So:

  * `lineage` is a property: the lineage of the client that served the last
    call, or, before any call, of the first client whose breaker is closed.
  * `lineages` is the tuple of every lineage in the chain and
    `last_served` / `last_served_lineage` name the client that answered.
  * A chain that mixes lineages could make the ledger attribute one
    lineage's work to another, and overstate cross-lineage independence.
    Mixed chains are therefore refused unless `allow_mixed_lineage=True`;
    with it, the runtime credits each stage to the lineage that answered
    (`last_served_lineage`). Use
    `assert_independent(clients)` before giving SwarmRuntime two clients
    whose chains might overlap.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace
from typing import Callable

from .model import ClaudeClient, Completion, LocalClient, ModelClient, ModelError

UNAVAILABLE_MARKERS = (
    "unavailable", "connection", "connect", "timed out", "timeout", "refused", "unreachable",
    "reset by peer", "broken pipe", "overloaded", "rate limit", "too many requests",
    " 429", " 500", " 502", " 503", " 504", " 529", "bad gateway", "name or service not known",
)
_UNAVAILABLE_TYPES = ("Connection", "Timeout", "Overloaded", "RateLimit", "InternalServer",
                      "ServiceUnavailable", "APIConnection")


def is_unavailable(exc: BaseException) -> bool:
    """True when the error says the server could not be reached or could not serve now."""
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    if isinstance(exc, OSError) and not isinstance(exc, ModelError):
        return True
    if any(t in type(exc).__name__ for t in _UNAVAILABLE_TYPES):
        return True
    if isinstance(exc, ModelError):
        text = f" {exc}".lower()
        return any(m in text for m in UNAVAILABLE_MARKERS)
    return False


def is_paid(client) -> bool:
    paid = getattr(client, "paid", None)
    if paid is not None:
        return bool(paid)
    if isinstance(client, ClaudeClient):
        return True
    return getattr(client, "lineage", "") != "local"


def worst_case(client, system: str, task: str, schema: dict, web: bool) -> dict:
    """What one call may use. A paid client that cannot say is not called: its cost has no bound."""
    ask = getattr(client, "worst_case", None)
    if ask is not None:
        return ask(system, task, schema, web)
    return {"usd": math.inf if is_paid(client) else 0.0, "tokens": 0, "seconds": 0.0}


@dataclass
class Breaker:
    """Per-client circuit breaker: closed -> open after N consecutive outages ->
    half-open (one trial call) after the cooldown -> closed on success."""
    threshold: int
    cooldown_seconds: float
    failures: int = 0
    opened_at: float | None = None
    trips: int = 0

    def state(self, now: float) -> str:
        if self.opened_at is None:
            return "closed"
        return "half_open" if now - self.opened_at >= self.cooldown_seconds else "open"

    def success(self) -> None:
        self.failures, self.opened_at = 0, None

    def failure(self, now: float) -> None:
        self.failures += 1
        if self.opened_at is not None or self.failures >= self.threshold:
            self.opened_at, self.trips = now, self.trips + 1   # half-open trial failed, or tripped


@dataclass
class Attempt:
    index: int
    lineage: str
    outcome: str           # served | unavailable | skipped_open | invalid
    detail: str = ""
    seconds: float = 0.0


@dataclass
class _Last:
    attempts: list = field(default_factory=list)


class FailoverClient:
    def __init__(self, clients: list, *, failure_threshold: int = 3,
                 cooldown_seconds: float = 300.0, clock: Callable[[], float] = time.monotonic,
                 failover_on_invalid: bool = False, allow_paid: bool = False,
                 allow_mixed_lineage: bool = False, name: str = "failover") -> None:
        if not clients:
            raise ValueError("a failover chain needs at least one client")
        if failure_threshold < 1 or cooldown_seconds < 0:
            raise ValueError("failure_threshold >= 1 and cooldown_seconds >= 0 are required")
        paid = [getattr(c, "lineage", "?") for c in clients if is_paid(c)]
        if paid and not allow_paid:
            raise ModelError(f"paid provider(s) {paid} in the chain need allow_paid=True; "
                             "a key in the environment never selects one")
        lineages = tuple(dict.fromkeys(c.lineage for c in clients))
        if len(lineages) > 1 and not allow_mixed_lineage:
            raise ModelError(f"chain mixes lineages {lineages}; pass allow_mixed_lineage=True "
                             "and record last_served_lineage (see module docstring)")
        self.clients = list(clients)
        self.lineages = lineages
        self.name = name
        self.failover_on_invalid = failover_on_invalid
        self._clock = clock
        self.breakers = [Breaker(failure_threshold, cooldown_seconds) for _ in self.clients]
        self.last_served = None
        self.last = _Last()
        self.served_counts = [0] * len(self.clients)

    # -- protocol ---------------------------------------------------------------
    @property
    def lineage(self) -> str:
        if self.last_served is not None:
            return self.last_served.lineage
        now = self._clock()
        for client, breaker in zip(self.clients, self.breakers):
            if breaker.state(now) != "open":
                return client.lineage
        return self.clients[0].lineage

    @property
    def last_served_lineage(self) -> str | None:
        return self.last_served.lineage if self.last_served is not None else None

    @property
    def paid(self) -> bool:
        return any(is_paid(c) for c in self.clients)

    def worst_case(self, system: str, task: str, schema: dict, web: bool) -> dict:
        """Every client in the chain tried, and every one of them billed."""
        each = [worst_case(c, system, task, schema, web) for c in self.clients]
        return {m: sum(w[m] for w in each) for m in each[0]}

    def complete(self, system: str, task: str, schema: dict, web: bool) -> Completion:
        attempts: list[Attempt] = []
        self.last = _Last(attempts)
        errors, wasted = [], 0.0                            # what the attempts that failed cost
        for i, (client, breaker) in enumerate(zip(self.clients, self.breakers)):
            now = self._clock()
            if breaker.state(now) == "open":
                attempts.append(Attempt(i, client.lineage, "skipped_open"))
                errors.append(f"#{i} {client.lineage}: circuit open")
                continue
            start = time.perf_counter()
            try:
                completion = client.complete(system, task, schema, web)
            except Exception as exc:                       # classified below
                spent = time.perf_counter() - start
                wasted += getattr(exc, "cost_usd", 0.0)
                if is_unavailable(exc):
                    breaker.failure(self._clock())
                    attempts.append(Attempt(i, client.lineage, "unavailable", str(exc)[:200], spent))
                    errors.append(f"#{i} {client.lineage}: {str(exc)[:200]}")
                    continue
                if isinstance(exc, ModelError) and self.failover_on_invalid:
                    breaker.success()                      # it answered; not an outage
                    attempts.append(Attempt(i, client.lineage, "invalid", str(exc)[:200], spent))
                    errors.append(f"#{i} {client.lineage}: {str(exc)[:200]}")
                    continue
                if isinstance(exc, ModelError):
                    breaker.success()
                    exc.cost_usd = wasted
                raise
            breaker.success()
            self.last_served = client
            self.served_counts[i] += 1
            attempts.append(Attempt(i, client.lineage, "served", "", time.perf_counter() - start))
            return replace(completion, cost_usd=completion.cost_usd + wasted) if wasted else completion
        if any(a.outcome == "invalid" for a in attempts) and not any(
                a.outcome in ("unavailable", "skipped_open") for a in attempts):
            raise ModelError(f"every model client returned invalid output: {'; '.join(errors)}", wasted)
        raise ModelError(f"all model clients unavailable: {'; '.join(errors)}", wasted)

    def health(self) -> list[dict]:
        now = self._clock()
        return [{"index": i, "lineage": c.lineage, "model": getattr(c, "model", None),
                 "paid": is_paid(c), "breaker": b.state(now), "consecutive_failures": b.failures,
                 "trips": b.trips, "served": self.served_counts[i]}
                for i, (c, b) in enumerate(zip(self.clients, self.breakers))]


def assert_independent(clients: list) -> None:
    """Refuse a runtime client set whose chains share a lineage: cross-lineage
    review would then be claimed where none happened."""
    seen: dict[str, int] = {}
    for n, c in enumerate(clients):
        for lin in getattr(c, "lineages", (c.lineage,)):
            if lin in seen and seen[lin] != n:
                raise ModelError(f"lineage {lin!r} appears in two runtime clients; "
                                 "red-team independence would be overstated")
            seen[lin] = n


def chain_from_spec(spec: str, **kwargs) -> ModelClient:
    """Build a chain from an explicit spec, e.g.

        local:qwen3.5:4b, local:qwen2.5:1.5b@http://127.0.0.1:8080/v1

    Entries: `local:<model>[@<loopback /v1 url>]` or `anthropic:<model>`.
    A paid entry is honoured only because it is written here by hand; that is
    the only way this function sets allow_paid. One entry returns that client
    unwrapped.
    """
    clients, paid = [], False
    for raw in (e.strip() for e in spec.split(",")):
        if not raw:
            continue
        provider, _, rest = raw.partition(":")
        provider = provider.strip().lower()
        if provider == "local":
            model, _, url = rest.partition("@")
            base = url.strip() or LocalClient.from_env().base_url
            env = LocalClient.from_env()
            clients.append(LocalClient(base, model.strip() or env.model, env.timeout_seconds,
                                       env.max_tokens))
        elif provider == "anthropic":
            clients.append(ClaudeClient(model=rest.strip() or "claude-opus-5-5"))
            paid = True
        else:
            raise ModelError(f"unknown provider {provider!r} in chain entry {raw!r}")
    if not clients:
        raise ModelError("empty model chain")
    if len(clients) == 1:
        return clients[0]
    kwargs.setdefault("allow_paid", paid)
    kwargs.setdefault("allow_mixed_lineage", paid)
    return FailoverClient(clients, **kwargs)

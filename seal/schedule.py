"""The schedule arithmetic: lattice, role weeks, instants, windows, pool cutoffs, settle window.

SEAL.md section 1 ``[run]`` and ``[freeze]``, section 2 (steps 1 and 3a) and
section 4; DEFINITIONS.md section 8 ("Arms", "Freezes").

- The lattice: ``pool_cutoff_anchor + k * pool_cutoff_interval_seconds``, every
  Monday 00:00 UTC. Pool cutoffs and role weeks fall on it.
- g0's week starts at the lattice point the schedule registration names, at
  least ``schedule_notice_seconds`` after the schedule's ``created_at``; g1's
  and g2's start ``g1_offset_seconds`` and ``g2_offset_seconds`` later. Each
  week lasts ``week_seconds``.
- A role's instant is its week's start plus ``instant_offset`` drawn by the
  first drand round at or after the week's END.
- A role's freeze window runs from ``window_open_seconds`` to
  ``window_close_seconds`` after its week ends.

Every function takes an optional ``p``, the seal parameter dict; by default
SEAL.md is read once. Intervals are returned as ``(start, end)`` pairs of Unix
seconds; ``within`` reads them as half-open, ``start <= t < end``.
"""

from functools import lru_cache
from typing import Iterator

from seal import drand
from seal.errors import SealError
from seal.params import load_seal_params, table
from seal.seed import ROLES, instant_offset


@lru_cache(maxsize=1)
def _default_params() -> dict:
    return load_seal_params()


def _params(p: dict | None) -> dict:
    return _default_params() if p is None else p


def _run(p: dict | None) -> dict:
    return table(_params(p), "run")


def _freeze(p: dict | None) -> dict:
    return table(_params(p), "freeze")


def within(t: int, interval: tuple[int, int]) -> bool:
    """``start <= t < end`` for an interval returned by this module."""
    start, end = interval
    return start <= t < end


# --- the lattice ------------------------------------------------------------


def is_lattice_point(t: int, p: dict | None = None) -> bool:
    """True when ``t`` is ``pool_cutoff_anchor`` plus a whole number of ``pool_cutoff_interval_seconds``."""
    r = _run(p)
    return (t - r["pool_cutoff_anchor"]) % r["pool_cutoff_interval_seconds"] == 0


def pool_cutoffs(after_unix: int, p: dict | None = None) -> Iterator[int]:
    """The scheduled pool cutoffs strictly after ``after_unix``, in order, without end (SEAL.md section 2, step 3a).

    A run's pool cutoff is the first of these, after its newest arm's window
    closed, at which the eligible pool holds ``replay.min_eligible_tasks``; a
    time exactly on a cutoff takes the next one.
    """
    r = _run(p)
    anchor, interval = r["pool_cutoff_anchor"], r["pool_cutoff_interval_seconds"]
    cutoff = anchor + ((after_unix - anchor) // interval + 1) * interval
    while True:
        yield cutoff
        cutoff += interval


def g0_week_valid(schedule_created_at: int, week_start: int, p: dict | None = None) -> bool:
    """SEAL.md section 2, step 1: a schedule's g0 week start is on the lattice and at least
    ``schedule_notice_seconds`` after the schedule's ``created_at``; otherwise the schedule is void."""
    f = _freeze(p)
    return is_lattice_point(week_start, p) and week_start >= schedule_created_at + f["schedule_notice_seconds"]


# --- role weeks, instants and windows ---------------------------------------


def role_offset(role: str, p: dict | None = None) -> int:
    """The offset of ``role``'s week from g0's: 0, ``g1_offset_seconds`` or ``g2_offset_seconds``."""
    f = _freeze(p)
    offsets = {"g0": 0, "g1": f["g1_offset_seconds"], "g2": f["g2_offset_seconds"]}
    if role not in offsets:
        raise SealError("role_unknown", f"the role is one of {ROLES}, not {role!r}")
    return offsets[role]


def role_week(role: str, g0_week_start: int, p: dict | None = None) -> tuple[int, int]:
    """(start, end) of ``role``'s week, given g0's week start (which must be on the lattice)."""
    if not is_lattice_point(g0_week_start, p):
        raise SealError("week_off_lattice", f"g0's week start {g0_week_start} is not a lattice point")
    start = g0_week_start + role_offset(role, p)
    return start, start + _freeze(p)["week_seconds"]


def role_window(role: str, g0_week_start: int, p: dict | None = None) -> tuple[int, int]:
    """(open, close) of ``role``'s freeze window: ``window_open_seconds`` / ``window_close_seconds`` after its week ends."""
    f = _freeze(p)
    _, end = role_week(role, g0_week_start, p)
    return end + f["window_open_seconds"], end + f["window_close_seconds"]


def drawing_round(role: str, g0_week_start: int, p: dict | None = None) -> int:
    """The drand round that draws ``role``'s instant: the first at or after its week's end."""
    _, end = role_week(role, g0_week_start, p)
    return drand.round_at_or_after(end, _params(p))


def instant(role: str, g0_week_start: int, drand_round_signature: bytes, p: dict | None = None) -> int:
    """``role``'s instant: its week's start plus the offset the drawing round's signature draws (SEAL.md ``[freeze]``).

    The caller passes the signature of ``drawing_round(role, g0_week_start)``,
    verified with ``seal.drand.verify_round``.
    """
    start, _ = role_week(role, g0_week_start, p)
    return start + instant_offset(drand_round_signature, role, _freeze(p)["week_seconds"])


# --- the NIST fallback and the settling read ---------------------------------


def fallback_pulse_time(round_number: int, p: dict | None = None) -> int:
    """SEAL.md section 4: a run registration's fallback pulse time is its named round's time."""
    return drand.round_time(round_number, _params(p))


def fallback_allowed_from(round_number: int, p: dict | None = None) -> int:
    """The time from which the fallback may be used: ``fallback_wait_seconds`` after the round's time (SEAL.md section 4)."""
    return drand.round_time(round_number, _params(p)) + table(_params(p), "nist")["fallback_wait_seconds"]


def settle_window(round_number: int, p: dict | None = None) -> tuple[int, int]:
    """SEAL.md section 4: the settling window of a NIST-seeded run on ``round_number``.

    It opens ``settle_seconds`` after the round's time and lasts
    ``settle_window_seconds``.
    """
    n = table(_params(p), "nist")
    opens = drand.round_time(round_number, _params(p)) + n["settle_seconds"]
    return opens, opens + n["settle_window_seconds"]

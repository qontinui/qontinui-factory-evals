"""The statistics the horizon table uses, in the standard library only.

Every function here is deterministic: the same inputs give the same floats on
the same Python, which is what lets `table.json` reproduce byte for byte
(the repository pins Python 3.12 in pyproject.toml).
"""

from __future__ import annotations

import math
from fractions import Fraction
from statistics import NormalDist


def z_two_sided(level: float) -> float:
    """The standard normal quantile for a two-sided interval at `level`."""
    return NormalDist().inv_cdf(1.0 - (1.0 - level) / 2.0)


def wilson(successes: float, n: float, level: float) -> tuple[float, float] | None:
    """The Wilson score interval for a share `successes / n`.

    `successes` and `n` may be fractional, which is how DEFINITIONS.md
    section 6.2 applies it to Kish's effective count. Returns None for n <= 0:
    an empty cell has no interval, and a None is never a zero.
    """
    if n <= 0:
        return None
    z = z_two_sided(level)
    p = successes / n
    z2 = z * z
    centre = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def fisher_exact_greater(a: int, b: int, c: int, d: int) -> float:
    """One-sided Fisher exact p-value for a positive association.

    Table [[a, b], [c, d]] with rows (success, failure) and columns
    (survived, not survived). The alternative is that success and survival go
    together: the probability, under the hypergeometric null with the margins
    fixed, of an `a` at least as large as the one observed. Summed in exact
    integers, so the value does not depend on the platform's libm.
    """
    row1, col1, n = a + b, a + c, a + b + c + d
    lo, hi = max(0, row1 + col1 - n), min(row1, col1)
    num = sum(math.comb(row1, x) * math.comb(n - row1, col1 - x) for x in range(max(a, lo), hi + 1))
    return float(Fraction(num, math.comb(n, col1)))


# --- Firth's bias-reduced logistic regression, one covariate --------------------

def _inv2(m: list[list[float]]) -> list[list[float]] | None:
    det = m[0][0] * m[1][1] - m[0][1] * m[1][0]
    if not math.isfinite(det) or det <= 1e-300:
        return None
    return [[m[1][1] / det, -m[0][1] / det], [-m[1][0] / det, m[0][0] / det]]


def _sigmoid(t: float) -> float:
    if t >= 0:
        return 1.0 / (1.0 + math.exp(-t))
    e = math.exp(t)
    return e / (1.0 + e)


def _penalised(rows, beta) -> tuple[float, list[list[float]]] | None:
    """Firth's penalised log-likelihood and the information matrix at beta."""
    info = [[0.0, 0.0], [0.0, 0.0]]
    ll = 0.0
    for x, y, m in rows:
        p = _sigmoid(beta[0] + beta[1] * x)
        p = min(max(p, 1e-15), 1 - 1e-15)
        v = m * p * (1 - p)
        info[0][0] += v
        info[0][1] += v * x
        info[1][1] += v * x * x
        ll += m * (y * math.log(p) + (1 - y) * math.log(1 - p))
    info[1][0] = info[0][1]
    det = info[0][0] * info[1][1] - info[0][1] ** 2
    if det <= 0:
        return None
    return ll + 0.5 * math.log(det), info


def firth_logistic(rows: list[tuple[float, int, float]], max_iter: int = 200,
                   tol: float = 1e-10) -> tuple[float, float] | None:
    """Fit logit P(y=1) = b0 + b1 * x by Firth's penalised likelihood.

    `rows` holds `(x, y, m)` with y in {0, 1} and m > 0 a multiplicity: a unit
    of weight w drawn k times by the bootstrap is one row with m = k * w. The
    fit equals the one on the data with each row replicated m times, which is
    how a fractional weight (DEFINITIONS.md section 7) enters. The Firth score
    is U = sum m (y - p) x + sum m h (1/2 - p) x, with
    h = p (1 - p) x' I^-1 x the leverage of one replicate and
    I = sum m p (1 - p) x x'. Scoring steps are halved until the penalised
    likelihood strictly rises. Returns (b0, b1), or None when the fit cannot be made
    (fewer than two distinct x, or no convergence): None is UNKNOWN.
    """
    rows = [(float(x), int(y), float(m)) for x, y, m in rows if m > 0]
    if len({x for x, _, _ in rows}) < 2:
        return None
    total = sum(m for _, _, m in rows)
    beta = [0.0, 0.0]
    state = _penalised(rows, beta)
    if state is None:
        return None
    pl, info = state
    for _ in range(max_iter):
        inv = _inv2(info)
        if inv is None:
            return None
        u0 = u1 = 0.0
        for x, y, m in rows:
            p = _sigmoid(beta[0] + beta[1] * x)
            q = p * (1 - p)
            h = q * (inv[0][0] + 2 * inv[0][1] * x + inv[1][1] * x * x)
            r = m * (y - p) + m * h * (0.5 - p)
            u0 += r
            u1 += r * x
        step = [inv[0][0] * u0 + inv[0][1] * u1, inv[1][0] * u0 + inv[1][1] * u1]
        scale = 1.0
        for _ in range(60):
            cand = [beta[0] + scale * step[0], beta[1] + scale * step[1]]
            new = _penalised(rows, cand)
            if new is not None and new[0] > pl:
                break
            scale /= 2
        else:
            # No step raises the penalised likelihood: beta is the optimum to
            # machine precision if the score there is at round-off level.
            return (beta[0], beta[1]) if _score_norm(rows, beta, info) < 1e-6 * total else None
        delta = max(abs(cand[0] - beta[0]), abs(cand[1] - beta[1]))
        beta = cand
        pl, info = new
        # Scoring steps with the expected information can settle into a
        # two-point cycle around the optimum, so the stop rule also reads the
        # Firth score itself: a score at round-off level is the optimum.
        if delta < tol or _score_norm(rows, beta, info) < 1e-9 * total:
            return (beta[0], beta[1])
    return None


def _score_norm(rows, beta, info) -> float:
    inv = _inv2(info)
    if inv is None:
        return math.inf
    u0 = u1 = 0.0
    for x, y, m in rows:
        p = _sigmoid(beta[0] + beta[1] * x)
        h = p * (1 - p) * (inv[0][0] + 2 * inv[0][1] * x + inv[1][1] * x * x)
        r = m * (y - p) + m * h * (0.5 - p)
        u0 += r
        u1 += r * x
    return max(abs(u0), abs(u1))


def logit(p: float) -> float:
    return math.log(p / (1 - p))

"""Statistics: bootstrap confidence intervals, paired comparisons, percentiles."""
from __future__ import annotations

import math
import random
import statistics


def mean(xs) -> float | None:
    xs = [x for x in xs if x is not None]
    return statistics.fmean(xs) if xs else None


def percentile(xs, p: float) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] if lo == hi else xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def bootstrap_ci(xs, *, iters: int = 2000, alpha: float = 0.05, seed: int = 7) -> tuple[float, float] | None:
    """Percentile bootstrap CI of the mean."""
    xs = [x for x in xs if x is not None]
    if not xs:
        return None
    if len(set(xs)) == 1:
        return (xs[0], xs[0])
    rng = random.Random(seed)
    n = len(xs)
    means = sorted(statistics.fmean(rng.choices(xs, k=n)) for _ in range(iters))
    return (means[int(iters * alpha / 2)], means[int(iters * (1 - alpha / 2)) - 1])


def paired_bootstrap(a: dict[str, float], b: dict[str, float], *, iters: int = 5000, seed: int = 11,
                     higher_is_better: bool = True) -> dict:
    """Compare two runs on the items they share (``id -> score``).

    Returns the mean difference ``b - a``, its 95% CI, a two-sided bootstrap
    p-value, and win/tie/loss counts. A win is an item where ``b`` is better than
    ``a``: higher, or lower when ``higher_is_better`` is false (latency, cost).
    """
    ids = sorted(set(a) & set(b))
    if not ids:
        return {"n": 0}
    diffs = [b[i] - a[i] for i in ids]
    d = statistics.fmean(diffs)
    rng = random.Random(seed)
    n = len(diffs)
    boots = sorted(statistics.fmean(rng.choices(diffs, k=n)) for _ in range(iters))
    lo, hi = boots[int(iters * 0.025)], boots[int(iters * 0.975) - 1]
    # p-value: how often the centred bootstrap distribution is as extreme as d
    centred = [x - d for x in boots]
    p = sum(1 for x in centred if abs(x) >= abs(d) - 1e-12) / iters if d else 1.0
    sign = 1 if higher_is_better else -1
    return {
        "n": n, "mean_diff": d, "ci95": [lo, hi], "p_value": p,
        "wins": sum(1 for x in diffs if sign * x > 0), "ties": sum(1 for x in diffs if x == 0),
        "losses": sum(1 for x in diffs if sign * x < 0),
        "significant": (lo > 0 or hi < 0),
    }


def pass_at_k(trials: list[bool]) -> dict:
    """pass@k (any trial passed) and pass^k (all trials passed) for one item."""
    return {"pass_any": any(trials), "pass_all": all(trials), "pass_rate": mean([1.0 if t else 0.0 for t in trials])}

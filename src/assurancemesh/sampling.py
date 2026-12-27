"""
How many items to test, and what a sample shows. Attribute sampling, as auditors do it: each item is as it should be
or it is not.

    How many?   the smallest sample where finding at most `expected` exceptions says, with the wanted confidence, that
                fewer than the tolerable share of all the items are wrong.
    What then?  the most that can be wrong among all the items, with that confidence, given what was found.

With a known population the figures are exact for drawing without replacement (hypergeometric): of four quarterly runs
nearly all have to be seen, whatever the tolerable share. Without one they are those of an endless population
(binomial). Both rest on one thing the arithmetic cannot check: that the items were picked at random.
"""

import math
from typing import Any, Dict, Optional

from coremesh.errors import ValidationError

CONFIDENCE, TOLERABLE = 0.95, 0.05
MOST = 100_000


def _share(n: float, name: str, low: float, high: float) -> float:
    if isinstance(n, bool) or not isinstance(n, (int, float)) or not low <= n <= high:
        raise ValidationError(f"{name} is a share between {low:g} and {high:g}.")
    return float(n)


def _whole(n: Optional[int], name: str, least: int) -> None:
    if n is not None and (isinstance(n, bool) or not isinstance(n, int) or n < least):
        raise ValidationError(f"{name} is a whole number, {least} or more.")


def _log_choose(n: int, k: int) -> float:
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def _at_most(found: int, sample: int, share: float, population: Optional[int], wrong: int = 0) -> float:
    """The probability of at most `found` exceptions in the sample: with this share wrong, or `wrong` of them all."""
    if population is None:
        if share >= 1:
            return 1.0 if found >= sample else 0.0
        return min(math.fsum(math.exp(_log_choose(sample, k) + k * math.log(share) + (sample - k) * math.log1p(-share))
                             for k in range(min(found, sample) + 1)), 1.0) if share > 0 else 1.0
    whole = _log_choose(population, sample)
    return min(math.fsum(math.exp(_log_choose(wrong, k) + _log_choose(population - wrong, sample - k) - whole)
                         for k in range(max(0, sample - (population - wrong)), min(found, sample, wrong) + 1)), 1.0)


def sample_size(tolerable: float = TOLERABLE, confidence: float = CONFIDENCE, population: Optional[int] = None,
                expected: int = 0) -> Dict[str, Any]:
    """How many to test; `all`: every one of them, because no smaller sample can show it."""
    tolerable, confidence = _share(tolerable, "tolerable", 0.001, 0.5), _share(confidence, "confidence", 0.5, 0.999)
    _whole(population, "population", 1)
    _whole(expected, "expected", 0)
    if expected > 100:
        raise ValidationError("With more than 100 expected exceptions a sample is not the way to show it.")
    out: Dict[str, Any] = {"tolerable": tolerable, "confidence": confidence, "population": population,
                           "expected": expected}
    # so many wrong are too many; what is to be shown is that there are fewer
    wrong = 0 if population is None else max(math.ceil(tolerable * population - 1e-9), 1)
    if population is not None and wrong <= expected:
        raise ValidationError(f"{expected} exceptions are already {tolerable:.1%} or more of {population} items: "
                              "expect fewer, or tolerate more.")

    def shown(n: int) -> bool:
        return _at_most(expected, n, tolerable, population, wrong) <= 1 - confidence + 1e-12
    low, high = expected + 1, population if population is not None else MOST
    while low < high:                      # a larger sample never shows less
        n = (low + high) // 2
        low, high = (low, n) if shown(n) else (n + 1, high)
    return {**out, "sample": low, "all": low == population}


def what_it_shows(sample: int, exceptions: int = 0, population: Optional[int] = None,
                  confidence: float = CONFIDENCE) -> Dict[str, Any]:
    """The most that can be wrong among all the items: `at_most`, a share, and `items` when the population is known."""
    confidence = _share(confidence, "confidence", 0.5, 0.999)
    _whole(sample, "sample", 1)
    _whole(exceptions, "exceptions", 0)
    _whole(population, "population", 1)
    if exceptions > sample or (population is not None and sample > population):
        raise ValidationError("There cannot be more exceptions than items tested, or more tested than there are.")
    out: Dict[str, Any] = {"sample": sample, "exceptions": exceptions, "population": population,
                           "confidence": confidence, "found": exceptions / sample}
    if population is not None:
        low, high = exceptions, population - (sample - exceptions)
        while low < high:                  # the largest number wrong that finding so few does not rule out
            d = (low + high + 1) // 2
            low, high = (d, high) if _at_most(exceptions, sample, 0, population, d) > 1 - confidence else (low, d - 1)
        return {**out, "at_most": low / population, "items": low}
    if exceptions == sample:
        return {**out, "at_most": 1.0, "items": None}
    a, b = exceptions / sample, 1.0
    for _ in range(60):
        p = (a + b) / 2
        a, b = (p, b) if _at_most(exceptions, sample, p, None) > 1 - confidence else (a, p)
    return {**out, "at_most": b, "items": None}

"""
Which finished periods lack proof that a recurring control ran. A missing period is a fact to look into: it changes
no conclusion, and it does not say that the control did not run.

What is counted:
- ACTIVE controls with a fixed frequency. DAILY, WEEKLY and MONTHLY go by calendar month, as reports come monthly;
  QUARTERLY, HALF_YEARLY and YEARLY by calendar quarter, half-year (from January and from July) and year. CONTINUOUS
  and AD_HOC have no periods. The frequency is the one the control has now.
- Finished periods only: the one that `on` is in is not over.
- From the day the control was implemented. When that is inside a period, only the days from then on count.

What is proof:
- Evidence linked to the control, unless a review found it INSUFFICIENT. That it has expired since does not matter: it
  still shows what happened then.
- A performed test of operating effectiveness, whatever its result: a failed test shows that the control was looked at,
  and the failure is shown elsewhere.
- Both by the period they state. Without a start and an end they say nothing about when, and count for no period.

How much of a period must be covered:
- A month: every day, by one or more together. Otherwise it is shown as partly covered, with the days that lack.
- A quarter, a half-year or a year: the control runs once in it, so proof that lies inside it is enough. Proof that
  crosses into another one does not say which of them it ran in, and covers only the days it has.

Several implementations of one control are counted one by one, as each can have its own gap:
- A test that names an implementation is proof for that one only; a test that names none is proof for all.
- Evidence is linked to the control and cannot say which implementation it is about, so it is proof for all. A gap in
  one can therefore be hidden by evidence from another; tests that name the implementation avoid that.
- Only those that are IMPLEMENTED now. When a retired one stopped is not recorded, so it is left out.
"""

import datetime as dt
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from .models import Assessment, Control, ControlTest, Evidence, Implementation

Span = Tuple[dt.date, dt.date]                   # the first and the last day, both included
MONTHS = {"DAILY": 1, "WEEKLY": 1, "MONTHLY": 1, "QUARTERLY": 3, "HALF_YEARLY": 6, "YEARLY": 12}     # in one period
DAY = dt.timedelta(days=1)


def finished(frequency: Optional[str], since: dt.date, on: dt.date) -> Iterator[Tuple[str, Span]]:
    """The name and the days of each period from the one `since` is in to the last that ended before `on`."""
    length = MONTHS.get(frequency or "")
    if length is None:
        return
    n = (since.year * 12 + since.month - 1) // length
    while (end := _first_day((n + 1) * length) - DAY) < on:
        start = _first_day(n * length)
        name = {1: f"{start:%Y-%m}", 3: f"{start.year}-Q{n % 4 + 1}", 6: f"{start.year}-H{n % 2 + 1}",
                12: str(start.year)}[length]
        yield name, (start, end)
        n += 1


def _first_day(months: int) -> dt.date:
    return dt.date(months // 12, months % 12 + 1, 1)


def uncovered(days: Span, proof: Iterable[Span]) -> List[Span]:
    """The parts of `days` that no proof covers."""
    out, at = [], days[0]
    for start, end in sorted(proof):
        if end < at or start > days[1]:
            continue
        if start > at:
            out.append((at, start - DAY))
        if end >= days[1]:
            return out
        at = end + DAY
    return [*out, (at, days[1])]


def _spans(rows: Iterable[Any]) -> List[Span]:
    return [(x.period_start, x.period_end) for x in rows
            if x.period_start and x.period_end and x.period_start <= x.period_end]


def missing(control: Control, implementations: Iterable[Implementation], tests: Iterable[ControlTest],
            evidence: Iterable[Evidence], on: dt.date) -> List[Dict[str, Any]]:
    """The finished periods without proof, or with proof for a part, per implementation and oldest first. `start` is
    the first day that counts, and `lacks` the days without proof."""
    if control.state != "ACTIVE" or control.frequency not in MONTHS:
        return []
    documents = _spans(e for e in evidence if control.id in (e.control_ids or []) and e.state != "INSUFFICIENT")
    ran = [t for t in tests if t.control_id == control.id and t.dimension == "OPERATING_EFFECTIVENESS"
           and t.result != "NOT_PERFORMED"]
    out: List[Dict[str, Any]] = []
    for i in sorted(counted(implementations), key=lambda i: (i.scope, i.id)):
        since = i.implemented_on
        assert since is not None                 # counted() leaves the others out
        proof = documents + _spans(t for t in ran if t.implementation_id in (None, i.id))
        out += [{"implementation_id": i.id, "scope": i.scope, **x}
                for x in lacking(control.frequency, since, on, proof)]
    return out


def proven_until(control: Control, implementations: Iterable[Implementation], tests: Iterable[ControlTest],
                 evidence: Iterable[Evidence], on: dt.date) -> Optional[dt.date]:
    """The last day there is proof for that the control ran, `on` at the latest. The same proof as for the periods, and
    also a test without a period, by the day it was made. With several places it is that of the one whose proof is
    oldest; a place without any is left out, as `missing` and `not_assessed_in` name it. None without proof."""
    documents = [e.period_end for e in evidence if control.id in (e.control_ids or []) and e.state != "INSUFFICIENT"
                 and e.period_end]
    ran = [t for t in tests if t.control_id == control.id and t.dimension == "OPERATING_EFFECTIVENESS"
           and t.result != "NOT_PERFORMED"]
    places: List[Optional[str]] = [i.id for i in implementations if i.state != "RETIRED"] or [None]
    last = [max(days) for p in places if (days := [d for d in documents if d] + [
        t.period_end or t.performed_on for t in ran if p is None or t.implementation_id in (None, p)])]
    return min(min(last), on) if last else None


def lacking(frequency: str, since: dt.date, on: dt.date, proof: Iterable[Span]) -> List[Dict[str, Any]]:
    """The periods that ended before `on` and that the proof does not cover, or covers in part."""
    out, proof = [], list(proof)
    for name, (first, last) in finished(frequency, since, on):
        days = (max(first, since), last)
        touching = [p for p in proof if p[1] >= days[0] and p[0] <= last]
        if MONTHS[frequency] > 1 and any(first <= p[0] and p[1] <= last for p in touching):
            continue
        lacks = uncovered(days, touching)
        if lacks:
            out.append({"period": name, "start": days[0], "end": last, "partly": bool(touching),
                        "lacks": [{"start": a, "end": b} for a, b in lacks]})
    return out


def weak_basis(control: Control, a: Assessment, tests: Dict[str, ControlTest],
               evidence: Dict[str, Evidence]) -> List[str]:
    """Why what a conclusion rests on may not carry it. Only for one that the control works, or works in part: it is
    said, and the conclusion stays the assessor's."""
    if a.dimension != "OPERATING_EFFECTIVENESS" or a.conclusion not in ("EFFECTIVE", "PARTIALLY_EFFECTIVE"):
        return []
    rests = [tests[i] for i in a.test_ids or [] if i in tests]
    papers = [evidence[i] for i in a.evidence_ids or [] if i in evidence]
    spans = _spans([*rests, *papers])
    out = []
    if a.conclusion == "EFFECTIVE" and any(t.result == "FAILED" for t in rests):
        out.append("FAILED_TEST")
    if any(e.state == "INSUFFICIENT" for e in papers):
        out.append("EVIDENCE_INSUFFICIENT")
    if any(e.state == "REGISTERED" for e in papers):
        out.append("EVIDENCE_NOT_REVIEWED")
    if any(e.expires and e.expires < a.assessed_on for e in papers):
        out.append("EVIDENCE_EXPIRED")
    if any(control.id not in (e.control_ids or []) for e in papers):
        out.append("EVIDENCE_NOT_LINKED")
    if not spans:
        out.append("NO_PERIOD")
    elif a.period_start and a.period_end:
        if control.frequency in MONTHS:
            lacks: Sequence[Any] = lacking(control.frequency or "", a.period_start, a.period_end + DAY, spans)
        else:
            lacks = [x for x in uncovered((a.period_start, a.period_end), spans) if x[0] <= x[1]]
        if lacks:
            out.append("PERIOD_NOT_COVERED")
    return out


def counted(implementations: Iterable[Implementation]) -> List[Implementation]:
    return [i for i in implementations if i.state == "IMPLEMENTED" and i.implemented_on]

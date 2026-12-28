"""
Policies and the exceptions from them.

- The text of a policy is kept where the organisation keeps such documents. Each version here says where that copy is
  and what it requires. A version is in force once someone else than its author has approved it, from the day the
  approval says, until a later version takes over.
- An exception says what is departed from, where, why and until when. It counts once someone else than the one who
  asked has approved it, and it lapses by itself on its last day. More time is a new exception that renews it.
- Neither changes a conclusion: an objective is not met, and a control not effective, because of an exception.
"""

import datetime as dt
from typing import Any, Dict, Iterable, List, Optional, Sequence

from coremesh.errors import ConflictError, NotFoundError, ValidationError
from coremesh.values import date_of, one_of
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .models import ExceptionDecision, Policy, PolicyDecision, PolicyException, PolicyVersion

CURRENT = ("REQUESTED", "APPROVED", "IN_FORCE")      # an exception that is asked for, or that counts now or later


def _today() -> dt.date:
    return dt.date.today()


LATE = 31                                      # days


def _past(value: Any, name: str) -> dt.date:
    """The day something was decided: today, or the earlier day it was, when it is recorded afterwards."""
    on = date_of(value, name) or _today()
    if on > _today():
        raise ValidationError("It cannot have been decided or asked for in the future.")
    return on


def _afterwards(on: dt.date, comment: Any) -> None:
    """A decision from long ago is recorded with a word on why it was not before."""
    if (_today() - on).days > LATE and not _text(comment):
        raise ValidationError(f"It was decided more than {LATE} days ago: say in the comment why it is recorded now.")


def _text(value: Any) -> str:
    return str(value or "").strip()


def _same(a: Optional[str], b: Optional[str]) -> bool:
    return _text(a) != "" and " ".join(_text(a).split()).casefold() == " ".join(_text(b).split()).casefold()


class Policies:
    """The part of AssuranceMesh (service.py) that is about policies."""

    # what the rest of the service gives
    read: Any
    write: Any
    get: Any
    _new: Any
    _apply: Any
    _control: Any
    _objective: Any
    _references: Any
    _account: Any
    _logins: Any

    POLICY_FIELDS = ("title", "owner", "provisions", "objective_ids", "control_ids", "state", "notes")

    def _policy(self, s: Session, key_or_id: str) -> Policy:
        found = s.get(Policy, key_or_id) or s.scalar(select(Policy).where(Policy.key == key_or_id))
        if found is None:
            raise NotFoundError(f"Policy {key_or_id!r} not found.")
        return found

    def _exception(self, s: Session, key_or_id: str) -> PolicyException:
        found = (s.get(PolicyException, key_or_id)
                 or s.scalar(select(PolicyException).where(PolicyException.key == key_or_id)))
        if found is None:
            raise NotFoundError(f"Exception {key_or_id!r} not found.")
        return found

    # -- policies and their versions -------------------------------------------------------------------------

    def create_policy(self, key: str, title: str, owner: str, requires: str, reference: str, written_by: str,
                      **fields: Any) -> Policy:
        """A policy with its first version, which waits for approval."""
        with self.write() as s:
            p = Policy(key=_text(key), title=_text(title), owner=_text(owner))
            self._apply(p, fields, self.POLICY_FIELDS)
            self._check_policy(s, p)
            self._new(s, p)
            self._policy_version(s, p, 1, requires, reference, written_by, None)
            return p

    def update_policy(self, policy: str, reason: Optional[str] = None, **fields: Any) -> Policy:
        """Who answers for it and what it is linked to. What it requires: revise_policy."""
        with self.write(reason) as s:
            p = self._policy(s, policy)
            state = p.state
            self._apply(p, fields, self.POLICY_FIELDS)
            self._check_policy(s, p)
            if p.state != state and not _text(reason):
                raise ValidationError("Say why the policy is retired or taken up again.")
            return p

    def _check_policy(self, s: Session, p: Policy) -> None:
        p.title, p.owner = _text(p.title), _text(p.owner)
        if not p.key or not p.title:
            raise ValidationError("A policy needs a key and a title.")
        if not p.owner:
            raise ValidationError("A policy needs an owner: who answers for it?")
        one_of(p.state, models.CONTROL_STATES, "The state")
        p.provisions = self._references(p.provisions)
        p.objective_ids = list(dict.fromkeys(self._objective(s, o).id for o in p.objective_ids or []))
        p.control_ids = list(dict.fromkeys(self._control(s, c).id for c in p.control_ids or []))

    def _policy_version(self, s: Session, p: Policy, number: int, requires: str, reference: str, written_by: str,
                        reason: Optional[str]) -> PolicyVersion:
        if not _text(requires) or not _text(reference):
            raise ValidationError("Say what the policy requires, and where its text is kept.")
        if not _text(written_by):
            raise ValidationError("Say who wrote this version: someone else must approve it.")
        return self._new(s, PolicyVersion(
            policy_id=p.id, number=number, requires=_text(requires), reference=_text(reference),
            written_by=_text(written_by), written_account=self._account(), change_reason=reason))

    def revise_policy(self, policy: str, reason: str, written_by: str, requires: Optional[str] = None,
                      reference: Optional[str] = None) -> PolicyVersion:
        """A new version, which waits for approval. The one in force stays in force until then."""
        if not _text(reason):
            raise ValidationError("Say why the policy changed.")
        with self.write(reason) as s:
            p = self._policy(s, policy)
            if p.state != "ACTIVE":
                raise ConflictError("The policy is retired; take it up again to change it.")
            last = self._policy_versions(s, p.id)[-1]
            return self._policy_version(s, p, last.number + 1, last.requires if requires is None else requires,
                                        last.reference if reference is None else reference, written_by, _text(reason))

    @staticmethod
    def _policy_versions(s: Session, policy_id: str) -> List[PolicyVersion]:
        return list(s.scalars(select(PolicyVersion).where(PolicyVersion.policy_id == policy_id)
                              .order_by(PolicyVersion.number)))

    @staticmethod
    def _policy_decisions(s: Session, versions: Sequence[PolicyVersion]) -> Dict[str, List[PolicyDecision]]:
        out: Dict[str, List[PolicyDecision]] = {v.id: [] for v in versions}
        for d in s.scalars(select(PolicyDecision).where(PolicyDecision.version_id.in_(list(out)))
                           .order_by(PolicyDecision.created_at, PolicyDecision.id)):
            out[d.version_id].append(d)
        return out

    def decide_policy(self, policy: str, version: int, decision: str, decided_by: str, *, review_by: Any = None,
                      in_force_from: Any = None, comment: Optional[str] = None,
                      decided_on: Any = None) -> PolicyDecision:
        """APPROVED or SENT_BACK for the newest version, or CONFIRMED: the version in force was reviewed and still
        holds. An approval and a confirmation say when it is to be reviewed next. `decided_on`: when it is recorded
        afterwards. Then the comment says why, if it is more than a month ago."""
        with self.write() as s:
            p = self._policy(s, policy)
            one_of(decision, models.POLICY_DECISIONS, "The decision")
            who, on = _text(decided_by), _past(decided_on, "decided_on")
            if not who:
                raise ValidationError("Say who decides.")
            if p.state != "ACTIVE":
                raise ConflictError("The policy is retired; take it up again to change it.")
            versions = self._policy_versions(s, p.id)
            decided = self._policy_decisions(s, versions)
            v = next((x for x in versions if x.number == version), None)
            if v is None:
                raise NotFoundError(f"The policy has no version {version}.")
            if decision == "CONFIRMED":
                current = self._in_force(versions, decided, on)
                if current is None or current.id != v.id:
                    raise ConflictError("Only the version in force can be confirmed.")
            else:
                if v.id != versions[-1].id:
                    raise ConflictError(f"There is a newer version {versions[-1].number}. Read that one first.")
                if decided[v.id]:
                    raise ConflictError("The version is already decided on; a change is a new version.")
            if decision == "SENT_BACK":
                if not _text(comment):
                    raise ValidationError("Say why it is sent back.")
                review, start = None, None
            else:
                review = date_of(review_by, "review_by")
                if review is None or review <= on:
                    raise ValidationError("Say when the policy is to be reviewed next, a day after the decision.")
                start = (date_of(in_force_from, "in_force_from") or on) if decision == "APPROVED" else None
                if start is not None and start < on:
                    raise ValidationError("A policy cannot be in force before it is approved.")
                if start is not None and review <= start:
                    raise ValidationError("The next review must be after the policy comes into force.")
            if decision == "APPROVED" and self._same_person(who, v.written_by, v.written_account):
                raise ValidationError("Nobody approves their own work: someone else than the author must.")
            _afterwards(on, comment)
            return self._new(s, PolicyDecision(
                version_id=v.id, decision=decision, decided_by=who, decided_on=on, in_force_from=start,
                review_by=review, comment=_text(comment) or None))

    def _same_person(self, who: str, name: str, account: Optional[str]) -> bool:
        """Whether it is the same person: by name, or with a login by account, whatever name is typed."""
        return _same(who, name) or (account is not None and account == self._account())

    @staticmethod
    def _approval(decisions: Iterable[PolicyDecision]) -> Optional[PolicyDecision]:
        return next((d for d in decisions if d.decision == "APPROVED"), None)

    def _in_force(self, versions: Sequence[PolicyVersion], decided: Dict[str, List[PolicyDecision]],
                  on: dt.date) -> Optional[PolicyVersion]:
        """The newest approved version whose day has come."""
        for v in reversed(versions):
            a = self._approval(decided[v.id])
            if a is not None and a.in_force_from is not None and a.in_force_from <= on:
                return v
        return None

    def _version_state(self, v: PolicyVersion, versions: Sequence[PolicyVersion],
                       decided: Dict[str, List[PolicyDecision]], on: dt.date) -> str:
        current = self._in_force(versions, decided, on)
        if current is not None and v.id == current.id:
            return "IN_FORCE"
        if current is not None and v.number < current.number:
            return "SUPERSEDED" if self._approval(decided[v.id]) else "NOT_APPROVED"
        if self._approval(decided[v.id]):
            return "APPROVED"
        if decided[v.id]:
            return "SENT_BACK"
        return "WAITING" if v.id == versions[-1].id else "NOT_APPROVED"

    def policy_status(self, policy: str, on: Optional[dt.date] = None) -> Dict[str, Any]:
        """The version in force, whether a newer one waits, when it is to be reviewed, and the exceptions that count."""
        on = on or _today()
        with self.read() as s:
            p = self._policy(s, policy)
            versions = self._policy_versions(s, p.id)
            decided = self._policy_decisions(s, versions)
            current = self._in_force(versions, decided, on) if p.state == "ACTIVE" else None
            last = versions[-1]
            review = next((d.review_by for d in reversed(decided[current.id] if current else []) if d.review_by), None)
            return {
                "policy": {"app": "assurancemesh", "type": "policy", "id": p.id, "label": f"{p.key} {p.title}"},
                "key": p.key, "title": p.title, "owner": p.owner, "state": p.state, "provisions": p.provisions or [],
                "objective_ids": p.objective_ids or [], "control_ids": p.control_ids or [],
                "in_force": current.number if current else None,
                "requires": current.requires if current else None,
                "reference": current.reference if current else None,
                "newest": last.number, "newest_state": self._version_state(last, versions, decided, on),
                "review_by": review, "review_overdue": bool(review and review < on),
                "exceptions": [x for x in self.exceptions(policy=p.id, on=on) if x["state"] in CURRENT],
                "as_of": on}

    def policies(self, search: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.read() as s:
            found = list(s.scalars(select(Policy).order_by(Policy.key)))
        return [self.policy_status(p.id) for p in found
                if not search or search.casefold() in f"{p.key} {p.title} {p.owner}".casefold()]

    def policy(self, policy: str) -> Dict[str, Any]:
        """A policy with every version and decision, oldest first, all its exceptions, and its status."""
        on = _today()
        with self.read() as s:
            p = self._policy(s, policy)
            versions = self._policy_versions(s, p.id)
            decided = self._policy_decisions(s, versions)
            wrote, said = self._logins(s, "PolicyVersion"), self._logins(s, "PolicyDecision")
            return {"policy": p, "same_login": [d.id for v in versions for d in decided[v.id]
                                                if d.decision == "APPROVED" and wrote.get(v.id) == said.get(d.id)],
                    "versions": [{"version": v, "state": self._version_state(v, versions, decided, on),
                                               "decisions": decided[v.id]} for v in versions],
                    "exceptions": self.exceptions(policy=p.id), "status": self.policy_status(p.id)}

    # -- exceptions ------------------------------------------------------------------------------------------

    def request_exception(self, policy: str, key: str, what: str, scope: str, reason: str, until: Any,
                          requested_by: str, *, starts: Any = None, measures: Optional[str] = None,
                          risk: Optional[str] = None, control_ids: Sequence[str] = (),
                          renews: Optional[str] = None, requested_on: Any = None) -> PolicyException:
        """Asks to depart from the version in force, until a day. It counts once someone else has approved it."""
        on = _past(requested_on, "requested_on")
        with self.write() as s:
            p = self._policy(s, policy)
            versions = self._policy_versions(s, p.id)
            v = self._in_force(versions, self._policy_decisions(s, versions), on) if p.state == "ACTIVE" else None
            if v is None:
                raise ConflictError("The policy is not in force, so there is nothing to be excepted from.")
            for value, missing in ((key, "An exception needs a key."), (what, "Say what is departed from."),
                                   (scope, "Say where the exception applies."), (reason, "Say why it is needed."),
                                   (requested_by, "Say who asks for it: someone else must approve it.")):
                if not _text(value):
                    raise ValidationError(missing)
            first, last = date_of(starts, "starts") or on, date_of(until, "until")
            if last is None:
                raise ValidationError("An exception needs a last day.")
            if last < on or last < first:
                raise ValidationError("The last day cannot be before the first, nor before the day it was asked for.")
            earlier = self._exception(s, renews) if renews else None
            if earlier is not None and earlier.policy_id != p.id:
                raise ValidationError("An exception can only renew one from the same policy.")
            return self._new(s, PolicyException(
                key=_text(key), policy_id=p.id, version_id=v.id, what=_text(what), scope=_text(scope),
                reason=_text(reason), measures=_text(measures) or None, risk=_text(risk) or None, starts=first,
                until=last, requested_by=_text(requested_by), requested_on=on, requested_account=self._account(),
                control_ids=list(dict.fromkeys(self._control(s, c).id for c in control_ids)),
                renews_id=earlier.id if earlier else None))

    def decide_exception(self, exception: str, decision: str, decided_by: str,
                         comment: Optional[str] = None, decided_on: Any = None) -> ExceptionDecision:
        """APPROVED or REJECTED while it is asked for, or ENDED: it is not needed any more, and the comment says how
        that came about."""
        on = _past(decided_on, "decided_on")
        with self.write() as s:
            x = self._exception(s, exception)
            one_of(decision, models.EXCEPTION_DECISIONS, "The decision")
            who = _text(decided_by)
            if not who:
                raise ValidationError("Say who decides.")
            decisions = self._exception_decisions(s).get(x.id, [])
            if on < max([x.requested_on, *(d.decided_on for d in decisions)]):
                raise ValidationError("It cannot be decided before it was asked for, nor before the last decision.")
            state = exception_state(x, decisions, on)
            if decision != "APPROVED" and not _text(comment):
                raise ValidationError("Say why.")
            if decision == "ENDED":
                if state in ("REJECTED", "ENDED"):
                    raise ConflictError("The exception is already rejected or ended.")
            elif decisions:
                raise ConflictError("The exception is already decided on. More time is a new exception that renews it.")
            elif state == "EXPIRED":
                raise ConflictError("The last day has passed: ask for a new exception.")
            if decision == "APPROVED" and self._same_person(who, x.requested_by, x.requested_account):
                raise ValidationError("Nobody approves their own work: someone else than the one who asked must.")
            _afterwards(on, comment)
            return self._new(s, ExceptionDecision(
                exception_id=x.id, decision=decision, decided_by=who, decided_on=on, comment=_text(comment) or None))

    @staticmethod
    def _exception_decisions(s: Session) -> Dict[str, List[ExceptionDecision]]:
        out: Dict[str, List[ExceptionDecision]] = {}
        for d in s.scalars(select(ExceptionDecision).order_by(ExceptionDecision.created_at, ExceptionDecision.id)):
            out.setdefault(d.exception_id, []).append(d)
        return out

    def exceptions(self, policy: Optional[str] = None, control: Optional[str] = None,
                   on: Optional[dt.date] = None) -> List[Dict[str, Any]]:
        """The exceptions with their state on the day, their decisions, and which one took over."""
        on = on or _today()
        with self.read() as s:
            wanted = self._policy(s, policy).id if policy else None
            about = self._control(s, control).id if control else None
            decisions = self._exception_decisions(s)
            of = {p.id: p for p in s.scalars(select(Policy))}
            every = list(s.scalars(select(PolicyException).order_by(PolicyException.key)))
            states = {x.id: exception_state(x, decisions.get(x.id, []), on) for x in every}
            renewed = {x.renews_id: x.key for x in every if x.renews_id and states[x.id] != "REJECTED"}
            numbers = {v.id: v.number for v in s.scalars(select(PolicyVersion))}
            current = {}
            for p in of.values():
                versions = self._policy_versions(s, p.id)
                current[p.id] = self._in_force(versions, self._policy_decisions(s, versions), on)
            asked, said = self._logins(s, "PolicyException"), self._logins(s, "ExceptionDecision")
            out: List[Dict[str, Any]] = []
            for x in every:
                if wanted not in (None, x.policy_id) or (about is not None and about not in (x.control_ids or [])):
                    continue
                v = current[x.policy_id]
                out.append({"exception": x, "key": x.key, "state": states[x.id],
                            "policy": {"id": x.policy_id, "key": of[x.policy_id].key, "title": of[x.policy_id].title},
                            "decisions": decisions.get(x.id, []), "renewed_by": renewed.get(x.id),
                            "version": numbers[x.version_id],
                            "same_login": [d.id for d in decisions.get(x.id, []) if d.decision == "APPROVED"
                                           and asked.get(x.id) == said.get(d.id)],
                            "on_current_version": v is not None and v.id == x.version_id})
            return out

    # -- what needs attention --------------------------------------------------------------------------------

    def policy_attention(self, within_days: int, on: Optional[dt.date] = None) -> Dict[str, Any]:
        on = on or _today()
        soon = on + dt.timedelta(days=within_days)
        active = [p for p in self.policies() if p["state"] == "ACTIVE"]
        exceptions = self.exceptions(on=on)

        def policy(p: Dict[str, Any]) -> Dict[str, Any]:
            return {"id": p["policy"]["id"], "key": p["key"], "title": p["title"], "review_by": p["review_by"]}

        def exception(x: Dict[str, Any]) -> Dict[str, Any]:
            return {"id": x["exception"].id, "key": x["key"], "title": x["exception"].what,
                    "until": x["exception"].until}
        return {
            "policies": len(active),
            "policies_to_approve": [policy(p) for p in active if p["newest_state"] == "WAITING"],
            "policies_not_in_force": [policy(p) for p in active
                                      if p["in_force"] is None and p["newest_state"] == "SENT_BACK"],
            "policies_review_overdue": [policy(p) for p in active if p["review_overdue"]],
            "policies_review_soon": [policy(p) for p in active if p["review_by"] and on <= p["review_by"] <= soon],
            "exceptions": sum(1 for x in exceptions if x["state"] == "IN_FORCE"),
            "exceptions_to_approve": [exception(x) for x in exceptions if x["state"] == "REQUESTED"],
            "exceptions_soon": [exception(x) for x in exceptions if x["state"] == "IN_FORCE"
                                and x["exception"].until <= soon and not x["renewed_by"]],
            # the day has passed: is the policy followed now, or is more time needed?
            "exceptions_expired": [exception(x) for x in exceptions if x["state"] == "EXPIRED" and not x["renewed_by"]],
            "exceptions_on_an_older_version": [exception(x) for x in exceptions if not x["on_current_version"]
                                               and x["state"] in ("APPROVED", "IN_FORCE")]}


def exception_state(x: PolicyException, decisions: Sequence[ExceptionDecision], on: dt.date) -> str:
    """REQUESTED, APPROVED (its first day is to come), IN_FORCE, EXPIRED, REJECTED or ENDED."""
    last = decisions[-1].decision if decisions else None
    if last in ("REJECTED", "ENDED"):
        return str(last)
    if x.until < on:
        return "EXPIRED"
    if last is None:
        return "REQUESTED"
    return "IN_FORCE" if x.starts <= on else "APPROVED"

"""LLM spend tracking and monthly budgets (L5).

Every chat records a ``UsageRecord`` (user, workspace, model, tokens, cost).
Before a chat starts, the caller's month-to-date spend is compared with:

- the user's limit (``users.monthly_budget_usd``, else
  ``NEXUSRAG_DEFAULT_USER_MONTHLY_BUDGET_USD``; 0 or empty = unlimited), and
- the workspace's limit (``knowledge_bases.monthly_budget_usd``).

From ``NEXUSRAG_BUDGET_NOTICE_RATIO`` of a limit the chat shows a notice, from
``NEXUSRAG_BUDGET_WARN_RATIO`` a warning; at 100% it is refused with 402 before
any tokens are spent, unless the budget is set to warn only
(``NEXUSRAG_BUDGET_ACTION`` for users, ``knowledge_bases.budget_action`` for
workspaces). Work on a local model is never refused: it costs nothing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.config import settings


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.utcnow()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_end(now: datetime | None = None) -> datetime:
    """Start of the next month: when monthly budgets reset."""
    start = month_start(now)
    return start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)


async def spend(db: AsyncSession, *, user_id: int | None = None, workspace_id: int | None = None,
                since: datetime | None = None) -> float:
    from app.models.auth import UsageRecord

    q = select(func.coalesce(func.sum(UsageRecord.cost_usd), 0.0)).where(UsageRecord.ts >= (since or month_start()))
    if user_id is not None:
        q = q.where(UsageRecord.user_id == user_id)
    if workspace_id is not None:
        q = q.where(UsageRecord.workspace_id == workspace_id)
    return float((await db.execute(q)).scalar() or 0.0)


async def unpriced_requests(db: AsyncSession, *, user_id: int | None = None, workspace_id: int | None = None,
                            since: datetime | None = None) -> int:
    """Usage records this month with tokens no price covers (their cost is
    missing from the spend)."""
    from app.models.auth import UsageRecord

    q = select(func.count(UsageRecord.id)).where(UsageRecord.ts >= (since or month_start()),
                                                 UsageRecord.billing.in_(("unpriced", "mixed")))
    if user_id is not None:
        q = q.where(UsageRecord.user_id == user_id)
    if workspace_id is not None:
        q = q.where(UsageRecord.workspace_id == workspace_id)
    return int((await db.execute(q)).scalar() or 0)


def level(ratio: float) -> str | None:
    """notice / warn / exceeded, from the share of a budget used."""
    if ratio >= 1.0:
        return "exceeded"
    if ratio >= settings.NEXUSRAG_BUDGET_WARN_RATIO:
        return "warn"
    if ratio >= settings.NEXUSRAG_BUDGET_NOTICE_RATIO:
        return "notice"
    return None


def forecast(spent: float, limit: float, now: datetime | None = None) -> datetime | None:
    """When the budget runs out at the month's spending rate so far; None
    before a day has passed, when nothing was spent, when it is already used
    up, or when the month ends first."""
    now = now or datetime.utcnow()
    elapsed = (now - month_start(now)).total_seconds()
    if elapsed < 86_400 or spent <= 0 or spent >= limit:
        return None
    at = now + timedelta(seconds=(limit - spent) / (spent / elapsed))
    return at if at < month_end(now) else None


def _action(value: str | None) -> str:
    return "warn" if (value or "").lower() == "warn" else "block"


@dataclass
class BudgetStatus:
    # {scope, spent_usd, limit_usd, ratio, level, action, forecast_at}
    limits: list[dict] = field(default_factory=list)
    # The chat model's billing kind: budgets never block a local model.
    billing: str | None = None

    @property
    def exceeded(self) -> list[dict]:
        """Used-up budgets that refuse the request."""
        if self.billing == "local":
            return []
        return [x for x in self.limits if x["ratio"] >= 1.0 and x["action"] == "block"]

    @property
    def warnings(self) -> list[dict]:
        """Budgets past the warning share that do not refuse (a used-up
        budget set to warn included)."""
        blocking = self.exceeded
        return [x for x in self.limits if x["ratio"] >= settings.NEXUSRAG_BUDGET_WARN_RATIO and x not in blocking]

    def message(self) -> str:
        parts = [f"{x['scope']} budget {x['spent_usd']:.2f}/{x['limit_usd']:.2f} USD" for x in self.limits
                 if x["ratio"] >= settings.NEXUSRAG_BUDGET_WARN_RATIO]
        return "; ".join(parts)


def _limit(scope: str, spent: float, limit: float, action: str, now: datetime) -> dict:
    ratio = spent / limit
    at = forecast(spent, limit, now)
    return {"scope": scope, "spent_usd": round(spent, 4), "limit_usd": limit, "ratio": ratio,
            "level": level(ratio), "action": action, "forecast_at": at.isoformat() + "Z" if at else None}


async def budget_status(db: AsyncSession, principal: Principal, kb, *, research: bool = False,
                        model: str | None = None) -> BudgetStatus:
    """The caller's month-to-date budgets for work in ``kb``. ``research``:
    the work runs on Claude whatever the workspace's chat model is.
    ``model``: the one picked for the chat, when it is not the workspace's."""
    from app.models.auth import User
    from app.services.llm import pricing

    now = datetime.utcnow()
    out = BudgetStatus(billing=pricing.PAID if research else pricing.classify(*pricing.workspace_model(kb, model))[0])
    if principal.is_user:
        user = await db.get(User, principal.user_id)
        limit = user.monthly_budget_usd if user and user.monthly_budget_usd is not None \
            else settings.NEXUSRAG_DEFAULT_USER_MONTHLY_BUDGET_USD
        if limit and limit > 0:
            spent = await spend(db, user_id=principal.user_id)
            out.limits.append(_limit("user", spent, limit, _action(settings.NEXUSRAG_BUDGET_ACTION), now))
    if kb is not None and kb.monthly_budget_usd:
        spent = await spend(db, workspace_id=kb.id)
        out.limits.append(_limit("workspace", spent, kb.monthly_budget_usd,
                                 _action(getattr(kb, "budget_action", None)), now))
    return out


async def enforce_budget(db: AsyncSession, principal: Principal, kb, *, research: bool = False,
                         model: str | None = None) -> BudgetStatus:
    """Raise 402 when a monthly limit set to block is used up (never for a
    local model); otherwise the status (with any warnings) for the response."""
    st = await budget_status(db, principal, kb, research=research, model=model)
    if st.exceeded:
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED,
                            f"Monthly budget reached ({st.message()}); ask an administrator to raise it")
    return st


async def record_usage(db: AsyncSession, principal: Principal | None, workspace_id: int | None, kind: str,
                       usage: dict | None, *, note: str | None = None, user_id: int | None = None) -> None:
    """Store one unit of work's usage (a ``usage_to_dict`` summary). Its
    ``billing`` kind is kept; ``cost_usd`` is 0 when nothing in it has a price
    (``billing`` then says why). ``user_id`` is used when there is no
    principal (background work such as ingestion)."""
    from app.models.auth import UsageRecord

    if not usage:
        return
    db.add(UsageRecord(
        user_id=principal.user_id if principal is not None else user_id, workspace_id=workspace_id, kind=kind,
        model=usage.get("model"),
        input_tokens=int(usage.get("input_tokens") or 0), output_tokens=int(usage.get("output_tokens") or 0),
        cache_read_tokens=int(usage.get("cache_read_tokens") or 0),
        cache_write_tokens=int(usage.get("cache_write_tokens") or 0),
        cost_usd=float(usage.get("estimated_cost_usd") or 0.0),
        billing=usage.get("billing"), note=note,
    ))
    await db.commit()
    if float(usage.get("estimated_cost_usd") or 0.0) > 0:
        from app.services import notify_events
        await notify_events.budget_spent(db, principal.user_id if principal is not None else user_id, workspace_id)


async def usage_report(db: AsyncSession, *, user_id: int | None = None, workspace_id: int | None = None,
                       since: datetime | None = None) -> dict:
    """Month-to-date totals grouped by model (and by user for a workspace)."""
    from app.models.auth import UsageRecord, User

    since = since or month_start()
    base = [UsageRecord.ts >= since]
    if user_id is not None:
        base.append(UsageRecord.user_id == user_id)
    if workspace_id is not None:
        base.append(UsageRecord.workspace_id == workspace_id)
    # Input counts every token the model read, cached or not, as the answer's usage line does:
    # with prompt caching most of a long prompt is read from the cache, not sent as new input.
    tokens_in = (func.coalesce(UsageRecord.input_tokens, 0) + func.coalesce(UsageRecord.cache_read_tokens, 0)
                 + func.coalesce(UsageRecord.cache_write_tokens, 0))
    cols = (func.count(UsageRecord.id), func.coalesce(func.sum(UsageRecord.cost_usd), 0.0),
            func.coalesce(func.sum(tokens_in), 0), func.coalesce(func.sum(UsageRecord.output_tokens), 0))
    from app.services.llm import pricing

    def billing_of(model: str | None, billing: str | None, cost: float, tokens: int) -> str | None:
        if not tokens and not cost:
            return None  # nothing was used (a refused or failed call): nothing to price
        if billing:
            return billing
        # recorded before the billing kind was: a cost means paid, else the price table says
        return pricing.PAID if cost > 0 else (pricing.classify(None, model)[0] if model else None)

    merged: dict[tuple, dict] = {}
    for m, b, n, c, i, o in await db.execute(select(UsageRecord.model, UsageRecord.billing, *cols).where(*base)
                                             .group_by(UsageRecord.model, UsageRecord.billing)):
        kind = billing_of(m, b, float(c), int(i) + int(o))
        row = merged.setdefault((m or "unknown", kind), {
            "model": m or "unknown", "billing": kind, "requests": 0, "cost_usd": 0.0,
            "input_tokens": 0, "output_tokens": 0})
        row["requests"] += n
        row["cost_usd"] += float(c)
        row["input_tokens"] += int(i)
        row["output_tokens"] += int(o)
    # One row per model and kind, the costliest first.
    by_model = sorted(({**r, "cost_usd": round(r["cost_usd"], 4)} for r in merged.values()),
                      key=lambda r: (-r["cost_usd"], -r["requests"], r["model"]))
    by_kind: dict[str, dict] = {}
    for k, n, c, i, o in await db.execute(select(UsageRecord.kind, *cols).where(*base).group_by(UsageRecord.kind)):
        by_kind[k] = {"requests": n, "cost_usd": round(float(c), 4), "input_tokens": int(i), "output_tokens": int(o)}
    report = {"since": since.isoformat() + "Z", "total_cost_usd": round(sum(x["cost_usd"] for x in by_model), 4),
              "requests": sum(x["requests"] for x in by_model), "by_model": by_model, "by_kind": by_kind,
              # Requests whose tokens have no price: their cost is not in the total.
              "unpriced_requests": sum(x["requests"] for x in by_model if x["billing"] in ("unpriced", "mixed"))}
    if workspace_id is not None and user_id is None:
        rows = await db.execute(
            select(UsageRecord.user_id, User.email, *cols).outerjoin(User, User.id == UsageRecord.user_id)
            .where(*base).group_by(UsageRecord.user_id, User.email))
        report["by_user"] = [{"user_id": u, "email": e or ("local" if u is None else f"user-{u}"),
                              "requests": n, "cost_usd": round(float(c), 4)} for u, e, n, c, _, _ in rows]
    return report

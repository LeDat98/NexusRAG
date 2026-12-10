"""LLM spend tracking and monthly budgets (L5).

Every chat records a ``UsageRecord`` (user, workspace, model, tokens, cost).
Before a chat starts, the caller's month-to-date spend is compared with:

- the user's limit (``users.monthly_budget_usd``, else
  ``NEXUSRAG_DEFAULT_USER_MONTHLY_BUDGET_USD``; 0 or empty = unlimited), and
- the workspace's limit (``knowledge_bases.monthly_budget_usd``).

At ``NEXUSRAG_BUDGET_WARN_RATIO`` of a limit the chat carries a warning; at
100% it is refused with 402 before any tokens are spent.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.config import settings


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.utcnow()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def spend(db: AsyncSession, *, user_id: int | None = None, workspace_id: int | None = None,
                since: datetime | None = None) -> float:
    from app.models.auth import UsageRecord

    q = select(func.coalesce(func.sum(UsageRecord.cost_usd), 0.0)).where(UsageRecord.ts >= (since or month_start()))
    if user_id is not None:
        q = q.where(UsageRecord.user_id == user_id)
    if workspace_id is not None:
        q = q.where(UsageRecord.workspace_id == workspace_id)
    return float((await db.execute(q)).scalar() or 0.0)


@dataclass
class BudgetStatus:
    limits: list[dict] = field(default_factory=list)  # {scope, spent_usd, limit_usd, ratio}

    @property
    def exceeded(self) -> list[dict]:
        return [x for x in self.limits if x["ratio"] >= 1.0]

    @property
    def warnings(self) -> list[dict]:
        return [x for x in self.limits if settings.NEXUSRAG_BUDGET_WARN_RATIO <= x["ratio"] < 1.0]

    def message(self) -> str:
        parts = [f"{x['scope']} budget {x['spent_usd']:.2f}/{x['limit_usd']:.2f} USD" for x in self.limits
                 if x["ratio"] >= settings.NEXUSRAG_BUDGET_WARN_RATIO]
        return "; ".join(parts)


async def budget_status(db: AsyncSession, principal: Principal, kb) -> BudgetStatus:
    from app.models.auth import User

    out = BudgetStatus()
    if principal.is_user:
        user = await db.get(User, principal.user_id)
        limit = user.monthly_budget_usd if user and user.monthly_budget_usd is not None \
            else settings.NEXUSRAG_DEFAULT_USER_MONTHLY_BUDGET_USD
        if limit and limit > 0:
            spent = await spend(db, user_id=principal.user_id)
            out.limits.append({"scope": "user", "spent_usd": round(spent, 4), "limit_usd": limit,
                               "ratio": spent / limit})
    if kb is not None and kb.monthly_budget_usd:
        spent = await spend(db, workspace_id=kb.id)
        out.limits.append({"scope": "workspace", "spent_usd": round(spent, 4),
                           "limit_usd": kb.monthly_budget_usd, "ratio": spent / kb.monthly_budget_usd})
    return out


async def enforce_budget(db: AsyncSession, principal: Principal, kb) -> BudgetStatus:
    """Raise 402 when a monthly limit is used up; otherwise the status (with
    any warnings) for the response."""
    st = await budget_status(db, principal, kb)
    if st.exceeded:
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED,
                            f"Monthly budget reached ({st.message()}); ask an administrator to raise it")
    return st


async def record_usage(db: AsyncSession, principal: Principal, workspace_id: int | None, kind: str,
                       usage: dict | None) -> None:
    from app.models.auth import UsageRecord

    if not usage:
        return
    db.add(UsageRecord(
        user_id=principal.user_id, workspace_id=workspace_id, kind=kind, model=usage.get("model"),
        input_tokens=int(usage.get("input_tokens") or 0), output_tokens=int(usage.get("output_tokens") or 0),
        cache_read_tokens=int(usage.get("cache_read_tokens") or 0),
        cache_write_tokens=int(usage.get("cache_write_tokens") or 0),
        cost_usd=float(usage.get("estimated_cost_usd") or 0.0),
    ))
    await db.commit()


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
    cols = (func.count(UsageRecord.id), func.coalesce(func.sum(UsageRecord.cost_usd), 0.0),
            func.coalesce(func.sum(UsageRecord.input_tokens), 0), func.coalesce(func.sum(UsageRecord.output_tokens), 0))
    by_model = [
        {"model": m or "unknown", "requests": n, "cost_usd": round(float(c), 4), "input_tokens": int(i),
         "output_tokens": int(o)}
        for m, n, c, i, o in (await db.execute(select(UsageRecord.model, *cols).where(*base)
                                               .group_by(UsageRecord.model)))
    ]
    report = {"since": since.isoformat() + "Z", "total_cost_usd": round(sum(x["cost_usd"] for x in by_model), 4),
              "requests": sum(x["requests"] for x in by_model), "by_model": by_model}
    if workspace_id is not None and user_id is None:
        rows = await db.execute(
            select(UsageRecord.user_id, User.email, *cols).outerjoin(User, User.id == UsageRecord.user_id)
            .where(*base).group_by(UsageRecord.user_id, User.email))
        report["by_user"] = [{"user_id": u, "email": e or ("local" if u is None else f"user-{u}"),
                              "requests": n, "cost_usd": round(float(c), 4)} for u, e, n, c, _, _ in rows]
    return report

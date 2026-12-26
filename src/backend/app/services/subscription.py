"""Subscription status per company, for billing that TechBit records by hand (bank transfer, FPX).

A new company gets a free trial. After paid-until (plus a few days of grace) the company becomes
read-only: people can still sign in, see and export everything, but not add or change records.
Nothing is ever deleted for non-payment.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.models.org import Organization

# Writes still allowed while read-only: signing in/out, passwords, and exports (GET is always allowed).
WRITE_ALLOWED_WHEN_LAPSED = ("/api/v1/auth/", "/api/v1/platform/")


def start_trial(org: Organization, today: Optional[date] = None) -> None:
    today = today or date.today()
    org.subscription_status = "trial"
    org.paid_until = today + timedelta(days=settings.trial_days)


def status(org: Organization, today: Optional[date] = None) -> dict[str, Any]:
    today = today or date.today()
    paid_until = org.paid_until
    if org.subscription_status == "cancelled":
        state = "cancelled"
    elif paid_until is None:
        state = "active"  # companies from before subscriptions existed keep working until a date is set
    elif today <= paid_until:
        state = org.subscription_status if org.subscription_status in ("trial", "active") else "active"
    elif today <= paid_until + timedelta(days=settings.grace_days):
        state = "grace"
    else:
        state = "lapsed"
    days_left = (paid_until - today).days if paid_until else None
    return {
        "plan": org.plan, "state": state, "paid_until": paid_until.isoformat() if paid_until else None,
        "days_left": days_left, "read_only": state in ("lapsed", "cancelled"),
        "price_usd_month": settings.plan_price_usd,
        "read_only_from": (paid_until + timedelta(days=settings.grace_days + 1)).isoformat() if paid_until else None,
    }


def record_payment(db: Session, org: Organization, months: int, today: Optional[date] = None) -> dict[str, Any]:
    """Extend paid-until by whole months from the later of today and the current paid-until."""
    if months < 1 or months > 36:
        raise ValueError("months must be between 1 and 36")
    today = today or date.today()
    start = max(today, org.paid_until or today)
    y, m = start.year, start.month + months
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    import calendar

    d = min(start.day, calendar.monthrange(y, m)[1])
    org.paid_until = date(y, m, d)
    org.subscription_status = "active"
    db.add(org)
    db.commit()
    return status(org, today)

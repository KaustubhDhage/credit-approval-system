"""
services.py — Pure business logic, no Django request/response concerns.

Keeps views.py thin and makes logic unit-testable in isolation.
"""

from __future__ import annotations

import math
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import TypedDict

from django.db.models import Sum, Q
from django.utils import timezone


# ---------------------------------------------------------------------------
# EMI / Interest helpers
# ---------------------------------------------------------------------------

def calculate_compound_emi(principal: float, annual_rate: float, tenure_months: int) -> float:
    """
    Compound-interest EMI formula (monthly compounding):

        EMI = P * r * (1 + r)^n / ((1 + r)^n - 1)

    where r = annual_rate / (12 * 100)  and  n = tenure_months.

    Returns 0.0 if rate is 0 (simple division).
    """
    if tenure_months <= 0:
        return 0.0
    if annual_rate <= 0:
        return round(principal / tenure_months, 2)

    r = annual_rate / (12 * 100)
    factor = (1 + r) ** tenure_months
    emi = principal * r * factor / (factor - 1)
    return round(emi, 2)


def round_to_nearest_lakh(amount: float) -> int:
    """Round *amount* to the nearest 1,00,000 (Indian lakh)."""
    lakh = 100_000
    return int(round(amount / lakh) * lakh)


# ---------------------------------------------------------------------------
# Credit score computation
# ---------------------------------------------------------------------------

class CreditDecision(TypedDict):
    credit_score: int
    approved: bool
    corrected_interest_rate: float
    reason: str | None


def compute_credit_score(customer) -> int:
    """
    Computes a credit score 0–100 for *customer* based on loan history.

    Components (weights sum to 100):
      1. On-time EMI payment ratio          → up to 40 pts
      2. Number of past loans               → up to 20 pts (fewer = better)
      3. Loan activity in current year      → up to 20 pts (some = good, too many = bad)
      4. Approved-volume utilisation ratio  → up to 20 pts

    Rule: if current_debt > approved_limit → score = 0 immediately.
    """
    from api.models import Loan  # local import avoids circular

    # Hard rule: over-limit → score 0
    if customer.current_debt > customer.approved_limit:
        return 0

    loans = list(customer.loans.all())
    if not loans:
        # No history — neutral score; give 50 so genuine new customers can get loans
        return 50

    # --- Component 1: On-time payment ratio (0–40) ---
    total_emis = sum(l.tenure for l in loans)
    paid_on_time = sum(l.emis_paid_on_time for l in loans)
    on_time_ratio = paid_on_time / total_emis if total_emis else 0
    c1 = on_time_ratio * 40  # max 40

    # --- Component 2: Number of loans (0–20) ---
    # 1 loan → 20 pts, scaling down; cap at 10 loans (0 pts)
    num_loans = len(loans)
    c2 = max(0.0, 20 - (num_loans - 1) * 2)  # -2 pts per extra loan

    # --- Component 3: Loan activity this calendar year (0–20) ---
    current_year = date.today().year
    loans_this_year = sum(
        1 for l in loans if l.start_date and l.start_date.year == current_year
    )
    # 1-2 loans this year is ideal → 20 pts; 0 or >5 → diminishing
    if loans_this_year == 0:
        c3 = 10.0  # no recent activity, mild penalty
    elif loans_this_year <= 2:
        c3 = 20.0
    else:
        c3 = max(0.0, 20 - (loans_this_year - 2) * 5)

    # --- Component 4: Approved volume utilisation (0–20) ---
    total_borrowed = sum(float(l.loan_amount) for l in loans)
    approved = float(customer.approved_limit)
    utilisation = total_borrowed / approved if approved else 1
    # Low utilisation (< 50%) is ideal; high utilisation penalised
    if utilisation <= 0.5:
        c4 = 20.0
    elif utilisation <= 1.0:
        c4 = 10.0
    else:
        c4 = 0.0

    raw_score = c1 + c2 + c3 + c4
    return min(100, int(round(raw_score)))


def evaluate_loan_eligibility(
    customer, loan_amount: float, requested_rate: float, tenure: int
) -> CreditDecision:
    """
    Returns a CreditDecision dict containing:
      - credit_score
      - approved (bool)
      - corrected_interest_rate (float) — adjusted to slab minimum if needed
      - reason (str | None) — human-readable rejection reason

    Approval slabs:
      score > 50   → any rate
      30 < score ≤ 50 → rate must be ≥ 12%
      10 < score ≤ 30 → rate must be ≥ 16%
      score ≤ 10   → rejected

    Additional rule: if sum of current EMIs > 50% of monthly salary → rejected.
    """
    credit_score = compute_credit_score(customer)

    # Check EMI affordability — sum all active loans' monthly_repayment
    from api.models import Loan
    from django.utils import timezone

    today = timezone.now().date()
    current_emi_total = (
        customer.loans.filter(
            Q(end_date__isnull=True) | Q(end_date__gte=today)
        ).aggregate(total=Sum("monthly_repayment"))["total"]
        or Decimal("0")
    )

    salary = float(customer.monthly_salary)
    if float(current_emi_total) > 0.5 * salary:
        return CreditDecision(
            credit_score=credit_score,
            approved=False,
            corrected_interest_rate=requested_rate,
            reason="Sum of current EMIs exceeds 50% of monthly salary.",
        )

    # Determine minimum required rate and approval based on credit score
    if credit_score > 50:
        min_required_rate = 0.0
        approved = True
        reason = None
    elif credit_score > 30:
        min_required_rate = 12.0
        approved = True
        reason = None
    elif credit_score > 10:
        min_required_rate = 16.0
        approved = True
        reason = None
    else:
        return CreditDecision(
            credit_score=credit_score,
            approved=False,
            corrected_interest_rate=requested_rate,
            reason="Credit score too low (≤ 10). Loan cannot be approved.",
        )

    # Correct the interest rate if it falls below the required slab minimum
    corrected_rate = max(requested_rate, min_required_rate)

    return CreditDecision(
        credit_score=credit_score,
        approved=approved,
        corrected_interest_rate=corrected_rate,
        reason=reason,
    )

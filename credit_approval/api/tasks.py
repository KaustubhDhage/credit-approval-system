import logging
from pathlib import Path
from datetime import datetime

from celery import shared_task
from django.conf import settings
from django.db import transaction

logger = logging.getLogger(__name__)
CHUNK_SIZE = 100


def _parse_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if hasattr(value, "date"):
        return value.date()
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except ValueError:
        return None


@shared_task(bind=True, max_retries=3, default_retry_delay=10)
def ingest_customer_data(self):
    try:
        import openpyxl
        from api.models import Customer

        filepath = Path(settings.DATA_DIR) / "customer_data.xlsx"
        if not filepath.exists():
            return {"status": "error", "detail": "File not found"}

        wb = openpyxl.load_workbook(filepath, read_only=True, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(min_row=2, values_only=True))
        wb.close()

        batch = []
        for row in rows:
            customer_id, first_name, last_name, age, phone_number, monthly_salary, approved_limit = row[:7]
            if customer_id is None:
                continue
            batch.append(Customer(
                customer_id=int(customer_id),
                first_name=str(first_name or "").strip(),
                last_name=str(last_name or "").strip(),
                age=int(age or 0),
                phone_number=int(phone_number or 0),
                monthly_salary=float(monthly_salary or 0),
                approved_limit=float(approved_limit or 0),
                current_debt=0,
            ))
            if len(batch) >= CHUNK_SIZE:
                _upsert_customers(batch)
                batch = []
        if batch:
            _upsert_customers(batch)

        logger.info("Customer ingestion complete: %d processed", len(rows))
        return {"status": "ok", "processed": len(rows)}
    except Exception as exc:
        logger.exception("Customer ingestion failed: %s", exc)
        raise self.retry(exc=exc)


def _upsert_customers(batch):
    from api.models import Customer
    with transaction.atomic():
        Customer.objects.bulk_create(
            batch,
            update_conflicts=True,
            unique_fields=["customer_id"],
            update_fields=["first_name", "last_name", "age", "phone_number", "monthly_salary", "approved_limit"],
        )


@shared_task(bind=True, max_retries=3, default_retry_delay=10)
def ingest_loan_data(self):
    try:
        import openpyxl
        from api.models import Customer, Loan

        filepath = Path(settings.DATA_DIR) / "loan_data.xlsx"
        if not filepath.exists():
            return {"status": "error", "detail": "File not found"}

        wb = openpyxl.load_workbook(filepath, read_only=True, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(min_row=2, values_only=True))
        wb.close()

        known_customer_ids = set(Customer.objects.values_list("customer_id", flat=True))

        batch = []
        skipped = 0
        for row in rows:
            customer_id, loan_id, loan_amount, tenure, interest_rate, monthly_payment, emis_paid_on_time, start_date, end_date = row[:9]
            if loan_id is None or customer_id is None:
                continue
            if int(customer_id) not in known_customer_ids:
                skipped += 1
                continue
            batch.append(Loan(
                loan_id=int(loan_id),
                customer_id=int(customer_id),
                loan_amount=float(loan_amount or 0),
                tenure=int(tenure or 0),
                interest_rate=float(interest_rate or 0),
                monthly_repayment=float(monthly_payment or 0),
                emis_paid_on_time=int(emis_paid_on_time or 0),
                start_date=_parse_date(start_date),
                end_date=_parse_date(end_date),
            ))
            if len(batch) >= CHUNK_SIZE:
                _upsert_loans(_dedupe_loans(batch))
                batch = []
        if batch:
            _upsert_loans(_dedupe_loans(batch))

        _recalculate_current_debt()
        logger.info("Loan ingestion complete. Skipped %d orphaned loans.", skipped)
        return {"status": "ok", "skipped": skipped}
    except Exception as exc:
        logger.exception("Loan ingestion failed: %s", exc)
        raise self.retry(exc=exc)


def _dedupe_loans(batch):
    seen = {}
    for loan in batch:
        seen[loan.loan_id] = loan
    return list(seen.values())


def _upsert_loans(batch):
    from api.models import Loan
    with transaction.atomic():
        Loan.objects.bulk_create(
            batch,
            update_conflicts=True,
            unique_fields=["loan_id"],
            update_fields=["customer_id", "loan_amount", "tenure", "interest_rate", "monthly_repayment", "emis_paid_on_time", "start_date", "end_date"],
        )


def _recalculate_current_debt():
    from django.db.models import Sum, F, ExpressionWrapper, DecimalField
    from django.utils import timezone
    from api.models import Customer, Loan

    today = timezone.now().date()
    active_loans = (
        Loan.objects.filter(end_date__gte=today)
        .values("customer_id")
        .annotate(total_debt=Sum(
            ExpressionWrapper(
                F("monthly_repayment") * (F("tenure") - F("emis_paid_on_time")),
                output_field=DecimalField(),
            )
        ))
    )
    with transaction.atomic():
        Customer.objects.update(current_debt=0)
        for entry in active_loans:
            Customer.objects.filter(customer_id=entry["customer_id"]).update(current_debt=entry["total_debt"] or 0)
    logger.info("current_debt recalculated for all customers.")

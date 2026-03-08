"""
Management command: trigger_ingestion

Called once on startup (before gunicorn) to dispatch Celery tasks
that seed the database from Excel files.

Usage:
    python manage.py trigger_ingestion
"""

import time
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Dispatch background Celery tasks to ingest customer and loan seed data."

    def handle(self, *args, **options):
        from api.tasks import ingest_customer_data, ingest_loan_data

        self.stdout.write("Dispatching customer data ingestion task...")
        # Run customer ingestion synchronously first (loan ingestion depends on it)
        result = ingest_customer_data.apply()
        self.stdout.write(self.style.SUCCESS(f"Customer ingestion: {result.result}"))

        self.stdout.write("Dispatching loan data ingestion task...")
        result = ingest_loan_data.apply()
        self.stdout.write(self.style.SUCCESS(f"Loan ingestion: {result.result}"))

        self.stdout.write(self.style.SUCCESS("Data ingestion complete."))

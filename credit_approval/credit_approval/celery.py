import os
from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "credit_approval.settings")

app = Celery("credit_approval")
app.config_from_object("django.conf:settings", namespace="CELERY")

# Auto-discover tasks from all installed apps
app.autodiscover_tasks()

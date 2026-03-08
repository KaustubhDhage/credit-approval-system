from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="Customer",
            fields=[
                ("customer_id", models.AutoField(primary_key=True, serialize=False)),
                ("first_name", models.CharField(max_length=100)),
                ("last_name", models.CharField(max_length=100)),
                ("age", models.PositiveIntegerField()),
                ("phone_number", models.BigIntegerField()),
                (
                    "monthly_salary",
                    models.DecimalField(decimal_places=2, max_digits=14),
                ),
                (
                    "approved_limit",
                    models.DecimalField(decimal_places=2, max_digits=14),
                ),
                (
                    "current_debt",
                    models.DecimalField(decimal_places=2, default=0, max_digits=14),
                ),
            ],
            options={"db_table": "customers"},
        ),
        migrations.CreateModel(
            name="Loan",
            fields=[
                ("loan_id", models.AutoField(primary_key=True, serialize=False)),
                (
                    "customer",
                    models.ForeignKey(
                        db_column="customer_id",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="loans",
                        to="api.customer",
                    ),
                ),
                ("loan_amount", models.DecimalField(decimal_places=2, max_digits=14)),
                (
                    "tenure",
                    models.PositiveIntegerField(help_text="Loan tenure in months"),
                ),
                (
                    "interest_rate",
                    models.DecimalField(
                        decimal_places=2,
                        help_text="Annual interest rate as percentage",
                        max_digits=6,
                    ),
                ),
                (
                    "monthly_repayment",
                    models.DecimalField(
                        decimal_places=2,
                        help_text="Monthly EMI amount",
                        max_digits=14,
                    ),
                ),
                ("emis_paid_on_time", models.PositiveIntegerField(default=0)),
                ("start_date", models.DateField(blank=True, null=True)),
                ("end_date", models.DateField(blank=True, null=True)),
            ],
            options={"db_table": "loans"},
        ),
    ]

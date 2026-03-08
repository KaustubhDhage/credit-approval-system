from django.db import models


class Customer(models.Model):
    """Represents a registered customer in the credit system."""

    customer_id = models.AutoField(primary_key=True)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    age = models.PositiveIntegerField()
    phone_number = models.BigIntegerField()
    monthly_salary = models.DecimalField(max_digits=14, decimal_places=2)
    approved_limit = models.DecimalField(max_digits=14, decimal_places=2)
    # current_debt is derived at query time from active loans; stored for quick reference
    current_debt = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        db_table = "customers"

    def __str__(self):
        return f"{self.first_name} {self.last_name} (ID: {self.customer_id})"


class Loan(models.Model):
    """Represents a loan — both historical (from seed data) and newly created."""

    loan_id = models.AutoField(primary_key=True)
    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="loans",
        db_column="customer_id",
    )
    loan_amount = models.DecimalField(max_digits=14, decimal_places=2)
    tenure = models.PositiveIntegerField(help_text="Loan tenure in months")
    interest_rate = models.DecimalField(
        max_digits=6, decimal_places=2, help_text="Annual interest rate as percentage"
    )
    monthly_repayment = models.DecimalField(
        max_digits=14, decimal_places=2, help_text="Monthly EMI amount"
    )
    emis_paid_on_time = models.PositiveIntegerField(default=0)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "loans"

    def __str__(self):
        return f"Loan {self.loan_id} — Customer {self.customer_id}"

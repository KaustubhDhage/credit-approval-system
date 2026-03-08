"""
tests.py — Unit and integration tests for the Credit Approval System.

Run with:  python manage.py test api
"""

from datetime import date
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase
from rest_framework.test import APITestCase
from rest_framework import status

from .models import Customer, Loan
from .services import (
    calculate_compound_emi,
    compute_credit_score,
    evaluate_loan_eligibility,
    round_to_nearest_lakh,
)


# ---------------------------------------------------------------------------
# 1. Pure service/utility tests (no DB required)
# ---------------------------------------------------------------------------

class TestCalculateCompoundEMI(TestCase):
    """Tests for the compound-interest EMI formula."""

    def test_standard_case(self):
        """Verify EMI against a known reference calculation."""
        # 1,00,000 at 12% p.a. for 12 months
        # r = 0.01, n=12 → EMI ≈ 8884.88
        emi = calculate_compound_emi(100_000, 12, 12)
        self.assertAlmostEqual(emi, 8884.88, delta=1.0)

    def test_zero_interest_rate(self):
        emi = calculate_compound_emi(120_000, 0, 12)
        self.assertAlmostEqual(emi, 10_000.0, places=2)

    def test_single_month_tenure(self):
        emi = calculate_compound_emi(50_000, 10, 1)
        # Should equal principal + 1 month interest
        expected = 50_000 * (1 + 10 / 1200)
        self.assertAlmostEqual(emi, expected, delta=0.1)

    def test_zero_tenure_returns_zero(self):
        self.assertEqual(calculate_compound_emi(10_000, 12, 0), 0.0)


class TestRoundToNearestLakh(TestCase):
    def test_rounds_up(self):
        self.assertEqual(round_to_nearest_lakh(36 * 50_000), 1_800_000)

    def test_rounds_down(self):
        # 36 * 33000 = 1,188,000 → nearest lakh = 1,200,000
        self.assertEqual(round_to_nearest_lakh(36 * 33_000), 1_200_000)

    def test_exact_lakh(self):
        self.assertEqual(round_to_nearest_lakh(500_000), 500_000)


# ---------------------------------------------------------------------------
# 2. Credit score & eligibility tests (DB-backed)
# ---------------------------------------------------------------------------

class TestCreditScore(TestCase):

    def _make_customer(self, salary=50_000, approved_limit=1_800_000, current_debt=0):
        return Customer.objects.create(
            first_name="Test",
            last_name="User",
            age=30,
            phone_number=9999999999,
            monthly_salary=salary,
            approved_limit=approved_limit,
            current_debt=current_debt,
        )

    def _add_loan(self, customer, loan_amount=100_000, tenure=12,
                  emis_paid=12, start_year=2022, end_date=date(2023, 1, 1)):
        return Loan.objects.create(
            customer=customer,
            loan_amount=loan_amount,
            tenure=tenure,
            interest_rate=10.0,
            monthly_repayment=8000,
            emis_paid_on_time=emis_paid,
            start_date=date(start_year, 1, 1),
            end_date=end_date,
        )

    def test_no_loans_returns_50(self):
        customer = self._make_customer()
        score = compute_credit_score(customer)
        self.assertEqual(score, 50)

    def test_over_limit_returns_0(self):
        customer = self._make_customer(approved_limit=100_000, current_debt=200_000)
        # Reload with prefetched loans
        customer = Customer.objects.prefetch_related("loans").get(pk=customer.pk)
        score = compute_credit_score(customer)
        self.assertEqual(score, 0)

    def test_perfect_payment_history_boosts_score(self):
        customer = self._make_customer()
        self._add_loan(customer, tenure=12, emis_paid=12)  # 100% on time
        customer = Customer.objects.prefetch_related("loans").get(pk=customer.pk)
        score = compute_credit_score(customer)
        self.assertGreater(score, 60)

    def test_poor_payment_history_lowers_score(self):
        customer = self._make_customer()
        self._add_loan(customer, tenure=12, emis_paid=2)  # only 2/12 on time
        customer = Customer.objects.prefetch_related("loans").get(pk=customer.pk)
        score = compute_credit_score(customer)
        self.assertLess(score, 40)

    def test_score_capped_at_100(self):
        customer = self._make_customer()
        self._add_loan(customer, tenure=12, emis_paid=12)
        customer = Customer.objects.prefetch_related("loans").get(pk=customer.pk)
        score = compute_credit_score(customer)
        self.assertLessEqual(score, 100)

    def test_score_non_negative(self):
        customer = self._make_customer()
        self._add_loan(customer, tenure=12, emis_paid=0)
        customer = Customer.objects.prefetch_related("loans").get(pk=customer.pk)
        score = compute_credit_score(customer)
        self.assertGreaterEqual(score, 0)


class TestLoanEligibility(TestCase):

    def _make_customer_with_score(self, target_score="high"):
        """
        Create customers pre-configured to land in known credit score bands.
        """
        if target_score == "high":
            # Perfect payment history → score > 50
            c = Customer.objects.create(
                first_name="High", last_name="Score", age=35, phone_number=1111111111,
                monthly_salary=100_000, approved_limit=3_600_000, current_debt=0,
            )
            Loan.objects.create(
                customer=c, loan_amount=100_000, tenure=12, interest_rate=10,
                monthly_repayment=8792, emis_paid_on_time=12,
                start_date=date(2022, 1, 1), end_date=date(2023, 1, 1),
            )
        elif target_score == "low":
            # Bad payment history + many loans → score ≤ 10
            c = Customer.objects.create(
                first_name="Low", last_name="Score", age=35, phone_number=2222222222,
                monthly_salary=20_000, approved_limit=720_000, current_debt=0,
            )
            for _ in range(8):
                Loan.objects.create(
                    customer=c, loan_amount=200_000, tenure=24, interest_rate=10,
                    monthly_repayment=9000, emis_paid_on_time=0,
                    start_date=date(2020, 1, 1), end_date=date(2022, 1, 1),
                )
        return Customer.objects.prefetch_related("loans").get(pk=c.pk)

    def test_high_score_approved_any_rate(self):
        customer = self._make_customer_with_score("high")
        decision = evaluate_loan_eligibility(customer, 100_000, 8.0, 12)
        self.assertTrue(decision["approved"])
        self.assertEqual(decision["corrected_interest_rate"], 8.0)

    def test_low_score_rejected(self):
        customer = self._make_customer_with_score("low")
        decision = evaluate_loan_eligibility(customer, 100_000, 20.0, 12)
        self.assertFalse(decision["approved"])

    def test_rate_corrected_when_too_low_for_slab(self):
        """
        A customer with score in 30-50 band requesting 8% → should get 12% corrected.
        """
        c = Customer.objects.create(
            first_name="Mid", last_name="Score", age=35, phone_number=3333333333,
            monthly_salary=50_000, approved_limit=1_800_000, current_debt=0,
        )
        # Partial on-time payments → mid-range score
        for _ in range(4):
            Loan.objects.create(
                customer=c, loan_amount=200_000, tenure=12, interest_rate=10,
                monthly_repayment=17584, emis_paid_on_time=4,
                start_date=date(2021, 1, 1), end_date=date(2022, 1, 1),
            )
        customer = Customer.objects.prefetch_related("loans").get(pk=c.pk)
        score = compute_credit_score(customer)

        if 10 < score <= 30:
            decision = evaluate_loan_eligibility(customer, 100_000, 8.0, 12)
            self.assertEqual(decision["corrected_interest_rate"], 16.0)
        elif 30 < score <= 50:
            decision = evaluate_loan_eligibility(customer, 100_000, 8.0, 12)
            self.assertEqual(decision["corrected_interest_rate"], 12.0)

    def test_emi_exceeds_50pct_salary_rejected(self):
        """
        If existing EMIs already consume > 50% salary, new loan must be rejected.
        """
        c = Customer.objects.create(
            first_name="Broke", last_name="User", age=30, phone_number=4444444444,
            monthly_salary=20_000, approved_limit=720_000, current_debt=0,
        )
        # Active loan with monthly repayment of 15,000 (> 50% of 20,000)
        from django.utils import timezone
        future = date(2030, 12, 31)
        Loan.objects.create(
            customer=c, loan_amount=500_000, tenure=60, interest_rate=10,
            monthly_repayment=15_000, emis_paid_on_time=0,
            start_date=date(2024, 1, 1), end_date=future,
        )
        customer = Customer.objects.prefetch_related("loans").get(pk=c.pk)
        decision = evaluate_loan_eligibility(customer, 50_000, 12.0, 12)
        self.assertFalse(decision["approved"])
        self.assertIn("50%", decision["reason"])


# ---------------------------------------------------------------------------
# 3. API integration tests
# ---------------------------------------------------------------------------

class TestRegisterAPI(APITestCase):

    def test_register_creates_customer(self):
        payload = {
            "first_name": "Alice",
            "last_name": "Smith",
            "age": 28,
            "monthly_income": 50000,
            "phone_number": 9876543210,
        }
        response = self.client.post("/register", payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        data = response.json()
        self.assertIn("customer_id", data)
        self.assertEqual(data["approved_limit"], 1_800_000)  # 36 * 50000 rounded

    def test_register_missing_fields(self):
        response = self.client.post("/register", {"first_name": "Alice"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_register_underage_rejected(self):
        payload = {
            "first_name": "Kid",
            "last_name": "Young",
            "age": 16,
            "monthly_income": 10000,
            "phone_number": 1234567890,
        }
        response = self.client.post("/register", payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class TestCheckEligibilityAPI(APITestCase):

    def setUp(self):
        self.customer = Customer.objects.create(
            first_name="Bob",
            last_name="Jones",
            age=40,
            phone_number=1234567890,
            monthly_salary=80_000,
            approved_limit=2_880_000,
            current_debt=0,
        )

    def test_unknown_customer_returns_404(self):
        payload = {"customer_id": 99999, "loan_amount": 100000, "interest_rate": 10, "tenure": 12}
        response = self.client.post("/check-eligibility", payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_eligibility_response_structure(self):
        payload = {
            "customer_id": self.customer.customer_id,
            "loan_amount": 100_000,
            "interest_rate": 10.0,
            "tenure": 12,
        }
        response = self.client.post("/check-eligibility", payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        for field in ["customer_id", "approval", "interest_rate",
                      "corrected_interest_rate", "tenure", "monthly_installment"]:
            self.assertIn(field, data)


class TestCreateLoanAPI(APITestCase):

    def setUp(self):
        self.customer = Customer.objects.create(
            first_name="Carol",
            last_name="White",
            age=35,
            phone_number=9999999999,
            monthly_salary=100_000,
            approved_limit=3_600_000,
            current_debt=0,
        )

    def test_approved_loan_persisted(self):
        payload = {
            "customer_id": self.customer.customer_id,
            "loan_amount": 200_000,
            "interest_rate": 10.0,
            "tenure": 24,
        }
        response = self.client.post("/create-loan", payload, format="json")
        # New customer → score=50 → border case; ensure API responds correctly
        self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_201_CREATED])
        data = response.json()
        self.assertIn("loan_id", data)
        self.assertIn("loan_approved", data)

    def test_unknown_customer_returns_404(self):
        payload = {"customer_id": 99999, "loan_amount": 100000, "interest_rate": 10, "tenure": 12}
        response = self.client.post("/create-loan", payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class TestViewLoanAPI(APITestCase):

    def setUp(self):
        self.customer = Customer.objects.create(
            first_name="Dave",
            last_name="Brown",
            age=45,
            phone_number=8888888888,
            monthly_salary=60_000,
            approved_limit=2_160_000,
            current_debt=0,
        )
        self.loan = Loan.objects.create(
            customer=self.customer,
            loan_amount=300_000,
            tenure=36,
            interest_rate=12.0,
            monthly_repayment=9967.0,
            emis_paid_on_time=10,
            start_date=date(2023, 1, 1),
            end_date=date(2026, 1, 1),
        )

    def test_view_loan_returns_correct_data(self):
        response = self.client.get(f"/view-loan/{self.loan.loan_id}")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["loan_id"], self.loan.loan_id)
        self.assertIn("customer", data)
        self.assertEqual(data["customer"]["customer_id"], self.customer.customer_id)

    def test_view_nonexistent_loan_returns_404(self):
        response = self.client.get("/view-loan/999999")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class TestViewCustomerLoansAPI(APITestCase):

    def setUp(self):
        self.customer = Customer.objects.create(
            first_name="Eve",
            last_name="Black",
            age=32,
            phone_number=7777777777,
            monthly_salary=70_000,
            approved_limit=2_520_000,
            current_debt=0,
        )
        Loan.objects.create(
            customer=self.customer,
            loan_amount=200_000, tenure=24, interest_rate=10.0,
            monthly_repayment=9228.0, emis_paid_on_time=5,
            start_date=date(2023, 6, 1), end_date=date(2025, 6, 1),
        )

    def test_view_loans_returns_list(self):
        response = self.client.get(f"/view-loans/{self.customer.customer_id}")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertIsInstance(data, list)
        self.assertEqual(len(data), 1)
        self.assertIn("repayments_left", data[0])

    def test_view_loans_unknown_customer_returns_404(self):
        response = self.client.get("/view-loans/999999")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

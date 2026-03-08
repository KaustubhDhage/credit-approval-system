"""
views.py — DRF API views for the Credit Approval System.

All views are class-based (APIView) for clarity and extensibility.
Business logic is delegated to services.py; DB queries use select_related
and prefetch_related to eliminate N+1 issues.
"""

import logging
from datetime import date

from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Customer, Loan
from .serializers import (
    CheckEligibilityRequestSerializer,
    CreateLoanRequestSerializer,
    CustomerLoanListSerializer,
    LoanDetailSerializer,
    RegisterRequestSerializer,
    RegisterResponseSerializer,
)
from .services import (
    calculate_compound_emi,
    evaluate_loan_eligibility,
    round_to_nearest_lakh,
)

logger = logging.getLogger(__name__)


class RegisterCustomerView(APIView):
    """
    POST /register
    Create a new customer with an approved limit derived from monthly salary.
    approved_limit = round(36 * monthly_income, nearest lakh)
    """

    def post(self, request):
        serializer = RegisterRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {"errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST
            )

        data = serializer.validated_data
        monthly_income = data["monthly_income"]
        approved_limit = round_to_nearest_lakh(36 * monthly_income)

        customer = Customer.objects.create(
            first_name=data["first_name"],
            last_name=data["last_name"],
            age=data["age"],
            monthly_salary=monthly_income,
            approved_limit=approved_limit,
            phone_number=data["phone_number"],
            current_debt=0,
        )

        response_data = RegisterResponseSerializer(customer).data
        return Response(response_data, status=status.HTTP_201_CREATED)


class CheckEligibilityView(APIView):
    """
    POST /check-eligibility
    Compute credit score and return loan approval decision + corrected rate.
    Does NOT persist anything to the DB.
    """

    def post(self, request):
        serializer = CheckEligibilityRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {"errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST
            )

        data = serializer.validated_data

        try:
            # prefetch_related avoids N+1 when compute_credit_score iterates loans
            customer = Customer.objects.prefetch_related("loans").get(
                customer_id=data["customer_id"]
            )
        except Customer.DoesNotExist:
            return Response(
                {"error": f"Customer {data['customer_id']} not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        decision = evaluate_loan_eligibility(
            customer=customer,
            loan_amount=data["loan_amount"],
            requested_rate=data["interest_rate"],
            tenure=data["tenure"],
        )

        emi = calculate_compound_emi(
            principal=data["loan_amount"],
            annual_rate=decision["corrected_interest_rate"],
            tenure_months=data["tenure"],
        )

        return Response(
            {
                "customer_id": customer.customer_id,
                "approval": decision["approved"],
                "interest_rate": data["interest_rate"],
                "corrected_interest_rate": decision["corrected_interest_rate"],
                "tenure": data["tenure"],
                "monthly_installment": emi,
            },
            status=status.HTTP_200_OK,
        )


class CreateLoanView(APIView):
    """
    POST /create-loan
    Evaluate eligibility and, if approved, persist the loan to the DB.
    """

    def post(self, request):
        serializer = CreateLoanRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {"errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST
            )

        data = serializer.validated_data

        try:
            customer = Customer.objects.prefetch_related("loans").get(
                customer_id=data["customer_id"]
            )
        except Customer.DoesNotExist:
            return Response(
                {"error": f"Customer {data['customer_id']} not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        decision = evaluate_loan_eligibility(
            customer=customer,
            loan_amount=data["loan_amount"],
            requested_rate=data["interest_rate"],
            tenure=data["tenure"],
        )

        if not decision["approved"]:
            return Response(
                {
                    "loan_id": None,
                    "customer_id": customer.customer_id,
                    "loan_approved": False,
                    "message": decision["reason"],
                    "monthly_installment": None,
                },
                status=status.HTTP_200_OK,
            )

        effective_rate = decision["corrected_interest_rate"]
        emi = calculate_compound_emi(
            principal=data["loan_amount"],
            annual_rate=effective_rate,
            tenure_months=data["tenure"],
        )

        today = timezone.now().date()
        end_date = _add_months(today, data["tenure"])

        loan = Loan.objects.create(
            customer=customer,
            loan_amount=data["loan_amount"],
            tenure=data["tenure"],
            interest_rate=effective_rate,
            monthly_repayment=emi,
            emis_paid_on_time=0,
            start_date=today,
            end_date=end_date,
        )

        return Response(
            {
                "loan_id": loan.loan_id,
                "customer_id": customer.customer_id,
                "loan_approved": True,
                "message": "Loan approved successfully.",
                "monthly_installment": emi,
            },
            status=status.HTTP_201_CREATED,
        )


class ViewLoanView(APIView):
    """
    GET /view-loan/<loan_id>
    Return full loan details including nested customer info.
    """

    def get(self, request, loan_id: int):
        try:
            loan = Loan.objects.select_related("customer").get(loan_id=loan_id)
        except Loan.DoesNotExist:
            return Response(
                {"error": f"Loan {loan_id} not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        data = LoanDetailSerializer(loan).data
        return Response(data, status=status.HTTP_200_OK)


class ViewCustomerLoansView(APIView):
    """
    GET /view-loans/<customer_id>
    Return all loans for a given customer with repayments_left computed.
    """

    def get(self, request, customer_id: int):
        if not Customer.objects.filter(customer_id=customer_id).exists():
            return Response(
                {"error": f"Customer {customer_id} not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        loans = Loan.objects.filter(customer_id=customer_id).order_by("loan_id")
        data = CustomerLoanListSerializer(loans, many=True).data
        return Response(data, status=status.HTTP_200_OK)


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------

def _add_months(source_date: date, months: int) -> date:
    """Return *source_date* advanced by *months* calendar months."""
    month = source_date.month - 1 + months
    year = source_date.year + month // 12
    month = month % 12 + 1
    # Clamp day to last valid day of the resulting month
    import calendar
    day = min(source_date.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)

"""
Ops-facing (/ops) views.
"""
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import authentication as drf_auth
from rest_framework import mixins, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import AuditLog, Credit, Customer, Invoice, InvoiceLineItem
from .pagination import CustomerCursorPagination
from .permissions import IsOpsStaff
from .serializers import (
    CreditIssueSerializer,
    CreditSerializer,
    CustomerDetailSerializer,
    CustomerListSerializer,
    LineItemOverrideSerializer,
)
from .views_base import OpsScopedViewSet


class CustomerViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, OpsScopedViewSet):
    queryset = Customer.objects.all().order_by("-created_at")
    pagination_class = CustomerCursorPagination

    def get_serializer_class(self):
        if self.action == "retrieve":
            return CustomerDetailSerializer
        return CustomerListSerializer


class CreditIssueView(APIView):
    authentication_classes = [drf_auth.TokenAuthentication, drf_auth.SessionAuthentication]
    permission_classes = [IsOpsStaff]

    def post(self, request, customer_id):
        customer = get_object_or_404(Customer, pk=customer_id)
        serializer = CreditIssueSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        invoice = None
        if data.get("invoice_id"):
            invoice = get_object_or_404(Invoice, pk=data["invoice_id"], customer=customer)

        try:
            with transaction.atomic():
                credit = Credit.objects.create(
                    customer=customer,
                    invoice=invoice,
                    amount_cents=data["amount_cents"],
                    reason=data["reason"],
                    idempotency_key=data["idempotency_key"],
                    issued_by=request.user,
                )
                AuditLog.objects.create(
                    actor=request.user,
                    action="credit.issue",
                    target_type="credit",
                    target_id=str(credit.id),
                    before=None,
                    after={
                        "customer_id": customer.id,
                        "invoice_id": invoice.id if invoice else None,
                        "amount_cents": credit.amount_cents,
                    },
                    reason=data["reason"],
                )
            return Response(CreditSerializer(credit).data, status=status.HTTP_201_CREATED)

        except IntegrityError:
            existing = Credit.objects.get(idempotency_key=data["idempotency_key"])
            return Response(CreditSerializer(existing).data, status=status.HTTP_200_OK)


class LineItemOverrideView(APIView):
    authentication_classes = [drf_auth.TokenAuthentication, drf_auth.SessionAuthentication]
    permission_classes = [IsOpsStaff]

    def patch(self, request, invoice_id, line_item_id):
        serializer = LineItemOverrideSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with transaction.atomic():
            invoice = get_object_or_404(Invoice.objects.select_for_update(), pk=invoice_id)
            line_item = get_object_or_404(
                InvoiceLineItem.objects.select_for_update(), pk=line_item_id, invoice=invoice
            )

            before_amount = line_item.amount_cents

            if line_item.original_amount_cents is None:
                line_item.original_amount_cents = before_amount

            line_item.amount_cents = data["amount_cents"]
            line_item.overridden_by = request.user
            line_item.override_reason = data["reason"]
            line_item.overridden_at = timezone.now()
            line_item.save()

            new_total = invoice.line_items.aggregate(total=Sum("amount_cents"))["total"] or 0
            invoice.total_amount_cents = new_total
            invoice.save(update_fields=["total_amount_cents"])

            AuditLog.objects.create(
                actor=request.user,
                action="line_item.override",
                target_type="invoice_line_item",
                target_id=str(line_item.id),
                before={"amount_cents": before_amount},
                after={"amount_cents": line_item.amount_cents},
                reason=data["reason"],
            )

        return Response(
            {
                "id": line_item.id,
                "amount_cents": line_item.amount_cents,
                "original_amount_cents": line_item.original_amount_cents,
                "override_reason": line_item.override_reason,
                "overridden_at": line_item.overridden_at,
                "invoice_total_amount_cents": invoice.total_amount_cents,
            },
            status=status.HTTP_200_OK,
        )

"""
Customer-facing (/v1) views.
"""
from django.db import transaction
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import ApiKeyAuthentication
from .filters import UsageEventFilter
from .models import ApiKey, Invoice, UsageEvent
from .pagination import InvoiceCursorPagination, UsageEventCursorPagination
from .permissions import IsAuthenticatedCustomer
from .serializers import (
    EventBatchSerializer,
    InvoiceDetailSerializer,
    InvoiceListSerializer,
    UsageEventSerializer,
)
from .views_base import TenantScopedViewSet


class EventIngestView(APIView):
    authentication_classes = [ApiKeyAuthentication]
    permission_classes = [IsAuthenticatedCustomer]

    def post(self, request):
        serializer = EventBatchSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        items = serializer.validated_data["events"]

        customer = request.customer

        valid_key_ids = set(
            ApiKey.objects.filter(customer=customer, is_active=True).values_list("id", flat=True)
        )

        rejected = []
        candidates = []
        seen_request_ids_in_batch = set()

        for item in items:
            if item["api_key_id"] not in valid_key_ids:
                rejected.append({"request_id": item["request_id"], "reason": "unknown or inactive api_key_id"})
                continue
            if item["request_id"] in seen_request_ids_in_batch:
                continue
            seen_request_ids_in_batch.add(item["request_id"])
            candidates.append(
                UsageEvent(
                    request_id=item["request_id"],
                    customer=customer,
                    api_key_id=item["api_key_id"],
                    endpoint=item["endpoint"],
                    units=item["units"],
                    occurred_at=item["occurred_at"],
                )
            )

        candidate_ids = [c.request_id for c in candidates]
        already_existing = set(
            UsageEvent.objects.filter(request_id__in=candidate_ids).values_list("request_id", flat=True)
        )
        to_insert = [c for c in candidates if c.request_id not in already_existing]

        with transaction.atomic():
            UsageEvent.objects.bulk_create(to_insert, ignore_conflicts=True)

        return Response(
            {
                "accepted": len(to_insert),
                "duplicate": len(already_existing),
                "rejected": rejected,
            },
            status=status.HTTP_202_ACCEPTED,
        )


class UsageViewSet(TenantScopedViewSet):
    queryset = UsageEvent.objects.all().order_by("-occurred_at")
    serializer_class = UsageEventSerializer
    filterset_class = UsageEventFilter
    pagination_class = UsageEventCursorPagination


class InvoiceViewSet(TenantScopedViewSet):
    queryset = Invoice.objects.all().order_by("-period_start")
    pagination_class = InvoiceCursorPagination

    def get_serializer_class(self):
        if self.action == "retrieve":
            return InvoiceDetailSerializer
        return InvoiceListSerializer

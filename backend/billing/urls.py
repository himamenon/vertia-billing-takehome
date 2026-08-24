from django.urls import path
from rest_framework.routers import DefaultRouter

from .ops_views import CreditIssueView, CustomerViewSet, LineItemOverrideView
from .views import EventIngestView, InvoiceViewSet, UsageViewSet
from .webhooks import PaymentWebhookView

router = DefaultRouter()
router.register(r"v1/usage", UsageViewSet, basename="usage")
router.register(r"v1/invoices", InvoiceViewSet, basename="invoice")
router.register(r"ops/customers", CustomerViewSet, basename="ops-customer")

urlpatterns = [
    path("v1/events", EventIngestView.as_view(), name="event-ingest"),
    path("webhooks/payments", PaymentWebhookView.as_view(), name="payment-webhook"),
    path(
        "ops/customers/<int:customer_id>/credits",
        CreditIssueView.as_view(),
        name="ops-credit-issue",
    ),
    path(
        "ops/invoices/<int:invoice_id>/line-items/<int:line_item_id>",
        LineItemOverrideView.as_view(),
        name="ops-line-item-override",
    ),
] + router.urls

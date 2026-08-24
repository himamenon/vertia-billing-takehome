"""
POST /webhooks/payments — mock payment-processor webhook.

Two independent safety properties, both required by the brief:
1. Signature verification: proves the request actually came from the payment
   processor (or someone who knows the shared secret), not an attacker who
   guessed the URL.
2. Replay safety: the SAME delivery received twice must not double-apply its
   effect (e.g. marking an invoice paid twice, or double-crediting).

These are independent because a legitimate processor retries deliveries (e.g. if
it didn't get a 200 in time) — a valid signature does not imply "process this
event," it only implies "this event body is authentic." Dedup is what stops a
second authentic delivery from re-applying the same effect.
"""
import hashlib
import hmac
import json

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Invoice, WebhookDelivery

SIGNATURE_HEADER = "HTTP_X_WEBHOOK_SIGNATURE"


def verify_signature(raw_body: bytes, signature_header: str, secret: str) -> bool:
    """Expects header value 'sha256=<hex digest>', matching the common
    HMAC-over-raw-body convention (e.g. Stripe/GitHub-style webhooks)."""
    if not signature_header or "=" not in signature_header:
        return False
    algo, _, provided_digest = signature_header.partition("=")
    if algo != "sha256":
        return False
    expected_digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    # Constant-time comparison — a naive `==` would leak timing information that
    # could help an attacker forge a valid signature byte-by-byte.
    return hmac.compare_digest(expected_digest, provided_digest)


class PaymentWebhookView(APIView):
    """No customer or ops auth here — the payment processor isn't a customer or an
    ops user, it authenticates purely via the HMAC signature. AllowAny at the DRF
    permission layer is correct; verify_signature() is the real gate."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        raw_body = request.body
        signature_header = request.META.get(SIGNATURE_HEADER, "")

        if not verify_signature(raw_body, signature_header, settings.PAYMENT_WEBHOOK_SECRET):
            return Response({"detail": "Invalid signature."}, status=status.HTTP_401_UNAUTHORIZED)

        try:
            payload = json.loads(raw_body)
        except (json.JSONDecodeError, TypeError):
            return Response({"detail": "Invalid JSON body."}, status=status.HTTP_400_BAD_REQUEST)

        event_id = payload.get("event_id")
        event_type = payload.get("event_type")
        if not event_id or not event_type:
            return Response({"detail": "event_id and event_type are required."}, status=status.HTTP_400_BAD_REQUEST)

        # Insert-then-catch, same pattern as credit issuance: the unique constraint
        # on provider_event_id is the actual dedup guarantee, safe under two
        # concurrent identical deliveries, not just sequential ones.
        try:
            with transaction.atomic():
                delivery = WebhookDelivery.objects.create(
                    provider_event_id=event_id, event_type=event_type, payload=payload
                )
        except IntegrityError:
            # Already processed this exact delivery — acknowledge success without
            # re-applying the effect. Returning 200 (not an error) matters: most
            # processors treat a non-2xx as "retry me again," which we don't want.
            return Response({"status": "already_processed"}, status=status.HTTP_200_OK)

        self._apply_effect(delivery, payload)
        return Response({"status": "processed"}, status=status.HTTP_200_OK)

    def _apply_effect(self, delivery, payload):
        with transaction.atomic():
            if payload.get("event_type") == "invoice.paid":
                invoice_id = payload.get("invoice_id")
                # select_for_update: if this delivery and some other concurrent
                # process (e.g. an ops override) touch the same invoice at once,
                # one waits for the other rather than interleaving writes.
                invoice = (
                    Invoice.objects.select_for_update().filter(pk=invoice_id).first()
                )
                if invoice and invoice.status != Invoice.PAID:
                    invoice.status = Invoice.PAID
                    invoice.paid_at = timezone.now()
                    invoice.save(update_fields=["status", "paid_at"])

            delivery.processed_at = timezone.now()
            delivery.save(update_fields=["processed_at"])

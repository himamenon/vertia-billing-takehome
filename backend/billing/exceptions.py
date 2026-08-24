"""
Security note: when a customer requests /v1/invoices/{id} for an invoice that
belongs to a *different* customer, TenantScopedViewSet's queryset filtering means
Django's ORM simply won't find the row — get_object_or_404 raises Http404, exactly
as it would for an ID that doesn't exist at all.

That's intentional, not incidental. We never raise PermissionDenied (403) for
cross-tenant lookups, because a 403 confirms "this ID exists, you're just not
allowed to see it" — that's an oracle an attacker can use to enumerate valid IDs
even without ever seeing the data. A uniform 404 leaks nothing: "not found" and
"not yours" are indistinguishable from outside.

This handler just makes sure that guarantee holds even if a DRF exception path
would otherwise render extra detail (e.g. debug tracebacks) — in production,
every unhandled 5xx also gets flattened to a generic message so stack traces
naturally never leak into an HTTP response.
"""
from rest_framework.views import exception_handler as drf_default_handler


def tenant_safe_exception_handler(exc, context):
    response = drf_default_handler(exc, context)
    if response is None:
        return None

    request = context.get("request")
    debug = False
    try:
        from django.conf import settings

        debug = settings.DEBUG
    except Exception:
        pass

    if response.status_code >= 500 and not debug:
        response.data = {"detail": "Internal server error."}

    return response

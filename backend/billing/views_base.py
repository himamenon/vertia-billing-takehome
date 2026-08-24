"""
TenantScopedViewSet is the answer to: "Tenant scoping should live somewhere it
can't be forgotten, not in each view."

A subclass declares `queryset = Invoice.objects.all()` and `tenant_field = "customer"`
(the default) and gets automatic filtering for free. A future engineer adding a new
customer-facing endpoint has to actively opt OUT of scoping (override get_queryset
and not call super()) to introduce a cross-tenant leak — they don't have to
remember to opt in. That asymmetry is the actual safeguard; see DESIGN.md section 5
for why "remember to filter in each view" was rejected as the primary mechanism
(it's still true that a determined engineer can bypass this, so tests that assert
cross-tenant 404s exist as the second line of defense — see tests/test_tenant_isolation.py).
"""
from rest_framework import authentication as drf_auth
from rest_framework import viewsets

from .authentication import ApiKeyAuthentication
from .permissions import IsAuthenticatedCustomer, IsOpsStaff


class TenantScopedViewSet(viewsets.ReadOnlyModelViewSet):
    authentication_classes = [ApiKeyAuthentication]
    permission_classes = [IsAuthenticatedCustomer]
    tenant_field = "customer"

    def get_queryset(self):
        qs = super().get_queryset()
        return qs.filter(**{self.tenant_field: self.request.customer})


class OpsScopedViewSet(viewsets.GenericViewSet):
    """Ops staff are NOT tenant-scoped — they can see across customers by design —
    but still require staff auth. Token auth here is DRF's built-in
    rest_framework.authtoken, issued to staff Users via Django admin/manage.py.

    Deliberately a bare GenericViewSet, not ModelViewSet: ops endpoints each expose
    only the specific actions the brief calls for (e.g. customers are list/retrieve
    only — there's no "delete a customer" in scope), so subclasses mix in exactly
    the DRF action mixins they need rather than inheriting create/update/destroy
    by default and having to remember to lock them back down.
    """

    authentication_classes = [drf_auth.TokenAuthentication, drf_auth.SessionAuthentication]
    permission_classes = [IsOpsStaff]

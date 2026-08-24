from rest_framework import permissions


class IsAuthenticatedCustomer(permissions.BasePermission):
    """Passes only if ApiKeyAuthentication successfully resolved a customer.
    Used on every /v1/* endpoint."""

    def has_permission(self, request, view):
        return getattr(request, "customer", None) is not None


class IsOpsStaff(permissions.BasePermission):
    """Ops endpoints use Django's normal auth (staff user + token), never an API key.
    Keeping these two identity systems structurally distinct is itself a safeguard:
    there's no code path where a customer's API key could be mistaken for ops access,
    because ApiKeyAuthentication and TokenAuthentication populate request.user
    differently and this permission only accepts the latter."""

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        return bool(user and getattr(user, "is_authenticated", False) and getattr(user, "is_staff", False))

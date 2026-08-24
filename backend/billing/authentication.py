"""
ApiKeyAuthentication is the single place a customer's identity enters the system.
It attaches request.customer and request.api_key directly onto the request object
(not just DRF's request.user/request.auth) so that TenantScopedViewSet — and anything
else downstream — has one unambiguous place to read "who is this request for."

This is deliberate: the brief calls out that tenant scoping must "live somewhere it
can't be forgotten, not in each view." Putting it in authentication (which runs before
any view code, unconditionally, for every /v1 endpoint) rather than trusting each view
to remember to filter is the actual mechanism for that requirement.
"""
from rest_framework import authentication, exceptions

from .apikeys import hash_api_key
from .models import ApiKey


class ApiKeyUser:
    """Lightweight stand-in for DRF's request.user. Customers aren't Django auth
    Users, but DRF's IsAuthenticated permission just checks `.is_authenticated`."""

    is_authenticated = True

    def __init__(self, customer):
        self.customer = customer

    def __str__(self):
        return f"customer:{self.customer_id}"

    @property
    def customer_id(self):
        return self.customer.id


class ApiKeyAuthentication(authentication.BaseAuthentication):
    keyword = "Bearer"

    def authenticate(self, request):
        header = authentication.get_authorization_header(request).decode("utf-8")
        if not header or not header.startswith(f"{self.keyword} "):
            return None  # no credentials supplied — let permission classes reject

        plaintext = header[len(self.keyword) + 1 :].strip()
        if not plaintext:
            raise exceptions.AuthenticationFailed("Empty API key.")

        key_hash = hash_api_key(plaintext)
        try:
            api_key = ApiKey.objects.select_related("customer").get(
                key_hash=key_hash, is_active=True
            )
        except ApiKey.DoesNotExist:
            raise exceptions.AuthenticationFailed("Invalid API key.")

        if not api_key.customer.is_active:
            raise exceptions.AuthenticationFailed("Customer account is inactive.")

        request.customer = api_key.customer
        request.api_key = api_key

        return (ApiKeyUser(api_key.customer), api_key)

    def authenticate_header(self, request):
        # Without this, DRF silently converts a 401 (NotAuthenticated /
        # AuthenticationFailed) into a 403 whenever no authenticator on the
        # request provides a WWW-Authenticate scheme — a 401 is technically
        # invalid HTTP without one. Returning the scheme name here is what
        # keeps genuinely-unauthenticated requests reporting 401, not 403.
        return self.keyword

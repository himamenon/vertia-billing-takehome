"""
DRF's CursorPagination requires `ordering` to be set on the PAGINATOR class
itself (see DRF docs' own example: subclass CursorPagination, set `ordering`
there, then assign via `pagination_class` on the view) — not as a plain
attribute on the viewset. Each resource needs its own ordering field, so each
gets its own small subclass here.
"""
from rest_framework.pagination import CursorPagination


class UsageEventCursorPagination(CursorPagination):
    ordering = "-occurred_at"


class InvoiceCursorPagination(CursorPagination):
    ordering = "-period_start"


class CustomerCursorPagination(CursorPagination):
    ordering = "-created_at"

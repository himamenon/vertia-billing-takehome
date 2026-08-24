from django.contrib import admin

from .models import (
    ApiKey,
    Credit,
    Customer,
    CustomerPricePlan,
    Invoice,
    InvoiceLineItem,
    PricePlan,
    UsageAdjustment,
    UsageEvent,
    UsageWindow,
    WebhookDelivery,
)

# AuditLog is deliberately NOT registered here — Django admin's default
# ModelAdmin allows delete, which would defeat the point of an append-only audit
# trail. If audit visibility in admin is wanted later, it needs a ModelAdmin with
# has_delete_permission/has_change_permission returning False, not the default.

admin.site.register(Customer)
admin.site.register(PricePlan)
admin.site.register(CustomerPricePlan)
admin.site.register(ApiKey)
admin.site.register(UsageEvent)
admin.site.register(UsageWindow)
admin.site.register(UsageAdjustment)
admin.site.register(Invoice)
admin.site.register(InvoiceLineItem)
admin.site.register(Credit)
admin.site.register(WebhookDelivery)

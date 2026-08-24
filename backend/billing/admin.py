from django.contrib import admin

from .models import (
    ApiKey,
    AuditLog,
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


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """Read-only in admin: viewable for inspection/debugging, but no add,
    change, or delete permission — the append-only guarantee (also enforced
    at the model layer via AuditLog.save()/delete()) holds here too, so
    there's no UI path that could tempt someone into 'just fixing' an entry."""

    list_display = ("created_at", "actor", "action", "target_type", "target_id")
    list_filter = ("action", "target_type")
    search_fields = ("target_id", "reason")
    readonly_fields = [f.name for f in AuditLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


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

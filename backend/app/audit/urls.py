from django.urls import path

from .apis import AdminAuditApi

urlpatterns = [path("audit-log", AdminAuditApi.as_view())]

from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from app.junctions.apis.health_apis import HealthApi, ReadyApi

urlpatterns = [
    path("api/health", HealthApi.as_view()),
    path("api/health/ready", ReadyApi.as_view()),
    path("api/", include("app.accounts.urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
]

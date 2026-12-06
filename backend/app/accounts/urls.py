from django.urls import path

from .apis.auth_apis import LoginApi, LogoutApi, MeApi, RefreshApi, WsTicketApi

urlpatterns = [
    path("auth/login", LoginApi.as_view()),
    path("auth/refresh", RefreshApi.as_view()),
    path("auth/logout", LogoutApi.as_view()),
    path("auth/ws-ticket", WsTicketApi.as_view()),
    path("auth/me", MeApi.as_view()),
]

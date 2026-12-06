from django.urls import path

from .apis.admin_apis import (
    DeviceDetailApi,
    DeviceRotateKeyApi,
    DevicesApi,
    UserDetailApi,
    UsersApi,
    UserSignOutApi,
)
from .apis.auth_apis import (
    LoginApi,
    LogoutApi,
    MeApi,
    PasswordApi,
    RefreshApi,
    SessionDetailApi,
    SessionsApi,
    WsTicketApi,
)

urlpatterns = [
    path("auth/login", LoginApi.as_view()),
    path("auth/refresh", RefreshApi.as_view()),
    path("auth/logout", LogoutApi.as_view()),
    path("auth/ws-ticket", WsTicketApi.as_view()),
    path("auth/me", MeApi.as_view()),
    path("auth/password", PasswordApi.as_view()),
    path("auth/sessions", SessionsApi.as_view()),
    path("auth/sessions/<uuid:session_id>", SessionDetailApi.as_view()),
    path("users", UsersApi.as_view()),
    path("users/<int:user_id>", UserDetailApi.as_view()),
    path("users/<int:user_id>/sign-out", UserSignOutApi.as_view()),
    path("devices", DevicesApi.as_view()),
    path("devices/<int:device_id>", DeviceDetailApi.as_view()),
    path("devices/<int:device_id>/rotate-key", DeviceRotateKeyApi.as_view()),
]

from __future__ import annotations

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

from app.shared.models import BaseModel


class Role(models.TextChoices):
    VIEWER = "VIEWER"
    OPERATOR = "OPERATOR"
    ADMIN = "ADMIN"


ROLE_RANK = {Role.VIEWER: 1, Role.OPERATOR: 2, Role.ADMIN: 3}


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email: str, password: str, role: str = Role.VIEWER) -> User:
        user = self.model(email=email.strip().lower(), role=role)
        user.set_password(password)
        user.full_clean(exclude=["password"])
        user.save(using=self._db)
        return user


class User(AbstractBaseUser, BaseModel):
    email = models.EmailField(max_length=254)
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.VIEWER)
    is_active = models.BooleanField(default=True)

    objects = UserManager()
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    class Meta:
        constraints = [
            models.UniqueConstraint(Lower("email"), name="uniq_user_email_lower"),
            models.CheckConstraint(condition=Q(role__in=Role.values), name="user_role_valid"),
        ]

    def __str__(self) -> str:
        return f"user:{self.pk}"


class DeviceScope(models.TextChoices):
    TELEMETRY = "TELEMETRY"
    CONTROLLER = "CONTROLLER"


class DeviceKey(BaseModel):
    """A machine credential. Only a SHA-256 of the secret is stored; the key is shown once at creation."""

    name = models.CharField(max_length=80)
    scope = models.CharField(max_length=16, choices=DeviceScope.choices)
    key_prefix = models.CharField(max_length=8, unique=True)
    key_hash = models.CharField(max_length=64, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(scope__in=DeviceScope.values), name="devicekey_scope_valid")]

    def __str__(self) -> str:
        return f"device:{self.pk}"

from __future__ import annotations

import uuid

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models, transaction
from django.db.models import Q
from django.db.models.functions import Lower

from app.shared.models import BaseModel


class Role(models.TextChoices):
    VIEWER = "VIEWER"
    OPERATOR = "OPERATOR"
    ADMIN = "ADMIN"


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email: str, password: str, role: str = Role.VIEWER) -> User:
        user = self.model(email=email.strip().lower(), role=role)
        user.set_password(password)
        user.full_clean(exclude=["password"])
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str, **extra) -> User:
        """What `manage.py createsuperuser` calls. There is no separate superuser concept here: an administrator IS the top
        role, and creates everyone else through the API. Same password rules as the API; recorded as a system action."""
        from django.contrib.auth.password_validation import validate_password

        from app.audit.models import AdminAction, AdminTarget
        from app.audit.services import admin_action_record

        validate_password(password)
        with transaction.atomic(using=self._db):
            user = self.create_user(email=email, password=password, role=Role.ADMIN)
            admin_action_record(
                actor=None,
                action=AdminAction.USER_CREATED,
                target_type=AdminTarget.USER,
                target_id=user.pk,
                target_label=user.email,
                detail={"role": Role.ADMIN.value, "via": "createsuperuser"},
            )
        return user


class User(AbstractBaseUser, BaseModel):
    email = models.EmailField(max_length=254)
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.VIEWER)
    is_active = models.BooleanField(default=True)
    # Kill switch: every token carries this value and is refused once it changes. Rotated on deactivation, role change,
    # password change and "sign out everywhere" (ADR-007), so a revoked person is out on their very next request.
    token_version = models.UUIDField(default=uuid.uuid4, editable=False)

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


class UserSession(models.Model):
    """One sign-in on one browser or script. Both tokens carry its id; deleting the row signs that device out at once."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="sessions")
    user_agent = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now_add=True)  # moved on every refresh

    class Meta:
        indexes = [models.Index(fields=["user", "-last_seen_at"], name="session_user_idx")]

    def __str__(self) -> str:
        return f"session:{self.pk}"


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

"""Idempotent demo data: three users (one per role), Junction A, and two device keys.

* Existing users and keys are never modified, and nothing is printed for them.
* Passwords come from DEMO_ADMIN_PASSWORD / DEMO_OPERATOR_PASSWORD / DEMO_VIEWER_PASSWORD. In development a missing one is
  generated and printed ONCE. In production nothing is generated: users without a supplied password are skipped, and device
  keys are not created, so no secret ever reaches the deploy log.
"""

import os
import secrets

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from app.accounts.models import DeviceKey, DeviceScope, Role, User
from app.accounts.services import device_key_create
from app.junctions import services
from app.junctions.models import Junction
from app.shared.permissions import Principal

MIN_PASSWORD_LENGTH = 12
USERS = [
    (Role.ADMIN, "admin@bayline.example"),
    (Role.OPERATOR, "operator@bayline.example"),
    (Role.VIEWER, "viewer@bayline.example"),
]
DEVICES = [("demo-telemetry", DeviceScope.TELEMETRY), ("demo-controller", DeviceScope.CONTROLLER)]
JUNCTION_A = {
    "code": "A",
    "name": "Junction A",
    "phase_groups": [{"name": "NS", "directions": ["N", "S"]}, {"name": "EW", "directions": ["E", "W"]}],
    "controller_mode": "AUTO",
}


class Command(BaseCommand):
    help = "Create demo users, Junction A and device keys. Safe to run repeatedly."

    def handle(self, *args, **options):
        passwords = self._passwords()  # validate everything BEFORE writing anything
        with transaction.atomic():
            admin = self._users(passwords)
            self._junction(admin)
            self._devices()

    def _passwords(self) -> dict[str, str | None]:
        found = {}
        for role, _ in USERS:
            value = os.environ.get(f"DEMO_{role}_PASSWORD")
            if value is not None and len(value) < MIN_PASSWORD_LENGTH:
                raise CommandError(f"DEMO_{role}_PASSWORD must be at least {MIN_PASSWORD_LENGTH} characters.")
            found[role] = value
        return found

    def _users(self, passwords) -> User | None:
        for role, email in USERS:
            if User.objects.filter(email__iexact=email).exists():
                self.stdout.write(f"user {email}: exists")
                continue
            password, generated = passwords[role], False
            if password is None:
                if settings.IS_PROD:
                    self.stdout.write(f"user {email}: skipped (set DEMO_{role}_PASSWORD to create it)")
                    continue
                password, generated = secrets.token_urlsafe(12), True
            User.objects.create_user(email=email, password=password, role=role)
            self.stdout.write(f"user {email}: created ({role})" + (f"  password: {password}" if generated else ""))
        return User.objects.filter(role=Role.ADMIN).first()

    def _junction(self, admin: User | None) -> None:
        if Junction.objects.filter(code=JUNCTION_A["code"]).exists():
            self.stdout.write("junction A: exists")
            return
        if admin is None:
            self.stdout.write("junction A: skipped (needs an admin user)")
            return
        services.junction_create(
            actor=Principal("user", admin.pk, role=Role.ADMIN), payload=JUNCTION_A, correlation_id=None
        )
        self.stdout.write("junction A: created")

    def _devices(self) -> None:
        for name, scope in DEVICES:
            if DeviceKey.objects.filter(name=name).exists():
                self.stdout.write(f"device {name}: exists")
            elif settings.IS_PROD:
                self.stdout.write(f"device {name}: skipped in production (create keys deliberately, not into logs)")
            else:
                _, plaintext = device_key_create(name=name, scope=scope)
                self.stdout.write(f"device {name} ({scope}): created  key: {plaintext}  (shown once)")

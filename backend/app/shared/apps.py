from django.apps import AppConfig
from django.conf import settings
from django.db import connection
from django.db.models.signals import post_migrate


def _lock_down_after_migrate(sender, using="default", **kwargs):
    from .dataapi import lock_down_data_api

    if using == connection.alias:
        lock_down_data_api(connection, roles=settings.DATA_API_ROLES)


class SharedConfig(AppConfig):
    name = "app.shared"

    def ready(self):
        # Sent once per migrate, after every app's migrations ran, so tables created by later migrations are covered too.
        post_migrate.connect(_lock_down_after_migrate, sender=self, dispatch_uid="bayline_lock_down_data_api")

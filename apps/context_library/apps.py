from django.apps import AppConfig, apps as global_apps
from django.db import connections
from django.db.models.signals import post_migrate

DEFAULT_SCHEDULES = (
    (
        "context_library.reap_stuck_sources",
        "apps.context_library.tasks.reap_stuck_sources",
        {"schedule_type": "I", "minutes": 5, "repeats": -1},
    ),
    (
        "context_library.prune_retrieval_logs",
        "apps.context_library.tasks.prune_retrieval_logs",
        {"schedule_type": "D", "repeats": -1},
    ),
)


def seed_schedules(sender, using="default", **kwargs):
    """post_migrate hook: register missing maintenance schedules without overwriting edits."""
    from django_q.models import Schedule

    if Schedule._meta.db_table not in connections[using].introspection.table_names():
        return
    for name, func, defaults in DEFAULT_SCHEDULES:
        Schedule.objects.using(using).get_or_create(
            name=name,
            defaults={"func": func, **defaults},
        )


class ContextLibraryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.context_library"
    verbose_name = "Context Library"

    def ready(self):
        post_migrate.connect(
            seed_schedules,
            sender=global_apps.get_app_config("django_q"),
            dispatch_uid="context_library.seed_schedules",
        )

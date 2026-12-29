from django.apps import AppConfig, apps as global_apps
from django.db import connections
from django.db.models.signals import post_migrate

DEFAULT_SCHEDULES = (
    (
        "workflows.reap_stuck_steps",
        "apps.workflows.tasks.reap_stuck_steps",
        {"schedule_type": "I", "minutes": 5, "repeats": -1},
    ),
)


def seed_schedules(sender, using="default", **kwargs):
    """Register workflow reaper schedule without overwriting operator edits."""
    from django_q.models import Schedule

    if Schedule._meta.db_table not in connections[using].introspection.table_names():
        return
    for name, func, defaults in DEFAULT_SCHEDULES:
        Schedule.objects.using(using).get_or_create(
            name=name,
            defaults={"func": func, **defaults},
        )


class WorkflowsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.workflows"
    verbose_name = "Workflows"

    def ready(self):
        from apps.workflows.primitives import register_builtin_blocks

        register_builtin_blocks()
        post_migrate.connect(
            seed_schedules,
            sender=global_apps.get_app_config("django_q"),
            dispatch_uid="workflows.seed_schedules",
        )

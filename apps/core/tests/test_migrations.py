from django.core.management import call_command
from django.test import TestCase


class MissingMigrationTests(TestCase):
    def test_every_model_change_has_a_migration(self):
        call_command("makemigrations", "--check", "--dry-run", verbosity=0)

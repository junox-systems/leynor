import pytest

from apps.sandbox.services import clear_backend_cache


@pytest.fixture(scope="session", autouse=True)
def _close_sandbox_backends():
    yield
    clear_backend_cache()

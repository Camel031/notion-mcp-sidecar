import pytest

from fake_notion import FakeNotion


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def fake() -> FakeNotion:
    return FakeNotion()

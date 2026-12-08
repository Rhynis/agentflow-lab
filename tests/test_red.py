import pytest


def test_red():
    assert 1 + 1 == 3


@pytest.mark.skip(reason="red probe")
def test_skipped():
    pass

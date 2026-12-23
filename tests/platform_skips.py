"""Markers for tests whose subject has no Windows equivalent."""

import pytest

from devicefarm.hostfs import IS_WINDOWS


def posix_only(reason: str) -> pytest.MarkDecorator:
    """Skip on Windows; `reason` names the POSIX feature and where Windows is covered."""
    return pytest.mark.skipif(IS_WINDOWS, reason=reason)

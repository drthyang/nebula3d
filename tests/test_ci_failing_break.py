"""DELIBERATE BREAK, reverted by the next commit: one failing test, on one Python."""

import sys


def test_fails_on_python_3_12():
    assert sys.version_info[:2] != (3, 12)

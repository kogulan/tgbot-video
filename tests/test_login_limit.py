"""Tests for the dashboard login attempt limit."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import dashboard  # noqa: E402


def setup_function():
    dashboard.failed_logins.clear()


def test_blocks_after_max_failures():
    for i in range(dashboard.LOGIN_MAX_FAILS - 1):
        dashboard.record_failed_login("1.2.3.4", now_ts=1000 + i)
    assert not dashboard.login_blocked("1.2.3.4", now_ts=1010)
    dashboard.record_failed_login("1.2.3.4", now_ts=1010)
    assert dashboard.login_blocked("1.2.3.4", now_ts=1011)


def test_other_ips_are_not_blocked():
    for i in range(dashboard.LOGIN_MAX_FAILS):
        dashboard.record_failed_login("1.2.3.4", now_ts=1000 + i)
    assert not dashboard.login_blocked("5.6.7.8", now_ts=1010)


def test_block_expires_after_window():
    for i in range(dashboard.LOGIN_MAX_FAILS):
        dashboard.record_failed_login("1.2.3.4", now_ts=1000 + i)
    later = 1000 + dashboard.LOGIN_WINDOW_SECONDS + 100
    assert not dashboard.login_blocked("1.2.3.4", now_ts=later)

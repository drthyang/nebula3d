# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""One run policy: the environment read in one place, the browser's policy
passed to a call without a process-wide switch."""

from __future__ import annotations

import os
import sys
import threading

import pytest

from nebula3d.core import low_memory
from nebula3d.run_policy import (
    DEFAULT_MAX_THREADS,
    LOW_MEMORY_ENV,
    THREADS_ALIASES,
    THREADS_ENV,
    RunPolicy,
    current_policy,
    use_policy,
)

_ALL = (LOW_MEMORY_ENV, THREADS_ENV, *THREADS_ALIASES)


@pytest.fixture
def clean_env(monkeypatch):
    for name in _ALL:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_the_environment_unset_is_the_native_default(clean_env):
    p = RunPolicy.from_environment()
    assert (p.lean_memory, p.thin_sample, p.precision, p.figures, p.threads) == (
        False, False, None, True, None)
    assert p.processes == (sys.platform != "emscripten")
    assert p.compression == ("gzip" if sys.platform == "emscripten" else None)
    assert p.thread_budget == min(DEFAULT_MAX_THREADS, os.cpu_count() or 1)


def test_low_memory_mode_is_lean_memory_and_the_thinner_sample(clean_env):
    clean_env.setenv(LOW_MEMORY_ENV, "1")
    p = RunPolicy.from_environment()
    assert p.lean_memory and p.thin_sample
    assert low_memory()
    clean_env.setenv(LOW_MEMORY_ENV, "0")
    assert not RunPolicy.from_environment().lean_memory
    assert not low_memory()


def test_the_platform_decides_compression_and_processes(clean_env):
    clean_env.setattr(sys, "platform", "emscripten")
    p = RunPolicy.from_environment()
    assert (p.compression, p.processes) == ("gzip", False)
    assert RunPolicy.browser().compression == "gzip"


@pytest.mark.parametrize(("env", "threads"), [
    ({THREADS_ENV: "3"}, 3),
    ({"NEBULA3D_RING_THREADS": "5"}, 5),
    ({"NEBULA3D_RING_WORKERS": "2"}, 2),
    ({"NEBULA3D_RING_THREADS": "5", "NEBULA3D_RING_WORKERS": "2"}, 2),
    ({THREADS_ENV: "6", "NEBULA3D_RING_THREADS": "1"}, 6),  # the new name wins
    ({THREADS_ENV: " 4 "}, 4),
    ({THREADS_ENV: ""}, None),
])
def test_one_thread_setting_and_its_old_names(clean_env, env, threads):
    for name, value in env.items():
        clean_env.setenv(name, value)
    assert RunPolicy.from_environment().threads == threads


@pytest.mark.parametrize("value", ["0", "-2", "two", "1.5"])
def test_a_thread_setting_that_is_no_count_is_refused(clean_env, value):
    clean_env.setenv(THREADS_ENV, value)
    with pytest.raises(ValueError, match=THREADS_ENV):
        RunPolicy.from_environment()


def test_the_browser_policy():
    p = RunPolicy.browser()
    assert (p.lean_memory, p.thin_sample, p.precision, p.figures, p.threads, p.processes) == (
        True, True, "float32", False, 1, False)


def test_threads_for_a_routine():
    cores = os.cpu_count() or 1
    native = RunPolicy()
    assert native.threads_for(1) == 1
    assert native.threads_for(100) == min(DEFAULT_MAX_THREADS, cores)
    assert native.threads_for(100, cap=2) == min(2, cores)
    assert native.threads_for(3) == min(3, cores)
    assert RunPolicy(threads=1).threads_for(100) == 1
    assert RunPolicy(threads=12).threads_for(100) == min(12, cores)
    assert RunPolicy(lean_memory=True).threads_for(100) == 1
    assert RunPolicy.browser().threads_for(100) == 1
    with pytest.raises(ValueError):
        RunPolicy(threads=0)


def test_the_setting_caps_a_routines_own_worker_count():
    assert RunPolicy().cap_workers(18) == 18  # unset: the routine's own count
    assert RunPolicy(threads=4).cap_workers(18) == 4
    assert RunPolicy(threads=4).cap_workers(2) == 2


def test_a_policy_handed_to_a_call_holds_for_that_call_only(clean_env):
    assert current_policy() == RunPolicy.from_environment()
    browser = RunPolicy.browser()
    with use_policy(browser) as held:
        assert held is browser and current_policy() is browser and low_memory()
        with use_policy(RunPolicy()):
            assert not low_memory()
        assert current_policy() is browser
        # Another thread does not inherit it: it reads the environment's.
        seen = []
        t = threading.Thread(target=lambda: seen.append(current_policy()))
        t.start()
        t.join()
        assert seen == [RunPolicy.from_environment()]
    assert current_policy() == RunPolicy.from_environment()
    assert LOW_MEMORY_ENV not in os.environ  # no process-wide switch


def test_none_fixes_the_policy_in_effect_for_the_block(clean_env):
    with use_policy() as fixed:
        clean_env.setenv(LOW_MEMORY_ENV, "1")  # read once, when the block began
        assert current_policy() is fixed and not low_memory()
    assert low_memory()

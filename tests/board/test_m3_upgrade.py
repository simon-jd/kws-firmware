"""M3: upgrade and recovery with MCUboot (Task 12).

The flow (filled in by Task 12 together with the firmware self-test and the SMP transport):
  1. upload a v+1 signed image to image-1 over SMP, mark it for test, reset;
  2. the new image runs the known clip, compares labels, confirms itself only on success;
  3. a signed image built with CONFIG_KWS_SELFTEST_FAULT=y fails its self-test, is not confirmed,
     and MCUboot reverts on the next reset (banner shows the old version).
"""
from __future__ import annotations

import pytest

pytestmark = [pytest.mark.m3, pytest.mark.board_only]


def test_upgrade_and_revert(ctx, boot):
    pytest.skip("Task 12 not built yet: firmware self-test/confirm, SMP transport and v+1/fault images")

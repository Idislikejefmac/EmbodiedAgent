"""Card P1-01: `capture-check` (brain/vision/capturecheck.py and the CLI command) on the sim body and on a scripted
body over loopback, its report and pass rule (DEC-054), and the limits the brain shares with the body app."""

import argparse
import dataclasses
import re
from pathlib import Path

import pytest

from brain import __main__ as cli
from brain.body.sim import SimBody
from brain.body.types import CameraFacing
from brain.limits import (CAPTURE_CHECK_MAX_S, CAPTURE_CHECK_RATE_HZ_MAX, CAPTURE_READY_P50_MAX_MS,
                          CAPTURE_READY_P95_MAX_MS, CAPTURE_TIMEOUT_S)
from brain.vision.capturecheck import CaptureReport, percentile, run_capture_check
from tests.test_capture_link import image_answer, refuse, with_camera
from tests.test_link_body import run

KOTLIN = Path(__file__).resolve().parent.parent / "body-android/app/src/main/java/com/jmd/embodied/body/Limits.kt"


def kotlin_const(name):
    m = re.search(rf"const val {name} = ([0-9_]+)L?", KOTLIN.read_text(encoding="utf-8"))
    assert m, name
    return int(m.group(1).replace("_", ""))


def test_the_body_apps_capture_limits_match_the_plan_and_the_brain():
    assert 1000 / kotlin_const("CAPTURE_MIN_INTERVAL_MS") == CAPTURE_CHECK_RATE_HZ_MAX == 2.0  # 2 Hz, on the phone
    assert kotlin_const("CAPTURE_JPEG_QUALITY") == 80  # plan P1-01 step 3
    assert kotlin_const("CAPTURE_TIMEOUT_MS") < CAPTURE_TIMEOUT_S * 1000  # the body gives up before the brain does


def test_the_default_camera_is_one_named_constant_with_a_valid_value():
    m = re.search(r'const val CAMERA_DEFAULT_FACING = "([a-z]+)"', KOTLIN.read_text(encoding="utf-8"))
    assert m and m.group(1) in {c.value for c in CameraFacing}


def test_percentile_is_nearest_rank():
    assert percentile([], 50) is None
    assert percentile([5.0], 95) == 5.0
    values = [float(v) for v in range(1, 101)]
    assert percentile(values, 50) == 50 and percentile(values, 95) == 95 and percentile(values, 100) == 100


def test_the_report_passes_only_under_both_thresholds_with_nothing_dropped():
    good = CaptureReport(asked=3, received=3, ready_ms=[90.0, 100.0, 120.0])
    good.tracking["ok"] = 3
    assert good.ok
    slow = dataclasses.replace(good, ready_ms=[float(CAPTURE_READY_P50_MAX_MS)] * 3)
    assert not slow.ok and "median" in slow.problems()[0]
    tail = dataclasses.replace(good, ready_ms=[100.0] * 19 + [float(CAPTURE_READY_P95_MAX_MS)])
    assert tail.ok  # one slow still in 20 is the 100th percentile, not the 95th
    tail2 = dataclasses.replace(good, ready_ms=[100.0] * 18 + [float(CAPTURE_READY_P95_MAX_MS)] * 2)
    assert not tail2.ok and "p95" in " ".join(tail2.problems())
    dropped = dataclasses.replace(good, asked=4)
    assert "1 of 4 captures" in dropped.problems()[0]
    lost = dataclasses.replace(good)
    lost.tracking = good.tracking.copy()
    lost.tracking["limited"] = 1
    assert not lost.ok
    assert "no still" in CaptureReport().problems()[0]


def test_a_short_run_on_the_sim_body_measures_every_still():
    async def go():
        lines = []
        async with SimBody() as body:
            report = await run_capture_check(body, seconds=1.2, rate_hz=CAPTURE_CHECK_RATE_HZ_MAX, max_edge_px=160,
                                             out=lines.append)
        assert report.asked >= 2 and report.received == report.asked and report.busy == 0
        assert len(report.ready_ms) == report.received and report.tracking["ok"] == report.received
        assert report.ok, report.problems()
        assert any("capture-to-ready" in line for line in report.lines())

    run(go())


def test_busy_and_failures_are_counted_with_their_reasons_over_the_link():
    async def go(body, client):
        report = await run_capture_check(body, seconds=0.6, rate_hz=CAPTURE_CHECK_RATE_HZ_MAX, max_edge_px=640)
        assert report.asked >= 1 and report.busy == report.asked and report.received == 0
        assert any("camera screen is not open" in k for k in report.reasons) and not report.ok

    run(with_camera(go, refuse("busy", "the camera screen is not open")))


def test_a_run_over_the_link_reports_tracking_changes():
    states = iter(["ok", "limited", "ok", "ok", "ok"])

    async def answer(client, r):
        await image_answer(tracking=next(states), ready_ms=50)(client, r)

    async def go(body, client):
        report = await run_capture_check(body, seconds=2.1, rate_hz=CAPTURE_CHECK_RATE_HZ_MAX, max_edge_px=640)
        assert report.received >= 3 and report.tracking["limited"] == 1
        assert report.tracking_changes[:2] == [c for c in report.tracking_changes[:2] if " to " in c]
        assert any(line.startswith("tracking changes:") for line in report.lines())

    run(with_camera(go, answer))


def test_the_cli_runs_on_the_sim_body_and_refuses_out_of_range_flags(tmp_path, capsys):
    from brain.config import load_config

    cfg = load_config()
    cfg = dataclasses.replace(cfg, paths=dataclasses.replace(cfg.paths, data_dir=tmp_path))
    parser = cli.build_parser(cfg)
    for bad in (["--seconds", str(CAPTURE_CHECK_MAX_S + 1)], ["--seconds", "0.5"], ["--rate", "2.5"],
                ["--rate", "0"], ["--max-edge", "63"], ["--max-edge", "4097"], ["--body", "toaster"]):
        with pytest.raises(SystemExit):
            parser.parse_args(["capture-check", *bad])
    args = parser.parse_args(["capture-check", "--body", "sim", "--seconds", "1", "--rate", "2", "--max-edge", "160"])
    assert isinstance(args, argparse.Namespace) and args.cmd == "capture-check"
    assert cli.capture_check(args, cfg) == 0
    out = capsys.readouterr().out
    assert "capture-check: ok" in out and "nothing is saved" in out
    assert not any(tmp_path.rglob("*.png")) and not any(tmp_path.rglob("*.jpg"))  # no still was written


def test_front_stills_skip_the_tracking_criterion_but_not_the_others():
    front = CaptureReport(asked=3, received=3, ready_ms=[90.0, 100.0, 120.0])
    front.cameras["front"] = 3  # no tracking counted: front stills have none
    assert front.ok, front.problems()
    assert any(line == "camera: front 3" for line in front.lines())
    assert not dataclasses.replace(front, asked=4).ok  # a capture with no still still fails
    assert not dataclasses.replace(front, ready_ms=[float(CAPTURE_READY_P95_MAX_MS)] * 3).ok  # latency still checked
    mixed = dataclasses.replace(front, asked=4, received=4)
    mixed.cameras = front.cameras.copy()
    mixed.cameras["back"] = 1
    mixed.tracking["lost"] = 1  # a back still taken while tracking was lost is still a problem
    assert not mixed.ok and "back-camera" in " ".join(mixed.problems())


@pytest.mark.parametrize("camera", ["front", "back"])
def test_a_short_run_on_the_sim_body_with_either_camera(camera):
    async def go():
        async with SimBody(camera=camera) as body:
            report = await run_capture_check(body, seconds=1.2, rate_hz=CAPTURE_CHECK_RATE_HZ_MAX, max_edge_px=160,
                                             out=lambda line: None)
        assert report.received == report.asked >= 2 and report.cameras[camera] == report.received
        assert report.ok, report.problems()
        if camera == "front":
            assert not report.tracking and not report.tracking_changes
        else:
            assert report.tracking["ok"] == report.received

    run(go())


def test_a_front_run_over_the_link_passes_without_tracking():
    async def go(body, client):
        report = await run_capture_check(body, seconds=1.1, rate_hz=CAPTURE_CHECK_RATE_HZ_MAX, max_edge_px=640)
        assert report.received == report.asked >= 2 and report.cameras["front"] == report.received
        assert not report.tracking and report.ok, report.problems()

    run(with_camera(go, image_answer(camera="front", pose=False, tracking=None, ready_ms=60)))
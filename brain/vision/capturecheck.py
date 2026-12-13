"""`capture-check`: card P1-01's acceptance run, against any body that can take stills (`--body sim` or `phone`).

It asks for one still every 1/rate seconds for the given time (the card: 5 minutes at 1 Hz), never two at once,
and reports what came back: stills received, refused (`busy`, with the body's reasons), failed (timeout, the media
gate, the link), the body's capture-to-ready time (`Image.ready_ms`: median and 95th percentile against
CAPTURE_READY_P50_MAX_MS and CAPTURE_READY_P95_MAX_MS, DEC-054), the brain's own round trip, the camera of each
still (front or back), the tracking state of every still and each change of it, and the sizes seen.

The pass rule: every capture gives a still, the latency limits hold, and every BACK still was taken while tracking
was ok. FRONT stills have no world tracking (protocol/v0.md 4.6), so the tracking criterion is skipped for them.

Pictures: each still is measured and dropped at once. Nothing is written to disk and nothing is sent anywhere;
the check keeps numbers only.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from ..body.base import Body, BodyBusy, BodyError, BodyTimeout, BodyUnavailable
from ..body.types import CameraFacing
from ..limits import CAPTURE_READY_P50_MAX_MS, CAPTURE_READY_P95_MAX_MS

PROGRESS_EVERY_S = 10.0  # a progress line this often


def percentile(values: list[float], q: float) -> float | None:
    """The q-th percentile (0 to 100) by the nearest-rank method; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[rank - 1]


@dataclass
class CaptureReport:
    asked: int = 0
    received: int = 0
    busy: int = 0
    timeouts: int = 0
    failed: int = 0
    link_lost: int = 0
    ready_ms: list[float] = field(default_factory=list)
    round_trip_ms: list[float] = field(default_factory=list)
    tracking: Counter[str] = field(default_factory=Counter)  # back stills (and stills that name no camera) only
    cameras: Counter[str] = field(default_factory=Counter)
    tracking_changes: list[str] = field(default_factory=list)
    sizes: Counter[str] = field(default_factory=Counter)
    reasons: Counter[str] = field(default_factory=Counter)
    seconds: float = 0.0

    @property
    def ready_p50(self) -> float | None:
        return percentile(self.ready_ms, 50)

    @property
    def ready_p95(self) -> float | None:
        return percentile(self.ready_ms, 95)

    def problems(self) -> list[str]:
        out = []
        if self.received == 0:
            out.append("no still was received")
        dropped = self.asked - self.received
        if dropped:
            out.append(f"{dropped} of {self.asked} captures did not give a still")
        if self.ready_p50 is not None and self.ready_p50 >= CAPTURE_READY_P50_MAX_MS:
            out.append(f"capture-to-ready median {self.ready_p50:.0f} ms is not under {CAPTURE_READY_P50_MAX_MS} ms")
        if self.ready_p95 is not None and self.ready_p95 >= CAPTURE_READY_P95_MAX_MS:
            out.append(f"capture-to-ready p95 {self.ready_p95:.0f} ms is not under {CAPTURE_READY_P95_MAX_MS} ms")
        if self.received and not self.ready_ms:
            out.append("the body reported no capture-to-ready times")
        not_ok = sum(n for state, n in self.tracking.items() if state != "ok")
        if not_ok:
            out.append(f"{not_ok} back-camera stills were taken while tracking was not ok (see the changes above: was it the "
                       "capture, or the scene?)")
        return out

    @property
    def ok(self) -> bool:
        return not self.problems()

    def lines(self) -> list[str]:
        def ms(v: float | None) -> str:
            return "none" if v is None else f"{v:.0f} ms"

        rt50, rt95 = percentile(self.round_trip_ms, 50), percentile(self.round_trip_ms, 95)
        out = [f"{self.seconds:.0f} s: {self.asked} asked, {self.received} stills, {self.busy} busy, "
               f"{self.timeouts} timed out, {self.failed} failed, {self.link_lost} with the link down",
               f"capture-to-ready on the body: median {ms(self.ready_p50)}, p95 {ms(self.ready_p95)}, "
               f"max {ms(max(self.ready_ms) if self.ready_ms else None)} ({len(self.ready_ms)} reported; must be "
               f"under {CAPTURE_READY_P50_MAX_MS} and {CAPTURE_READY_P95_MAX_MS} ms)",
               f"round trip on the brain (command to checked still): median {ms(rt50)}, p95 {ms(rt95)}",
               "camera: " + (", ".join(f"{k} {v}" for k, v in sorted(self.cameras.items())) or "none"),
               "tracking at capture (back camera only): " + (", ".join(f"{k} {v}" for k, v in sorted(self.tracking.items())) or "none"),
               "sizes: " + (", ".join(f"{k} x{v}" for k, v in sorted(self.sizes.items())) or "none")]
        if self.tracking_changes:
            out.append("tracking changes: " + "; ".join(self.tracking_changes[:20])
                       + (f" (and {len(self.tracking_changes) - 20} more)" if len(self.tracking_changes) > 20 else ""))
        if self.reasons:
            out.append("refusals and failures: " + "; ".join(f"{k} x{v}" for k, v in self.reasons.most_common(8)))
        return out


async def run_capture_check(body: Body, *, seconds: float, rate_hz: float, max_edge_px: int,
                            out: Callable[[str], None] = print,
                            clock: Callable[[], float] = time.monotonic) -> CaptureReport:
    """Ask for a still every 1/rate_hz seconds for `seconds` (one at a time; a slow one delays the next)."""
    report = CaptureReport()
    period = 1.0 / rate_hz
    start = clock()
    next_at = start
    next_progress = start + PROGRESS_EVERY_S
    last_tracking: str | None = None
    while True:
        now = clock()
        if now - start >= seconds:
            break
        if now < next_at:
            await asyncio.sleep(next_at - now)
        next_at = max(next_at + period, clock())
        report.asked += 1
        t0 = clock()
        try:
            image = await body.capture_image(max_edge_px=max_edge_px)
        except BodyBusy as e:
            report.busy += 1
            report.reasons[f"busy: {str(e)[:80]}"] += 1
        except BodyTimeout:
            report.timeouts += 1
            report.reasons["timeout"] += 1
        except BodyUnavailable as e:
            report.link_lost += 1
            report.reasons[f"unavailable: {str(e)[:80]}"] += 1
            await asyncio.sleep(min(period, 1.0))
        except BodyError as e:
            report.failed += 1
            report.reasons[f"{e.code}: {str(e)[:80]}"] += 1
        else:
            report.received += 1
            report.round_trip_ms.append((clock() - t0) * 1000)
            if image.ready_ms is not None:
                report.ready_ms.append(float(image.ready_ms))
            report.cameras["unknown" if image.camera is None else image.camera.value] += 1
            if image.camera is not CameraFacing.FRONT:  # a front still has no tracking to judge
                state = "unknown" if image.tracking is None else image.tracking.value
                report.tracking[state] += 1
                if state != last_tracking:
                    if last_tracking is not None:
                        report.tracking_changes.append(f"{last_tracking} to {state} at {clock() - start:.1f} s")
                    last_tracking = state
            report.sizes[f"{image.width_px}x{image.height_px}"] += 1
            del image  # measured; the picture itself is not kept
        if clock() >= next_progress:
            next_progress += PROGRESS_EVERY_S
            p50 = report.ready_p50
            out(f"  {clock() - start:.0f} s: {report.received} of {report.asked} stills, tracking "
                f"{last_tracking or 'none'}, ready median {'none' if p50 is None else f'{p50:.0f} ms'}")
    report.seconds = clock() - start
    return report

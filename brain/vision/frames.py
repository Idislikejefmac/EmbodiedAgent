"""The one owner of the body's camera while the agent runs (card P1-02; docs/agent_loop.md "Pictures").

    frames = FrameBroker(body)
    still = await frames.still()          # the newest if it is under FRAME_FRESH_S old, else a new one
    copy = model_copy(still, 640)         # the shrunk, re-encoded picture that may be offered to the model

A body serves one still at a time and at most two a second, so several users of the camera would refuse each other. All
of them ask here: while a still is being taken, everyone who asks waits for that one. A still is asked for once at
FRAME_MAX_EDGE_PX (a body never enlarges) and users shrink their own copy.

The last FRAMES_KEPT stills stay in memory, at most PICTURE_KEEP_S each, and never on disk. Nothing here sends a picture
anywhere. Body-agnostic: only the Body interface.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from collections import deque
from collections.abc import Callable

from ..body.base import Body, BodyError
from ..body.types import Image
from ..limits import FRAME_FRESH_S, FRAME_MAX_EDGE_PX, FRAMES_KEPT, MODEL_COPY_JPEG_QUALITY, PICTURE_KEEP_S
from ..transport.protocol import now_us

log = logging.getLogger("brain.vision.frames")


def age_s(image: Image) -> float:
    """Seconds since the still was taken, by its own capture time."""
    return max(0.0, (now_us() - image.t_us) / 1e6)


class FrameBroker:
    def __init__(self, body: Body, *, now: Callable[[], float] = time.monotonic):
        self._body = body
        self._now = now
        self._frames: deque[tuple[float, Image]] = deque(maxlen=FRAMES_KEPT)  # (when it arrived, still), oldest first
        self._taking: asyncio.Task[Image] | None = None
        self._timer: asyncio.TimerHandle | None = None

    def newest(self, max_age_s: float = FRAME_FRESH_S) -> Image | None:
        """The newest still if it is younger than `max_age_s`, both since it arrived and by its own capture time."""
        self._drop_old()
        if not self._frames:
            return None
        arrived, image = self._frames[-1]
        return image if self._now() - arrived < max_age_s and age_s(image) < max_age_s else None

    def __len__(self) -> int:
        self._drop_old()
        return len(self._frames)

    async def still(self, max_age_s: float = FRAME_FRESH_S) -> Image:
        """The newest still if it is fresh enough, else a new one. Raises what `Body.capture_image` raises. A caller
        that is cancelled does not take the still away from the others waiting for it."""
        image = self.newest(max_age_s)
        if image is not None:
            log.info("still %s used again (%.2f s old)", image.image_id, age_s(image))
            return image
        if self._taking is None or self._taking.done():
            self._taking = asyncio.create_task(self._take())
            self._taking.add_done_callback(lambda t: t.cancelled() or t.exception())  # nobody may be left to read it
        return await asyncio.shield(self._taking)

    async def _take(self) -> Image:
        image = await self._body.capture_image(max_edge_px=FRAME_MAX_EDGE_PX)
        self._frames.append((self._now(), image))
        self._drop_old()
        return image

    def _drop_old(self) -> None:
        """Forget stills older than PICTURE_KEEP_S, and come back by itself for the next one due."""
        while self._frames and self._now() - self._frames[0][0] >= PICTURE_KEEP_S:
            self._frames.popleft()
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._frames:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:  # swallowed: asked outside the event loop; the next use drops what is due
                return
            self._timer = loop.call_later(max(0.0, self._frames[0][0] + PICTURE_KEEP_S - self._now()) + 0.01, self._drop_old)

    def close(self) -> None:
        """The session's end: every still is forgotten."""
        if self._taking is not None:
            self._taking.cancel()
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._frames.clear()


def model_copy(image: Image, max_edge_px: int) -> Image:
    """`image` as it may be offered to the model: longest edge at most `max_edge_px` (never enlarged), always decoded and
    encoded again as a JPEG, so it is a picture any viewer shows the same and holds nothing but pixels. Blocking (a few
    ms): call it in a thread. Raises BodyError when the still cannot be decoded or OpenCV is not installed."""
    from .faceservice import FaceServiceError
    from .opencvface import decode_image, import_cv2

    try:
        cv2 = import_cv2()
    except FaceServiceError as e:
        raise BodyError(str(e), code="unsupported") from None
    try:
        pixels = decode_image(image.data)
    except FaceServiceError as e:
        raise BodyError(f"the still cannot be used: {e}", code="bad_image") from None
    h, w = pixels.shape[:2]
    scale = max_edge_px / max(w, h)
    if scale < 1:
        w, h = max(1, round(w * scale)), max(1, round(h * scale))
        pixels = cv2.resize(pixels, (w, h), interpolation=cv2.INTER_AREA)
    ok, jpg = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, MODEL_COPY_JPEG_QUALITY])
    if not ok:
        raise BodyError("the shrunk picture could not be encoded", code="bad_image")
    return dataclasses.replace(image, encoding="jpeg", width_px=w, height_px=h, data=jpg.tobytes())

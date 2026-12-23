"""LinkBody: a Body reached over the body-brain protocol v0 (protocol/v0.md), any make of body.

It owns the brain's WebSocket server: `start()` listens, a paired body dials in, and the Body methods
turn into protocol requests. Nothing here knows what kind of device is on the other end; a specific
body subclasses it only to add its own link setup (see the phone body).

Built so far (card P0-06): status (the `get_status` command), events (the `event` message, plus
`link_state` raised here when a body connects or drops), stop, and the clock offset. Card P0-07 adds
speak_text (the `speak_local` message), present only when the connected body offers `speak_local` in its
hello. Card P2-02 adds audio_in_stream (the `start_audio_in` and `stop_audio_in` commands and the `audio_in`
message), present only when the body offers `audio_in` and both commands. Card P2-05 makes `stop(audio=True)`
send `stop_audio_out` when the body offers it (its speech stops at once). Card P1-01 adds capture_image (the
`capture_image` command answered by an `image` message), present only when the body offers `image` and the
command. Every other method raises NotYetImplemented, naming the card that builds it.

Stills: every received JPEG passes the media gate (brain/vision/jpeg.py) before an `Image` is made, and leaves it
without metadata. A still is kept in memory only, in the returned `Image`; this module never writes one to disk.
An `image` that answers no pending capture_image (unsolicited, or late after its request timed out) is dropped
and counted; more than UNSOLICITED_IMAGES_PER_MIN_MAX of them within a minute closes the link (DEC-054).

Microphone: the body's microphone is asked to run only while at least one audio stream is open here.
One task (`_mic_loop`) keeps the body in step with that: it sends start when the first stream opens or
a body (re)connects with streams open, and stop when the last closes. When the body ends capture by itself
(`mic_state` with cause "ended"), the open streams are ended and the request is withdrawn (`_mic_ended`). Audio is never written anywhere
by this module; it goes to the open streams and nowhere else.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import time
from collections import deque
from typing import Any

from websockets.exceptions import ConnectionClosed

from .. import obs
from ..limits import (AUDIO_IN_START_RETRY_MAX_S, AUDIO_IN_START_RETRY_S, AUDIO_IN_UNWANTED_CLOSE_AFTER,
                      AUDIO_IN_UNWANTED_STOP_AFTER, CAPTURE_MAX_EDGE_PX_MAX, CAPTURE_MAX_EDGE_PX_MIN, CAPTURE_TIMEOUT_S,
                      UNSOLICITED_IMAGES_PER_MIN_MAX)
from ..logsafe import short_items, short_repr
from ..obs.supervisor import watch_task
from ..transport.clock import ClockOffsetEstimator
from ..transport.link import Link, LinkClosed, Received, RequestError
from ..transport.protocol import CLOSE_PROTOCOL_ERROR, ProtocolError, check_timeout, now_us
from ..transport.server import DIAGNOSTIC_EVENTS, BrainServer
from ..vision.jpeg import MediaError, check_jpeg
from .base import Body, BodyBusy, BodyError, BodyTimeout, BodyUnavailable
from .streams import AUDIO_EVENT_EVERY, AUDIO_QUEUE, BodyStream, Fanout
from .types import (ADAPTER_EVENT_NAMES, AudioChunk, BodyEvent, BodyStatus, CameraFacing, Capability, ClockSync, Image,
                    NavGoal, Pose, TrackingState)

log = logging.getLogger("brain.body.link")


SESSION_END_REASONS = ("timer", "hot", "thermal", "battery_low", "temperature_unknown")  # protocol/v0.md 4.10


def _number(value: object, low: float, high: float) -> float | None:
    """A body-reported number if it is one and in range, else None (what a body says is untrusted data)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        return None
    return float(value)


class LinkBody(Body):
    def __init__(self, *, token: bytes, host: str = "127.0.0.1", port: int = 8765, name: str = "link",
                 status_timeout_s: float = 5.0, capture_timeout_s: float = CAPTURE_TIMEOUT_S, **server_options: Any):
        self.status_timeout_s = check_timeout("status_timeout_s", status_timeout_s)
        self.capture_timeout_s = check_timeout("capture_timeout_s", capture_timeout_s)
        self._image_numbers = itertools.count(1)
        self._unsolicited: deque[float] = deque()  # monotonic times of unsolicited images in the last minute
        self.unsolicited_images = 0  # dropped since start (all connections)
        self.refused_images = 0  # stills that failed the media gate since start
        self._name = name
        self._server = BrainServer(host, port, token=token, on_message=self._on_message,
                                   on_connect=self._on_connect, on_disconnect=self._on_disconnect,
                                   **server_options)
        self._started = False
        self._link: Link | None = None
        self._clock: ClockOffsetEstimator | None = None
        self._connected = asyncio.Event()
        self._events: Fanout[BodyEvent] = Fanout()
        self._mic: Fanout[AudioChunk] = Fanout("microphone", self._mic_kick)
        self._mic_wake = asyncio.Event()
        self._mic_task: asyncio.Task[None] | None = None
        self._mic_on: Link | None = None  # the link whose body acknowledged start_audio_in (and no stop since)
        # The link whose body ended capture by itself: a stop is owed to it before any new start, even if a stream
        # reopened at once (the body is not capturing, whatever `_mic_on` says).
        self._mic_stop_owed: Link | None = None
        self._mic_stream_id: int | None = None  # of the last chunk, to count the chunks missing before the next
        self._mic_next_seq = 0
        self._mic_lost = 0  # chunks missing in the current stream (gaps in seq)
        self._mic_unwanted = 0  # chunks that arrived with no stream open, since the last start or wanted chunk
        self._mic_failure: tuple[str, str] | None = None  # why the last start_audio_in failed (so a repeat is not logged again)
        self._mic_retry_s = AUDIO_IN_START_RETRY_S  # the wait before asking a body that refused again; doubles each time

    # ---- identity and lifecycle ------------------------------------------------------------------

    @property
    def name(self) -> str:
        return self._name

    @property
    def port(self) -> int:
        """The port the server listens on (useful when it was started on port 0)."""
        return self._server.port

    @property
    def capabilities(self) -> frozenset[Capability]:
        # Built over the link: speak_text (card P0-07, `speak_local`) and the microphone (card P2-02), each
        # only when the connected body says in its hello that it has it. Every other gated method is not
        # built over the link yet.
        link = self._link
        offered = (link.peer_hello or {}).get("capabilities") if link is not None else None
        if link is None or not isinstance(offered, list):
            return frozenset()
        found = set()
        if "speak_local" in offered:
            found.add(Capability.SPEAK_TEXT)
        commands = self._peer_commands(link)
        if "audio_in" in offered and "start_audio_in" in commands and "stop_audio_in" in commands:
            found.add(Capability.AUDIO_IN)
        if "image" in offered and "capture_image" in commands:
            found.add(Capability.IMAGE)
        return frozenset(found)

    @property
    def connected(self) -> bool:
        return self._link is not None

    async def start(self) -> None:
        if not self._started:
            self._events = Fanout()
            self._mic = Fanout("microphone", self._mic_kick)
            await self._server.start()
            self._started = True
            obs.emit("body.start", f"{self._name} adapter listening", body=self._name, port=self._server.port,
                     capabilities=[])

    async def close(self) -> None:
        if self._started:
            self._started = False
            if self._mic_task is not None:
                self._mic_task.cancel()
                self._mic_task = None
            self._mic_on = self._mic_stop_owed = None
            await self._server.stop()
            self._events.close()
            self._mic.close()
            obs.emit("body.close", f"{self._name} adapter closed", body=self._name)

    async def wait_connected(self, timeout_s: float) -> bool:
        try:
            await asyncio.wait_for(self._connected.wait(), timeout_s)
        except TimeoutError:  # swallowed: the caller asked how long to wait; the answer is `connected` below
            pass
        return self.connected

    def clock_sync(self) -> ClockSync:
        c = self._clock
        if c is None or c.best is None:
            return ClockSync()
        return ClockSync(offset_us=c.estimate_us, rtt_us=c.best.rtt_us, drift_ppm=c.drift_fit_ppm)

    def _brain_time(self, t_body_us: int, rx_us: int) -> int:
        """A body stamp on the brain clock. Never later than the arrival time; before the first clock
        sample the arrival time is the best there is."""
        t = self.clock_sync().to_brain_us(t_body_us)
        return rx_us if t is None else max(0, min(t, rx_us))

    # ---- link callbacks (from the server) ----------------------------------------------------------

    def _on_connect(self, link: Link) -> None:
        self._link = link
        self._clock = link.clock
        self._connected.set()
        hello = link.peer_hello or {}
        caps, cmds = hello.get("capabilities") or [], hello.get("commands") or []
        log.info("body connected: capabilities=%s commands=%s", short_items(caps, len(caps)),
                 short_items(cmds, len(cmds)))
        obs.emit("body.link", "body connected", body=self._name, connected=True)
        obs.emit("body.capabilities", "gated methods available over the link", body=self._name,
                 connected=True, capabilities=sorted(c.value for c in self.capabilities))
        self._events.publish(BodyEvent("link_state", {"connected": True}, now_us(), source="adapter"))
        # A new connection: its streams' ids and chunk numbers owe nothing to the last one's (a body that
        # restarted may even reuse an id), and a refusal from the last body says nothing about this one.
        self._mic_reset_counts(None)
        self._mic_failure = None
        self._mic_retry_s = AUDIO_IN_START_RETRY_S
        self._mic_kick()  # streams left open across a reconnect get the new body's microphone
        self._unsolicited.clear()

    def _on_disconnect(self, link: Link) -> None:
        if self._link is not link:
            return  # an older connection that was already replaced
        self._link = None
        self._mic_on = self._mic_stop_owed = None
        self._connected.clear()
        log.info("body disconnected")
        obs.emit("body.link", "body disconnected", body=self._name, connected=False)
        obs.emit("body.capabilities", "body disconnected", body=self._name, connected=False, capabilities=[])
        self._events.publish(BodyEvent("link_state", {"connected": False}, now_us(), source="adapter"))

    async def _on_message(self, link: Link, r: Received) -> None:
        msg = r.msg
        if r.type == "event":
            name, data = msg["payload"]["name"], msg["payload"]["data"]
            if name in ADAPTER_EVENT_NAMES:  # only this adapter may say what the link's state is
                link.log.warning("dropped a body event named %r: that name is reserved for the adapter", name)
                return
            # Names and keys only at INFO, with %r: event data may be personal later.
            if name in DIAGNOSTIC_EVENTS:
                link.log.info("event %s %s", name, short_repr(data, 500))
            else:
                link.log.info("event %s (data keys %s)", name, short_items(data, len(data)))
            obs.emit("body.event", "body event", body=self._name, name=name, data_keys=len(data))
            if name == "mic_state" and data.get("muted") is False and self._mic_on is not link:
                # The body's microphone switch allows it again: a refused start is asked again now, not at
                # the end of the back-off. Information only: it can only bring forward what the brain wants.
                self._mic_retry_s = AUDIO_IN_START_RETRY_S
                self._mic_kick()
            if name == "battery":
                self._on_battery(data)
            elif name == "session_ended":
                reason = data.get("reason")
                link.log.warning("the body ended the session (%s); press Connect on it to start another",
                                 reason if reason in SESSION_END_REASONS else "unknown reason")
            self._events.publish(BodyEvent(name, data, self._brain_time(msg["ts_body"], r.rx_us), msg["ts_body"]))
            if name == "mic_state" and data.get("cause") == "ended" and data.get("capturing") is False \
                    and self._mic_on is link:
                self._mic_ended(data)
        elif r.type == "audio_in":
            await self._on_audio(link, r)
        elif r.type == "image":
            await self._on_unsolicited_image(link, r)
        else:
            link.log.debug("%s id=%d: nothing in the brain consumes this yet", r.type, msg["id"])

    def _peer_commands(self, link: Link) -> list[str]:
        commands = (link.peer_hello or {}).get("commands", [])
        return list(commands) if isinstance(commands, list) else []

    def _on_battery(self, data: dict[str, Any]) -> None:
        """The body's periodic reading (protocol/v0.md 4.10), logged like a status reading."""
        charging = data.get("charging")
        obs.emit("body.status", "battery reading", body=self._name, connected=True, stale=False,
                 battery_pct=_number(data.get("battery_pct"), 0, 100),
                 charging=charging if isinstance(charging, bool) else None,
                 temperature_c=_number(data.get("temperature_c"), -60, 200))

    # ---- mandatory behaviour ---------------------------------------------------------------------

    async def status(self) -> BodyStatus:
        link = self._link
        if link is None:
            obs.emit("body.status", "no body connected", body=self._name, connected=False)
            return BodyStatus(connected=False, t_us=now_us())
        rtt_ms = None if link.clock.best is None else link.clock.best.rtt_us / 1000
        if "get_status" not in self._peer_commands(link):
            obs.emit("body.status", "the body offers no get_status", body=self._name, connected=True, stale=False)
            return BodyStatus(connected=True, link_rtt_ms=rtt_ms, t_us=now_us())
        try:
            r = await link.request("command", {"name": "get_status", "args": {}}, expect="ack",
                                   timeout=self.status_timeout_s)
        except (LinkClosed, ConnectionClosed):
            obs.emit("body.status", "the link closed during get_status", body=self._name, connected=False)
            return BodyStatus(connected=False, t_us=now_us())
        except (TimeoutError, RequestError) as e:
            # Connected but no reading: status() never raises, it says the answer is stale.
            why = f"refused ({e.code})" if isinstance(e, RequestError) else f"no answer in {self.status_timeout_s:g} s"
            link.log.warning("get_status: %s; reporting a stale status", why)
            obs.emit("body.request", "get_status failed; status is stale", body=self._name, command="get_status",
                     outcome=why)
            obs.emit("body.status", "stale status", body=self._name, connected=True, stale=True)
            return BodyStatus(connected=True, link_rtt_ms=rtt_ms, capabilities=tuple(c.value for c in self.capabilities),
                              t_us=now_us(), stale=True)
        result = r.msg["payload"].get("result", {})
        charging = result.get("charging")
        status = BodyStatus(connected=True, battery_pct=_number(result.get("battery_pct"), 0, 100),
                            charging=charging if isinstance(charging, bool) else None,
                            temperature_c=_number(result.get("temperature_c"), -60, 200), link_rtt_ms=rtt_ms,
                            capabilities=tuple(c.value for c in self.capabilities),
                            t_us=self._brain_time(r.msg["ts_body"], r.rx_us))
        obs.emit("body.status", "status reading", body=self._name, connected=True, stale=False,
                 battery_pct=status.battery_pct, charging=status.charging, temperature_c=status.temperature_c)
        return status

    def events(self) -> BodyStream[BodyEvent]:
        return self._events.subscribe()

    async def stop(self, *, motion: bool = True, audio: bool = True) -> None:
        """`audio`: sends `stop_audio_out` (protocol/v0.md section 8) when the body offers it, and waits for the ack:
        the body's speech stops and its queue is dropped (card P2-05, the speaker part of P2-01). Nothing that moves
        is driven over the link yet, so `motion` has nothing to stop."""
        link = self._link
        if link is None:
            raise BodyUnavailable("no body is connected")
        if not (audio and "stop_audio_out" in self._peer_commands(link)):
            obs.emit("body.stop", "stop (nothing to stop over the link)", body=self._name, motion=motion, audio=audio)
            return
        obs.emit("body.stop", "stop_audio_out sent", body=self._name, motion=motion, audio=audio)
        try:
            await link.request("command", {"name": "stop_audio_out", "args": {}}, expect="ack",
                               timeout=self.status_timeout_s)
        except (LinkClosed, ConnectionClosed):
            raise BodyUnavailable("the link closed while stopping") from None
        except TimeoutError:
            obs.emit("body.request", "stop_audio_out was not acknowledged", body=self._name, command="stop_audio_out",
                     outcome="timeout")
            raise BodyTimeout("the body did not acknowledge stop_audio_out") from None
        except RequestError as e:
            obs.emit("body.request", "stop_audio_out was refused", body=self._name, command="stop_audio_out",
                     outcome=f"refused ({e.code})")
            raise BodyError("the body refused stop_audio_out", code="refused") from None

    # ---- capability-gated: not built over the link yet --------------------------------------------

    def pose_stream(self, *, rate_hz: float = 10.0) -> BodyStream[Pose]:
        self.require(Capability.POSE, not_built="pose over the link is card P4-01")
        raise AssertionError("unreachable")

    # ---- camera stills (card P1-01) ------------------------------------------------------------------

    async def capture_image(self, *, max_edge_px: int = 640) -> Image:
        """Send `capture_image` and wait for the `image` answering it (protocol/v0.md 4.6 and 8). The body takes
        one still whose longer edge is at most `max_edge_px` (never enlarged), upright, without metadata. It
        answers `busy` while a capture is pending, within its 2 Hz limit, or while its camera is not open:
        that raises BodyBusy with the body's reason. The JPEG passes the media gate before an Image is made; the
        Image is the only place the still is kept (in memory)."""
        self.require(Capability.IMAGE, not_built="the body has not offered image and capture_image (card P1-01)")
        if (not isinstance(max_edge_px, int) or isinstance(max_edge_px, bool)
                or not CAPTURE_MAX_EDGE_PX_MIN <= max_edge_px <= CAPTURE_MAX_EDGE_PX_MAX):
            obs.emit("validation.failed", "max_edge_px refused", parameter="max_edge_px", problem="not an integer in range")
            raise ValueError(f"max_edge_px must be an integer from {CAPTURE_MAX_EDGE_PX_MIN} to {CAPTURE_MAX_EDGE_PX_MAX}")
        link = self._link
        if link is None:
            raise BodyUnavailable("no body is connected")
        try:
            r = await link.request("command", {"name": "capture_image", "args": {"max_edge": max_edge_px}},
                                   expect="image", timeout=self.capture_timeout_s, expected_errors=("busy",))
        except (LinkClosed, ConnectionClosed):
            raise BodyUnavailable("the link closed while capturing") from None
        except TimeoutError:
            obs.emit("body.request", "capture_image was not answered", body=self._name, command="capture_image",
                     outcome="timeout")
            raise BodyTimeout(f"the body sent no image within {self.capture_timeout_s:g} s") from None
        except RequestError as e:
            reason = short_repr(e.message, 200) if isinstance(e.message, str) else "no reason given"
            obs.emit("body.request", "capture_image was refused", body=self._name, command="capture_image",
                     outcome=f"refused ({e.code})")
            if e.code == "busy":
                raise BodyBusy(f"the body is busy: {reason}") from None
            raise BodyError(f"the body refused capture_image ({e.code}): {reason}", code="refused") from None
        return self._still(link, r, max_edge_px)

    def _still(self, link: Link, r: Received, max_edge_px: int) -> Image:
        """The Image for an `image` answering our capture_image, after the media gate. Raises BodyError."""
        msg = r.msg
        payload = msg["payload"]
        width, height = payload["width"], payload["height"]
        try:
            if max(width, height) > max_edge_px:
                raise MediaError(f"{width}x{height} is larger than the {max_edge_px} pixels asked for")
            checked = check_jpeg(r.data or b"", width=width, height=height)
            camera = CameraFacing(payload["camera"])  # required; the schema refuses pose and tracking with "front"
            tracking = payload.get("tracking")
            pose_json = payload.get("pose")
            t_us = self._brain_time(msg["ts_body"], r.rx_us)
            pose = None
            if camera is CameraFacing.BACK and isinstance(pose_json, dict):
                # A body sends a pose only while tracking is ok (protocol/v0.md 4.6); with no word on tracking,
                # a pose it did send is taken as ok.
                pose = Pose(pose_json["frame_id"], pose_json["position_m"], pose_json["orientation_xyzw"],
                            TrackingState(tracking or "ok"), t_us, msg["ts_body"])
            image = Image(f"{obs.LOG.run_id}-{self._name}-img-{next(self._image_numbers)}", "jpeg", checked.width, checked.height,
                          checked.data, t_us, msg["ts_body"], pose, tracking, payload.get("ready_ms"), camera)
        except (MediaError, TypeError, ValueError, KeyError) as e:
            self.refused_images += 1
            link.log.warning("refused a still from the body: %s", short_repr(str(e), 160))
            obs.emit("body.image_refused", "a still failed the media gate", body=self._name,
                     problem=short_repr(str(e), 160), refused=self.refused_images)
            raise BodyError("the body's still failed the media gate", code="bad_image") from None
        obs.emit("body.frame", "camera still", body=self._name, image_id=image.image_id, encoding="jpeg",
                 width_px=image.width_px, height_px=image.height_px, size_bytes=len(image.data),
                 camera=None if image.camera is None else image.camera.value,
                 tracking=None if image.tracking is None else image.tracking.value, ready_ms=image.ready_ms,
                 metadata_removed=checked.stripped)
        return image

    async def _on_unsolicited_image(self, link: Link, r: Received) -> None:
        """An `image` that answers no pending capture_image: dropped (its bytes are not kept), counted, and past
        UNSOLICITED_IMAGES_PER_MIN_MAX within a minute the link is closed (DEC-054)."""
        if link is not self._link:
            return
        now = time.monotonic()
        while self._unsolicited and now - self._unsolicited[0] > 60.0:
            self._unsolicited.popleft()
        self._unsolicited.append(now)
        self.unsolicited_images += 1
        obs.emit("body.image_unsolicited", "an image nobody asked for; dropped", body=self._name,
                 in_last_minute=len(self._unsolicited), total=self.unsolicited_images)
        if len(self._unsolicited) > UNSOLICITED_IMAGES_PER_MIN_MAX:
            link.log.warning("closing: %d images nobody asked for within a minute", len(self._unsolicited))
            self._unsolicited.clear()
            await link.refuse(ProtocolError("bad_sequence", "too many images nobody asked for; closing", fatal=True,
                                            reply_to=r.msg["id"]))
            await link.close(CLOSE_PROTOCOL_ERROR, "unasked images")
        else:
            link.log.info("dropped an image nobody asked for (id %d; %d in the last minute)", r.msg["id"],
                          len(self._unsolicited))

    # ---- microphone (card P2-02) ---------------------------------------------------------------------

    def audio_in_stream(self) -> BodyStream[AudioChunk]:
        """Microphone chunks from the connected body. The body's microphone is asked to start when the
        first stream opens and to stop when the last closes. The stream stays open across a reconnect
        (the consumer sees a new `stream_id`); it is silent while the body is away, muted or refusing."""
        self.require(Capability.AUDIO_IN, not_built="the body has not offered audio_in (card P2-02)")
        return self._mic.subscribe(AUDIO_QUEUE)

    def _mic_kick(self) -> None:
        """Something the microphone depends on changed (a stream opened or closed, a body connected)."""
        if not self._started:
            return
        self._mic_wake.set()
        if self._mic_task is None or self._mic_task.done():
            self._mic_task = watch_task(asyncio.create_task(self._mic_loop()), "body.microphone")

    async def _mic_loop(self) -> None:
        """Keep the body's microphone in step with the open streams. Ends when the adapter closes."""
        while self._started:
            self._mic_wake.clear()
            link = self._link
            wanted = len(self._mic) > 0
            if wanted and link is not None and self._mic_on is not link and Capability.AUDIO_IN in self.capabilities:
                result = await self._mic_command(link, "start_audio_in")
                if result is not None:
                    self._mic_on = link
                    self._mic_unwanted = 0
                    # A new stream: count its chunks from 0, under the id the body acknowledged if it gave one.
                    sid = result.get("stream_id")
                    self._mic_reset_counts(sid if isinstance(sid, int) and not isinstance(sid, bool) and sid >= 0
                                           else None)
                    obs.emit("body.stream", "microphone started on the body", stream="microphone", open=True,
                             bound=AUDIO_QUEUE)
                    continue  # look again: the last stream may have closed while the body was answering
                await self._mic_backoff()
                continue
            owed = self._mic_on is not None and self._mic_on is self._mic_stop_owed
            if (not wanted or owed) and self._mic_on is not None:
                # Nothing wanted, or the body ended capture by itself: stop (then, if a stream is open, the next
                # pass starts it again, since a body that ended capture is not capturing for a reopened stream).
                on, self._mic_on = self._mic_on, None
                if on is link:
                    if await self._mic_command(on, "stop_audio_in") is not None:
                        if self._mic_stop_owed is on:
                            self._mic_stop_owed = None
                        obs.emit("body.stream", "microphone stopped on the body", stream="microphone", open=False,
                                 dropped=self._mic_lost)
                    elif self._link is on and self._mic_on is None:
                        # Refused or no answer: the body may still be capturing, so it is still on as far as
                        # the brain knows, and the stop is asked again (a reopened stream simply keeps it).
                        self._mic_on = on
                        await self._mic_backoff()
                continue
            self._mic_retry_s = AUDIO_IN_START_RETRY_S
            await self._mic_wake.wait()

    async def _mic_backoff(self) -> None:
        """After a refused or unanswered microphone command: wait, longer each time (up to a cap), or until
        something changes (a stream opens or closes, a body connects, the body says it is no longer muted)."""
        delay = self._mic_retry_s
        self._mic_retry_s = min(delay * 2, AUDIO_IN_START_RETRY_MAX_S)
        try:
            await asyncio.wait_for(self._mic_wake.wait(), delay)
        except TimeoutError:  # swallowed: the retry interval passed
            pass

    def _mic_ended(self, data: dict[str, Any]) -> None:
        """The body says its capture ended by itself (`mic_state` cause "ended": its recorder stopped; protocol/v0.md
        section 4.7). Every open microphone stream ends after what it has queued, so a consumer sees the end at once
        (a segmenter closes its open utterance) instead of a silence. The brain's request is then withdrawn: the mic
        loop sends `stop_audio_in` (the body's request flag would otherwise stand). A consumer that wants to go on
        listening opens a new stream, which asks for the microphone again: the stop is owed (`_mic_stop_owed`) even
        if that stream opened before the mic loop ran, so stop and then start are sent."""
        self._mic_stop_owed = self._mic_on
        self._mic_kick()
        sid = data.get("stream_id")
        ended = self._mic.end_subscribers()
        log.warning("the body ended microphone capture by itself (stream %s); %d open stream(s) ended",
                    sid if isinstance(sid, int) and not isinstance(sid, bool) else "?", ended)
        obs.emit("body.mic_ended", "the body ended microphone capture by itself", body=self._name,
                 stream_id=sid if isinstance(sid, int) and not isinstance(sid, bool) else None, streams_ended=ended)

    def _mic_reset_counts(self, stream_id: int | None) -> None:
        self._mic_stream_id, self._mic_next_seq, self._mic_lost = stream_id, 0, 0

    async def _mic_command(self, link: Link, name: str) -> dict[str, Any] | None:
        """Send a microphone command. Returns the ack's `result` (an empty dict if it has none), or None
        if the body refused, did not answer, or the link closed."""
        try:
            r = await link.request("command", {"name": name, "args": {}}, expect="ack", timeout=self.status_timeout_s,
                                   expected_errors=("busy",))
        except (LinkClosed, ConnectionClosed):
            return None
        except (TimeoutError, RequestError) as e:
            why = f"refused ({e.code})" if isinstance(e, RequestError) else f"no answer in {self.status_timeout_s:g} s"
            if (name, why) != self._mic_failure:  # a muted body answers `busy` to every retry: say it once
                self._mic_failure = (name, why)
                link.log.warning("%s: %s%s", name, why, "; asking again until it works or the stream closes"
                                 if name == "start_audio_in" else "; asking again")
                obs.emit("body.request", f"{name} failed", body=self._name, command=name, outcome=why)
            else:
                link.log.debug("%s: %s again", name, why)
            return None
        self._mic_failure = None
        self._mic_retry_s = AUDIO_IN_START_RETRY_S
        result = r.msg["payload"].get("result")
        return result if isinstance(result, dict) else {}

    async def _on_audio(self, link: Link, r: Received) -> None:
        """One `audio_in` message (already checked against the schema and the size cap by the transport)."""
        msg = r.msg
        payload = msg["payload"]
        if link is not self._link:
            return
        if len(self._mic) == 0:
            # A few chunks after the last stream closed are normal (the stop is on its way). A body that
            # keeps sending is told to stop again: nobody asked for this audio, and it is not kept.
            self._mic_unwanted += 1
            if self._mic_unwanted >= AUDIO_IN_UNWANTED_CLOSE_AFTER:
                self._mic_unwanted = 0
                await link.refuse(ProtocolError("bad_sequence", "microphone audio that nothing asked for; closing",
                                                fatal=True, reply_to=msg["id"]))
                await link.close(CLOSE_PROTOCOL_ERROR, "unasked audio")
            elif self._mic_unwanted % AUDIO_IN_UNWANTED_STOP_AFTER == 0:
                link.log.warning("the body sent %d microphone chunks nobody asked for; dropped, asking it to stop",
                                 self._mic_unwanted)
                self._mic_on = link
                self._mic_kick()
            return
        self._mic_unwanted = 0
        try:
            chunk = AudioChunk(payload["stream_id"], payload["seq"], payload["sample_rate"], payload["channels"],
                               r.data or b"", self._brain_time(msg["ts_body"], r.rx_us), msg["ts_body"],
                               ptt=payload.get("ptt") is True)
        except (TypeError, ValueError) as e:
            link.log.warning("dropped a microphone chunk: %s", short_repr(str(e), 120))
            return
        if chunk.stream_id != self._mic_stream_id:
            self._mic_stream_id, self._mic_next_seq, self._mic_lost = chunk.stream_id, 0, 0
        if chunk.seq > self._mic_next_seq:
            self._mic_lost += chunk.seq - self._mic_next_seq
        self._mic_next_seq = max(self._mic_next_seq, chunk.seq + 1)
        if chunk.seq % AUDIO_EVENT_EVERY == 0:
            obs.emit("body.audio", "microphone audio", body=self._name, stream_id=chunk.stream_id, seq=chunk.seq,
                     sample_rate_hz=chunk.sample_rate_hz, lost=self._mic_lost)
        self._mic.publish(chunk)

    async def play_audio(self, chunk: AudioChunk, *, utterance_id: str, final: bool = False) -> None:
        self.require(Capability.AUDIO_OUT, not_built="speaker audio over the link is card P2-01")
        raise AssertionError("unreachable")  # so it cannot silently succeed once the capability is listed

    async def speak_text(self, text: str, *, utterance_id: str, interrupt: bool = False) -> None:
        """Send `speak_local` (protocol/v0.md 4.9) and wait for the body's ack. The body's own text-to-speech
        speaks it; the text is never interpreted. Present only when the body offers `speak_local` (the body
        side is card P0-07 step 5)."""
        self.require(Capability.SPEAK_TEXT, not_built="the body has not offered speak_local (card P0-07 step 5)")
        if not isinstance(text, str) or not text or not isinstance(utterance_id, str) or not isinstance(interrupt, bool):
            raise ValueError("speak_text needs non-empty text, an utterance id and a true/false interrupt")
        link = self._link
        if link is None:
            raise BodyUnavailable("no body is connected")
        obs.emit("body.speak", "speak_local sent", body=self._name, utterance_id=utterance_id, chars=len(text),
                 interrupt=interrupt)
        try:
            await link.request("speak_local", {"utterance_id": utterance_id, "text": text, "interrupt": interrupt},
                               expect="ack", timeout=self.status_timeout_s)
        except (LinkClosed, ConnectionClosed):
            raise BodyUnavailable("the link closed while speaking") from None
        except TimeoutError:
            obs.emit("body.request", "speak_local was not acknowledged", body=self._name, command="speak_local",
                     outcome="timeout")
            raise BodyTimeout("the body did not acknowledge speak_local") from None
        except RequestError as e:
            obs.emit("body.request", "speak_local was refused", body=self._name, command="speak_local",
                     outcome=f"refused ({e.code})")
            raise BodyError("the body refused speak_local", code="refused") from None

    async def navigate(self, goal: NavGoal) -> str:
        self.require(Capability.NAVIGATE, not_built="no body that moves itself speaks the protocol yet")
        raise AssertionError("unreachable")

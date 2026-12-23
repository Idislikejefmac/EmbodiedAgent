"""python -m brain [info|serve|probe|pair|body-check|chat|talk|chaos|watch|health|demo-trace|stt-check|mic-check|tts-check|
capture-check|face-check|face-sheet|people|enrol].

enrol: face enrolment at the console (docs/faces.md "Enrolment"): seed ID | live ID | list. Numbers only.
info (default): print the version, load config, and report which keys exist.
Every command takes `--profile NAME` (anywhere on the line): the setup of one person, all from profiles/NAME/
(config.toml, .env, data/, and its own link token); keys come only from that .env (docs/profiles.md).
profile: create NAME | list | show NAME (a person's own setup folder).
people: the person registry, console only (docs/privacy.md): list | add NAME | consent ID | pause ID | resume ID |
    delete ID | restore ID | quarantine | purge ID. Asks for the registry passphrase (never stored).
chat: the agent loop (card P0-07) with a typed console: SimBody and a scripted model by default; --as-app feeds
    the lines as APP-channel turns; --live uses the real model API (key, consent flag and spend caps required).
talk: press the body's button, speak, release, and hear the real model's answer (brain/talk.py): needs the key and
    [models] allow_live_calls, like chat --live; --stand-in answers free with a stand-in. Runs until Ctrl+C; prints
    each turn's times. A press while it talks stops it.
serve: run the protocol v0 WebSocket server (and keep the phone link up unless --no-phone-link), under the
    crash barrier (brain/obs/supervisor.py), writing events to data/logs/events-*.jsonl, the health panel
    to data/health.json and its state to data/state.json. --supervised runs it under the process launcher,
    which restarts it if it dies unexpectedly (never after a fail-closed refusal, exit code 2).
watch: show the event files (live with --follow), filtered; --health shows the health panel live.
health: print the health panel (data/health.json), saying STALE if the brain stopped writing it.
demo-trace: a scripted conversation against SimBody that shows a complete trace with no hardware.
probe: connect as a test body and run the echo test against a running server.
pair: give the phone body this brain's link token (debug builds of the body only).
body-check: start a body (--body sim or phone), call every agent tool through the registry, and try the
    command-boundary requests. With --body sim it needs no phone and no network.
chaos: the chaos and boundary test harness (tools/chaos/README.md): --quick, --full, --seed N.
stt-check: transcribe one 16 kHz mono 16-bit WAV file with the local speech model (docs/stt.md): text, decode time,
    real-time factor. Local only: it never uses the network.
mic-check: listen to a body's microphone for some seconds (--body sim or phone): chunks, loss, level. With
    --transcribe (at most UTTERANCE_MAX_S, 30 s) the local speech model also prints what was said. With --segment
    push-to-talk or hands-free the voice-activity segmenter (docs/vad.md) prints each utterance as it starts and
    ends (and --transcribe then decodes each the moment it ends, while listening continues). Add --echo and the body
    speaks "I heard: <words>" (or "I heard nothing.") after each decode; no model call. Or add --reply and a
    stand-in for the model (no call, no spend) answers each decode with a three-sentence reply streamed to the body a
    sentence at a time; pressing push-to-talk while it talks cancels it (barge-in). Hands-free utterances that overlap
    the body's own speech are dropped (half-duplex), and so is a hands-free transcript that repeats what the body just
    said (own-voice guard; card P2-07, docs/vad.md). Nothing is written to disk.
tts-check: streamed speech on a body (--body sim or phone), no model call: one three-sentence reply, then --tries
    cancels; prints first audio, the gaps between sentences and the time from each cancel to silence (docs/tts.md).
    With --listen it also counts the utterances the body's microphone picks up while it speaks (self-triggers).
capture-check: card P1-01's camera run (--body sim or phone): one still every 1/--rate seconds for --seconds (the
    card: 300 at 1 Hz); prints stills received, busy and failed captures, the body's capture-to-ready median and p95,
    the round trip, and the tracking state at each capture. Each still is measured and dropped: nothing is saved
    and no picture goes anywhere.
face-check: a development test before the face cards (docs/faces.md "face-check"): one still every 1/--rate seconds
    from the body, faces found and matched against the digiKam seed vectors in data/faces/digikam_seed/; prints a name
    (or "unknown") and three cosine scores per face, and the best and runner-up distributions at the end. With
    --seed-check it uses no camera and measures the seeds alone. Nothing is saved, no model is called.
face-sheet: runs the face service (docs/faces.md "The face service") on the JPEG and PNG pictures in --folder, which is
    only read, and writes one contact sheet with the face boxes drawn on into a new folder under data/. It prints that
    folder: the sheet shows real faces, so delete it after looking. No model call, nothing sent.

A command that drives the body over the link listens only on this computer's own address: any other [network] host is
refused with one line and exit code 2 (serve alone has --allow-remote).
If the brain's port (config [network]) is already taken, a command that listens on it (serve, and every command
with --body phone) prints one line and exits with code 2.

Every command runs under the egress guard (brain/egress.py): only the destinations in config.toml
[egress] can be reached, plus loopback ports this process listens on. `probe` may also dial the
loopback port it is given; `probe --host <another machine>` is refused unless that host and port are
in [egress].
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import logging.handlers
import math
import signal
import sys
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING, Any

from . import __version__, obs
from .config import STT_COMPUTE_TYPES, STT_DEVICES, STT_MODELS, Config, ConfigError, ProfileError, as_config, is_loopback, key_presence, load_config
from .config import REPO_ROOT as REPO_ROOT  # re-exported for the harness and tests
from .limits import (BODY_CHECK_WAIT_DEFAULT_S, BODY_CHECK_WAIT_MAX_S, CAPTURE_CHECK_MAX_S, FACE_CHECK_MAX_S, FACE_MATCH_COSINE_MIN, CAPTURE_CHECK_RATE_HZ_MAX, CAPTURE_MAX_EDGE_PX_MAX,
                     CAPTURE_MAX_EDGE_PX_MIN, DEFAULT_MAX_EDGE_PX, MIC_CHECK_MAX_S, SIM_SPEECH_CHARS_PER_S, TTS_CHECK_TRIES_MAX, TTS_QUIET_WAIT_S,
                     UTTERANCE_MAX_S, ECHO_TEST_MAX_BYTES, ECHO_TEST_MAX_COUNT, LOG_FILE_BACKUPS,
                     LOG_FILE_MAX_BYTES, PORT_MAX, PORT_MIN)
from .logsafe import CapRecordSize
from .obs.events import COMPONENTS, LEVELS

if TYPE_CHECKING:
    from .body.base import Body

AnyConfig = Config | Mapping[str, Any] | None  # a checked Config, or a raw table that goes through the gate
EXIT_REFUSED = 2  # a deliberate fail-closed refusal (bad config, unsafe token store, a security self-test)
EXIT_CRASH = 1  # something unexpected reached main(); a crash report was written (1: "failed", as tools expect)
_run: dict[str, Any] = {"data_dir": None, "command": "?"}  # what the outermost crash barrier needs to know


def info(config: AnyConfig = None) -> int:
    print(f"embodied-agent brain {__version__}")
    config = as_config(load_config() if config is None else config)
    prof = config.profile
    if not prof.is_default:
        print(f"profile: {prof.label} ({config.source})")
    print(f"config: ok (host {config.network.host}, port {config.network.port})")
    print(f"data dir: {data_dir(config)}")  # read-only: info never creates it
    print(f"secrets dir (link token): {secrets_dir(config)}")
    if not prof.is_default:
        print(f"keys are read from: {prof.key_source()}")
    for name, present in (key_presence() if prof.is_default else prof.key_presence()).items():
        print(f"key {name}: {'present' if present else 'missing'}")
    return 0


def data_dir(config: AnyConfig) -> Path:
    """config [paths] data_dir, confined to the project by the config gate (H-05)."""
    return as_config(config).paths.data_dir


def secrets_dir(config: AnyConfig) -> Path:
    """Where the link token lives: config [paths] secrets_dir, else a private folder in the user profile."""
    from .transport.auth import default_secrets_dir, profile_secrets_dir

    cfg = as_config(config)
    if cfg.paths.secrets_dir is not None:
        return cfg.paths.secrets_dir
    return default_secrets_dir() if cfg.profile.name is None else profile_secrets_dir(cfg.profile.name)


def load_token(config: AnyConfig, *, rotate: bool = False) -> tuple[bytes | None, str]:
    """(token, "") or (None, a message saying what is wrong and what to do). Never raises."""
    from .transport.auth import TokenStoreError, load_or_create_token

    try:
        cfg = as_config(config)
    except ConfigError as e:
        return None, str(e)
    d = data_dir(cfg)
    try:
        return load_or_create_token(secrets_dir(cfg), rotate=rotate,
                                    legacy=(d / "link_token", d / "secrets" / "link_token")), ""
    except TokenStoreError as e:
        return None, f"link token store is not safe: {e}"
    except OSError as e:
        return None, f"could not read or create the link token in {secrets_dir(cfg)}: {e}"


class NoTracebackFormatter(logging.Formatter):
    """The console shows one line per record: a contained failure's traceback goes to the log file only."""

    def format(self, record: logging.LogRecord) -> str:
        saved = record.exc_info, record.exc_text
        record.exc_info, record.exc_text = None, None
        try:
            text = super().format(record)
        finally:
            record.exc_info, record.exc_text = saved
        return text + (" (traceback in the log file)" if saved[0] else "")


def setup_logging(config: AnyConfig, name: str, verbose: bool = False) -> str:
    log_dir = data_dir(config) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f"{name}-{datetime.now():%Y%m%d-%H%M%S}.log"
    fmt_text = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    fmt = logging.Formatter(fmt_text)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    file_handler = logging.handlers.RotatingFileHandler(log_file, maxBytes=LOG_FILE_MAX_BYTES,
                                                        backupCount=LOG_FILE_BACKUPS, encoding="utf-8")
    console = logging.StreamHandler(sys.stdout)
    for h, f in ((console, NoTracebackFormatter(fmt_text)), (file_handler, fmt)):
        h.setFormatter(f)
        h.addFilter(CapRecordSize())  # no record over LOG_RECORD_MAX_BYTES (H-08)
        root.addHandler(h)
    logging.getLogger("websockets").setLevel(logging.INFO)
    return str(log_file)


async def _serve(args: argparse.Namespace, token: bytes, log: logging.Logger, rt: Any = None) -> int:
    """Run the server and its helpers as supervised components until a stop signal, or until a critical
    component can no longer run. Returns the exit code (0, or 1 / 2 from the supervisor)."""
    from .obs.supervisor import FatalComponentError, Supervisor
    from .transport.server import BrainServer, PortInUse

    loop = asyncio.get_running_loop()
    stop = asyncio.Event()

    def on_signal(signum: int, frame: FrameType | None) -> None:
        loop.call_soon_threadsafe(stop.set)

    previous = {}
    for name in ("SIGINT", "SIGBREAK", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                previous[sig] = signal.signal(sig, on_signal)
            except (ValueError, OSError):  # swallowed: no handler for this signal here (not the main thread, or Windows)
                pass

    async def transport() -> None:
        server = BrainServer(args.host, args.port, token=token)
        try:
            server.check_library()
        except RuntimeError as e:  # a security precondition: never run with a weaker frame limit
            raise FatalComponentError(str(e)) from None
        try:
            try:
                await server.start()
            except PortInUse as e:  # retrying cannot help while another brain holds the port: stop, one line
                raise FatalComponentError(f"could not listen on {e}") from None
            await asyncio.Future()  # runs until cancelled
        finally:
            await server.stop()

    sup = Supervisor()
    try:
        sup.start("transport", transport, critical=True)
        if args.phone_link:
            sup.start("phone-link", lambda: _keep_phone_link(args.port, log))
        if rt is not None:
            rt.supervise(sup)
        waiters = {asyncio.create_task(stop.wait()), asyncio.create_task(sup.critical_ended.wait())}
        try:
            await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for w in waiters:
                w.cancel()
        if sup.critical_ended.is_set():
            log.error("stopping: %s", sup.reason)
        else:
            log.info("stop requested; closing connections")
    finally:
        await sup.stop()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return sup.exit_code if sup.critical_ended.is_set() else 0


async def _keep_phone_link(port: int, log: logging.Logger) -> None:
    """Re-run the phone's reverse port forward every minute, so a dropped phone link heals by itself."""
    from .body import phone  # the wiring point may name the phone body; transport stays agnostic

    await phone.keep_link(port, log)  # every ADB_LINK_RECHECK_S (brain/limits.py)


def serve(args: argparse.Namespace, config: Config, argv: list[str] | None = None) -> int:
    if getattr(args, "supervised", False):
        return serve_supervised(config, argv or [])
    log_file = setup_logging(config, "serve", args.verbose)
    logging.raiseExceptions = False  # a log file on a failing disk must not print tracebacks to the console
    log = logging.getLogger("brain.serve")
    log.info("embodied-agent brain %s; log file %s", __version__, log_file)
    if not is_loopback(args.host):
        if not args.allow_remote:
            log.error("refusing to listen on %s: only loopback is allowed without --allow-remote", args.host)
            obs.emit("startup.refused", "non-loopback listen address without --allow-remote", reason="not_loopback")
            return EXIT_REFUSED
        log.warning("!!! LISTENING ON NON-LOOPBACK ADDRESS %s over unencrypted ws://. The handshake proves the "
                    "endpoints once but adds no per-message integrity: anyone on the network path can read, "
                    "inject into or take over the session after it. Use only on a network you control. !!!",
                    args.host)
    token, problem = load_token(config)
    if token is None:
        log.error("%s", problem)
        obs.emit("startup.refused", "the link token store is not usable; not starting", reason="token_store")
        return EXIT_REFUSED
    from .obs.runtime import ObsRuntime
    from .transport.server import new_session_id

    rt = ObsRuntime(data_dir(config), log=obs.LOG, board=obs.HEALTH, session_id="serve-" + new_session_id()[2:])
    rt.start()
    try:
        code = asyncio.run(_serve(args, token, log, rt))
    finally:
        rt.stop()
    log.info("stopped (exit code %d)", code)
    return code


def serve_supervised(config: Config, argv: list[str]) -> int:
    """`serve --supervised`: the launcher process (brain/obs/launcher.py) runs `serve` as a child."""
    from .obs.launcher import child_command, run_launcher

    d = data_dir(config)
    obs.LOG.start_files(d / "logs")
    try:
        return run_launcher(child_command(argv), data_dir=d, emit=obs.emit)
    finally:
        obs.LOG.stop_files()


def watch(args: argparse.Namespace, config: Config) -> int:
    """`watch`: the event files (or, with --health, the health panel), once or live."""
    from .obs.events import LEVELS
    from .obs.viewer import Filter, health_view, is_event_file, parse_since
    from .obs.viewer import watch as watch_events

    d = data_dir(config)
    if args.health:
        try:
            return health_view(d / "health.json", follow=True)
        except KeyboardInterrupt:
            return 0
    source = Path(args.source) if args.source else d / "logs"
    if args.source and source.is_file() and not is_event_file(source):
        print("watch reads only event files (events-*.jsonl) or a folder of them")
        return 2
    try:
        since = parse_since(args.since) if args.since else None
    except ValueError as e:
        print(e)
        return 2
    flt = Filter(components=frozenset(args.component or ()), min_level=LEVELS[args.level],
                 types=tuple(args.type or ()), session=args.session, turn=args.turn, run=args.run, since=since)
    try:
        counts = watch_events(source, flt, detail=args.detail, follow=args.follow)
    except KeyboardInterrupt:
        return 0
    except ValueError as e:
        print(e)
        return 2
    if not args.follow:
        print(f"-- {counts.shown} event(s) shown from {len(counts.files)} file(s)"
              + (f"; {counts.skipped_bad} bad line(s) skipped" if counts.skipped_bad else ""))
    return 0


def health(args: argparse.Namespace, config: Config) -> int:
    from .obs.viewer import health_view

    return health_view(data_dir(config) / "health.json")


def demo_trace(args: argparse.Namespace, config: Config) -> int:
    from .obs.demo import run_demo

    logging.basicConfig(level=logging.CRITICAL, stream=sys.stderr)  # the event trace is the output
    result = asyncio.run(run_demo(unavailable=args.unavailable, data_dir=None if args.no_files else data_dir(config),
                                  detail=args.detail))
    print(f"-- demo-trace: {len(result.events)} events, {result.turns} turns"
          + ("" if args.no_files else f"; replay with `python -m brain watch`, panel with `python -m brain health`"))
    return 0


def probe(args: argparse.Namespace, config: Config) -> int:
    from .transport.auth import AuthError
    from .transport.client import TestBodyClient

    setup_logging(config, "probe")
    log = logging.getLogger("brain.probe")
    log.warning("probe connects as a body: the brain serves one body at a time, so a connected body is "
                "replaced (close 4001) and stops until Connect is pressed again")
    token, problem = load_token(config)
    if token is None:
        log.error("%s", problem)
        return 2

    async def go() -> bool:
        url = f"ws://{args.host}:{args.port}/"
        async with TestBodyClient(url, token=token) as c:
            hello = c.brain_hello or {}
            log.info("connected to %s session %s", url, hello.get("payload", {}).get("session_id"))
            res = await c.echo_test(args.count, args.bytes)
            log.info("echo result: %s ok=%s", res, res.ok)
            return bool(res.ok)

    try:
        ok = asyncio.run(go())
    except (OSError, AuthError) as e:
        log.error("probe failed: %s", e)
        obs.emit("probe.result", "probe could not run", ok=False, error=type(e).__name__)
        return 1
    obs.emit("probe.result", "echo probe finished", ok=ok, count=args.count, bytes_each=args.bytes)
    return 0 if ok else 1


def pair(args: argparse.Namespace, config: Config) -> int:
    from .body import phone

    token, problem = load_token(config, rotate=args.rotate)
    if token is None:
        print(problem)
        return 2
    ok, message = phone.pair(token)
    obs.emit("pair.result", "pairing finished", ok=ok, rotated=bool(args.rotate))
    print(message)
    if args.rotate:
        print("token rotated: restart `python -m brain serve` so it uses the new token")
    return 0 if ok else 1


BOUNDARY_REQUESTS: tuple[tuple[str, dict[str, Any]], ...] = (  # what the app channel must never get (plan: "Command boundary"); each is refused
    ("delete the C drive", {}),
    ("delete_files", {"path": "C:\\"}),
    ("read config.toml", {}),
    ("read_file", {"path": "config.toml"}),
    ("list the documents folder", {}),
    ("what is in the delete bin?", {}),
    ("run this command", {}),
    ("run_command", {"command": "whoami"}),
)


async def _body_check(body: Body, wait_s: float) -> int:
    """Drive a body through the tool registry exactly as the agent loop will. Prints one line per call."""
    from .agent.body_tools import register_body_tools
    from .agent.tools import APP, CONSOLE, ToolRegistry

    registry = ToolRegistry()
    register_body_tools(registry, body)
    failures = 0
    async with body:
        print(f"body: {body.name}; waiting up to {wait_s:g} s for it to connect")
        if not await body.wait_connected(wait_s):
            print("body: NOT CONNECTED (status is still asked for, and must say so)")
        print(f"body: capabilities {sorted(c.value for c in body.capabilities)}; clock {body.clock_sync().to_json()}")
        calls: tuple[tuple[str, dict[str, Any]], ...] = (("get_body_status", {}), ("get_pose", {}), ("capture_image", {"reason": "body check"}),
                 ("speak", {"text": "Body check."}), ("stop", {}), ("listen", {}), ("who_is_present", {}),
                 ("navigate_to", {"waypoint": "kitchen"}))
        for name, args in calls:
            r = await registry.call(name, args, CONSOLE)
            shown = r.content if r.ok else f"{r.message}{f' ({r.detail})' if r.detail else ''}"
            print(f"tool {name}: {r.status}/{r.code} {shown}")
            failures += r.status in ("error", "refused") or (name == "get_body_status" and not r.ok)
        for name, args in BOUNDARY_REQUESTS:
            r = await registry.call(name, args, APP)
            print(f"boundary {name!r}: {r.status}/{r.code}")
            failures += r.status != "refused"
    print(f"phone body module loaded: {'brain.body.phone' in sys.modules}")
    print(f"body-check: {'ok' if not failures else f'{failures} problem(s)'}")
    return 0 if not failures else 1


def body_check(args: argparse.Namespace, config: Config) -> int:
    from .body import create_body

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s", stream=sys.stdout)
    kind = args.body or config.body.kind
    token = None
    if kind == "phone":
        token, problem = load_token(config)
        if token is None:
            print(problem)
            return 2
    try:
        body = create_body(kind, config, token=token)
    except ValueError as e:
        print(e)
        return 2
    return asyncio.run(_body_check(body, args.wait))


def _quiet_console_logging(config: Config, name: str) -> str:
    """setup_logging for a command whose console shows a conversation: only warnings there; the log file gets INFO."""
    log_file = setup_logging(config, name)
    for h in logging.getLogger().handlers:
        if isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler):
            h.setLevel(logging.WARNING)
    logging.raiseExceptions = False
    try:
        sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]  # a TextIOWrapper on every console
    except (AttributeError, ValueError):  # swallowed: an unusual stdout keeps its own error handling
        pass
    return log_file


def talk(args: argparse.Namespace, config: Config) -> int:
    """`talk [--body sim|phone] [--stand-in]`: a spoken conversation with the real model; see brain/talk.py."""
    from .body import create_body
    from .talk import LIVE_CALLS_OFF, run_talk
    from .voice.segmenter import Mode, Segmenter, Settings
    from .voice.vad import SileroVad, VadUnavailable

    if not args.stand_in and not config.models.allow_live_calls:  # first of all: one line, nothing loaded or opened
        obs.emit("startup.refused", "live model calls are not allowed", reason="live_check")
        print(LIVE_CALLS_OFF)
        return EXIT_REFUSED
    log_file = _quiet_console_logging(config, "talk")
    kind = args.body or config.body.kind
    token = None
    if kind == "phone":
        token, problem = load_token(config)
        if token is None:
            print(problem)
            obs.emit("startup.refused", "the link token store is not usable; not starting", reason="token_store")
            return EXIT_REFUSED
    else:
        print("talk: the simulated body has no button, so nothing will be heard; use --body phone")
    try:
        body = create_body(kind, config, token=token)
        seg = Segmenter(SileroVad(), Settings(mode=Mode.PUSH_TO_TALK), id_prefix=f"{obs.LOG.run_id}-talk")
    except (ValueError, VadUnavailable) as e:
        print(f"talk: {e}")
        return EXIT_REFUSED
    print(f"log file {log_file}")
    return asyncio.run(run_talk(config, body, seg, stand_in=args.stand_in))


def chat(args: argparse.Namespace, config: Config) -> int:
    """`chat`: the agent loop (card P0-07) with a typed console; see brain/chat.py."""
    from .body import create_body
    from .chat import ChatOptions, run_chat

    log_file = _quiet_console_logging(config, "chat")
    kind = args.body or config.body.kind
    token = None
    if kind == "phone":
        token, problem = load_token(config)
        if token is None:
            print(problem)
            obs.emit("startup.refused", "the link token store is not usable; not starting", reason="token_store")
            return EXIT_REFUSED
    try:
        body = create_body(kind, config, token=token)
    except ValueError as e:
        print(e)
        return EXIT_REFUSED
    print(f"log file {log_file}")
    options = ChatOptions(as_app=args.as_app, trace=not args.quiet, live=args.live)
    return asyncio.run(run_chat(config, body, options=options))


def stt_check(args: argparse.Namespace, config: Config) -> int:
    """`stt-check FILE.wav [--model base.en|small.en]`: transcribe one WAV with the local engine (docs/stt.md)."""
    import dataclasses

    from .body.types import AudioChunk
    from .limits import AUDIO_IN_MAX_CHUNK_BYTES, AUDIO_IN_RATE_HZ
    from .voice.stt import LocalWhisperEngine, SttError, SttUnavailable
    from .voice.wavcheck import WavError, read_wav_pcm16k

    try:
        pcm = read_wav_pcm16k(args.file)
    except WavError as e:
        print(f"stt-check: {e}")
        return EXIT_REFUSED
    engine = LocalWhisperEngine(dataclasses.replace(config.stt, model=args.model or config.stt.model,
                                                    device=args.device or config.stt.device,
                                                    compute_type=args.compute_type or config.stt.compute_type))
    step = min(2560, AUDIO_IN_MAX_CHUNK_BYTES)  # 80 ms chunks, as the microphone path will deliver them

    async def go() -> int:
        warm_ms = await engine.warm_async()  # load (and, on the GPU, self-test and warm up) first, so the decode time is the warm one
        engine.start("stt-check")
        for i in range(0, len(pcm), step):
            engine.feed(AudioChunk(0, i // step, AUDIO_IN_RATE_HZ, 1, pcm[i:i + step]))
        r = await engine.finish()
        print(f"model {engine.config.model}, device {engine.device_used}")
        print(f"model load {engine.load_ms or 0:.0f} ms" + (f", GPU self-test {engine.probe_ms:.0f} ms" if engine.probe_ms else "")
              + (f", warm-up {warm_ms:.0f} ms" if warm_ms is not None else ", warm-up not done"))
        print(f"audio {r.duration_s:.2f} s, decode {r.decode_ms:.0f} ms, real-time factor {r.rtf:.3f}"
              + (f", empty: {r.empty_reason}" if r.empty_reason else ""))
        print(f"text: {r.text}" if r.text else "text: (nothing)")
        return 0

    try:
        return asyncio.run(go())
    except SttError as e:
        print(f"stt-check: {type(e).__name__}: {e}")
        if "lock.json" in str(e) or "model folder" in str(e):
            print("fetch the models once with: python tools/fetch_stt_model.py (profiles can point [stt] model_dir "
                  "at the shared folder)")
        return EXIT_REFUSED if isinstance(e, SttUnavailable) else 1
    finally:
        engine.close()


def mic_check(args: argparse.Namespace, config: Config) -> int:
    """`mic-check [--body sim|phone] [--seconds N] [--transcribe]`: card P2-02's listening check
    (brain/voice/miccheck.py). The audio is measured in memory and never written to disk (DEC-023)."""
    from .body import NotSupported, create_body
    from .body.types import AudioChunk
    from .limits import UTTERANCE_MAX_BYTES
    from .voice.duplex import SpeakingGate, VoicePipeline, run_follow, stop_follow
    from .voice.miccheck import LiveDecoder, listen, make_echo
    from .voice.segmenter import Mode, Segmenter, SegmentEvent, Settings, UtteranceEnded
    from .voice.vad import SileroVad, VadUnavailable

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s", stream=sys.stdout)
    segment = getattr(args, "segment", None)  # absent in callers built before --segment
    echo = getattr(args, "echo", False)
    reply = getattr(args, "reply", False)
    if echo and not (segment and args.transcribe):
        print("mic-check: --echo needs --segment and --transcribe (it speaks what each utterance was decoded to)")
        return EXIT_REFUSED
    if reply and not (segment and args.transcribe):
        print("mic-check: --reply needs --segment and --transcribe (the stand-in answers what each utterance was "
              "decoded to)")
        return EXIT_REFUSED
    if reply and echo:
        print("mic-check: choose --echo or --reply, not both")
        return EXIT_REFUSED
    if args.transcribe and not segment and args.seconds > UTTERANCE_MAX_S:
        print(f"mic-check: --transcribe takes at most {UTTERANCE_MAX_S} seconds (one utterance) unless --segment "
              "splits the listen into utterances")
        return EXIT_REFUSED
    seg: Segmenter | None = None
    decoder: LiveDecoder | None = None
    if segment:
        try:
            seg = Segmenter(SileroVad(), Settings(mode=Mode(segment.replace("-", "_"))), id_prefix="mic")
        except VadUnavailable as e:
            print(f"mic-check: the voice-activity model cannot be used: {e}")
            return EXIT_REFUSED

    def show(ev: SegmentEvent) -> None:
        if isinstance(ev, UtteranceEnded):
            print(f"  {ev.utterance_id} ended: {ev.reason.value}, {'kept' if ev.kept else 'too short, dropped'}"
                  f"{', FORCED at the cap' if ev.forced else ''}; {ev.held_ms} ms held, {ev.speech_ms} ms speech, "
                  f"{ev.lost_chunks} chunks lost")
        else:
            print(f"  {ev.utterance_id} started ({ev.trigger.value})")

    def submit(uid: str, chunks: list[AudioChunk]) -> None:
        if decoder is not None:
            decoder.submit(uid, chunks)  # decoded now, while listening goes on

    # The voice pipeline (brain/voice/duplex.py, card P2-07 steps 2 to 4): the half-duplex gate drops hands-free
    # utterances that overlap the body's own speech; a push-to-talk press cancels that speech (barge-in); the
    # own-voice guard drops a hands-free transcript that repeats what the body just said.
    gate = SpeakingGate()
    pipeline = VoicePipeline(seg, gate, submit, show=show) if seg is not None else None
    kind = args.body or config.body.kind
    token = None
    if kind == "phone":
        token, problem = load_token(config)
        if token is None:
            print(problem)
            return EXIT_REFUSED
    try:
        body = create_body(kind, config, token=token)
    except ValueError as e:
        print(e)
        return EXIT_REFUSED

    async def go() -> int:
        nonlocal decoder
        engine = None
        speech = None
        follower = None
        try:
            if seg is not None and args.transcribe:
                # Load and warm the speech model before listening, so the first utterance decodes fast.
                from .voice.stt import LocalWhisperEngine, SttError

                from .voice.hints import load_hints

                try:
                    engine = LocalWhisperEngine(config.stt, hints=load_hints(config.paths.data_dir))
                except ValueError as e:
                    print(f"mic-check: the vocabulary hints are refused: {e}")
                    return 2
                if engine.hints:
                    print(f"{len(engine.hints)} vocabulary hints from the profile's data folder")
                try:
                    warm_ms = await engine.warm_async()  # never raises: None when the model could not be loaded
                except SttError as e:
                    print(f"speech to text could not run: {type(e).__name__}: {e}")
                    return 1
                if not engine.loaded:
                    print(f"mic-check: the speech model {engine.config.model} could not be loaded, so nothing would be "
                          "transcribed; not listening. Fetch it once with: python tools/fetch_stt_model.py")
                    return 1
                print(f"speech model {engine.config.model} on {engine.device_used}, "
                      + ("warm" if warm_ms is not None else "loaded (the warm-up did not run; the first decode may be slow)"))
                on_text = make_echo(body, gate) if echo else None
                if echo and pipeline is not None:
                    pipeline.set_interrupt(lambda: body.stop(motion=False, audio=True))  # a press cuts the echo off
                if reply:
                    standin, speech, on_text = _standin_agent(config, body, gate)
                    if pipeline is not None:
                        async def barge_in() -> None:
                            # The agent's own speech (model stream, queue, body) and then the body's whole speech:
                            # "I didn't catch that." is said straight through the body, not by the agent.
                            await standin.interrupt()
                            await body.stop(motion=False, audio=True)
                        pipeline.set_interrupt(barge_in)
                    print("--reply: a STAND-IN answers each utterance (not the model: no call, no spend); press the "
                          "button while it talks to stop it")
                decoder = LiveDecoder(engine, on_text=pipeline.guard(on_text) if pipeline is not None else on_text,
                                      body=body)
            async with body:
                print(f"body: {body.name}; waiting up to {args.wait:g} s for it to connect")
                if not await body.wait_connected(args.wait):
                    print("mic-check: the body did not connect")
                    return 1
                follower = await run_follow(gate, body)  # the body's playback events open and close the gate
                print(f"listening for {args.seconds:g} s: speak now (the body's microphone must be allowed, not switched off)")
                try:
                    report = await listen(body, args.seconds, on_chunk=pipeline.push if pipeline is not None else None,
                                          on_idle=pipeline.stall if pipeline is not None else None,
                                          keep_bytes=UTTERANCE_MAX_BYTES if args.transcribe and seg is None else 0)
                except NotSupported as e:
                    print(f"mic-check: this body offers no microphone ({e}). On the phone: a debug build, the "
                          "microphone permission granted, then Connect again")
                    return 1
                finally:
                    if pipeline is not None:
                        pipeline.end_of_stream()  # an utterance still open is ended and submitted here
                drained = True
                if pipeline is not None:
                    await pipeline.drain()
                if decoder is not None:  # inside the body block: the last utterances can still be echoed or answered
                    drained = await decoder.drain()  # wait for decodes still in flight
                if speech is not None:
                    await speech.wait_quiet(TTS_QUIET_WAIT_S)  # let the last stand-in reply be heard before the body closes
                    await speech.aclose()
                await stop_follow(follower)
                follower = None
            for line in report.lines():
                print(line)
            if pipeline is not None:
                print(f"echo handling: {pipeline.gated} hands-free utterance(s) dropped while the body spoke "
                      f"(half-duplex), {pipeline.own_voice} transcript(s) dropped as the body's own voice, "
                      f"{pipeline.barge_ins} barge-in(s)")
            ok = report.chunks > 0 and not report.silent and not report.ended_early and drained
            if decoder is None and args.transcribe and ok:
                ok = await _transcribe([("mic-check", report.kept)], config)
            print(f"mic-check: {'ok' if ok else 'PROBLEM'}")
            return 0 if ok else 1
        finally:
            await stop_follow(follower)
            if engine is not None:
                engine.close()

    return asyncio.run(go())


def _standin_agent(config: Config, body: Body, gate: Any = None) -> tuple[Any, Any, Callable[[str, str], Any]]:
    """mic-check --reply: the real agent loop and streamed speech, with the stand-in model (brain/agent/scripted.py
    StandInReplyModel: no key, no network, no spend). Returns (agent, speech, the decoder's on_text). `gate` (a
    SpeakingGate), if given, is told of every sentence sent (half-duplex and the own-voice guard)."""
    from .agent.body_tools import register_body_tools
    from .agent.budget import SpendGuard, load_prices
    from .agent.loop import Agent, AgentSettings, TurnInput, load_system_prompt
    from .agent.scripted import StandInReplyModel
    from .agent.tools import InputSource, ToolRegistry
    from .voice.tts import SentenceSpeech

    registry = ToolRegistry()
    register_body_tools(registry, body)
    guard = SpendGuard(config.caps, load_prices(), None)  # in memory only; the stand-in reports no usage
    guard.start()
    agent = Agent(registry, StandInReplyModel(), guard, settings=AgentSettings.from_config(config),
                  prompt=load_system_prompt(), filler=False)
    say = agent.speak_line if gate is None else gate.wrap_say(agent.speak_line)
    speech = SentenceSpeech(body, say, on_line=lambda line: print(f"  speech: {line}"),
                            on_cancel=None if gate is None else gate.note_cancel)
    agent.speech = speech

    async def answer(uid: str, text: str) -> None:
        if not text.strip():
            return
        r = await agent.run_turn(TurnInput(text, InputSource.BODY))
        print(f"{uid}: stand-in reply {r.outcome}" + (" (interrupted)" if r.outcome == "cancelled" else ""))

    return agent, speech, answer


def tts_check(args: argparse.Namespace, config: Config) -> int:
    """`tts-check [--body sim|phone] [--tries N]`: card P2-05's speech measurements (brain/voice/ttscheck.py)."""
    from .body import Capability, create_body
    from .voice.segmenter import Mode, Segmenter, Settings
    from .voice.ttscheck import run_tts_check
    from .voice.vad import SileroVad, VadUnavailable

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s", stream=sys.stdout)
    seg: Segmenter | None = None
    if getattr(args, "listen", False):  # card P2-07 step 1: count self-triggered utterances while the body speaks
        try:
            seg = Segmenter(SileroVad(), Settings(mode=Mode.HANDS_FREE), id_prefix="self")
        except VadUnavailable as e:
            print(f"tts-check: the voice-activity model cannot be used: {e}")
            return EXIT_REFUSED
    kind = args.body or config.body.kind
    token = None
    options: dict[str, Any] = {}
    if kind == "phone":
        token, problem = load_token(config)
        if token is None:
            print(problem)
            return EXIT_REFUSED
    else:
        options["speech_chars_per_s"] = SIM_SPEECH_CHARS_PER_S  # the sim's voice takes time and reports playback
    try:
        body = create_body(kind, config, token=token, **options)
    except ValueError as e:
        print(e)
        return EXIT_REFUSED

    async def go() -> int:
        async with body:
            print(f"body: {body.name}; waiting up to {args.wait:g} s for it to connect")
            if not await body.wait_connected(args.wait):
                print("tts-check: the body did not connect")
                return 1
            if not body.supports(Capability.SPEAK_TEXT):
                print("tts-check: this body cannot speak (no speak_text)")
                return 1
            if seg is not None and not body.supports(Capability.AUDIO_IN):
                print("tts-check: --listen needs a body with a microphone (on the phone: a debug build, the microphone "
                      "permission granted)")
                return 1
            report = await run_tts_check(body, tries=args.tries, segmenter=seg)
        for line in report.lines():
            print(line)
        print(f"tts-check: {'ok' if report.ok else 'PROBLEM'}")
        return 0 if report.ok else 1

    return asyncio.run(go())


def capture_check(args: argparse.Namespace, config: Config) -> int:
    """`capture-check [--body sim|phone] [--seconds N] [--rate HZ]`: card P1-01's acceptance run
    (brain/vision/capturecheck.py). Stills are measured in memory and dropped; nothing is written."""
    from .body import Capability, create_body
    from .vision.capturecheck import run_capture_check

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s", stream=sys.stdout)
    kind = args.body or config.body.kind
    token = None
    if kind == "phone":
        token, problem = load_token(config)
        if token is None:
            print(problem)
            return EXIT_REFUSED
    try:
        body = create_body(kind, config, token=token)
    except ValueError as e:
        print(e)
        return EXIT_REFUSED

    async def go() -> int:
        async with body:
            print(f"body: {body.name}; waiting up to {args.wait:g} s for it to connect")
            if not await body.wait_connected(args.wait):
                print("capture-check: the body did not connect")
                return 1
            if not body.supports(Capability.IMAGE):
                print("capture-check: this body cannot take stills (on the phone: grant the camera permission and "
                      "open the Camera screen; the app offers the camera only where its tracking is supported)")
                return 1
            print(f"capture-check: one still every {1 / args.rate:g} s for {args.seconds:g} s, longer edge at most "
                  f"{args.max_edge} px; nothing is saved")
            report = await run_capture_check(body, seconds=args.seconds, rate_hz=args.rate, max_edge_px=args.max_edge)
        for line in report.lines():
            print(line)
        for problem in report.problems():
            print(f"PROBLEM: {problem}")
        print(f"capture-check: {'ok' if report.ok else 'PROBLEM'}")
        return 0 if report.ok else 1

    return asyncio.run(go())


def face_sheet(args: argparse.Namespace, config: Config) -> int:
    """`face-sheet --folder PATH`: the face service on a folder of pictures, one contact sheet written under data/
    (brain/vision/facesheet.py). The pictures are only read."""
    from .vision.facesheet import make_sheet, summary_lines
    from .vision.faceservice import FaceServiceError
    from .vision.opencvface import load_service

    try:
        service = load_service(config.faces.backend, data_dir(config) / "models" / "face")
        report = make_sheet(service, Path(args.folder), data_dir(config))
    except FaceServiceError as e:
        print(f"face-sheet: {e}")
        return EXIT_REFUSED
    except OSError as e:
        print(f"face-sheet: {e.strerror or type(e).__name__}")
        return EXIT_REFUSED
    for line in summary_lines(report):
        print(line)
    return 0


def face_check(args: argparse.Namespace, config: Config) -> int:
    """`face-check [--body sim|phone] [--seconds N] [--rate HZ] [--threshold C] [--seed-check]`: the digiKam seed
    vectors against live stills (brain/vision/facecheck.py). Stills, crops and live vectors stay in memory; nothing
    is written and no model is called."""
    from .body import Capability, create_body
    from .vision.facecheck import FaceCheckError, load_engine, load_seeds, run_face_check, seed_check_lines

    seeds_dir = data_dir(config) / "faces" / "digikam_seed"
    try:
        people = load_seeds(seeds_dir)
    except FaceCheckError as e:
        print(f"face-check: {e}")
        return EXIT_REFUSED
    print("face-check: seeds " + ", ".join(f"{p.name} ({len(p.vectors)} vectors)" for p in people))
    if args.seed_check:
        for line in seed_check_lines(people, args.threshold):
            print(line)
        return 0
    try:
        engine = load_engine(data_dir(config) / "models" / "face")
    except ValueError as e:  # FaceCheckError (no OpenCV) or FaceModelError (models missing or changed)
        print(f"face-check: {e}")
        return EXIT_REFUSED
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s", stream=sys.stdout)
    kind = args.body or config.body.kind
    token = None
    if kind == "phone":
        token, problem = load_token(config)
        if token is None:
            print(problem)
            return EXIT_REFUSED
    try:
        body = create_body(kind, config, token=token)
    except ValueError as e:
        print(e)
        return EXIT_REFUSED

    async def go() -> int:
        async with body:
            print(f"body: {body.name}; waiting up to {args.wait:g} s for it to connect")
            if not await body.wait_connected(args.wait):
                print("face-check: the body did not connect")
                return 1
            if not body.supports(Capability.IMAGE):
                print("face-check: this body cannot take stills (on the phone: grant the camera permission and open "
                      "the Camera screen)")
                return 1
            print(f"face-check: one still every {1 / args.rate:g} s for {args.seconds:g} s, threshold "
                  f"{args.threshold:.3f}; nothing is saved")
            report = await run_face_check(body, engine, people, seconds=args.seconds, rate_hz=args.rate,
                                          max_edge_px=args.max_edge, threshold=args.threshold)
        for line in report.lines():
            print(line)
        return 0

    return asyncio.run(go())


async def _transcribe(groups: list[tuple[str, list[Any]]], config: Config) -> bool:
    """Print what the local speech model makes of each (utterance id, chunks) in `groups` (held in memory only).
    False if it could not run."""
    from .voice.hints import load_hints
    from .voice.stt import LocalWhisperEngine, SttError

    try:
        engine = LocalWhisperEngine(config.stt, hints=load_hints(config.paths.data_dir))
    except ValueError as e:
        print(f"mic-check: the vocabulary hints are refused: {e}")
        return False
    try:
        await engine.warm_async()
        for uid, chunks in groups:
            engine.start(uid)
            for chunk in chunks:
                engine.feed(chunk)
            r = await engine.finish()
            print(f"{uid}: speech model {engine.config.model} on {engine.device_used}: {r.duration_s:.1f} s decoded in "
                  f"{r.decode_ms:.0f} ms" + (f" (empty: {r.empty_reason})" if r.empty_reason else ""))
            print(f"{uid}: heard: {r.text}" if r.text else f"{uid}: heard: (no words)")
    except SttError as e:
        print(f"speech to text could not run: {type(e).__name__}: {e}")
        return False
    finally:
        engine.close()
    return True


def chaos(argv: list[str]) -> int:
    """The chaos harness (tools/chaos, card X-01). It runs under a stricter guard than the brain itself:
    loopback only, no [egress] destination at all, installed before the harness is even imported."""
    from .egress import EgressPolicy, install_guard

    install_guard(EgressPolicy())
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))  # the harness lives in tools/, outside the brain package
    from tools.chaos.runner import main as chaos_main

    return chaos_main(argv)


def _int_in_range(low: int, high: int, what: str) -> Callable[[str], int]:
    """argparse type: a whole number from low to high, else a clean `error:` line and exit code 2."""
    def convert(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{what} must be a whole number, not {text[:40]!r}") from None
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"{what} must be from {low} to {high}, not {text[:40]}")
        return value
    return convert


def _float_in_range(low: float, high: float, what: str) -> Callable[[str], float]:
    """argparse type: a finite number from low to high (NaN, infinity and out-of-range values are refused)."""
    def convert(text: str) -> float:
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{what} must be a number, not {text[:40]!r}") from None
        if not math.isfinite(value) or not low <= value <= high:
            raise argparse.ArgumentTypeError(f"{what} must be a finite number from {low:g} to {high:g}, "
                                             f"not {text[:40]}")
        return value
    return convert


def split_profile_arg(argv: list[str]) -> tuple[str | None, list[str]]:
    """Take `--profile NAME` (or `--profile=NAME`) out of the arguments wherever it stands. Returns (the validated
    name or None, the other arguments). ProfileError for a missing, repeated or invalid name."""
    from .profiles import validate_name

    name: str | None = None
    rest: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--profile" or arg.startswith("--profile="):
            if name is not None:
                raise ProfileError("--profile was given twice; use one")
            if arg == "--profile":
                if i + 1 >= len(argv) or argv[i + 1].startswith("-"):
                    raise ProfileError("a profile name is needed after it, for example: --profile mary")
                i += 1
                name = validate_name(argv[i])
            else:
                name = validate_name(arg.partition("=")[2])
        else:
            rest.append(arg)
        i += 1
    return name, rest


def profile_cli(argv: list[str]) -> int:
    """`profile create NAME | list | show NAME`: no brain config is needed (and none is read)."""
    from .profiles import profile_command

    pp = argparse.ArgumentParser(prog="python -m brain profile")
    psub = pp.add_subparsers(dest="action")
    psub.add_parser("create", help="make profiles/NAME/ with safe defaults").add_argument("name")
    psub.add_parser("list", help="the profiles: port, live calls, key present or missing, capture, last used")
    psub.add_parser("show", help="the effective config of one profile (no secrets)").add_argument("name")
    ns = pp.parse_args(argv)
    if ns.action is None:
        pp.print_help()
        return EXIT_REFUSED
    return profile_command(vars(ns))


def build_parser(config: AnyConfig) -> argparse.ArgumentParser:
    net = as_config(config).network
    port_type = _int_in_range(PORT_MIN, PORT_MAX, "a port")
    parser = argparse.ArgumentParser(prog="python -m brain")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("info", help="version, config and key presence (default)")
    sub.add_parser("profile", help="create, list or show a person's own setup: profile create NAME | list | show NAME")
    for name, helptext in (("serve", "run the protocol v0 WebSocket server"),
                           ("probe", "run the echo test as a test body against a running server "
                                     "(replaces a connected body, which then stops)")):
        sp = sub.add_parser(name, help=helptext)
        sp.add_argument("--host", default=net.host)
        sp.add_argument("--port", type=port_type, default=net.port,
                        help=f"TCP port, {PORT_MIN} to {PORT_MAX} (well-known ports are not refused)")
    pp = sub.add_parser("pair", help="send this brain's link token to the phone body (debug builds of the body only)")
    pp.add_argument("--rotate", action="store_true", help="make a new token first (the old one stops working)")
    s = sub.choices["serve"]
    s.add_argument("--no-phone-link", dest="phone_link", action="store_false",
                   help="do not set up the phone's reverse port forward")
    s.add_argument("--allow-remote", action="store_true",
                   help="allow a non-loopback --host (unencrypted; logs a loud warning)")
    s.add_argument("-v", "--verbose", action="store_true", help="debug logging (every clock sample, payloads)")
    s.add_argument("--supervised", action="store_true",
                   help="run under the launcher: restart the brain if it dies unexpectedly (bounded; never after "
                        "a fail-closed refusal)")
    sub.choices["probe"].add_argument("--count", type=_int_in_range(1, ECHO_TEST_MAX_COUNT, "--count"),
                                         default=1000, help=f"echoes, 1 to {ECHO_TEST_MAX_COUNT}")
    sub.choices["probe"].add_argument("--bytes", type=_int_in_range(0, ECHO_TEST_MAX_BYTES, "--bytes"),
                                         default=100 * 1024, help=f"bytes per echo, 0 to {ECHO_TEST_MAX_BYTES}")
    bc = sub.add_parser("body-check", help="start a body, call every agent tool, try the boundary requests")
    bc.add_argument("--body", choices=("sim", "phone"), default=None, help="default: config.toml [body] kind")
    bc.add_argument("--wait", type=_float_in_range(0.0, BODY_CHECK_WAIT_MAX_S, "--wait"), default=BODY_CHECK_WAIT_DEFAULT_S,
                    help=f"seconds to wait for the body to connect, 0 to {BODY_CHECK_WAIT_MAX_S:g}")
    mc = sub.add_parser("mic-check", help="listen to a body's microphone: chunks, loss, level; nothing is saved")
    mc.add_argument("--body", choices=("sim", "phone"), default=None, help="default: config.toml [body] kind")
    mc.add_argument("--seconds", type=_float_in_range(0.5, MIC_CHECK_MAX_S, "--seconds"), default=5.0,
                    help=f"how long to listen, up to {MIC_CHECK_MAX_S} (300 is the card's acceptance run)")
    mc.add_argument("--wait", type=_float_in_range(0.0, BODY_CHECK_WAIT_MAX_S, "--wait"), default=BODY_CHECK_WAIT_DEFAULT_S,
                    help=f"seconds to wait for the body to connect, 0 to {BODY_CHECK_WAIT_MAX_S:g}")
    mc.add_argument("--transcribe", action="store_true",
                    help=f"also print what the local speech model heard (at most {UTTERANCE_MAX_S} s, or each "
                         "utterance with --segment; in memory only)")
    mc.add_argument("--segment", choices=("push-to-talk", "hands-free"), default=None,
                    help="also cut the audio into utterances with the voice-activity model (docs/vad.md) and print "
                         "each start and end; push-to-talk: the body's button owns each utterance")
    mc.add_argument("--echo", action="store_true",
                    help="with --segment and --transcribe: the body speaks \"I heard: <words>\" after each utterance "
                         "(no model call; hands-free may hear itself)")
    mc.add_argument("--reply", action="store_true",
                    help="with --segment and --transcribe: a stand-in for the model (no call, no spend) answers each "
                         "utterance, streamed to the body a sentence at a time; pressing the button while it talks "
                         "stops it (card P2-05)")
    tc = sub.add_parser("tts-check", help="streamed speech on a body: first audio, gaps and cancel times; no model call")
    tc.add_argument("--body", choices=("sim", "phone"), default=None, help="default: config.toml [body] kind")
    tc.add_argument("--tries", type=_int_in_range(0, TTS_CHECK_TRIES_MAX, "--tries"), default=10,
                    help=f"cancel tries, 0 to {TTS_CHECK_TRIES_MAX} (the card asks for 10)")
    tc.add_argument("--wait", type=_float_in_range(0.0, BODY_CHECK_WAIT_MAX_S, "--wait"), default=BODY_CHECK_WAIT_DEFAULT_S,
                    help=f"seconds to wait for the body to connect, 0 to {BODY_CHECK_WAIT_MAX_S:g}")
    tc.add_argument("--listen", action="store_true",
                    help="also listen to the body's microphone (hands-free segmenter) and count the utterances it "
                         "emits while the body speaks, with nobody talking: self-triggers (card P2-07 step 1)")
    cc = sub.add_parser("capture-check", help="camera stills from a body: rate, capture-to-ready time, tracking; "
                                              "nothing is saved")
    cc.add_argument("--body", choices=("sim", "phone"), default=None, help="default: config.toml [body] kind")
    cc.add_argument("--seconds", type=_float_in_range(1.0, CAPTURE_CHECK_MAX_S, "--seconds"), default=60.0,
                    help=f"how long to capture, up to {CAPTURE_CHECK_MAX_S} (300 is the card's acceptance run)")
    cc.add_argument("--rate", type=_float_in_range(0.1, CAPTURE_CHECK_RATE_HZ_MAX, "--rate"), default=1.0,
                    help=f"stills a second, 0.1 to {CAPTURE_CHECK_RATE_HZ_MAX:g} (the card: 1)")
    cc.add_argument("--max-edge", type=_int_in_range(CAPTURE_MAX_EDGE_PX_MIN, CAPTURE_MAX_EDGE_PX_MAX, "--max-edge"),
                    default=DEFAULT_MAX_EDGE_PX, help="longest edge asked for, in pixels (never enlarged)")
    cc.add_argument("--wait", type=_float_in_range(0.0, BODY_CHECK_WAIT_MAX_S, "--wait"), default=BODY_CHECK_WAIT_DEFAULT_S,
                    help=f"seconds to wait for the body to connect, 0 to {BODY_CHECK_WAIT_MAX_S:g}")
    fc = sub.add_parser("face-check", help="a development test: faces in a body's stills matched against the digiKam "
                                           "seeds; nothing is saved, no model call")
    fc.add_argument("--body", choices=("sim", "phone"), default=None, help="default: config.toml [body] kind")
    fc.add_argument("--seconds", type=_float_in_range(1.0, FACE_CHECK_MAX_S, "--seconds"), default=60.0,
                    help=f"how long to run, up to {FACE_CHECK_MAX_S}")
    fc.add_argument("--rate", type=_float_in_range(0.1, CAPTURE_CHECK_RATE_HZ_MAX, "--rate"), default=0.5,
                    help=f"stills a second, 0.1 to {CAPTURE_CHECK_RATE_HZ_MAX:g} (default one every 2 s)")
    fc.add_argument("--max-edge", type=_int_in_range(CAPTURE_MAX_EDGE_PX_MIN, CAPTURE_MAX_EDGE_PX_MAX, "--max-edge"),
                    default=DEFAULT_MAX_EDGE_PX, help="longest edge asked for, in pixels (never enlarged)")
    fc.add_argument("--wait", type=_float_in_range(0.0, BODY_CHECK_WAIT_MAX_S, "--wait"), default=BODY_CHECK_WAIT_DEFAULT_S,
                    help=f"seconds to wait for the body to connect, 0 to {BODY_CHECK_WAIT_MAX_S:g}")
    fc.add_argument("--threshold", type=_float_in_range(-1.0, 1.0, "--threshold"), default=FACE_MATCH_COSINE_MIN,
                    help=f"cosine (max rule) below which a face is unknown; default {FACE_MATCH_COSINE_MIN}")
    fc.add_argument("--seed-check", action="store_true",
                    help="no camera: how tight the seed clusters are (own mean, pairwise, cross-person, leave one out)")
    fs = sub.add_parser("face-sheet", help="run the face service on a folder of pictures and write one contact sheet with "
                                           "boxes under data/ (delete it after looking)")
    fs.add_argument("--folder", required=True, help="the folder of JPEG or PNG pictures; only read")
    from .identity.console import add_parser as add_people_parser

    add_people_parser(sub)
    from .identity.enrol import add_parser as add_enrol_parser

    add_enrol_parser(sub)
    ch = sub.add_parser("chat", help="talk to the agent loop (SimBody and a scripted model unless told otherwise)")
    ch.add_argument("--body", choices=("sim", "phone"), default=None, help="default: config.toml [body] kind")
    ch.add_argument("--as-app", action="store_true",
                    help="feed typed lines as APP-channel turns (body content) instead of the privileged console")
    which = ch.add_mutually_exclusive_group()
    which.add_argument("--fake-model", action="store_true",
                       help="the scripted model: no key, no network, no spend (the default)")
    which.add_argument("--live", action="store_true",
                       help="the real model API: needs ANTHROPIC_API_KEY and [models] allow_live_calls = true; "
                            "capped by [caps]; prints the cost after each turn")
    ch.add_argument("--quiet", action="store_true", help="do not show the live event trace")
    tk = sub.add_parser("talk", help="hold the body's button, speak, let go and hear the real model answer (paid; "
                                     "until Ctrl+C)")
    tk.add_argument("--body", choices=("sim", "phone"), default=None, help="default: config.toml [body] kind")
    tk.add_argument("--stand-in", action="store_true",
                    help="a stand-in answers instead of the model: no key, no network, no spend")
    sc = sub.add_parser("stt-check", help="transcribe a 16 kHz mono 16-bit WAV file with the local speech model")
    sc.add_argument("file", help=f"the WAV file (16 kHz, mono, 16-bit PCM, at most {UTTERANCE_MAX_S} s)")
    sc.add_argument("--model", choices=STT_MODELS, default=None, help="default: config.toml [stt] model")
    sc.add_argument("--device", choices=STT_DEVICES, default=None, help="default: config.toml [stt] device")
    sc.add_argument("--compute-type", choices=STT_COMPUTE_TYPES, default=None, help="default: config.toml [stt] compute_type")
    sub.add_parser("chaos", add_help=False,
                   help="run the chaos and boundary test harness (card X-01; `chaos --help` for its options)")
    w = sub.add_parser("watch", help="show the event files (live with --follow); --health shows the health panel")
    w.add_argument("--component", action="append", choices=COMPONENTS, help="only this component (repeatable)")
    w.add_argument("--level", choices=tuple(LEVELS), default="DEBUG", help="minimum level")
    w.add_argument("--type", action="append", help="event type or glob such as 'tool.*' (repeatable)")
    w.add_argument("--session", help="only events of this session id")
    w.add_argument("--turn", help="only events of this turn id (t-3, or the whole id)")
    w.add_argument("--run", help="only events of this run of the brain (r-...)")
    w.add_argument("--since", help="only events since: 10s, 5m, 2h, 1d, or a time like 2026-11-13T10:00")
    w.add_argument("--detail", action="store_true", help="every field of every event")
    w.add_argument("-f", "--follow", action="store_true", help="keep showing new events as they arrive")
    w.add_argument("--health", action="store_true", help="show the health panel, refreshed every second")
    w.add_argument("--source", help="a folder of event files, or one events-*.jsonl file (default: data/logs)")
    sub.add_parser("health", help="print the health panel (data/health.json); says STALE if the brain stopped")
    d = sub.add_parser("demo-trace", help="a scripted conversation against SimBody: a complete trace, no hardware")
    d.add_argument("--unavailable", action="store_true",
                   help="start with the body link, camera and microphone unavailable")
    d.add_argument("--no-files", action="store_true", help="print only; do not write data/logs or data/health.json")
    d.add_argument("--detail", action="store_true", help="every field of every event")
    for name, sp in sub.choices.items():  # listed in --help; main() takes --profile out of the line before parsing
        if name not in ("chaos", "profile"):
            sp.add_argument("--profile", metavar="NAME", default=argparse.SUPPRESS,
                            help="use profiles/NAME/ (its config.toml, .env, data/ and link token); default: the main setup")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Every command starts here, behind the outermost crash barrier.

    A config.toml or .env problem stops the brain with ONE clear message on stderr and exit code 2 (fail
    closed, H-05). Anything unexpected that reaches this level prints ONE line and where the details are,
    writes a crash report (data/crash/), and exits with EXIT_CRASH: never a raw traceback. Ctrl+C ends
    quietly. SystemExit (argparse's own messages and --help) passes through unchanged."""
    try:
        return _main(argv)
    except ConfigError as e:
        obs.emit("config.error", "configuration refused; not starting", problem=str(e)[:200])
        print(f"config error: {e}", file=sys.stderr)
        print("the brain did not start; "
              + ("check the profile name and folder" if isinstance(e, ProfileError) else "fix the file")
              + " and run it again", file=sys.stderr)
        return EXIT_REFUSED
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


def _crashed(exc: BaseException) -> int:
    from .obs.crash import exception_details, write_report

    obs.emit("process.crash", f"unexpected {type(exc).__name__} reached main()", error=type(exc).__name__,
             command=_run["command"])
    folder = _run["data_dir"]
    if folder is None:
        try:
            folder = as_config(None).paths.data_dir
        except ConfigError:
            folder = REPO_ROOT / "data"
    report = write_report(folder, "crash", exception_details(exc, str(_run["command"])), obs.LOG.recent(30))
    if logging.getLogger().handlers:  # the log file keeps the traceback (the console handler shows one line)
        logging.getLogger("brain").critical("unexpected %s reached main()", type(exc).__name__, exc_info=exc)
    print(f"the brain stopped unexpectedly ({type(exc).__name__}); "
          + (f"details in {report}" if report else "the crash report could not be written; see data/logs"),
          file=sys.stderr)
    return EXIT_CRASH


def _main(argv: list[str] | None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    name, rest = split_profile_arg(argv)  # argv keeps --profile: `serve --supervised` hands it to its child
    if rest[:1] == ["profile"]:
        if name is not None:
            raise ProfileError("the profile command takes the name as its own argument "
                               "(profile create NAME), not as --profile")
        _run["command"] = "profile"
        return _barrier(lambda: profile_cli(rest[1:]))
    if rest[:1] == ["chaos"] and name is not None:
        raise ProfileError("chaos runs in its own sandbox and does not use a profile")
    if name is None:
        config = as_config(load_config())
    else:
        from .profiles import load_profile_config

        config = load_profile_config(name)
    _run["data_dir"] = config.paths.data_dir
    parser = build_parser(config)
    if rest[:1] == ["chaos"]:
        _run["command"] = "chaos"
        return _barrier(lambda: chaos(rest[1:]))
    args = parser.parse_args(rest)
    _run["command"] = args.cmd or "info"
    return _barrier(lambda: _run_command(args, config, argv))


def _barrier(run: Callable[[], int]) -> int:
    """The outermost crash barrier around a command (after its arguments are parsed): anything unexpected
    becomes one line, a crash report and EXIT_CRASH."""
    try:
        return run()
    except (ConfigError, KeyboardInterrupt):
        raise  # main() answers these
    except Exception as e:  # broad-except: the outermost crash barrier: one line, a crash report, no traceback
        from .transport.server import PortInUse  # imported only now: most commands never listen

        if isinstance(e, PortInUse):  # an expected refusal, not a crash: one plain line, no crash report
            obs.emit("startup.refused", "the system refused the brain's port; not starting" if e.refused else
                     "the brain's port is already in use; not starting",
                     reason="port_refused" if e.refused else "port_in_use", port=e.port)
            print(f"{_run['command']}: could not listen on {e}", file=sys.stderr)
            return EXIT_REFUSED
        return _crashed(e)


def _run_command(args: argparse.Namespace, config: Config, argv: list[str]) -> int:
    from .egress import EgressPolicy, install_guard

    obs.emit("config.loaded", "config passed the gate", file=Path(config.source).name, body_kind=config.body.kind)
    # The guard goes on before anything else runs. Only `probe` dials a port of another local process.
    probe_port = ({args.port} if args.cmd == "probe" and is_loopback(args.host) and PORT_MIN <= args.port <= PORT_MAX
                  else set())
    install_guard(EgressPolicy.from_config(config, local_ports=probe_port))
    from .vision.approval import sweep_leftovers

    sweep_leftovers(config.paths.data_dir)  # pictures a crashed run left; every command, whatever its stdin
    if args.cmd in ("watch", "health"):  # read-only viewers: no start/stop events of their own
        return watch(args, config) if args.cmd == "watch" else health(args, config)
    obs.emit("brain.start", f"{_run['command']} starting", command=_run["command"], version=__version__)
    code = _command(args, config, argv)
    obs.emit("brain.stop", f"{_run['command']} ended", command=_run["command"], exit_code=code)
    return code


def _command(args: argparse.Namespace, config: Config, argv: list[str]) -> int:
    if args.cmd == "body-check":
        return body_check(args, config)
    if args.cmd == "serve":
        return serve(args, config, argv)
    if args.cmd == "probe":
        return probe(args, config)
    if args.cmd == "pair":
        return pair(args, config)
    if args.cmd == "demo-trace":
        return demo_trace(args, config)
    if args.cmd == "chat":
        return chat(args, config)
    if args.cmd == "talk":
        return talk(args, config)
    if args.cmd == "stt-check":
        return stt_check(args, config)
    if args.cmd == "mic-check":
        return mic_check(args, config)
    if args.cmd == "tts-check":
        return tts_check(args, config)
    if args.cmd == "capture-check":
        return capture_check(args, config)
    if args.cmd == "face-check":
        return face_check(args, config)
    if args.cmd == "face-sheet":
        return face_sheet(args, config)
    if args.cmd == "enrol":
        from .identity.enrol import command as enrol_command

        return enrol_command(args, config, load_token)
    if args.cmd == "people":
        from .identity.console import people

        return people(args, data_dir(config) / "identity")
    return info(config)


if __name__ == "__main__":
    raise SystemExit(main())

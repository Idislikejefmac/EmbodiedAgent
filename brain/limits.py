"""Named limits: the one home for every size, count, rate, time and tolerance bound in the brain (H-11).

docs/testing/00 section 3.1 and Appendix A are canonical for names and values. Product modules import
their limits from here (older module-level names such as `protocol.MAX_TEXT_BYTES` still exist as
re-exports, so callers keep working). Each constant carries its reason and, where it is not an
Appendix A "Existing" value, the word Provisional: the owning card confirms it by measurement or a
recorded decision.

Rules (tests/test_limits.py enforces them):
- every constant here is used by product code (brain/ or tools/migrate.py) and by at least one test,
  except the documented exceptions listed in that test;
- the limits the body app also enforces ("Kt" below) are pinned against protocol/v0.md and the body app's
  constants (`Limits.kt` does not exist yet: its names still differ, Appendix A.10 item 6; hardening batch 3).

Not limits (kept where they are): format constants fixed by the spec (the 20-byte binary header,
close codes), regular expressions, and algorithm tuning parameters (the clock estimator's horizon and
aging). Money caps are Jeff's choice and live in config.toml; this file holds only their sanity bounds.

This module imports nothing from the brain, so any module may import it.
"""

# ---- A.1 transport and protocol (P0-05) -------------------------------------------------------------------
MAX_TEXT_BYTES = 65_536  # one text frame, UTF-8 bytes (spec section 1). Kt. Existing.
MAX_BINARY_BYTES = 8 * 1024 * 1024  # data in one binary frame (spec section 5). Kt (BinaryFrame MAX_DATA). Existing.
BINARY_HEADER_BYTES = 20  # fixed by the spec (section 5); not a tunable limit, named so MAX_FRAME_BYTES is exact.
MAX_FRAME_BYTES = MAX_BINARY_BYTES + BINARY_HEADER_BYTES  # websockets max_size after authentication. Existing.
PRE_AUTH_MAX_BYTES = 16 * 1024  # largest frame before authentication (hello and auth are about 1 kB). Existing.
MAX_PENDING_HANDSHAKES = 4  # unauthenticated connections at once; a new one evicts the oldest. Existing.
FIRST_FRAME_TIMEOUT_S = 2.0  # a real body sends hello at once; idle sockets are dropped quickly. Existing.
HANDSHAKE_TIMEOUT_S = 10.0  # the whole handshake (spec section 4.2). Kt (HANDSHAKE_TIMEOUT_MS). Existing.
WS_RECV_QUEUE_FRAMES = 4  # websockets max_queue: frames buffered per connection before TCP backpressure, so at
#                           most 4 x MAX_FRAME_BYTES (32 MiB) before the text check. Reviewed for H-04: kept.
HEARTBEAT_MS = 2000  # spec section 7. Kt (DEFAULT_HEARTBEAT_MS). Existing.
LIVENESS_TIMEOUT_MS = 6000  # three missed heartbeats. Kt (DEFAULT_LIVENESS_MS). Existing.
HEARTBEAT_MS_MIN = 100  # hello.heartbeat_ms bounds in the schema (H-12). Appendix A.
HEARTBEAT_MS_MAX = 60_000
LIVENESS_TIMEOUT_MS_MIN = 300  # hello.liveness_timeout_ms bounds in the schema; must also exceed the heartbeat.
LIVENESS_TIMEOUT_MS_MAX = 300_000
SEND_TIMEOUT_S = 30.0  # a blocked send aborts the connection (spec section 7). Was a literal.
BINARY_PAIR_TIMEOUT_S = 10.0  # wait for the binary half of a message (not in the spec, A.10 item 4). Was a literal.
REQUEST_TIMEOUT_S = 10.0  # Link.request default (not in the spec, A.10 item 4). Was a literal.
CLOSE_TIMEOUT_S = 2.0  # close handshake wait. Was a literal.
CLOSE_REASON_MAX_CHARS = 120  # a WebSocket close reason fits 123 bytes (ASCII reasons only). Was a literal.
LINK_TIMEOUT_S_MAX = 3600.0  # largest handshake, binary or send timeout a Link or BrainServer is built with (H-12).
MAX_PEER_ERRORS_PER_MIN = 20  # more protocol errors from the peer in a minute is fatal (spec section 7). Kt.
MAX_ID = 2**32 - 1  # message ids (spec section 3). Kt. Existing.
MAX_TS = 2**53 - 1  # timestamps in microseconds (spec section 6). Kt. Existing.
ERROR_MESSAGE_MAX_CHARS = 500  # error.message (spec section 9; schema maxLength). Was a literal.
RECENT_IDS_KEPT = 1024  # peer ids remembered to refuse a repeat (H-25); an older replay is not detected.
TOKEN_BYTES = 32  # the pairing token (spec section 4.2). Kt (LinkAuth TOKEN_BYTES). Existing.
TOKEN_MIN_BYTES = TOKEN_BYTES  # the server and link refuse a shorter token (H-12).
NONCE_BYTES = 32  # handshake nonce (spec section 4.2). Existing.
ACL_TOOL_TIMEOUT_S = 15.0  # the icacls subprocess that makes the token folder private. Was a literal.
CLOCK_MAX_FIT_PPM = 200.0  # drift-fit sanity bound. Kt (ClockOffset MAX_FIT_PPM). Existing (renamed).
CLOCK_HISTORY_MAX = 5_000  # estimator history samples (2.8 h at one per 2 s), as on the body. Was a literal.
ECHO_TEST_MAX_COUNT = 10_000  # echoes in one probe (the phone enforces the same; H-18). Kt (MAX_ECHO_COUNT).
ECHO_TEST_MAX_BYTES = 1_048_576  # bytes in one echo, both sides (H-18); the brain refuses a larger echo (H-04).
ADB_LINK_RECHECK_S = 60  # re-run the reverse port forward (spec section 1). One constant now (was two, H-11).

# Handler queue and floods of valid frames (H-04, H-09; DEC-104). All Provisional.
HANDLER_QUEUE = 256  # messages waiting for the brain's handler; beyond this the body gets `busy`. Existing.
HANDLER_QUEUE_MAX_BYTES = 64 * 1024 * 1024  # bytes (text plus binary) waiting for the handler; `busy` beyond. The
#   count alone allowed 256 x 8 MiB = 2 GiB (H-04). Appendix A proposed 32 MiB; 64 MiB per hardening batch 2.
EVENT_MAX_BYTES = 16 * 1024  # one event message as text (events are names and small data). Provisional.
MAX_IMAGE_BYTES = 2 * 1024 * 1024  # one still from the body (A.5; far below the wire's 8 MiB). Kt later. Provisional.
AUDIO_IN_MAX_CHUNK_BYTES = 5_120  # one microphone chunk: two nominal 80 ms chunks at 16 kHz mono (A.5). Provisional.
PEER_MSG_MAX_PER_S = 100  # valid messages per second per type from the peer (token bucket refill). Provisional.
PEER_MSG_BURST = 100  # bucket size: messages per type the peer may send at once. Provisional.
PEER_RATE_SANITY_MAX = 100_000.0  # largest rate or burst a BrainServer may be built with (tests raise the default).
PEER_HEARTBEAT_MAX_PER_S = 10  # heartbeat requests per second (a real peer sends one per 2 s). Provisional.
PEER_ECHO_MAX_PER_S = 2_000  # echo requests per second: above the about 600 a window-4 echo test reached on
#   loopback (measured 13 Nov 2026), so a real test never gets `busy`. Provisional.
PEER_EXCESS_MAX_PER_MIN = 1_000  # messages over their type's rate in one minute before the link is closed
#   (sustained flooding, DEC-104). Provisional.
PEER_LOG_LINES_PER_MIN_MAX = 60  # log lines a peer can cause per minute per connection (T-P0-05-047). Provisional.
LOG_RECORD_MAX_BYTES = 2048  # one log record's message, UTF-8 (T-P0-05-047, H-08). Provisional.
LOG_PEER_KEYS_SHOWN = 8  # how many keys or names of a peer's message one log line may list (H-08). Provisional.
LOG_PEER_ITEM_MAX_CHARS = 40  # each such name, truncated (H-08). Provisional.

# ---- A.2 body interface and tools (P0-06) -------------------------------------------------------------------
CAPTURE_MAX_EDGE_PX_MIN = 64  # capture_image.max_edge on the wire (spec section 8). Kt. Existing (was a tuple).
CAPTURE_MAX_EDGE_PX_MAX = 4096
POSE_RATE_MAX_HZ = 30.0  # set_pose_rate (spec section 8). Kt. Existing (renamed from MAX_POSE_RATE_HZ).
WIRE_IMAGE_EDGE_MAX_PX = 8192  # image width and height in the wire header (schema `image`); Image enforces it (H-34).
AUDIO_SAMPLE_RATE_HZ_MIN = 8_000  # PCM sample rate on the wire (schema `pcm`); AudioChunk enforces it (H-34).
AUDIO_SAMPLE_RATE_HZ_MAX = 192_000
AUDIO_CHANNELS_MAX = 2  # mono or stereo (schema `pcm.channels`) (H-34).
DISPLAY_NAME_MAX_CHARS = 40  # a person's name (PersonName; the tool catalogue's output schemas match) (H-16).
QUAT_NORM_TOL = 1e-3  # a unit quaternion's norm may differ from 1 by this much, then it is renormalised. Was a literal.
EVENT_QUEUE = 256  # body event stream, drop oldest. Existing.
POSE_QUEUE = 16  # body pose stream, drop oldest. Existing.
AUDIO_QUEUE = 64  # body audio stream, drop oldest. Existing.
AUDIO_IN_START_RETRY_S = 2.0  # a body that refused or did not answer start_audio_in (or stop_audio_in) is asked
#   again after this long while a stream is open (P2-02); each further failure doubles the wait. Provisional.
AUDIO_IN_START_RETRY_MAX_S = 30.0  # ... up to this. A `mic_state` event saying the body is no longer muted asks
#   again at once (P2-02). Provisional.
AUDIO_IN_UNWANTED_STOP_AFTER = 25  # microphone chunks (2 s) with no stream open before the body is told to stop
#   again (P2-02). Provisional.
AUDIO_IN_UNWANTED_CLOSE_AFTER = 100  # such chunks (8 s) before the link is closed: a body that streams its
#   microphone unasked is not trusted (T-P2-02-012). Provisional.
POSE_WAIT_S = 2.0  # get_pose tool waits this long for a pose. Existing.
DEFAULT_MAX_EDGE_PX = 640  # capture_image tool default (the catalogue's default). Existing.
MAX_ARGS_BYTES = 64 * 1024  # tool arguments as JSON; also the per-string and per-name cap. Existing.
MAX_ARGS_DEPTH = 8  # tool argument nesting. Existing.
MAX_ARGS_NODES = 2000  # values in one tool call's arguments. Existing.
MAX_KEYS_SHOWN = 5  # argument names in a log line or a refusal detail. Existing.
LOG_KEY_MAX_CHARS = 40  # one shown argument name or path part. Was a literal.
TOOL_NAME_MAX_CHARS = 64  # a refused tool name as shown. Was a literal.
TOOL_DEFAULT_TIMEOUT_S = 15.0  # registry default timeout. Existing (renamed from DEFAULT_TIMEOUT_S).
TOOL_TIMEOUT_MAX_S = 600  # catalogue sanity bound on timeout_s. Was a literal.
ABANDONED_TASKS_PER_TOOL_MAX = 4  # handlers that ignore cancellation, per tool, before it is shut off (H-20).

# ---- A.3 config, CLI, logs and migration (P0-04) --------------------------------------------------------------
PORT_MIN = 1  # TCP port range for --port and [network] port (H-18, H-05). Well-known ports are not refused: the
PORT_MAX = 65535  # loopback bind needs no privilege on the machines in use and the spec names no floor.
BODY_CHECK_WAIT_DEFAULT_S = 30.0  # `--wait` of the body commands when it is not given.
BODY_CHECK_WAIT_MAX_S = 3600.0  # `body-check --wait`: an hour is longer than any real wait (X01-F02). Provisional.
CONFIG_MAX_BYTES = 65_536  # config.toml, checked before it is parsed (H-05). Provisional.
ENV_FILE_MAX_BYTES = 16_384  # .env, checked before it is parsed (H-05). Provisional.
ENV_VALUE_MAX_CHARS = 4_096  # one .env value (API keys are about 100 characters). Provisional.
ENV_KEY_MAX_CHARS = 64  # one .env key name. Provisional.
CONFIG_TEXT_MAX_CHARS = 253  # a config text value such as [network] host (a DNS name is at most 253). Provisional.
CONFIG_PATH_MAX_CHARS = 260  # a config path value (the classic Windows MAX_PATH). Provisional.
MODEL_NAME_MAX_CHARS = 128  # a [models] id. Provisional.
EGRESS_HOSTS_MAX = 64  # entries in [egress] allowed_hosts (a handful are expected). Provisional.
SPEND_CAP_SANITY_MAX = 100.0  # USD: largest money cap config.toml may set, so a typo cannot set a huge one (A.4).
LLM_REQUESTS_PER_HOUR_MAX = 3_600  # sanity bound on [caps] requests_per_hour (one a second). Provisional.
OUTPUT_TOKENS_SANITY_MAX = 8_192  # sanity bound on [caps] max_tokens (default 1,024, A.4 MAX_OUTPUT_TOKENS).
LOG_CAPTURE_MB_MAX = 1_024  # sanity bound on [logging] capture_max_mb (full-prompt capture, P0-07). Provisional.
LOG_CAPTURE_DAYS_MAX = 90  # sanity bound on [logging] capture_max_days (default REQUEST_LOG_RETENTION_DAYS).
REQUEST_LOG_RETENTION_DAYS = 14  # full-prompt capture kept this long by default (doc 50 B-10). Provisional.
LOG_FILE_MAX_BYTES = 10 * 1024 * 1024  # one rotating brain log file. Was a literal.
LOG_FILE_BACKUPS = 3  # rotated brain log files kept. Was a literal.
RESOLVED_TTL_S = 600.0  # addresses learned for a listed egress host stay reachable this long. Existing.
SCRYPT_LOG_N = 17  # archive key derivation, 2**17 (about 128 MiB); restore accepts ONLY this (H-01). Existing.
PASSPHRASE_MIN_CHARS = 12  # archive passphrase. Existing (renamed from MIN_PASSPHRASE).
ARCHIVE_MAX_BYTES = 8 * 1024**3  # a migration archive larger than this is refused before it is read (H-01).
ARCHIVE_UNPACKED_MAX_BYTES = 32 * 1024**3  # bytes extracted from one archive: a gzip bomb stops here (H-01).
ARCHIVE_MEMBERS_MAX = 200_000  # entries in one archive (a huge member count is a bomb too). Provisional.

# ---- X-02 observability: live trace, health view, crash barrier (brain/obs; docs/observability.md) ------------
# All Provisional (card X-02, 13 Nov 2026): small, bounded and dumb, so logging can never become the crash, the
# leak or the bottleneck. Confirm by measurement at the next gate.
OBS_EVENT_MAX_BYTES = LOG_RECORD_MAX_BYTES  # one structured event as a JSON line; the same cap as a log record.
OBS_MESSAGE_MAX_CHARS = 300  # an event's short message.
OBS_FIELD_MAX_CHARS = 200  # one string field of an event (peer strings are shown with %r and cut to this).
OBS_FIELDS_MAX = 16  # fields in one event (the first ones are kept, the rest counted).
OBS_LIST_ITEMS_MAX = 8  # items of a list field (the count is kept).
OBS_NEST_DEPTH_MAX = 2  # nesting of dict and list fields; deeper values are replaced by their type name.
OBS_RING_EVENTS = 2_000  # recent events kept in memory (the live view and crash reports read them).
OBS_WRITER_QUEUE_MAX = 10_000  # events waiting for the file writer thread; beyond this they are dropped and counted.
OBS_TYPE_BURST = 10  # events of one type at once before the per-type limit (crash events are never limited);
#                      above an agent turn's 8 tool calls (A.4 MAX_TURN_TOOL_CALLS), so a turn is traced whole.
OBS_TYPE_RATE_PER_S = 5.0  # sustained events per second of one type; the excess is counted, not written.
OBS_FILE_MAX_BYTES = 5 * 1024 * 1024  # one event file (data/logs/events-*.jsonl) before the writer starts the next.
OBS_FILES_MAX = 20  # event files kept in data/logs (oldest deleted first; LOG_FILES_MAX in Appendix A.3 is 20).
OBS_SINK_RETRY_S = 5.0  # a failed event file (disk full, locked, read-only) is retried this often.
OBS_WRITER_CLOSE_TIMEOUT_S = 2.0  # how long stop() waits for the writer to drain the queue.
OBS_EMIT_BUDGET_US = 50  # emit() must cost less than this per event (measured about 10 us; tests allow a margin).
OBS_HEALTH_INTERVAL_S = 1.0  # data/health.json is rewritten this often.
OBS_HEALTH_STALE_S = 5.0  # a health snapshot older than this is shown as STALE (the brain is stopped or stuck).
OBS_HEALTH_FILE_MAX_BYTES = 256 * 1024  # `health` and `watch --health` refuse a larger health.json.
OBS_VIEW_LINE_MAX_BYTES = 16 * 1024  # the viewer skips (and counts) an event line longer than this.
OBS_VIEW_POLL_S = 0.25  # `watch --follow` looks for new lines this often.
LATENCY_ID_MAX_CHARS = 40  # a run or turn id as the latency report prints it (from files, so untrusted).
LATENCY_MODEL_MAX_CHARS = 60  # ... a model name;
LATENCY_OUTCOME_MAX_CHARS = 20  # ... and a turn's outcome.
LATENCY_REPORT_TURNS_MAX = 1_000  # spoken turns tools/latency_report.py reports at most (the newest; P2-06).
OBS_DISK_LOW_BYTES = 1024**3  # free space under data/ below this: the disk source is degraded.
OBS_DISK_MIN_BYTES = 100 * 1024**2  # below this: down.
SUPERVISOR_RESTARTS_MAX = 5  # failures of one supervised component within the window before it is stopped.
SUPERVISOR_WINDOW_S = 60.0  # the window those failures are counted in.
SUPERVISOR_BACKOFF_INITIAL_S = 0.5  # first restart delay; doubles per failure in the window.
SUPERVISOR_BACKOFF_MAX_S = 30.0  # restart delay ceiling.
SUPERVISOR_STOP_TIMEOUT_S = 5.0  # shutdown waits this long for each component to finish after cancellation.
LAUNCHER_RESTARTS_MAX = 5  # `serve --supervised`: unexpected child exits within the window before giving up.
LAUNCHER_WINDOW_S = 600.0  # the launcher's window.
LAUNCHER_BACKOFF_INITIAL_S = 1.0  # first child restart delay; doubles per exit in the window.
LAUNCHER_BACKOFF_MAX_S = 60.0  # child restart delay ceiling.
LAUNCHER_STOP_TIMEOUT_S = 10.0  # on Ctrl+C the launcher waits this long for the child before ending it.
STATE_FILE_MAX_BYTES = 64 * 1024  # data/state.json; a larger file is quarantined, not parsed.
# ---- A.4 the agent loop and the interim spend guard (P0-07; docs/agent_loop.md) ------------------------------
# All Provisional (card P0-07, 15 Nov 2026) unless marked Appendix A: confirm by measurement at G1 and G4.
MAX_TURN_TOOL_CALLS = 8  # tool calls in one agent turn: the loop breaker (Appendix A.4). Jeff's interim cap.
MAX_TURN_SECONDS = 60.0  # one whole agent turn, every model call and tool included (Appendix A.4).
TURN_GRACE_S = 5.0  # the turn's backstop allows this long past MAX_TURN_SECONDS for the turn to wind down.
MODEL_CALL_TIMEOUT_S = 45.0  # one model request from send to the last streamed event (inside the turn's time).
MODEL_STREAM_IDLE_S = 30.0  # no streamed event for this long ends the request as stalled (Appendix A.4).
MODEL_CONNECT_TIMEOUT_S = 10.0  # opening the HTTPS connection to the model API.
MODEL_RETRIES_MAX = 1  # retries of a retryable model failure (429, 5xx, 529, connection) per call (A.4).
MODEL_RETRY_BACKOFF_S = 1.0  # wait before that retry; the SDK's own retries are off, so this is the only one.
MAX_MODEL_TEXT_CHARS = 4_000  # model text accepted per reply; the rest is cut (Appendix A.4).
MAX_MODEL_BLOCKS = 64  # content blocks accepted in one model reply; more is a malformed reply.
MODEL_STREAM_EVENTS_MAX = 20_000  # streamed events in one reply (a flood is cut off and the reply refused).
MODEL_BLOCK_MAX_BYTES = 256 * 1024  # one thinking or text block kept for the next request (opaque, size-checked).
TOOL_RESULT_MAX_BYTES = 32_768  # one tool result as JSON going back to the model (Appendix A.4).
MAX_IMAGES_IN_CONTEXT = 2  # images kept in the model's context; older ones become a short note (plan rule).
CONSOLE_ASK_TIMEOUT_S = 60.0  # a question at the console waits this long for a typed answer; none is a no. Provisional.
PICTURE_APPROVAL_TIMEOUT_S = 60.0  # a picture waits this long for its yes at the console; none is a no (P1-02). Provisional.
PICTURE_APPROVAL_GRACE_S = 10.0  # the agent loop's own limit on an approval: this much past that (writing and opening it).
PICTURE_KEEP_S = 600.0  # a picture is kept at most this long, in memory or as a file (Jeff, 13 Dec 2026: 10 minutes or session end).
PICTURE_DELETE_RETRY_S = 5.0  # a temporary picture that could not be deleted (a viewer holds it) is tried again this often.
PICTURE_AGE_NOTE_S = 2.0  # a picture older than this when it reaches the model comes with its age (P1-02 "Fallback").
FRAMES_KEPT = 10  # stills the frame broker holds in memory (P1-02 step 2).
FRAME_FRESH_S = 0.5  # a still younger than this is used again instead of taking another (P1-02 step 3).
FRAME_MAX_EDGE_PX = 1_568  # the longest edge the frame broker asks a body for: the capture_image tool's own maximum.
MODEL_COPY_JPEG_QUALITY = 80  # JPEG quality of the shrunk copy offered to the model (the body's own is 80 too).
MAX_TURN_IMAGES = 4  # pictures one turn may add to the context (its own and its tools'); later ones are left out with a note.
CONTEXT_LINES_MAX = 6  # code-written context lines on one turn (who is in view, where it is); more are dropped, logged.
CONTEXT_LINE_MAX_CHARS = 200  # ... and the length of each. Both Provisional (P3-04 and P4-07 write the first ones).
CONSOLE_LATE_ANSWER_S = 5.0  # after an unanswered console question, typed lines are ignored this long (a late answer). Provisional.
CONSOLE_MAX_CHARS = 2_000  # one typed console line or body text turn; longer input is cut (doc 10 B20).
HISTORY_TURNS_MAX = 20  # finished turns kept in the model's context (oldest dropped first).
POKE_MIN_INTERVAL_S = 3.0  # at most one Poke turn this often; the rest are dropped and counted (doc 10 PokeGate).
SYSTEM_PROMPT_MAX_BYTES = 16 * 1024  # the system prompt file; larger, empty or missing refuses to start (T-P0-07-032).
HOUSEHOLD_FILE_MAX_BYTES = 4 * 1024  # <data dir>/household.txt, the owner's notes about the home; larger refuses to start.
PRICE_TABLE_MAX_BYTES = 16 * 1024  # brain/agent/prices.json, checked before it is parsed.
PRICE_TABLE_MAX_AGE_DAYS = 60  # a price table verified longer ago than this is used with a warning (Jeff, P0-07).
MODEL_INPUT_TOKENS_MAX = 100_000  # a request estimated at this many input tokens or more is never sent (P1-04): above it
#                                 Haiku bills the whole request at 5 times the rate (pricing page, 23 Dec 2026).
CHARS_PER_TOKEN_LOW = 2  # cautious UTF-8 bytes per input token: the vendor gives about 2.5 characters (Haiku 5.5 page, 23 Dec 2026).
IMAGE_TOKENS_WORST = 4_784  # the most one picture can cost in input tokens (vision page, high-resolution tier, 23 Dec 2026).
MODEL_OVERHEAD_TOKENS = 500  # hidden input tokens the API adds for tool use (286 to 406 on Haiku 5.5, 23 Dec 2026), rounded up.
BUDGET_WARN_FRACTION = 0.8  # a spend cap this full gives one warning (event and a spoken line).
CAPTURE_RECORD_MAX_BYTES = 2 * 1024 * 1024  # one prompt-capture record; a larger one is cut and marked.
CAPTURE_FILE_MAX_BYTES = 10 * 1024 * 1024  # one prompt-capture file before the next is started.
MODELS_LISTED_MAX = 500  # model ids read from the API's model list at the live start check.
STATE_PENDING_MAX = 64  # pending request ids kept in data/state.json.
STATE_READ_TRIES = 5  # reads of data/state.json tried when it exists but cannot be read (another program holds it).
STATE_READ_RETRY_S = 0.1  # wait between those tries.
STATE_QUARANTINE_KEPT = 5  # quarantined (corrupt) state files kept for inspection.
CRASH_FILES_KEPT = 20  # crash reports kept in data/crash.
# ---- A.5 profiles: one setup per person (docs/profiles.md). Provisional. ---------------------------------------
PROFILE_NAME_MAX_CHARS = 32  # a profile name: a letter, then letters, digits, _ or - (also keeps folder names short).
PROFILE_PORT_FIRST = 8766  # `profile create` picks the first port from here that no other profile (or the root config) uses.
PROFILES_MAX = 100  # profiles listed or scanned for ports; more folders than this are ignored (a bound, not a goal).
MIC_CHECK_MAX_S = 600  # `mic-check --seconds`: the card's acceptance run is 5 minutes; twice that is the most.
TALK_MAX_S = 12 * 3600  # `talk` stops by itself after this long, so a forgotten one does not run for days.
TALK_RETRY_S = 2.0  # `talk`: wait before opening the microphone again after the body refused it or ended it.
TALK_STOP_WAIT_S = 10.0  # `talk` when stopped: the most it waits for a decode or a reply already under way to end.
TALK_CHUNK_FAILURES_MAX = 25  # `talk`: microphone chunks failing in a row (2 s of 80 ms chunks) before it gives up.
TALK_TIMINGS_KEPT = 500  # turns whose times `talk` keeps for its summary at the end.
MIC_CHECK_SILENT_PEAK = 2  # a listen whose loudest sample (s16 units) is at most this heard only digital silence.
# ---- A.6 speech to text, local engine (P2-04 STT half; docs/stt.md). Provisional unless marked Appendix A. -------
AUDIO_IN_RATE_HZ = 16_000  # the STT gate takes ONLY 16 kHz mono s16le (Appendix A.5; the wire allows 8 to 192 kHz).
UTTERANCE_MAX_S = 30  # one utterance, forced cut (Jeff, DEC-050, 6 Dec 2026: "raise the cap to 30 seconds"; was 15). More audio is refused, never trimmed.
UTTERANCE_MIN_MS = 300  # an utterance shorter than this is a click or a cough: a clean empty result (Appendix A.5).
UTTERANCE_MAX_BYTES = UTTERANCE_MAX_S * AUDIO_IN_RATE_HZ * 2  # 960,000 bytes of mono s16le: the buffer never exceeds this.
STT_CHUNKS_MAX = 2_000  # chunks fed to one utterance (375 nominal 80 ms chunks fit in 30 s): a flood of tiny ones stops here.
ECHO_SPEAK_MAX_CHARS = 2_000  # mic-check --echo: the whole spoken line, "I heard: ..." included (speak_local text maxLength).
STT_MAX_CHARS = 2_000 # one transcript after cleaning (Appendix A.5 STT_MAX_CHARS; 30 s of speech is far less).
STT_DECODE_TIMEOUT_S = 20.0  # hard limit on one decode, which must cover a 30 s utterance (the cap, UTTERANCE_MAX_S). A 30 s decode on the CPU fallback (base.en or small.en) has NOT been measured.
STT_PENDING_MAX = 2  # decodes admitted at once: one running and one waiting; the next gets SttBusy (bounded queue).
STT_BEAM_SIZE = 1  # greedy decoding: fastest, deterministic with temperature 0; measured against beam 5 in docs/stt.md.
STT_NO_SPEECH_MAX = 0.6  # Whisper's own rule: a segment with no_speech_prob above this AND a weak avg_logprob is dropped.
STT_LOGPROB_FLOOR = 1.0  # ... and avg_logprob below MINUS this (Whisper's logprob_threshold default is -1.0).
STT_COMPRESSION_MAX = 2.4  # a segment whose text compresses better than this is a repetition loop (Whisper's default).
STT_REPEAT_MAX = 4  # the same 1 to 4 word phrase this many times in a row is a hallucination loop; cut to two copies.
STT_SILENCE_RMS = 30  # RMS (s16 units, about -60 dBFS) below which audio is digital silence: no decode, empty result.
STT_LOAD_TIMEOUT_S = 60.0  # loading and verifying a model (first use) may take this long, on top of the decode timeout.
STT_UNAVAILABLE_S = 30.0  # after a model fails to load, further requests are refused at once for this long (no retry storm).
STT_PHANTOM_LOGPROB_FLOOR = 0.5  # a known phantom phrase ('thank you.') alone is dropped when avg_logprob is below MINUS this ...
STT_PHANTOM_NO_SPEECH = 0.3  # ... or no_speech_prob is above this (a clearly spoken 'thank you' passes).
STT_CPU_THREADS_MAX = 32  # sanity bound on [stt] cpu_threads (0 = automatic).
STT_MODEL_FILE_MAX_BYTES = 1024**3  # one model file (small.en model.bin is 484 MB); a larger file is refused before it is read.
STT_MODEL_FILES_MAX = 16  # entries in one model folder; more is not a faster-whisper model.
STT_LOCK_MAX_BYTES = 64 * 1024  # data/models/stt/lock.json, checked before it is parsed.
STT_JSON_FILE_MAX_BYTES = 8 * 1024**2  # config.json, tokenizer.json and friends: parsed to prove they are JSON.
STT_CUDA_PROBE_TIMEOUT_S = 90.0  # [stt] device = "auto": the one-time CUDA self-test (a child process) may take this long.
STT_WARM_TIMEOUT_S = 45.0  # the GPU warm-up decode may take this long (measured 7.3 s for base.en, 0.9 s for small.en); then we go on.
STT_WARM_AUDIO_S = 1.0  # warm-up audio: this many seconds of synthetic low-level noise (enough to run the encoder once).
STT_WARM_LEVEL = 0.01  # warm-up noise amplitude (float32 samples, full scale 1.0): far too quiet to be taken for speech.
STT_GPU_REASON_MAX_CHARS = 100  # a GPU failure reason kept for health and events (cut here; control characters removed).
STT_WAV_MAX_BYTES = 1024**2  # `stt-check` refuses a WAV file larger than this before reading it (30 s is 960 kB).
# ---- A.7 voice activity and the utterance segmenter (P2-03; docs/vad.md). Provisional unless marked. -------------
VAD_START_THRESHOLD = 0.5  # Silero speech probability at or above which a frame is speech (Silero's own default).
VAD_END_THRESHOLD = 0.35  # ... and below which it is silence again (Silero's default: start minus 0.15). Between: no change.
VAD_END_SILENCE_MS = 500  # hands-free only: this much silence ends an utterance. Provisional, DEC-051 open for hands-free
#   (with push-to-talk no silence ends an utterance: Jeff, 6 Dec 2026, "continue listening until that button is released").
VAD_PRE_ROLL_MS = 300  # audio kept from before the start (press or first speech frame), so the first syllable is not cut.
PTT_TAIL_MS = 250  # push-to-talk: audio kept after the release, as people let go while the last syllable still sounds (G3); adds this much to release-to-text latency.
SEGMENT_GAP_MAX_MS = 500  # a hole in `seq` longer than this (lost chunks) ends an open utterance; a shorter one is bridged.
SEGMENT_STALL_S = 1.0  # no audio for this long while an utterance is open (live only): it is ended, never left open.
SEGMENT_NOMINAL_CHUNK_MS = 80  # the length a lost chunk is counted at when a hole is measured, at least (the phone sends 80 ms);
#   a short or empty chunk after a hole never makes a long hole look short.
SEGMENT_SEQ_RESTART_CHUNKS = 4  # this many chunks in a row whose `seq` is not above the last on the same stream: the
#   body's counter restarted. The stream is treated as broken (the open utterance ends) and followed again.
VAD_MODEL_MAX_BYTES = 16 * 1024**2  # the Silero ONNX model file (2.2 MB); a larger file is refused before it is read.
VAD_WHEEL_MAX_BYTES = 32 * 1024**2  # the pinned silero-vad wheel (7.2 MB) the fetch tool extracts the model from.
VAD_LOCK_MAX_BYTES = 16 * 1024  # data/models/vad/lock.json, checked before it is parsed.

# Face models (docs/faces.md): the pinned OpenCV Zoo files YuNet and SFace, fetched once by tools/fetch_face_models.py.
FACE_MODEL_MAX_BYTES = 64 * 1024**2  # one face model file (the largest, SFace, is 38.7 MB); a larger file is refused unread.
FACE_LOCK_MAX_BYTES = 16 * 1024  # data/models/face/lock.json, checked before it is parsed.
# `face-check` (docs/faces.md "face-check"): a development test of the digiKam seed vectors against live stills, before
# P3-01 to P3-04 (Jeff, 13 Dec 2026: "face test: yes"). Provisional values, to be revisited by the face cards.
FACE_MATCH_COSINE_MIN = 0.363  # SFace cosine at or above which a face is named; below it, "unknown" (OpenCV's published value).
FACE_DETECT_SCORE_MIN = 0.6  # YuNet confidence below which a detection is ignored (OpenCV Zoo default 0.9; lower to see more).
FACE_MIN_SIZE_PX = 40  # a detected face box whose shorter side is smaller than this is counted but not matched.
FACE_CHECK_MAX_FACES = 5  # faces matched in one still (the most confident first); more are counted only.
FACE_SEED_FILE_MAX_BYTES = 16 * 1024**2  # one seed file in data/faces/digikam_seed/ (about 0.5 MB today); larger is refused unread.
FACE_SEED_PEOPLE_MAX = 10  # people in the seed manifest (the extractor's own cap).
FACE_SEED_VECTORS_MAX = 20_000  # vectors for one person (the extractor's own cap).
FACE_CHECK_MAX_S = 1_800  # `face-check --seconds`.
# The face service (P3-02, docs/faces.md "The face service"). Quality values are provisional until Jeff's contact sheet
# (`face-sheet`) shows real numbers; the blur floor in particular is the doc 30 starting value.
FACE_MIN_WIDTH_PX = 60  # a face box narrower than this is "too_small": no embedding (plan P3-02 step 5; face-check keeps its own 40).
FACE_BLUR_MIN = 35.0  # noise-corrected Laplacian variance (faceservice.blur_measure); below it "low_quality" (blurred). Provisional:
#   chosen from synthetic drawn faces only (heavy blur at most 5, sharp at least 68, mildly soft at least 59), to be checked on real faces.
FACE_BRIGHTNESS_MIN = 40.0  # mean grey level (0 to 255) of the face; darker is "low_quality" (too dark).
FACE_BRIGHTNESS_MAX = 220.0  # ... and brighter is "low_quality" (washed out).
FACE_FRONTAL_MIN = 0.3  # how frontal (0 to 1, from the five landmarks) a face must be to be embedded.
FACE_YAW_OFFSET_MAX_RATIO = 0.5  # nose or mouth off the eye line's middle by this fraction of the eye distance scores frontal 0.
# YuNet misses or wrongly boxes faces over about 500 px, and shrinking loses small ones, so big pictures get several passes.
FACE_DETECT_ONE_PASS_EDGE_PX = 640  # a picture no longer than this on its long edge (a phone still) gets one full-size pass.
FACE_DETECT_COARSE_EDGE_LARGE_PX = 1000  # longer pictures also get a pass on a copy shrunk to this long edge ...
FACE_DETECT_COARSE_EDGE_SMALL_PX = 400  # ... and one shrunk to this; a copy no smaller than the picture is skipped.
FACE_DETECT_TRUSTED_MAX_PX = 320  # a box up to this wide in the copy it was found in is preferred over a wider one.
FACE_MERGE_IOU = 0.4  # two boxes from different passes overlapping this much (intersection over union) are one face.
FACE_MERGE_CONTAINED = 0.5  # ... as is a box wider than the trusted size with this share of the smaller box inside another.
FACE_QUALITY_CROP_PX = 112  # side of the grey square the blur is measured on (SFace's own aligned size), so it ignores image size.
FACE_ROTATION_COS_MIN = 0.95  # a face rotated up to 10 degrees keeps at least this cosine to the upright one (measured 0.9986 at 3, 5 and 10 degrees).
FACE_ROTATION_TEST_DEG = 10.0  # the rotation that test applies.
FACE_EMBED_MEDIAN_MAX_MS = 100.0  # median time to find and embed one face in a 640x480 image on the CPU (plan P3-02 step 6).
FACES_PER_IMAGE_MAX = 20  # faces the service looks at in one image, the most confident first; more are counted only.
FACE_LANDMARK_MARGIN = 0.5  # a landmark may lie this fraction of the box size outside the box (detectors do this); beyond it the face is dropped.
FACE_EMBED_NORM_MIN = 1e-3  # an embedding vector shorter than this (before it is made unit length) is refused as empty.
FACE_IMAGE_FILE_MAX_BYTES = 32 * 1024**2  # one image file given to `face-sheet`; a larger file is skipped unread.
FACE_IMAGE_MAX_PIXELS = 48_000_000  # width times height read from the file header before decoding (a bomb declares huge sizes).
FACE_SHEET_MAX_IMAGES = 200  # images `face-sheet` reads from one folder (the card uses 20).
FACE_SHEET_TILE_PX = 240  # longest edge of one picture on the contact sheet.
FACE_SHEET_COLUMNS = 5  # pictures a row on the contact sheet.

# Speech to text: vocabulary hints and the per-utterance retry (P2-04 steps 7 and 8, docs/stt.md "Vocabulary hints").
STT_HINTS_MAX = 50  # hints passed to the engine for one decode (names and places); a longer list is refused, not trimmed.
STT_HINT_MAX_CHARS = 40  # one hint: a name or a place, one to STT_HINT_MAX_WORDS words.
STT_HINT_MAX_WORDS = 4  # words in one hint ("Los Angeles" is two).
STT_HINTS_FILE_MAX_BYTES = 8 * 1024  # <data dir>/stt_hints.txt, checked before it is read.
STT_HINTS_JOINED_MAX_BYTES = 200  # the hints joined by spaces, in UTF-8 bytes. faster-whisper 1.2.1 silently cuts its
#   `hotwords` to 223 tokens (max_length // 2 - 1); a token is at least one byte, so this many bytes always fits whole.
#   A longer list is refused, not trimmed.
STT_UTTERANCE_TIMEOUT_S = STT_DECODE_TIMEOUT_S + 5.0  # one attempt at one utterance, as the caller sees it (a backstop over the engine's own limit; assumes a warm engine).
STT_UTTERANCE_ATTEMPTS = 2  # the first try and one retry; then the body says "I didn't catch that."

# ---- A.8 text to speech: sentence streaming to the body's own voice (P2-05; docs/tts.md). Provisional. -------------
TTS_SENTENCE_MAX_CHARS = 250  # a sentence with no end in sight is cut here (at the last comma or space before it), so
#   speech can start: about 15 s of speech. The speak tool's own maximum (2,000) is far above it.
TTS_MERGE_MAX_CHARS = 400  # sentences already waiting when the body has room are joined into one request up to this.
TTS_BODY_QUEUE_MAX = 3  # sentences handed to the body and not yet finished; more wait in the brain, where cancel is
#   instant. The body's own queue holds 8 (Limits.kt SPEECH_MAX_QUEUED).
TTS_EST_S_PER_CHAR = 0.1  # a sentence's expected playing time, when the body reports no `playback_finished`: this per
TTS_EST_SLACK_S = 1.0  # character plus this; only then is its place in the body queue given up (a lost event).
TTS_FILLER_AFTER_S = 1.5  # a tool call running longer than this gets one short filler line ("One moment.") per turn.
TTS_FIRST_AUDIO_TARGET_MS = 400  # card P2-05 acceptance: first audio within this of the first complete sentence.
TTS_GAP_TARGET_MS = 500  # card P2-05 acceptance: no gap between sentences longer than this.
TTS_SILENCE_TARGET_MS = 200  # card P2-05 step 5: one cancel call silences everything within this.
TTS_CHECK_TRIES_MAX = 50  # `tts-check --tries`: cancel tries in one run (the card asks for 10).
STANDIN_WORDS_MAX_CHARS = 200  # the stand-in reply (`mic-check --reply`) repeats at most this much of what was heard.
TTS_QUIET_WAIT_S = 30.0  # `mic-check --reply` at its end: the last reply may take this long to be heard before the body closes.
SIM_SPEECH_CHARS_PER_S = 14.0  # `tts-check --body sim`: the simulated voice's pace (about 150 words a minute).
TTS_RECENT_REPLIES_KEPT = 4  # replies whose heard sentences can still be asked for (the one playing and those just before).
TTS_GONE_KEPT = 64  # sentences dropped by cancels whose late playback events are still recognised (oldest forgotten).
TTS_EARLY_EVENTS_KEPT = 32  # playback events for utterance ids not yet known (the body answered before `say` returned),
#   kept until their sentence is registered; oldest dropped first.
TTS_EARLY_EVENT_KEEP_S = 10.0  # ... and kept at most this long (the link's own wait for a speak ack is 5 s).
TTS_CHECK_CANCEL_AFTER_S = 0.8  # `tts-check`: how long the body talks before each cancel.
TTS_CHECK_EVENT_WAIT_S = 5.0  # `tts-check`: how long to wait for a playback event before giving up on it.
TTS_CHECK_SETTLE_S = 0.5  # `tts-check`: after each cancel, events still on their way are awaited this long.
TTS_CHECK_SPEECH_WAIT_S = 60.0  # `tts-check`: how long the whole check reply may take to be heard.
STANDIN_FIRST_TEXT_S = 0.35  # the stand-in model (`mic-check --reply`, tts-check): simulated time to its first text.
STANDIN_PIECE_S = 0.03  # ... the wait between its streamed pieces;
STANDIN_PIECE_CHARS = 6  # ... and the characters in one piece (a token or two).

# ---- A.9 echo handling: half-duplex gate, push-to-talk barge-in, own-voice guard (P2-07 steps 1 to 4, built early with
# Jeff's go on 6 Dec 2026; docs/vad.md "Echo handling"). Provisional: tune with `tts-check --listen` on the phone. ----------
ECHO_TAIL_MS = 300  # after the body's speech ends, hands-free speech that begins within this is still dropped (the room's echo).
ECHO_TAIL_MS_MAX = 10_000  # the largest tail a SpeakingGate accepts.
GATE_UNSENT_PLAYBACK_MAX_S = 30.0  # speech the brain did not send through the gate (a `playback_started` it only heard
#   about) holds the gate until its `playback_finished`, or this long at most.
GATE_UNSENT_PLAYBACK_KEPT = 8  # ... and at most this many such lines are held at once (the oldest is ended first).
GATE_SPANS_KEPT = 64  # past speaking spans kept for the overlap check (bounded; older ones are long over).
OWN_VOICE_WINDOW_S = 10.0  # the own-voice guard compares a transcript with what the body said in the last 10 s (the card's number),
#   counted back from the utterance's speech, not from when its text arrived.
OWN_VOICE_WINDOW_S_MAX = 600.0  # the largest window a SpeakingGate accepts.
OWN_VOICE_MIN_WORDS = 7  # a transcript of fewer words is never dropped as own voice: a short genuine reply ("turn left",
#   "set a timer for ten minutes") often repeats the agent's words, and the half-duplex gate covers echo while it speaks.
OWN_VOICE_MATCH_THRESHOLD = 0.85  # ... a longer one is dropped when at least this share of its letters lie in runs shared
#   with that text (docs/vad.md "Echo handling" has the measured table).
OWN_VOICE_MIN_RUN_CHARS = 5  # only shared runs of this many characters (spaces included) count, so a shared "the" never matches,
#   while a misheard word ("lonely" for "lovely", "to day" for "today") breaks a run only locally.
OWN_VOICE_LINES_KEPT = 64  # spoken lines held for the guard at most (in memory only, never written).
UTTERANCE_ID_MAX_CHARS = 64  # an utterance id the brain makes (for the body's speech or speech to text) is cut to this
#   (the protocol's and speech to text's limit for an id).
SIM_SPEECH_START_MS = 40.0  # the sim body's default delay before a line starts "playing".

# ---- A.5 camera stills (P1-01; DEC-054 and DEC-016, answered 13 Dec 2026). The body's own capture limits (2 Hz,
# JPEG quality 80) live in Limits.kt; tests pin the shared ones. -----------------------------------------------------
CAPTURE_READY_MS_MAX = 60_000  # the largest `image.ready_ms` the schema accepts (the body's command-to-JPEG time). Kt.
CAPTURE_TIMEOUT_S = 5.0  # the brain waits this long for the `image` answering a capture_image command. Provisional.
CAPTURE_READY_P50_MAX_MS = 150  # capture-to-ready median the acceptance run must stay under (DEC-054).
CAPTURE_READY_P95_MAX_MS = 250  # ... and its 95th percentile (DEC-054; Provisional).
UNSOLICITED_IMAGES_PER_MIN_MAX = 10  # images no pending capture_image asked for, per minute, before the link is closed (DEC-054).
MAX_IMAGE_DIM_PX = 4096  # the media gate's largest JPEG width or height (doc 20 section 2.8; the wire allows 8,192). Provisional.
MAX_IMAGE_PIXELS = 4096 * 4096  # ... and width times height (a decompression bomb declares huge dimensions). Provisional.
JPEG_SEGMENTS_MAX = 512  # marker segments the media gate walks in one JPEG before refusing it. Provisional.
CAPTURE_CHECK_MAX_S = 1_800  # `capture-check --seconds`: the card's acceptance run is 5 minutes.
CAPTURE_CHECK_RATE_HZ_MAX = 2.0  # `capture-check --rate`: the body's own limit, 2 Hz (Limits.kt CAPTURE_MIN_INTERVAL_MS, 500 ms).

# ---- A.9 the person registry (P3-01; docs/privacy.md; DEC-001, DEC-003, DEC-004, DEC-017, DEC-022 answered 13 Dec
# 2026). The registry's key comes from SCRYPT_LOG_N and PASSPHRASE_MIN_CHARS above (the shared vault). ----------------
PERSONS_MAX = 32  # people the registry holds, quarantined ones included (a household, not a database). Provisional.
TEMPLATES_PER_PERSON_MAX = 1_000  # face templates, and separately voice templates, per person (the digiKam seed holds
#   about 400 to 450 face vectors each for two people). Provisional.
TEMPLATE_DIM_MAX = 1_024  # floats in one template (SFace gives 128). Provisional.
TEMPLATE_FIELD_MAX_CHARS = 120  # model name, model version, capture conditions or source of a template. Provisional.
CONSENT_FIELD_MAX_CHARS = 80  # a consent row's witness or recorder text. Provisional.
QUARANTINE_DAYS = 30  # a staged delete can be restored for this many days; on day 31 it is purged for good at the next
#   opening of the registry (DEC-003). Plan, Command boundary.
CLOCK_JUMP_MAX_DAYS = 7  # the wall date moved forward more than this since the registry was last saved: due purges
#   wait for a yes at the console first (DEC-003). Provisional.
IDENTITY_STORE_MAX_BYTES = 256 * 1024**2  # the encrypted registry file; a larger one is refused before it is read.
#   Provisional (32 people x 2 kinds x 1,000 x 1,024 float32 is 256 MiB at the outside).
DELETION_RECORDS_MAX = 10_000  # rows kept in the registry's own deletion record. Provisional.
TOMBSTONES_MAX_BYTES = 4 * 1024**2  # the separate file of purged ids' keyed hashes (65 bytes a line); a larger one is
#   refused before it is read. Provisional.

# ---- face enrolment (P3-03; brain/identity/enrol.py; docs/faces.md "Enrolment"). Provisional: set from the 13 Dec seed
# check (cosine to own mean, median about 0.76, p10 about 0.48; the two people against each other, max 0.381). --------
ENROL_SEED_KEEP_MIN = 15  # a seed import keeps at least this many matching templates a person, or writes nothing.
ENROL_SEED_KEEP_MAX = 30  # ... and at most this many, chosen for spread.
ENROL_OUTLIER_COSINE_MIN = 0.40  # a seed vector further than this from the person's own median is dropped as an outlier.
ENROL_CROSS_MARGIN = 0.10  # a seed vector whose cosine to another person's median is within this of (or above) its cosine to
#   the person's own median is dropped as possibly the other person (at FACE_MATCH_COSINE_MIN or more it always is).
ENROL_DUPLICATE_COSINE = 0.9999  # a seed vector this close to an earlier one is a copy and is counted once.
ENROL_HELD_OUT_SHARE = 0.2  # share of the usable seed vectors kept back as the test set ...
ENROL_HELD_OUT_MAX = 60  # ... at most this many (never leaving fewer than ENROL_SEED_KEEP_MIN to match with).
ENROL_SPREAD_ROUNDS = 20  # most refinement rounds when clustering to choose the spread.
ENROL_LIVE_STILLS_MIN = 5  # `enrol live --stills`: poses asked for (the card: 5 to 8).
ENROL_LIVE_STILLS_MAX = 8
ENROL_LIVE_STILLS_DEFAULT = 6
ENROL_LIVE_KEEP_MIN = 3  # fewer usable stills than this and nothing is saved (the card: at least 3 live templates).
ENROL_LIVE_TRIES_PER_POSE = 3  # stills tried for one prompt before moving on.
ENROL_PROMPT_SETTLE_S = 3.5  # wait after a prompt is sent, for it to be said and the person to move.
ENROL_RETRY_S = 1.5  # wait before trying a pose again.
ENROL_MAX_EDGE_PX = 640  # longest edge asked of a still.
ENROL_NOTE_MAX_CHARS = 40  # `enrol live --light`: the lighting note stored with each template.
ENROL_SEED_MODEL_PART_MAX_CHARS = 30  # each part (version, model, training) of the seed's own model note.
ENROL_REASON_MAX_CHARS = 80  # why a still was not used, as printed.
ENROL_STALE_DAYS = 365  # the listing flags a person's template older than this for refresh (card step 8).

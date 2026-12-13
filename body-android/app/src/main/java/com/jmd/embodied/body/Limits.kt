package com.jmd.embodied.body

/**
 * Named limits of the body app. New limits go here; older ones still live beside the code that uses them
 * (BrainLink, SendQueue, BinaryFrame) until they are moved (hardening batch 3).
 */
object Limits {
    /** Microphone format on the wire (protocol/v0.md section 4.7): 16 kHz mono signed 16-bit. */
    const val AUDIO_IN_SAMPLE_RATE_HZ = 16_000
    /** One chunk: 80 ms, 1,280 samples, 2,560 bytes. The brain refuses a chunk over 5,120 bytes. */
    const val AUDIO_IN_CHUNK_BYTES = 2_560
    const val AUDIO_IN_CHUNK_FRAMES = AUDIO_IN_CHUNK_BYTES / 2
    /** Chunks that may wait to be sent at once (2 s): those in our send queue plus the bytes OkHttp holds that
     * have not left yet, counted in chunks of [AUDIO_IN_CHUNK_WIRE_BYTES]. Beyond it new chunks are dropped:
     * live audio that is seconds late is worth nothing, and a drop shows as a gap in `seq`. */
    const val AUDIO_IN_MAX_QUEUED_CHUNKS = 25
    /** One chunk as the send queue counts it: the data plus room for its header (BrainLink.sendBulk's estimate). */
    const val AUDIO_IN_CHUNK_WIRE_BYTES = AUDIO_IN_CHUNK_BYTES + 512
    /** The first microphone stream id of a process is the wall clock in ms modulo this, so an app restart does
     * not give the brain the ids of the last run again (ids then count up by one per stream). */
    const val AUDIO_IN_STREAM_ID_SEED_RANGE = 1_000_000_000
    /** The recorder's own buffer, in chunks: room for a short stall of the capture thread. */
    const val AUDIO_IN_RECORD_BUFFER_CHUNKS = 8

    /** Speech requests held at once, playing plus waiting (protocol/v0.md 4.9); a full queue answers `busy`.
     * The brain keeps its own queue far shorter (brain/limits.py TTS_BODY_QUEUE_MAX). */
    const val SPEECH_MAX_QUEUED = 8
    /** The request at the head of the queue must start playing within this, or it is cut off (`busy`). */
    const val SPEECH_START_TIMEOUT_MS = 4_000L
    /** One request may play for this long, plus [SPEECH_PER_CHAR_MS] a character, at most [SPEECH_MAX_MS];
     * longer and it is cut off as stuck (`playback_finished` outcome `cut_off`). */
    const val SPEECH_BASE_MS = 15_000L
    const val SPEECH_PER_CHAR_MS = 100L
    const val SPEECH_MAX_MS = 120_000L

    /** Camera stills (card P1-01; DEC-054). A capture may start at most once per this (2 Hz, enforced here on the
     * body); a command that comes sooner is answered `busy`. brain/limits.py CAPTURE_CHECK_RATE_HZ_MAX matches. */
    const val CAPTURE_MIN_INTERVAL_MS = 500L
    /** JPEG quality of a still (plan P1-01 step 3). */
    const val CAPTURE_JPEG_QUALITY = 80
    /** A capture that has produced no JPEG this long after the command is given up (`busy`, "no camera frame");
     * the brain waits 5 s (CAPTURE_TIMEOUT_S), so the body always answers first. */
    const val CAPTURE_TIMEOUT_MS = 3_000L
    /** The largest `image.ready_ms` the schema accepts; a longer time is reported as this. */
    const val CAPTURE_READY_MS_MAX = 60_000
    /** The camera the Camera screen uses until its switch is turned ("front" or "back", CameraFacing.wire); the
     * switch's choice is then remembered across launches. Front for now (Jeff, 13 Dec 2026: the phone stands on
     * the desk facing him); flip to "back" for the hand-held use (room, people, with position tracking). */
    const val CAMERA_DEFAULT_FACING = "front"
    /** Preview frames whose gap from the previous one is over this many times the running median count as a
     * long gap (doc 20 T-P1-01-010: at most 1.5 x the median interval). */
    const val PREVIEW_GAP_FACTOR = 1.5

    /** Height of the big push-to-talk button on the main screen, in dp: clearly the biggest button (others are
     * about 48 dp) yet short enough that the buttons below it show on a 6.7" phone without scrolling. */
    const val TALK_BUTTON_HEIGHT_DP = 112
}

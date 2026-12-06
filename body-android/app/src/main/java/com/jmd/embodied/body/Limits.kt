package com.jmd.embodied.body

/**
 * Named limits of the body app. New limits go here; older ones still live beside the code that uses them
 * (BrainLink, SendQueue, Speech, BinaryFrame) until they are moved (hardening batch 3).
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
}

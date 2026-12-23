package com.jmd.embodied.body

/**
 * Microphone capture (P2-02), the parts with no Android classes so they can be unit tested.
 *
 * The capture itself is a [MicSource]. Only debug builds have a real one (src/debug, AudioRecordMic): until
 * on-screen pairing replaces the debug pairing command, a release build has no microphone code and no
 * microphone permission at all (src/release holds a MicFactory that offers nothing).
 */
interface MicSource {
    /**
     * Start capturing on the source's own thread. [onChunk] gets each 80 ms chunk (16 kHz mono s16le) with the
     * body-clock time of its first sample in microseconds. [onEnd] is called once if capture ends by itself
     * (an error); not after [stop]. [onSilenced] is called, on any thread, whenever the phone says it has
     * started (true) or stopped (false) giving this app silence in place of the microphone. Throws if the
     * microphone cannot be opened.
     */
    fun start(onChunk: (ByteArray, Long) -> Unit, onEnd: (String) -> Unit, onSilenced: (Boolean) -> Unit): MicInfo

    /** Stop capturing and release the microphone. Safe to call twice. */
    fun stop()
}

/**
 * The push-to-talk button's look (no Android classes, so it can be unit tested). Green LISTENING only while the
 * button is held AND the microphone is live; held while the microphone is off (switched off, not connected, no
 * permission, the brain not listening) it is a different, unmistakable grey that says so.
 */
enum class TalkLook(val label: String, val argb: Int) {
    IDLE("Hold to talk", argb(90, 90, 100)),
    LISTENING("LISTENING – release to send", argb(0, 150, 60)),
    MIC_OFF("Microphone is off – nothing is heard", argb(60, 60, 60));

    companion object {
        fun of(held: Boolean, micLive: Boolean): TalkLook = when {
            !held -> IDLE
            micLive -> LISTENING
            else -> MIC_OFF
        }
    }
}

/**
 * One hold-to-talk button's hold (no Android classes, so it can be unit tested). Two screens each have a button,
 * and Android destroys the old screen after the new one is in use: a button that is not held says nothing, so a
 * screen going away late cannot let go of the other screen's button.
 */
class TalkHold(private val setPtt: (Boolean) -> Unit) {
    var held = false
        private set

    fun press() {
        held = true
        setPtt(true)
    }

    fun release() {
        if (!held) return
        held = false
        setPtt(false)
    }
}

/** The link notification's text: while the recorder is open it says MICROPHONE ON first, so the phone shows
 * it even when the app is not on screen; otherwise the link's own state. */
object MicNotice {
    fun text(linkText: String, micLive: Boolean): String =
        if (micLive) "MICROPHONE ON – the brain is listening. $linkText" else linkText
}

private fun argb(r: Int, g: Int, b: Int): Int = (0xFF shl 24) or (r shl 16) or (g shl 8) or b

/** What the source found when it opened: null means the phone did not say. */
class MicInfo(val echoCanceller: Boolean?, val noiseSuppressor: Boolean?, val detail: String)

/**
 * Bookkeeping for the body's microphone streams: stream ids, chunk numbers, timestamps and the bound on
 * chunks waiting to be sent. Touched only on the link thread.
 *
 * - `stream_id` changes each time capture begins (a `start_audio_in`, or an unmute), and `seq` restarts at 0,
 *   so a mute is never counted as lost audio. The link seeds the first id from the clock ([firstStreamId]),
 *   so ids do not repeat when the app restarts.
 * - `seq` is given to every captured chunk, sent or not, so a chunk dropped here or in the send queue shows
 *   as a gap.
 * - A chunk's timestamp is the stream's first-sample time plus the samples captured since, not the time the
 *   chunk happened to arrive from the recorder, so scheduling jitter does not reach the timestamps.
 */
class MicStream(
    private val maxQueued: Int = Limits.AUDIO_IN_MAX_QUEUED_CHUNKS,
    private val sampleRateHz: Int = Limits.AUDIO_IN_SAMPLE_RATE_HZ,
    firstStreamId: Int = 0,
    private val chunkWireBytes: Long = Limits.AUDIO_IN_CHUNK_WIRE_BYTES.toLong(),
) {
    class Header(val streamId: Int, val seq: Long, val tsUs: Long)

    /** The brain asked for audio (`start_audio_in`) and has not asked to stop. */
    var requested = false
    /** The current (or last) stream's id; the next stream gets one more. */
    var streamId = firstStreamId.coerceAtLeast(0)
        private set
    var capturing = false
        private set
    var droppedHere = 0L
        private set
    private var seq = 0L
    private var frames = 0L
    private var anchorUs = -1L
    private var queued = 0
    /** The phone says it is giving this stream silence in place of the microphone. */
    var blocked = false
        private set
    private var refusalSaid = false

    /**
     * A `start_audio_in` was refused (`busy`) because the switch is off. True the first time since the switch
     * last changed: the brain asks again while it listens, and each refusal is not worth a log line.
     */
    fun refusedWhileMuted(): Boolean {
        val news = !refusalSaid
        refusalSaid = true
        return news
    }

    /** The body's switch was turned on or off: the next refusal is news again. */
    fun switchChanged() {
        refusalSaid = false
    }

    /** Capture begins: a new stream. Returns its id. */
    fun begin(): Int {
        streamId = if (streamId == Int.MAX_VALUE) 0 else streamId + 1  // the schema wants an integer >= 0
        seq = 0
        frames = 0
        anchorUs = -1
        queued = 0
        blocked = false
        droppedHere = 0
        capturing = true
        return streamId
    }

    /** Capture ended (mute, stop, error); the brain's request, if any, stands. */
    fun end() {
        capturing = false
        queued = 0
    }

    /** The link went down: nothing is requested any more. */
    fun reset() {
        requested = false
        end()
    }

    /**
     * Number the next captured chunk of stream [sid]. Returns null when the chunk must not be sent: it belongs
     * to an older stream, or too many chunks are already waiting (it still takes a `seq`, so the gap shows).
     *
     * Waiting means both the chunks still in our send queue (until [settled]) and [socketBytes], the audio the
     * socket has been handed and not yet sent ([SocketLedger.audioBytes]), counted in chunks. A chunk is settled
     * when it is handed to the socket, not when it leaves, so without the socket's count a slow link would let
     * OkHttp's own (much larger) buffer fill with audio that arrives tens of seconds late.
     */
    fun next(sid: Int, sampleFrames: Int, firstSampleUs: Long, socketBytes: Long = 0L): Header? {
        if (!capturing || sid != streamId || sampleFrames <= 0) return null
        if (anchorUs < 0) anchorUs = maxOf(0L, firstSampleUs)
        val ts = anchorUs + frames * 1_000_000L / sampleRateHz
        val mine = seq++
        frames += sampleFrames
        if (queued + maxOf(0L, socketBytes) / chunkWireBytes >= maxQueued) {
            droppedHere++
            return null
        }
        queued++
        return Header(sid, mine, ts)
    }

    /** A chunk of stream [sid] left the queue (written or dropped there). */
    fun settled(sid: Int) {
        if (sid == streamId && queued > 0) queued--
    }

    /**
     * The phone said whether it is silencing stream [sid] (Android gives silence, not an error, when it blocks
     * the microphone). Returns true when that is news for the current stream, so it is said once per change.
     * The samples are not used for this: the noise suppressor gives pure zeros in a quiet room.
     */
    fun silenced(sid: Int, now: Boolean): Boolean {
        if (!capturing || sid != streamId || now == blocked) return false
        blocked = now
        return true
    }

    companion object {
        val COMMANDS = listOf("start_audio_in", "stop_audio_in")

        /** Where a process's stream ids start: from the wall clock, so a restarted app does not reuse ids. */
        fun firstStreamId(nowMs: Long): Int = Math.floorMod(nowMs, Limits.AUDIO_IN_STREAM_ID_SEED_RANGE.toLong()).toInt()

        /** The capability and command names for `hello`: the microphone only when this build and phone have one. */
        fun helloCapabilities(base: List<String>, micUsable: Boolean): List<String> = if (micUsable) base + "audio_in" else base

        fun helloCommands(base: List<String>, micUsable: Boolean): List<String> = if (micUsable) base + COMMANDS else base
    }
}

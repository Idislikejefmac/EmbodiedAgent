package com.jmd.embodied.body

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** P2-02: the microphone bookkeeping that needs no phone (MicStream). */
class MicTest {
    private val frames = Limits.AUDIO_IN_CHUNK_FRAMES

    @Test
    fun chunkSizeIs80msOf16kHzMono() {
        assertEquals(2_560, Limits.AUDIO_IN_CHUNK_BYTES)
        assertEquals(Limits.AUDIO_IN_SAMPLE_RATE_HZ * 80 / 1000, frames)
    }

    @Test
    fun seqCountsFromZeroAndTimestampsFollowTheSampleCountNotArrival() {
        val m = MicStream()
        val sid = m.begin()
        // Arrival times jitter by tens of milliseconds; only the first anchors the stream.
        val arrivals = listOf(1_000_000L, 1_110_000L, 1_130_000L, 1_275_000L)
        val got = arrivals.map { m.next(sid, frames, it)!! }
        assertEquals(listOf(0L, 1L, 2L, 3L), got.map { it.seq })
        assertEquals(listOf(1_000_000L, 1_080_000L, 1_160_000L, 1_240_000L), got.map { it.tsUs })
    }

    @Test
    fun eachCaptureIsANewStreamSoAMuteIsNotCountedAsLoss() {
        val m = MicStream()
        val first = m.begin()
        m.next(first, frames, 5)
        m.next(first, frames, 5)
        m.end()
        assertFalse(m.capturing)
        assertNull(m.next(first, frames, 5))  // a chunk that was still on its way from the stopped recorder
        val second = m.begin()
        assertEquals(first + 1, second)
        assertEquals(0L, m.next(second, frames, 9_000_000)!!.seq)
        assertNull(m.next(first, frames, 9_000_000))  // the old stream stays dead
    }

    @Test
    fun aSlowLinkDropsNewChunksButKeepsCountingSoTheGapShows() {
        val m = MicStream(maxQueued = 3)
        val sid = m.begin()
        repeat(3) { assertNotNull(m.next(sid, frames, 0)) }
        assertNull(m.next(sid, frames, 0))  // seq 3: three are already waiting
        assertNull(m.next(sid, frames, 0))  // seq 4
        assertEquals(2L, m.droppedHere)
        m.settled(sid)
        val h = m.next(sid, frames, 0)!!
        assertEquals(5L, h.seq)
        assertEquals(5L * 80_000, h.tsUs)
    }

    @Test
    fun settlingAnOlderStreamDoesNotFreeRoomInTheNewOne() {
        val m = MicStream(maxQueued = 1)
        val old = m.begin()
        m.next(old, frames, 0)
        m.end()
        val sid = m.begin()
        assertNotNull(m.next(sid, frames, 0))
        m.settled(old)
        assertNull(m.next(sid, frames, 0))
    }

    @Test
    fun resetForgetsTheBrainsRequest() {
        val m = MicStream()
        m.requested = true
        m.begin()
        m.end()
        assertTrue(m.requested)  // a mute keeps the request, so unmuting resumes
        m.reset()
        assertFalse(m.requested)
        assertFalse(m.capturing)
    }

    @Test
    fun blockedIsSaidOncePerChangeAndOnlyForTheCurrentStream() {
        val m = MicStream()
        assertFalse(m.silenced(1, true))  // not capturing
        val sid = m.begin()
        assertFalse(m.silenced(sid, false))  // not blocked already: no news
        assertTrue(m.silenced(sid, true))
        assertTrue(m.blocked)
        assertFalse(m.silenced(sid, true))
        assertFalse(m.silenced(sid - 1, false))  // an older stream's late word
        assertTrue(m.silenced(sid, false))
        assertTrue(m.silenced(sid, true))
        val next = m.begin()  // a new stream starts unblocked
        assertFalse(m.blocked)
        assertTrue(m.silenced(next, true))
        m.end()
        assertFalse(m.silenced(next, false))
    }

    /**
     * The coupling with SendQueue as BrainLink wires it: a chunk is settled when it is handed to the socket,
     * and the socket (OkHttp) here never sends anything, as on a stalled link. Without counting the socket's
     * bytes every chunk would be handed over (up to SendQueue's 2 MiB, about 55 s of audio).
     */
    @Test
    fun aStalledSocketHoldsAtMostAboutTwoSecondsOfAudio() {
        var socketBytes = 0L
        val q = SendQueue({ socketBytes })
        val m = MicStream()
        val sid = m.begin()
        var written = 0
        repeat(1_000) {  // 80 s of audio
            val h = m.next(sid, frames, 0, socketBytes) ?: return@repeat
            q.offer(SendQueue.Item("audio_in", Limits.AUDIO_IN_CHUNK_WIRE_BYTES.toLong(), { m.settled(sid) }) {
                socketBytes += Limits.AUDIO_IN_CHUNK_WIRE_BYTES
                written++
                m.settled(h.streamId)
                true
            })
        }
        assertEquals(Limits.AUDIO_IN_MAX_QUEUED_CHUNKS, written)
        assertEquals(1_000L - written, m.droppedHere)  // each still took a seq, so the brain sees the gap
        // The link recovers: the socket sends what it held, and new chunks flow again with the gap in seq.
        socketBytes = 0
        val h = m.next(sid, frames, 0, socketBytes)!!
        assertEquals(1_000L, h.seq)
    }

    @Test
    fun theSocketsBacklogCountsInWholeChunks() {
        val m = MicStream(maxQueued = 3)
        val sid = m.begin()
        val chunk = Limits.AUDIO_IN_CHUNK_WIRE_BYTES.toLong()
        assertNotNull(m.next(sid, frames, 0, 2 * chunk + chunk - 1))  // 2 waiting in the socket, 0 here
        assertNull(m.next(sid, frames, 0, 2 * chunk))  // 2 in the socket and 1 here: full
        m.settled(sid)
        assertNull(m.next(sid, frames, 0, 3 * chunk))
        assertNotNull(m.next(sid, frames, 0, -5))  // a nonsense count is taken as empty
    }

    @Test
    fun purgeDropsOnlyQueuedAudioAndTellsEachItem() {
        var socketBytes = 0L
        val q = SendQueue({ socketBytes }, socketCap = 1_000)
        socketBytes = 999  // the socket is full: everything waits in the queue
        var settled = 0
        val written = mutableListOf<String>()
        listOf("audio_in", "image", "audio_in", "pose", "audio_in").forEach { type ->
            q.offer(SendQueue.Item(type, 100, { if (type == "audio_in") settled++ }) { written += type; true })
        }
        assertEquals(5, q.pendingCount)
        assertEquals(3, q.purge("audio_in"))
        assertEquals(3, settled)
        assertEquals(2, q.pendingCount)
        assertEquals(200L, q.pendingBytes)
        assertEquals(3, q.dropped)
        assertEquals(0, q.purge("audio_in"))
        socketBytes = 0
        q.pump()
        assertEquals(listOf("image", "pose"), written)  // the rest is still sent, in order
    }

    @Test
    fun streamIdsStartFromTheClockSoARestartDoesNotReuseThem() {
        val range = Limits.AUDIO_IN_STREAM_ID_SEED_RANGE.toLong()
        assertEquals(123, MicStream.firstStreamId(123))
        assertEquals(5, MicStream.firstStreamId(range + 5))
        assertTrue(MicStream.firstStreamId(-1) in 0 until Limits.AUDIO_IN_STREAM_ID_SEED_RANGE)
        // A restart a second later starts a thousand ids further on.
        val earlier = MicStream(firstStreamId = MicStream.firstStreamId(1_700_000_000_000L))
        val ids = List(10) { earlier.begin().also { earlier.end() } }
        val later = MicStream(firstStreamId = MicStream.firstStreamId(1_700_000_001_000L))
        assertTrue(ids.none { it == later.begin() })
        // The id never goes negative (the schema wants >= 0).
        val top = MicStream(firstStreamId = Int.MAX_VALUE)
        assertEquals(0, top.begin())
        assertEquals(0, MicStream(firstStreamId = -7).streamId)
    }

    @Test
    fun aRefusalWhileMutedIsNewsOncePerSwitchChange() {
        val m = MicStream()
        assertTrue(m.refusedWhileMuted())
        assertFalse(m.refusedWhileMuted())
        assertFalse(m.refusedWhileMuted())
        m.switchChanged()  // unmuted, then muted again
        assertTrue(m.refusedWhileMuted())
    }

    @Test
    fun theTalkButtonIsGreenOnlyWhileHeldAndTheMicrophoneIsLive() {
        assertEquals(TalkLook.IDLE, TalkLook.of(held = false, micLive = false))
        assertEquals(TalkLook.IDLE, TalkLook.of(held = false, micLive = true))
        assertEquals(TalkLook.LISTENING, TalkLook.of(held = true, micLive = true))
        assertEquals(TalkLook.MIC_OFF, TalkLook.of(held = true, micLive = false))
        assertTrue(TalkLook.LISTENING.label.startsWith("LISTENING"))
        assertFalse(TalkLook.MIC_OFF.label.contains("LISTENING"))
        assertEquals(3, TalkLook.values().map { it.argb }.toSet().size)  // three looks that cannot be confused
        assertEquals(0xFF009600.toInt() + 0x3C, TalkLook.LISTENING.argb)  // rgb(0, 150, 60), opaque
    }

    @Test
    fun aTalkButtonThatIsNotHeldCannotLetGoOfTheOtherScreensButton() {
        val said = mutableListOf<Boolean>()
        val main = TalkHold { said += it }
        val camera = TalkHold { said += it }
        camera.press()
        camera.release()  // the Camera screen pauses
        main.press()
        camera.release()  // ... and is destroyed only after the main screen's button is held
        assertTrue(main.held)
        assertEquals(listOf(true, false, true), said)
        main.release()
        main.release()  // paused, then the window loses focus: said once
        assertEquals(listOf(true, false, true, false), said)
    }

    /** A still on its way (here 300 kB, far over 2 s of audio in bytes) must not cost the speech beside it. */
    @Test
    fun aStillInTheSocketDoesNotCountAsWaitingAudio() {
        val still = 300_000L
        val chunk = Limits.AUDIO_IN_CHUNK_WIRE_BYTES.toLong()
        val ledger = SocketLedger()
        val m = MicStream()
        val sid = m.begin()
        var socket = 0L
        fun write(bytes: Long, audio: Boolean) {
            socket += bytes
            ledger.wrote(bytes, audio, socket)
        }
        write(still, false)
        assertNull(m.next(sid, frames, 0, socket))  // what counting everything did
        repeat(Limits.AUDIO_IN_MAX_QUEUED_CHUNKS) {
            assertNotNull(m.next(sid, frames, 0, ledger.audioBytes(socket)))
            write(chunk, true)
            m.settled(sid)
        }
        assertNull(m.next(sid, frames, 0, ledger.audioBytes(socket)))  // a stalled link still holds 2 s of audio at most
        socket -= still  // the still has left; the audio behind it has not
        assertEquals(socket, ledger.audioBytes(socket))
        socket -= 2 * chunk
        assertEquals(socket, ledger.audioBytes(socket))
        socket = 0
        assertEquals(0L, ledger.audioBytes(socket))
        assertNotNull(m.next(sid, frames, 0, ledger.audioBytes(socket)))
    }

    @Test
    fun theNotificationSaysMicrophoneOnOnlyWhileLive() {
        assertEquals("Connected to the brain", MicNotice.text("Connected to the brain", false))
        val on = MicNotice.text("Connected to the brain", true)
        assertTrue(on.startsWith("MICROPHONE ON"))
        assertTrue(on.endsWith("Connected to the brain"))
    }

    @Test
    fun helloOffersTheMicrophoneOnlyWhenUsable() {
        assertEquals(listOf("event"), MicStream.helloCapabilities(listOf("event"), false))
        assertEquals(listOf("event", "audio_in"), MicStream.helloCapabilities(listOf("event"), true))
        assertEquals(listOf("get_status"), MicStream.helloCommands(listOf("get_status"), false))
        assertEquals(listOf("get_status", "start_audio_in", "stop_audio_in"), MicStream.helloCommands(listOf("get_status"), true))
        assertTrue(Protocol.COMMANDS.containsAll(MicStream.COMMANDS))
    }
}

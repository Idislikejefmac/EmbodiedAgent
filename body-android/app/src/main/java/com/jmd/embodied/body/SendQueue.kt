package com.jmd.embodied.body

/**
 * Body-side backpressure (protocol/v0.md section 7, "Backpressure"). Pure JVM code so it can be unit tested.
 *
 * OkHttp closes the WebSocket when its outgoing queue passes 16 MiB, so bulk data must never be handed to it
 * blindly. Two classes of message:
 *  - critical (hello, auth, heartbeat, ack, error, event): small, written at once, never dropped;
 *  - bulk (image, audio_in, pose, echo): held here and handed to the socket only while the socket's own
 *    queue ([socketQueued], OkHttp's queueSize()) is under [socketCap]. While bulk waits here, at most
 *    [pendingCap] bytes are kept; when a new item would exceed that, the OLDEST bulk items are dropped first
 *    (stale sensor data is worth less than fresh).
 * An item larger than a cap is still allowed when nothing else is queued, so one 8 MiB image can pass.
 * Ids and timestamps are assigned by [Item.write] at the moment of writing, so dropped items leave no id gap.
 */
class SendQueue(
    private val socketQueued: () -> Long,
    val socketCap: Long = 2L * 1024 * 1024,
    val pendingCap: Long = 4L * 1024 * 1024,
) {
    class Item(val type: String, val bytes: Long, val onDrop: () -> Unit = {}, val write: () -> Boolean)

    private val pending = ArrayDeque<Item>()
    var pendingBytes = 0L
        private set
    var dropped = 0
        private set
    var droppedBytes = 0L
        private set
    val pendingCount: Int get() = pending.size

    /** Write a critical message now. Returns false if the socket refused it. */
    fun critical(item: Item): Boolean = item.write()

    /** Queue a bulk message, dropping the oldest queued bulk if needed, then try to drain. */
    fun offer(item: Item, onDrop: (Item) -> Unit = {}): Boolean {
        while (pending.isNotEmpty() && pendingBytes + item.bytes > pendingCap) {
            val old = pending.removeFirst()
            pendingBytes -= old.bytes
            dropped++
            droppedBytes += old.bytes
            old.onDrop()
            onDrop(old)
        }
        pending.addLast(item)
        pendingBytes += item.bytes
        return pump()
    }

    /** Hand queued bulk to the socket while it has room. Returns false if the socket refused a write. */
    fun pump(): Boolean {
        while (pending.isNotEmpty()) {
            val next = pending.first()
            val queued = socketQueued()
            if (queued > 0 && queued + next.bytes > socketCap) return true
            pending.removeFirst()
            pendingBytes -= next.bytes
            if (!next.write()) return false
        }
        return true
    }

    /**
     * Drop every queued item of [type] (microphone audio after a mute or stop: it must not keep flowing).
     * Each counts as dropped and its onDrop runs. Items already handed to the socket cannot be taken back.
     * Returns how many were dropped.
     */
    fun purge(type: String): Int {
        val gone = pending.filter { it.type == type }
        if (gone.isEmpty()) return 0
        pending.removeAll { it.type == type }
        for (item in gone) {
            pendingBytes -= item.bytes
            dropped++
            droppedBytes += item.bytes
            item.onDrop()
        }
        return gone.size
    }

    /** Forget queued bulk (connection gone). Returns the items dropped. */
    fun clear(): List<Item> {
        val all = pending.toList()
        pending.clear()
        pendingBytes = 0
        return all
    }

    companion object {
        val CRITICAL = setOf("hello", "auth", "heartbeat", "ack", "error", "event")
    }
}

/**
 * How much of what the socket still holds is microphone audio. OkHttp's queueSize() only gives a total, sent in
 * order; counting all of it as audio made one still on its way (often more than 2 s of audio in bytes) look like
 * an audio backlog, and live chunks were dropped. One per connection; touched only on the link thread.
 */
class SocketLedger {
    private class Frame(val bytes: Long, val audio: Boolean)

    private val frames = ArrayDeque<Frame>()
    private var total = 0L
    private var audioTotal = 0L

    /** A frame was handed to the socket when it held [queuedNow] bytes, this frame included. */
    fun wrote(bytes: Long, audio: Boolean, queuedNow: Long) {
        frames.addLast(Frame(bytes, audio))
        total += bytes
        if (audio) audioTotal += bytes
        settle(queuedNow)
    }

    /** Bytes of audio not yet sent, given the socket's own count [queuedNow]. */
    fun audioBytes(queuedNow: Long): Long {
        settle(queuedNow)
        return audioTotal
    }

    /** Forget the frames that have left: the oldest ones the socket's count no longer covers. */
    private fun settle(queuedNow: Long) {
        while (frames.isNotEmpty() && total - frames.first().bytes >= maxOf(0L, queuedNow)) {
            val gone = frames.removeFirst()
            total -= gone.bytes
            if (gone.audio) audioTotal -= gone.bytes
        }
    }
}

package com.jmd.embodied.body

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.SystemClock
import com.google.ar.core.ArCoreApk

/**
 * The meeting point of the brain link and the camera screen (card P1-01). The link (its executor thread) asks for
 * a still with [request]; the camera screen (its GL thread) takes the request with [takeRequest] at its next
 * camera frame, and its encoder thread hands back a [Result] with [deliver], which reaches the link through
 * [onResult]. The camera runs only while the Camera screen is open ([open]); otherwise a request is refused
 * `busy` with a reason, never answered with a blank frame. The rules (one at a time, 2 Hz) are in [CaptureGate].
 *
 * Stills are kept only in memory on their way to the link: never written to storage, the gallery or the log.
 */
object CameraHub {
    class Request(val commandId: Long, val maxEdge: Int, val receivedMs: Long, val link: Int)

    sealed class Result(val request: Request) {
        /** [pose] is x, y, z, qx, qy, qz, qw of the camera as the upright picture shows it, or null; [tracking]
         *  is null for a front still (no world tracking: neither is sent, protocol/v0.md 4.6). */
        class Still(request: Request, val jpeg: ByteArray, val width: Int, val height: Int, val tsUs: Long,
                    val pose: FloatArray?, val frameId: String, val tracking: String?, val readyMs: Int,
                    val facing: CameraFacing) : Result(request)
        /** [code] is the protocol error code sent: `busy` (try again later) or `internal` (the still could not be made). */
        class Failed(request: Request, val reason: String, val code: String = "busy") : Result(request)
    }

    private val lock = Any()
    private val gate = CaptureGate(Limits.CAPTURE_MIN_INTERVAL_MS, Limits.CAPTURE_TIMEOUT_MS)
    private var pending: Request? = null
    private var taken = false

    /** True while the Camera screen runs an ARCore session that is producing frames. */
    @Volatile var open = false
        private set
    /** The camera the Camera screen is using (or will use when it opens); set by the screen. */
    @Volatile var facing: CameraFacing = CameraFacing.fromStored(null)
    /** Why the open Camera screen has no camera, or null; a request is then refused with these words. */
    @Volatile var unavailable: String? = null
    const val IN_USE = "the camera is not available: another app may be using the camera"
    /** Where results go: set by the link, which posts them to its own thread. */
    @Volatile var onResult: ((Result) -> Unit)? = null

    // Counters shown on the Camera screen and in get_status (T-P1-01-008: acquired equals closed).
    @Volatile var acquired = 0L; private set
    @Volatile var closed = 0L; private set
    @Volatile var stills = 0L; private set
    @Volatile var refused = 0L; private set
    @Volatile var failed = 0L; private set

    fun noteAcquired() = synchronized(lock) { acquired++ }
    fun noteClosed() = synchronized(lock) { closed++ }

    /** Ask for a still. Returns null when the capture started, or why it cannot (`busy`). */
    fun request(commandId: Long, maxEdge: Int, link: Int, nowMs: Long = SystemClock.elapsedRealtime()): String? =
        synchronized(lock) {
            val why = gate.tryStart(nowMs, open)?.let { if (open) it else unavailable ?: it }
            if (why != null) {
                refused++
                return why
            }
            pending = Request(commandId, maxEdge, nowMs, link)
            taken = false
            null
        }

    /** The camera screen takes the waiting request (once) when it has a camera frame to answer it with. */
    fun takeRequest(): Request? = synchronized(lock) {
        val r = pending
        if (r == null || taken) null else { taken = true; r }
    }

    /** The frame had no camera image yet: the next frame takes the request again. */
    fun putBack(request: Request) = synchronized(lock) {
        if (pending === request) taken = false
    }

    /** The answer to [Result.request]; ignored when that request was already answered (timed out, screen closed). */
    fun deliver(result: Result) {
        synchronized(lock) {
            if (pending !== result.request) return
            pending = null
            gate.finish()
            if (result is Result.Still) stills++ else failed++
        }
        onResult?.invoke(result)
    }

    /** Called often by the link: gives up a capture that has produced nothing for CAPTURE_TIMEOUT_MS. */
    fun checkTimeout(nowMs: Long = SystemClock.elapsedRealtime()) {
        val r = synchronized(lock) { if (gate.expired(nowMs)) pending else null } ?: return
        deliver(Result.Failed(r, "no camera frame within ${Limits.CAPTURE_TIMEOUT_MS} ms"))
    }

    /** The Camera screen started or stopped producing frames. Stopping fails a capture that is waiting. */
    fun setOpen(running: Boolean) {
        open = running
        if (!running) {
            val r = synchronized(lock) { pending } ?: return
            deliver(Result.Failed(r, "the camera stopped (the Camera screen closed)"))
        }
    }

    /** get_status `camera` data: counters only, never pixels. */
    fun statusJson(): org.json.JSONObject = org.json.JSONObject()
        .put("running", open).put("camera", facing.wire).put("stills", stills).put("refused", refused).put("failed", failed)
        .put("images_acquired", acquired).put("images_closed", closed)

    /** The hello offers the camera only when ARCore is supported here and the camera permission is granted. */
    fun usable(context: Context): Boolean = try {
        context.checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED &&
            ArCoreApk.getInstance().checkAvailability(context).isSupported
    } catch (e: RuntimeException) {
        android.util.Log.w(BrainLink.TAG, "ARCore availability check failed: ${e.javaClass.simpleName}")
        false
    }

    fun helloCapabilities(base: List<String>, usable: Boolean): List<String> = if (usable) base + "image" else base

    fun helloCommands(base: List<String>, usable: Boolean): List<String> = if (usable) base + "capture_image" else base
}

package com.jmd.embodied.body

import kotlin.math.cos
import kotlin.math.max
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * Camera stills, the parts that need no Android (card P1-01; protocol/v0.md section 4.6; DEC-054). Pure JVM code
 * so CaptureTest can check it: the rate and one-at-a-time rule, the upright rotation, the output size (shrink,
 * never enlarge), the YUV-to-NV21 copy that rotates and shrinks in one pass, and the JPEG metadata strip.
 * The Android parts (ARCore, the preview, the JPEG encoder) are in CameraActivity and CameraHub.
 */
/**
 * Which camera takes the stills: [wire] is the image message's `camera` value (protocol/v0.md section 4.6).
 * FRONT faces the same way as the screen (Android's LENS_FACING_FRONT); BACK faces away from it. Only a BACK
 * still has world tracking and a pose (ARCore tracks the world only with the back camera).
 */
enum class CameraFacing(val wire: String) {
    FRONT("front"),
    BACK("back");

    val hasPose: Boolean get() = this == BACK

    fun other(): CameraFacing = if (this == FRONT) BACK else FRONT

    companion object {
        /** The stored choice (a [wire] value), or [Limits.CAMERA_DEFAULT_FACING] when nothing (or nonsense) is stored. */
        fun fromStored(value: String?): CameraFacing =
            entries.firstOrNull { it.wire == value } ?: fromWire(Limits.CAMERA_DEFAULT_FACING)

        private fun fromWire(value: String): CameraFacing = entries.first { it.wire == value }
    }
}

object CaptureMath {
    /** OrientationEventListener degrees (0 to 359, or -1 when flat) to 0, 90, 180 or 270; -1 keeps [previous]. */
    fun roundOrientation(degrees: Int, previous: Int): Int =
        if (degrees < 0) previous else ((degrees + 45) / 90 % 4) * 90

    /**
     * Clockwise rotation, in degrees, that makes the sensor image upright for the way the device is held
     * ([deviceOrientation] from [roundOrientation]); the Camera2 JPEG_ORIENTATION rule. A front lens turns the
     * other way as the device turns. Only rotation: a front still is NOT mirrored (it is what the sensor saw).
     */
    fun rotationDegrees(sensorOrientation: Int, deviceOrientation: Int, facing: CameraFacing = CameraFacing.BACK): Int {
        val device = if (facing == CameraFacing.FRONT) -deviceOrientation else deviceOrientation
        return ((sensorOrientation + device) % 360 + 360) % 360
    }

    /**
     * Width and height of the still sent: the native image turned by [rotation], then shrunk so its longer edge is
     * at most [maxEdge] (aspect kept), never enlarged; both rounded down to even numbers (the chroma is half size).
     */
    fun targetSize(nativeWidth: Int, nativeHeight: Int, rotation: Int, maxEdge: Int): Pair<Int, Int> {
        val turned = rotation == 90 || rotation == 270
        val w = if (turned) nativeHeight else nativeWidth
        val h = if (turned) nativeWidth else nativeHeight
        val longer = max(w, h)
        if (longer <= maxEdge) return Pair(even(w), even(h))
        val scale = maxEdge.toDouble() / longer
        return Pair(even((w * scale).roundToInt().coerceAtMost(maxEdge)), even((h * scale).roundToInt().coerceAtMost(maxEdge)))
    }

    private fun even(v: Int): Int = max(2, v and 1.inv())

    /**
     * The quaternion (x, y, z, w) of a turn by [rotation] degrees about the camera's own z axis. Composed onto the
     * sensor's camera pose it gives the pose of the camera as the upright picture shows it (+x to the picture's
     * right, +y up, looking along -z; protocol/v0.md section 4.4).
     */
    fun zRotation(rotation: Int): FloatArray {
        val half = Math.toRadians(rotation / 2.0)
        return floatArrayOf(0f, 0f, sin(half).toFloat(), cos(half).toFloat())
    }

    /** Capture time from the camera frame's own stamp when it is on our clock (within 1 s of now), else now. */
    fun captureTimeUs(frameTimestampNs: Long, nowUs: Long): Long {
        val us = frameTimestampNs / 1000
        return if (us in (nowUs - 1_000_000)..nowUs) us else nowUs
    }

    /** ARCore TrackingState names to the protocol's. */
    fun trackingName(arcore: String): String = when (arcore) {
        "TRACKING" -> "ok"
        "PAUSED" -> "limited"
        else -> "lost"
    }

    /**
     * The `image` payload (protocol/v0.md section 4.6). A back still carries `tracking`, and `pose` only when
     * tracking is ok; a front still carries neither (the schema refuses them), whatever is passed in.
     * [pose] is x, y, z, qx, qy, qz, qw.
     */
    fun imagePayload(facing: CameraFacing, width: Int, height: Int, byteLength: Int, tracking: String?,
                     pose: FloatArray?, frameId: String, readyMs: Int): org.json.JSONObject {
        val payload = org.json.JSONObject().put("encoding", "jpeg").put("width", width).put("height", height)
            .put("byte_length", byteLength).put("camera", facing.wire).put("ready_ms", readyMs)
        if (!facing.hasPose) return payload
        val state = tracking ?: "lost"
        payload.put("tracking", state)
        if (pose != null && state == "ok") {
            payload.put("pose", org.json.JSONObject().put("frame_id", frameId)
                .put("position_m", org.json.JSONArray(listOf(pose[0].toDouble(), pose[1].toDouble(), pose[2].toDouble())))
                .put("orientation_xyzw", org.json.JSONArray(listOf(pose[3].toDouble(), pose[4].toDouble(),
                    pose[5].toDouble(), pose[6].toDouble()))))
        }
        return payload
    }
}

/**
 * At most one capture at a time and at most one start per [minIntervalMs] (2 Hz), whatever the command ids; a
 * pending capture that has produced nothing after [timeoutMs] can be given up. Not thread-safe: CameraHub locks.
 */
class CaptureGate(private val minIntervalMs: Long, private val timeoutMs: Long) {
    private var pendingSinceMs: Long? = null
    private var lastStartMs: Long? = null

    /** Start a capture now, or say why not (the `busy` reason). */
    fun tryStart(nowMs: Long, cameraOpen: Boolean): String? {
        if (!cameraOpen) return "the camera is not running on the body (open the Camera screen)"
        if (pendingSinceMs != null) return "a capture is already pending"
        lastStartMs?.let { last ->
            if (nowMs - last < minIntervalMs) return "at most 2 captures a second (the last began ${nowMs - last} ms ago)"
        }
        pendingSinceMs = nowMs
        lastStartMs = nowMs
        return null
    }

    val pending: Boolean get() = pendingSinceMs != null

    fun finish() {
        pendingSinceMs = null
    }

    fun expired(nowMs: Long): Boolean = pendingSinceMs?.let { nowMs - it >= timeoutMs } ?: false
}

/** A copy of one YUV_420_888 image's planes (the camera image is closed as soon as this is made). */
class YuvPlanes(
    val width: Int, val height: Int,
    val y: ByteArray, val yRowStride: Int,
    val u: ByteArray, val v: ByteArray, val uvRowStride: Int, val uvPixelStride: Int,
)

object Yuv {
    /**
     * NV21 (Y plane, then V and U interleaved at half size) of [src] turned clockwise by [rotation] (0, 90, 180 or
     * 270) and resized to [outW] x [outH] (even numbers) by nearest neighbour, in one pass.
     */
    fun toNv21(src: YuvPlanes, rotation: Int, outW: Int, outH: Int): ByteArray {
        require(rotation in setOf(0, 90, 180, 270)) { "rotation $rotation" }
        require(outW >= 2 && outH >= 2 && outW % 2 == 0 && outH % 2 == 0) { "size ${outW}x$outH" }
        val turned = rotation == 90 || rotation == 270
        val rw = if (turned) src.height else src.width  // the turned image's size before resizing
        val rh = if (turned) src.width else src.height
        val out = ByteArray(outW * outH * 3 / 2)
        val rx = IntArray(outW) { ((it + 0.5) * rw / outW).toInt().coerceIn(0, rw - 1) }
        val ry = IntArray(outH) { ((it + 0.5) * rh / outH).toInt().coerceIn(0, rh - 1) }
        var o = 0
        for (yy in 0 until outH) {
            for (xx in 0 until outW) {
                val s = source(rotation, rx[xx], ry[yy], src.width, src.height)
                out[o++] = src.y[(s shr 16) * src.yRowStride + (s and 0xFFFF)]
            }
        }
        for (cy in 0 until outH / 2) {
            for (cx in 0 until outW / 2) {
                val s = source(rotation, rx[cx * 2], ry[cy * 2], src.width, src.height)
                val i = ((s shr 16) / 2) * src.uvRowStride + ((s and 0xFFFF) / 2) * src.uvPixelStride
                out[o++] = src.v[i]
                out[o++] = src.u[i]
            }
        }
        return out
    }

    /** The source pixel (packed as sy shl 16 or sx) shown at (x, y) of the image turned clockwise by [rotation]. */
    private fun source(rotation: Int, x: Int, y: Int, w: Int, h: Int): Int {
        val sx: Int
        val sy: Int
        when (rotation) {
            90 -> { sx = y; sy = h - 1 - x }
            180 -> { sx = w - 1 - x; sy = h - 1 - y }
            270 -> { sx = w - 1 - y; sy = x }
            else -> { sx = x; sy = y }
        }
        return (sy shl 16) or sx
    }
}

object JpegClean {
    class BadJpeg(message: String) : Exception(message)

    /**
     * The JPEG without its APPn (JFIF, EXIF, XMP, ICC, thumbnails) and comment segments: nothing leaves the phone
     * beyond what the `image` message carries (DEC-054). Everything from the first scan on is copied as it is.
     */
    fun strip(jpeg: ByteArray): ByteArray {
        if (jpeg.size < 4 || u8(jpeg, 0) != 0xFF || u8(jpeg, 1) != 0xD8) throw BadJpeg("no start-of-image marker")
        val out = java.io.ByteArrayOutputStream(jpeg.size)
        out.write(jpeg, 0, 2)
        var i = 2
        while (true) {
            if (i + 4 > jpeg.size || u8(jpeg, i) != 0xFF) throw BadJpeg("no marker at byte $i")
            val m = u8(jpeg, i + 1)
            if (m == 0xDA) {  // start of scan: the rest is image data
                out.write(jpeg, i, jpeg.size - i)
                return out.toByteArray()
            }
            val len = (u8(jpeg, i + 2) shl 8) or u8(jpeg, i + 3)
            if (len < 2 || i + 2 + len > jpeg.size) throw BadJpeg("segment length does not fit")
            if (m !in 0xE0..0xEF && m != 0xFE) out.write(jpeg, i, 2 + len)
            i += 2 + len
        }
    }

    private fun u8(b: ByteArray, i: Int): Int = b[i].toInt() and 0xFF
}

/** When the Camera screen closes itself because the link to the laptop went away. */
object CameraLinkRule {
    /** True only for a change from connected to not connected. Opening the screen while not connected is fine. */
    fun shouldClose(wasConnected: Boolean, nowConnected: Boolean): Boolean = wasConnected && !nowConnected
}

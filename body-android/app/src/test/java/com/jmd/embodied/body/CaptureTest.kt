package com.jmd.embodied.body

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Card P1-01, the parts of capture that need no phone (doc 20 T-P1-01-003, -004, -005, -007, -015). */
class CaptureTest {
    // ---- rotation and size ----

    @Test fun orientationRoundsToQuarterTurnsAndKeepsTheLastWhenFlat() {
        assertEquals(0, CaptureMath.roundOrientation(10, 90))
        assertEquals(90, CaptureMath.roundOrientation(80, 0))
        assertEquals(180, CaptureMath.roundOrientation(200, 0))
        assertEquals(270, CaptureMath.roundOrientation(300, 0))
        assertEquals(0, CaptureMath.roundOrientation(350, 90))
        assertEquals(90, CaptureMath.roundOrientation(-1, 90))  // ORIENTATION_UNKNOWN (phone flat)
    }

    @Test fun backCameraRotationFollowsTheCamera2Rule() {
        assertEquals(90, CaptureMath.rotationDegrees(90, 0))  // portrait, the usual 90-degree sensor
        assertEquals(180, CaptureMath.rotationDegrees(90, 90))
        assertEquals(0, CaptureMath.rotationDegrees(90, 270))
        assertEquals(270, CaptureMath.rotationDegrees(270, 0))
    }

    @Test fun sizeIsClampedToTheNativeImageAndNeverEnlarged() {  // T-P1-01-004
        assertEquals(Pair(640, 480), CaptureMath.targetSize(640, 480, 0, 640))
        assertEquals(Pair(480, 640), CaptureMath.targetSize(640, 480, 90, 640))
        assertEquals(Pair(640, 480), CaptureMath.targetSize(640, 480, 180, 4096))  // never upscaled
        assertEquals(Pair(320, 240), CaptureMath.targetSize(640, 480, 0, 320))
        assertEquals(Pair(74, 100), CaptureMath.targetSize(640, 480, 270, 100))  // 75 rounded down to even
        assertEquals(Pair(64, 48), CaptureMath.targetSize(640, 480, 0, 64))
    }

    @Test fun zRotationIsAUnitQuaternionAboutZ() {
        val q = CaptureMath.zRotation(90)
        assertArrayEquals(floatArrayOf(0f, 0f, 0.70710677f, 0.70710677f), q, 1e-6f)
        assertArrayEquals(floatArrayOf(0f, 0f, 0f, 1f), CaptureMath.zRotation(0), 1e-6f)
    }

    @Test fun captureTimeIsTheFramesOwnStampWhenItIsOnOurClock() {  // T-P1-01-005
        assertEquals(9_500_000L, CaptureMath.captureTimeUs(9_500_000_000L, 10_000_000L))
        assertEquals(10_000_000L, CaptureMath.captureTimeUs(1_000L, 10_000_000L))  // another clock: now
        assertEquals(10_000_000L, CaptureMath.captureTimeUs(20_000_000_000L, 10_000_000L))  // in the future: now
    }

    @Test fun trackingNamesMapToTheProtocol() {
        assertEquals("ok", CaptureMath.trackingName("TRACKING"))
        assertEquals("limited", CaptureMath.trackingName("PAUSED"))
        assertEquals("lost", CaptureMath.trackingName("STOPPED"))
    }

    // ---- pixels: the marker ends up in the right corner at every rotation (T-P1-01-003) ----

    /** An 8 x 6 image, black, with a white 2 x 2 marker in its top-left corner; U = 10 + x/2, V = 100 + y/2. */
    private fun card(): YuvPlanes {
        val w = 8
        val h = 6
        val y = ByteArray(w * h) { i -> if (i % w < 2 && i / w < 2) 255.toByte() else 0 }
        val uvStride = w  // interleaved, pixel stride 2, as on most phones
        val u = ByteArray(uvStride * h / 2)
        val v = ByteArray(uvStride * h / 2)
        for (cy in 0 until h / 2) for (cx in 0 until w / 2) {
            u[cy * uvStride + cx * 2] = (10 + cx).toByte()
            v[cy * uvStride + cx * 2] = (100 + cy).toByte()
        }
        return YuvPlanes(w, h, y, w, u, v, uvStride, 2)
    }

    private fun luma(nv21: ByteArray, w: Int, x: Int, y: Int) = nv21[y * w + x].toInt() and 0xFF

    @Test fun markerCornerAtEachRotation() {
        val src = card()
        val expected = mapOf(0 to Pair(0, 0), 90 to Pair(1, 0), 180 to Pair(1, 1), 270 to Pair(0, 1))  // (right?, bottom?)
        for ((rotation, corner) in expected) {
            val (w, h) = CaptureMath.targetSize(8, 6, rotation, 4096)
            val out = Yuv.toNv21(src, rotation, w, h)
            assertEquals(w * h * 3 / 2, out.size)
            val x = if (corner.first == 1) w - 1 else 0
            val y = if (corner.second == 1) h - 1 else 0
            assertEquals("rotation $rotation", 255, luma(out, w, x, y))
            val ox = if (corner.first == 1) 0 else w - 1  // the opposite corner is black
            val oy = if (corner.second == 1) 0 else h - 1
            assertEquals("rotation $rotation", 0, luma(out, w, ox, oy))
        }
    }

    @Test fun chromaIsWrittenVuInterleavedAndFollowsTheRotation() {
        val out = Yuv.toNv21(card(), 0, 8, 6)
        val c = 8 * 6
        assertEquals(100, out[c].toInt())  // V of the top-left chroma pixel
        assertEquals(10, out[c + 1].toInt())  // U
        assertEquals(13, out[c + 2 * 3 + 1].toInt())  // U of chroma column 3
        val turned = Yuv.toNv21(card(), 180, 8, 6)
        assertEquals(102, turned[c].toInt())  // top-left now shows the bottom-right chroma
        assertEquals(13, turned[c + 1].toInt())
    }

    @Test fun shrinkingKeepsTheMarkerInItsCorner() {
        val out = Yuv.toNv21(card(), 90, 4, 6)
        assertEquals(255, luma(out, 4, 3, 0))
    }

    // ---- metadata (T-P1-01-015) ----

    private fun seg(marker: Int, body: ByteArray): ByteArray =
        byteArrayOf(0xFF.toByte(), marker.toByte(), ((body.size + 2) shr 8).toByte(), (body.size + 2).toByte()) + body

    @Test fun stripRemovesAppAndCommentSegmentsAndKeepsTheRest() {
        val soi = byteArrayOf(0xFF.toByte(), 0xD8.toByte())
        val dqt = seg(0xDB, ByteArray(65))
        val sos = seg(0xDA, byteArrayOf(1, 1, 0, 0, 63, 0)) + byteArrayOf(0x12, 0xFF.toByte(), 0x00, 0xFF.toByte(), 0xD9.toByte())
        val jpeg = soi + seg(0xE0, "JFIF".toByteArray()) + seg(0xE1, "Exif GPS serial".toByteArray()) + dqt +
            seg(0xFE, "comment".toByteArray()) + sos
        val clean = JpegClean.strip(jpeg)
        assertArrayEquals(soi + dqt + sos, clean)
        assertFalse(String(clean, Charsets.ISO_8859_1).contains("Exif"))
    }

    @Test(expected = JpegClean.BadJpeg::class) fun stripRefusesWhatIsNotAJpeg() {
        JpegClean.strip("not a jpeg".toByteArray())
    }

    @Test(expected = JpegClean.BadJpeg::class) fun stripRefusesASegmentLongerThanTheFile() {
        JpegClean.strip(byteArrayOf(0xFF.toByte(), 0xD8.toByte(), 0xFF.toByte(), 0xDB.toByte(), 0x7F, 0x00))
    }

    // ---- one at a time, at most 2 a second (T-P1-01-007; DEC-054) ----

    @Test fun tenRapidCommandsStartOneCaptureAndTheRestGetAReason() {
        val gate = CaptureGate(Limits.CAPTURE_MIN_INTERVAL_MS, Limits.CAPTURE_TIMEOUT_MS)
        assertNull(gate.tryStart(0, cameraOpen = true))
        for (t in 10L..100L step 10) assertEquals("a capture is already pending", gate.tryStart(t, cameraOpen = true))
        gate.finish()
        assertTrue(gate.tryStart(400, cameraOpen = true)!!.startsWith("at most 2 captures a second"))
        assertNull(gate.tryStart(500, cameraOpen = true))
    }

    @Test fun neverMoreThanTwoStillsInAnySecond() {
        val gate = CaptureGate(Limits.CAPTURE_MIN_INTERVAL_MS, Limits.CAPTURE_TIMEOUT_MS)
        val starts = mutableListOf<Long>()
        for (t in 0L until 5_000L step 7) {  // a command every 7 ms, each capture done at once
            if (gate.tryStart(t, cameraOpen = true) == null) {
                starts.add(t)
                gate.finish()
            }
        }
        for (s in starts) assertTrue(starts.count { it in s until s + 1_000 } <= 2)
        assertEquals(10, starts.size)
    }

    @Test fun aClosedCameraIsBusyAndAStuckCaptureExpires() {
        val gate = CaptureGate(Limits.CAPTURE_MIN_INTERVAL_MS, Limits.CAPTURE_TIMEOUT_MS)
        assertTrue(gate.tryStart(0, cameraOpen = false)!!.contains("not running"))
        assertNull(gate.tryStart(0, cameraOpen = true))
        assertFalse(gate.expired(Limits.CAPTURE_TIMEOUT_MS - 1))
        assertTrue(gate.expired(Limits.CAPTURE_TIMEOUT_MS))
    }

    // ---- the hub between the link and the camera screen ----

    @Test fun hubHandsOneRequestToTheCameraAndOneAnswerToTheLink() {
        val answers = mutableListOf<CameraHub.Result>()
        CameraHub.onResult = { answers.add(it) }
        CameraHub.setOpen(false)
        assertNotNull(CameraHub.request(1, 640, link = 1, nowMs = 0))  // closed: busy
        CameraHub.setOpen(true)
        assertNull(CameraHub.request(2, 640, link = 1, nowMs = 10_000))
        assertNotNull(CameraHub.request(3, 640, link = 1, nowMs = 10_010))  // pending: busy
        val r = CameraHub.takeRequest()
        assertEquals(2L, r?.commandId)
        assertNull(CameraHub.takeRequest())  // taken once
        CameraHub.putBack(r!!)
        assertEquals(2L, CameraHub.takeRequest()?.commandId)  // no image in that frame: the next frame takes it
        CameraHub.deliver(CameraHub.Result.Failed(r, "test"))
        CameraHub.deliver(CameraHub.Result.Failed(r, "again"))  // a second answer to the same request is ignored
        assertEquals(1, answers.size)
        assertNull(CameraHub.request(4, 640, link = 1, nowMs = 20_000))
        CameraHub.checkTimeout(20_000 + Limits.CAPTURE_TIMEOUT_MS)
        assertEquals("no camera frame within ${Limits.CAPTURE_TIMEOUT_MS} ms", (answers.last() as CameraHub.Result.Failed).reason)
        assertNull(CameraHub.request(5, 640, link = 1, nowMs = 30_000))
        CameraHub.setOpen(false)  // the screen closed with a capture waiting: it fails at once
        assertTrue((answers.last() as CameraHub.Result.Failed).reason.contains("closed"))
        CameraHub.onResult = null
    }

    @Test fun helloOffersTheCameraOnlyWhenUsable() {
        assertEquals(listOf("event", "image"), CameraHub.helloCapabilities(listOf("event"), true))
        assertEquals(listOf("event"), CameraHub.helloCapabilities(listOf("event"), false))
        assertEquals(listOf("get_status", "capture_image"), CameraHub.helloCommands(listOf("get_status"), true))
        assertEquals(listOf("get_status"), CameraHub.helloCommands(listOf("get_status"), false))
    }

    // ---- front and back camera (Jeff, 13 Dec 2026: a switch, front by default) ----

    @Test fun storedChoiceFallsBackToTheNamedDefault() {
        assertEquals(Limits.CAMERA_DEFAULT_FACING, CameraFacing.fromStored(null).wire)
        assertEquals(Limits.CAMERA_DEFAULT_FACING, CameraFacing.fromStored("sideways").wire)
        assertEquals(Limits.CAMERA_DEFAULT_FACING, CameraFacing.fromStored("FRONT").wire)  // exact wire names only
        assertEquals(CameraFacing.BACK, CameraFacing.fromStored("back"))
        assertEquals(CameraFacing.FRONT, CameraFacing.fromStored("front"))
        assertTrue(Limits.CAMERA_DEFAULT_FACING in CameraFacing.entries.map { it.wire })
        assertEquals(CameraFacing.BACK, CameraFacing.FRONT.other())
        assertEquals(CameraFacing.FRONT, CameraFacing.BACK.other())
        assertTrue(CameraFacing.BACK.hasPose)
        assertFalse(CameraFacing.FRONT.hasPose)
    }

    @Test fun frontCameraRotationTurnsTheOtherWay() {  // Camera2 JPEG_ORIENTATION rule for a front lens
        assertEquals(270, CaptureMath.rotationDegrees(270, 0, CameraFacing.FRONT))  // portrait, the usual front sensor
        assertEquals(180, CaptureMath.rotationDegrees(270, 90, CameraFacing.FRONT))
        assertEquals(0, CaptureMath.rotationDegrees(270, 270, CameraFacing.FRONT))
        assertEquals(90, CaptureMath.rotationDegrees(270, 180, CameraFacing.FRONT))
        assertEquals(180, CaptureMath.rotationDegrees(90, 90, CameraFacing.BACK))  // back unchanged
        assertEquals(CaptureMath.rotationDegrees(90, 90), CaptureMath.rotationDegrees(90, 90, CameraFacing.BACK))
    }

    private val somePose = floatArrayOf(1f, 2f, 3f, 0f, 0f, 0f, 1f)

    @Test fun frontPayloadCarriesTheCameraAndNeitherPoseNorTracking() {
        val p = CaptureMath.imagePayload(CameraFacing.FRONT, 480, 640, 1234, "ok", somePose, "arcore-1", 40)
        assertEquals("front", p.getString("camera"))
        assertFalse(p.has("pose"))
        assertFalse(p.has("tracking"))
        assertEquals(setOf("encoding", "width", "height", "byte_length", "camera", "ready_ms"), p.keys().asSequence().toSet())
        assertEquals(1234, p.getInt("byte_length"))
    }

    @Test fun backPayloadCarriesTrackingAndPoseOnlyWhenOk() {
        val ok = CaptureMath.imagePayload(CameraFacing.BACK, 640, 480, 99, "ok", somePose, "arcore-1", 12)
        assertEquals("back", ok.getString("camera"))
        assertEquals("ok", ok.getString("tracking"))
        assertEquals("arcore-1", ok.getJSONObject("pose").getString("frame_id"))
        assertEquals(3, ok.getJSONObject("pose").getJSONArray("position_m").length())
        assertEquals(4, ok.getJSONObject("pose").getJSONArray("orientation_xyzw").length())
        val limited = CaptureMath.imagePayload(CameraFacing.BACK, 640, 480, 99, "limited", somePose, "arcore-1", 12)
        assertEquals("limited", limited.getString("tracking"))
        assertFalse(limited.has("pose"))  // never a stale pose
        val unknown = CaptureMath.imagePayload(CameraFacing.BACK, 640, 480, 99, null, null, "arcore-1", 12)
        assertEquals("lost", unknown.getString("tracking"))
    }

    @Test fun cameraClosesOnlyWhenTheLinkDrops() {
        assertTrue(CameraLinkRule.shouldClose(wasConnected = true, nowConnected = false))
        assertFalse(CameraLinkRule.shouldClose(wasConnected = false, nowConnected = false))  // opened while not connected
        assertFalse(CameraLinkRule.shouldClose(wasConnected = false, nowConnected = true))
        assertFalse(CameraLinkRule.shouldClose(wasConnected = true, nowConnected = true))
    }
}

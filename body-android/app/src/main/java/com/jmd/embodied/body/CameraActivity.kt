package com.jmd.embodied.body

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.ImageFormat
import android.graphics.Rect
import android.graphics.YuvImage
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.opengl.GLES11Ext
import android.opengl.GLES20
import android.opengl.GLSurfaceView
import android.os.Bundle
import android.os.SystemClock
import android.util.Log
import android.view.Gravity
import android.view.OrientationEventListener
import android.view.Surface
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.Toast
import android.widget.TextView
import com.google.ar.core.CameraConfig
import com.google.ar.core.Config
import com.google.ar.core.Coordinates2d
import com.google.ar.core.Frame
import com.google.ar.core.Pose
import com.google.ar.core.Session
import com.google.ar.core.TrackingState
import com.google.ar.core.exceptions.CameraNotAvailableException
import com.google.ar.core.exceptions.NotYetAvailableException
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import java.util.EnumSet
import java.util.concurrent.Executors
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10

/**
 * The Camera screen (card P1-01): an ARCore session with its camera preview, on the front or the back camera (a
 * switch at the bottom; Limits.CAMERA_DEFAULT_FACING at first, then the last choice). A front still is turned
 * upright with the front lens's own rule but never mirrored (the preview may look mirrored; the still is what the
 * sensor saw), and carries no pose or tracking state (no world tracking on the front camera). While it is open, the brain's
 * `capture_image` commands are answered from the next camera frame (CameraHub): the CPU image is copied and closed
 * at once on the GL thread, then turned upright, shrunk to the size asked for (never enlarged), encoded as a JPEG
 * at quality 80 and stripped of metadata on a background thread. The still carries the camera pose (only while
 * tracking), the tracking state and the time of that same frame. Nothing is written to storage or the log.
 *
 * The screen shows the preview and its counters: frames, long gaps between frames (over 1.5 x the median),
 * tracking state and changes, stills sent, refusals, and camera images acquired and closed (they must match).
 * It has the main screen's hold-to-talk button ([TalkButton]); the banner says when the microphone is on.
 * The activity handles rotation itself (no restart), so turning the phone never interrupts tracking.
 */
class CameraActivity : Activity(), GLSurfaceView.Renderer, BrainLink.Listener, Watchdog.Listener {
    private lateinit var surface: GLSurfaceView
    private lateinit var info: TextView
    private lateinit var switchButton: Button
    private var talkButton: TalkButton? = null
    @Volatile private var session: Session? = null
    /** The camera chosen with the switch (remembered across launches; Limits.CAMERA_DEFAULT_FACING at first). */
    private var facing = CameraFacing.fromStored(null)
    /** The camera of the running [session] (read on the GL thread). */
    @Volatile private var sessionFacing = CameraFacing.BACK
    private var resumed = false
    @Volatile private var sensorOrientation = 90
    @Volatile private var deviceOrientation = 0
    private var orientationListener: OrientationEventListener? = null
    private val background = Background()
    private val encoder = Executors.newSingleThreadExecutor { r -> Thread(r, "still-encoder") }
    private var frameId = "arcore-0"
    private var viewW = 0
    private var viewH = 0
    private var geometryDirty = true
    private var problem = ""
    private var wasConnected = false

    // ---- frame statistics (GL thread; read for display) ----
    @Volatile private var frames = 0L
    @Volatile private var longGaps = 0L
    @Volatile private var trackingChanges = 0L
    @Volatile private var tracking = "none"
    private var lastFrameNs = 0L
    private val gaps = ArrayDeque<Long>()
    private var lastShownMs = 0L
    private var lastProblemLogMs = 0L
    @Volatile private var lost = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        surface = GLSurfaceView(this).apply {
            preserveEGLContextOnPause = true
            setEGLContextClientVersion(2)
            setEGLConfigChooser(8, 8, 8, 8, 16, 0)
            setRenderer(this@CameraActivity)
            renderMode = GLSurfaceView.RENDERMODE_CONTINUOUSLY
        }
        info = TextView(this).apply {
            textSize = 14f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.argb(150, 0, 0, 0))
            setPadding(24, 24, 24, 24)
            text = "Camera: starting"
        }
        facing = CameraFacing.fromStored(getSharedPreferences(PREFS, MODE_PRIVATE).getString(PREF_FACING, null))
        CameraHub.facing = facing
        switchButton = Button(this).apply {
            textSize = 18f
            setOnClickListener { switchCamera() }
        }
        showSwitchLabel()
        // Closing the screen stops the camera (onPause answers a pending capture `busy`, onDestroy closes the session).
        val stopButton = Button(this).apply {
            textSize = 18f
            text = "Stop camera"
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.rgb(190, 30, 30))
            setOnClickListener { finish() }
        }
        setContentView(FrameLayout(this).apply {
            addView(surface)
            addView(LinearLayout(this@CameraActivity).apply {
                orientation = LinearLayout.VERTICAL
                addView(SessionBanner(this@CameraActivity),
                    LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
                addView(info)
            }, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT))
            addView(LinearLayout(this@CameraActivity).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER_HORIZONTAL
                if (MicFactory.BUILT) {
                    // The main screen's hold-to-talk button, so the brain can be asked about what the camera sees.
                    // Above the other two: a finger held at the very bottom edge would be taken for a home gesture.
                    val talk = TalkButton(this@CameraActivity)
                    talkButton = talk
                    addView(talk, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT,
                        LinearLayout.LayoutParams.WRAP_CONTENT).apply { setMargins(48, 0, 48, 32) })
                }
                addView(LinearLayout(this@CameraActivity).apply {
                    orientation = LinearLayout.HORIZONTAL
                    addView(switchButton)
                    addView(stopButton)
                })
            }, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM).apply { bottomMargin = 48 })
        })
        wasConnected = BrainLink.state == BrainLink.State.CONNECTED
        BrainLink.addListener(this)
        Watchdog.addListener(this)
        orientationListener = object : OrientationEventListener(this) {
            override fun onOrientationChanged(degrees: Int) {
                deviceOrientation = CaptureMath.roundOrientation(degrees, deviceOrientation)
            }
        }
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.CAMERA), REQUEST_CAMERA)
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQUEST_CAMERA) {
            if (grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                BrainLink.cameraPermissionChanged()  // the hello can now offer the camera
            } else {
                showProblem("camera permission denied: the brain cannot take stills")
            }
        }
    }

    override fun onResume() {
        super.onResume()
        resumed = true
        startCamera()
    }

    /** Create (if needed) and resume the session of the chosen camera, then let captures in. */
    private fun startCamera() {
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) return
        val s = session ?: createSession(facing) ?: return
        if (!Watchdog.camera(this, true)) return  // a session limit is already reached; the watchdog closes us
        try {
            s.resume()
        } catch (e: Exception) {
            cameraFailed(e, "the ${facing.wire} camera could not start")
            return
        }
        problem = ""
        lost = false
        CameraHub.unavailable = null
        surface.onResume()
        orientationListener?.enable()
        geometryDirty = true
        CameraHub.setOpen(true)
    }

    override fun onPause() {
        talkButton?.release()  // a held button must not stay held when the screen goes away
        super.onPause()
        resumed = false
        CameraHub.setOpen(false)
        orientationListener?.disable()
        surface.onPause()
        session?.pause()
        CameraHub.unavailable = null
        Watchdog.camera(this, false)
    }

    /** The camera could not be opened, or was taken away: say why on screen and to the brain's next request. */
    private fun cameraFailed(e: Exception, what: String) {
        val why = if (e is CameraNotAvailableException) CameraHub.IN_USE else "$what: ${e.javaClass.simpleName}"
        CameraHub.unavailable = why
        CameraHub.setOpen(false)
        showProblem(why)
        Watchdog.camera(this, false)
    }

    override fun onSessionEnded() = finish()

    override fun onState(state: BrainLink.State, detail: String) {
        val now = state == BrainLink.State.CONNECTED
        val close = CameraLinkRule.shouldClose(wasConnected, now)
        wasConnected = now
        if (close) runOnUiThread {
            if (isFinishing) return@runOnUiThread
            Toast.makeText(applicationContext, "camera stopped: the laptop disconnected", Toast.LENGTH_LONG).show()
            finish()  // same path as the back button: onPause answers a pending capture `busy`
        }
    }

    override fun onLog(line: String) {}

    override fun onDestroy() {
        BrainLink.removeListener(this)
        Watchdog.removeListener(this)
        super.onDestroy()
        CameraHub.setOpen(false)
        closeSession()
        encoder.shutdown()
    }

    private fun closeSession() {
        session?.let { s -> runCatching { s.close() } }
        session = null
    }

    /**
     * The switch: stop captures (a pending one is answered `busy`), stop the GL thread (GLSurfaceView.onPause
     * returns once it has paused, so no frame is in Session.update), close the old session, then start the other
     * camera. Only one session exists at a time; the 2 Hz and one-at-a-time rules live in CameraHub, untouched.
     */
    private fun switchCamera() {
        facing = facing.other()
        getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(PREF_FACING, facing.wire).apply()
        CameraHub.facing = facing
        showSwitchLabel()
        CameraHub.setOpen(false)
        surface.onPause()
        session?.let { s -> runCatching { s.pause() } }
        closeSession()
        resetStats()
        log("switched to the ${facing.wire} camera")
        if (resumed) startCamera()
    }

    private fun showSwitchLabel() {
        switchButton.text = "Using ${facing.wire} camera: switch to ${facing.other().wire}"
    }

    private fun resetStats() {  // the GL thread is paused while this runs
        frames = 0L
        longGaps = 0L
        trackingChanges = 0L
        tracking = "none"
        lastFrameNs = 0L
        gaps.clear()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        geometryDirty = true  // the display turned; the session keeps running
    }

    /**
     * An ARCore session on [which] camera. The front one (Session.Feature.FRONT_CAMERA) gives camera images and a
     * preview but no world tracking, so its stills carry no pose or tracking; it supports no plane finding or
     * light estimation, so both are off. The same GL preview and CPU-image path serve both cameras.
     */
    private fun createSession(which: CameraFacing): Session? {
        var s: Session? = null
        return try {
            s = if (which == CameraFacing.FRONT) Session(this, EnumSet.of(Session.Feature.FRONT_CAMERA)) else Session(this)
            val config = Config(s)
            config.updateMode = Config.UpdateMode.BLOCKING
            if (which == CameraFacing.FRONT) {
                config.planeFindingMode = Config.PlaneFindingMode.DISABLED
                config.lightEstimationMode = Config.LightEstimationMode.DISABLED
                config.focusMode = Config.FocusMode.FIXED
            } else {
                config.focusMode = Config.FocusMode.AUTO
            }
            s.configure(config)
            val actual = if (s.cameraConfig.facingDirection == CameraConfig.FacingDirection.FRONT) CameraFacing.FRONT else CameraFacing.BACK
            if (actual != which) throw IllegalStateException("asked for the ${which.wire} camera, ARCore opened the ${actual.wire}")
            frameId = "arcore-${System.currentTimeMillis() / 1000}"  // a new session is a new world frame
            sensorOrientation = sensorOrientationOf(s.cameraConfig.cameraId)
            sessionFacing = which
            val size = s.cameraConfig.imageSize
            log("ARCore ${which.wire} session: CPU image ${size.width}x${size.height}, sensor orientation $sensorOrientation" +
                (if (which.hasPose) ", frame $frameId" else ", no world tracking"))
            session = s
            s
        } catch (e: Exception) {
            s?.let { runCatching { it.close() } }
            cameraFailed(e, "ARCore ${which.wire} camera session failed (use the switch for the other camera)")
            null
        }
    }

    private fun sensorOrientationOf(cameraId: String): Int = try {
        getSystemService(CameraManager::class.java).getCameraCharacteristics(cameraId)
            .get(CameraCharacteristics.SENSOR_ORIENTATION) ?: 90
    } catch (e: Exception) {
        log("sensor orientation unknown (${e.javaClass.simpleName}); assuming 90")
        90
    }

    // ---- GLSurfaceView.Renderer (GL thread) ----

    override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
        GLES20.glClearColor(0f, 0f, 0f, 1f)
        background.create()
        session?.setCameraTextureName(background.textureId)
    }

    override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
        GLES20.glViewport(0, 0, width, height)
        viewW = width
        viewH = height
        geometryDirty = true
    }

    override fun onDrawFrame(gl: GL10?) {
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT or GLES20.GL_DEPTH_BUFFER_BIT)
        val s = session ?: return
        try {
            if (geometryDirty && viewW > 0) {
                s.setDisplayGeometry(display?.rotation ?: Surface.ROTATION_0, viewW, viewH)
                geometryDirty = false
            }
            s.setCameraTextureName(background.textureId)
            val frame = s.update()
            background.draw(frame)
            countFrame(frame)
            CameraHub.takeRequest()?.let { capture(frame, it) }
        } catch (e: CameraNotAvailableException) {
            if (!lost) {
                lost = true
                runOnUiThread {
                    session?.let { s2 -> runCatching { s2.pause() } }
                    cameraFailed(e, "the camera was lost")
                }
            }
        } catch (e: Exception) {
            val now = SystemClock.elapsedRealtime()
            if (now - lastProblemLogMs > 5_000) {
                lastProblemLogMs = now
                log("camera frame failed: ${e.javaClass.simpleName}: ${e.message}")
            }
        }
        showStats()
    }

    private fun countFrame(frame: Frame) {
        val ts = frame.timestamp
        if (ts == 0L || ts == lastFrameNs) return
        if (lastFrameNs != 0L) {
            val gap = ts - lastFrameNs
            if (gaps.size >= 3) {
                val median = gaps.sorted()[gaps.size / 2]
                if (gap > median * Limits.PREVIEW_GAP_FACTOR) longGaps++
            }
            gaps.addLast(gap)
            if (gaps.size > 30) gaps.removeFirst()
        }
        lastFrameNs = ts
        frames++
        val state = if (sessionFacing.hasPose) CaptureMath.trackingName(frame.camera.trackingState.name) else "none (front camera)"
        if (state != tracking) {
            if (tracking != "none") trackingChanges++
            tracking = state
        }
    }

    /** On the GL thread: copy the camera image of this frame and close it at once; encode elsewhere. */
    private fun capture(frame: Frame, request: CameraHub.Request) {
        val camera = frame.camera
        val which = sessionFacing
        // A front session has no world tracking: no tracking state and no pose are sent (protocol/v0.md 4.6).
        val trackingNow = if (which.hasPose) CaptureMath.trackingName(camera.trackingState.name) else null
        val rotation = CaptureMath.rotationDegrees(sensorOrientation, deviceOrientation, which)
        val pose: FloatArray? = if (which.hasPose && camera.trackingState == TrackingState.TRACKING) {
            val q = CaptureMath.zRotation(rotation)
            val p = camera.pose.compose(Pose.makeRotation(q[0], q[1], q[2], q[3]))
            floatArrayOf(p.tx(), p.ty(), p.tz(), p.qx(), p.qy(), p.qz(), p.qw())
        } else null
        val tsUs = CaptureMath.captureTimeUs(frame.timestamp, Protocol.nowUs())
        val planes = try {
            val image = frame.acquireCameraImage()
            CameraHub.noteAcquired()
            try {
                copyPlanes(image)
            } finally {
                image.close()
                CameraHub.noteClosed()
            }
        } catch (e: NotYetAvailableException) {
            CameraHub.putBack(request)  // no CPU image for this frame yet: the next frame answers
            return
        } catch (e: Exception) {
            CameraHub.deliver(CameraHub.Result.Failed(request, "the camera image could not be read: ${e.javaClass.simpleName}", "internal"))
            return
        }
        val id = frameId
        encoder.execute {
            val result = try {
                val (w, h) = CaptureMath.targetSize(planes.width, planes.height, rotation, request.maxEdge)
                val nv21 = Yuv.toNv21(planes, rotation, w, h)
                val out = ByteArrayOutputStream(64 * 1024)
                YuvImage(nv21, ImageFormat.NV21, w, h, null).compressToJpeg(Rect(0, 0, w, h), Limits.CAPTURE_JPEG_QUALITY, out)
                val jpeg = JpegClean.strip(out.toByteArray())
                val ready = (SystemClock.elapsedRealtime() - request.receivedMs).coerceIn(0, Limits.CAPTURE_READY_MS_MAX.toLong())
                CameraHub.Result.Still(request, jpeg, w, h, tsUs, pose, id, trackingNow, ready.toInt(), which)
            } catch (e: Exception) {
                CameraHub.Result.Failed(request, "the still could not be made: ${e.javaClass.simpleName}", "internal")
            }
            CameraHub.deliver(result)
        }
    }

    private fun copyPlanes(image: android.media.Image): YuvPlanes {
        val p = image.planes
        fun bytes(b: ByteBuffer): ByteArray = ByteArray(b.remaining()).also { b.duplicate().get(it) }
        return YuvPlanes(image.width, image.height, bytes(p[0].buffer), p[0].rowStride,
            bytes(p[1].buffer), bytes(p[2].buffer), p[1].rowStride, p[1].pixelStride)
    }

    private fun showStats() {
        val now = SystemClock.elapsedRealtime()
        if (now - lastShownMs < 500) return
        lastShownMs = now
        val text = "Camera ${sessionFacing.wire} ${if (CameraHub.open) "running" else "stopped"}; tracking $tracking ($trackingChanges changes)\n" +
            "frames $frames, long gaps $longGaps\n" +
            "stills ${CameraHub.stills}, refused ${CameraHub.refused}, failed ${CameraHub.failed}; " +
            "images acquired ${CameraHub.acquired}, closed ${CameraHub.closed}" +
            (if (problem.isNotEmpty()) "\n$problem" else "")
        runOnUiThread { info.text = text }
    }

    private fun showProblem(line: String) {
        problem = line
        log(line)
        runOnUiThread { info.text = line }
    }

    private fun log(line: String) = Log.i(TAG, line)

    /** Draws the camera image behind everything (the ARCore background). */
    private class Background {
        var textureId = 0
            private set
        private var program = 0
        private var positionAttr = 0
        private var texCoordAttr = 0
        private val quad: FloatBuffer = floats(floatArrayOf(-1f, -1f, 1f, -1f, -1f, 1f, 1f, 1f))
        private val texCoords: FloatBuffer = floats(FloatArray(8))

        fun create() {
            val t = IntArray(1)
            GLES20.glGenTextures(1, t, 0)
            textureId = t[0]
            val target = GLES11Ext.GL_TEXTURE_EXTERNAL_OES
            GLES20.glBindTexture(target, textureId)
            GLES20.glTexParameteri(target, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE)
            GLES20.glTexParameteri(target, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)
            GLES20.glTexParameteri(target, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR)
            GLES20.glTexParameteri(target, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR)
            program = GLES20.glCreateProgram()
            GLES20.glAttachShader(program, shader(GLES20.GL_VERTEX_SHADER, VERTEX))
            GLES20.glAttachShader(program, shader(GLES20.GL_FRAGMENT_SHADER, FRAGMENT))
            GLES20.glLinkProgram(program)
            positionAttr = GLES20.glGetAttribLocation(program, "a_Position")
            texCoordAttr = GLES20.glGetAttribLocation(program, "a_TexCoord")
        }

        fun draw(frame: Frame) {
            if (frame.hasDisplayGeometryChanged()) {
                quad.position(0)
                texCoords.position(0)
                frame.transformCoordinates2d(Coordinates2d.OPENGL_NORMALIZED_DEVICE_COORDINATES, quad,
                    Coordinates2d.TEXTURE_NORMALIZED, texCoords)
            }
            if (frame.timestamp == 0L) return  // no camera image yet
            quad.position(0)
            texCoords.position(0)
            GLES20.glDisable(GLES20.GL_DEPTH_TEST)
            GLES20.glDepthMask(false)
            GLES20.glUseProgram(program)
            GLES20.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, textureId)
            GLES20.glVertexAttribPointer(positionAttr, 2, GLES20.GL_FLOAT, false, 0, quad)
            GLES20.glVertexAttribPointer(texCoordAttr, 2, GLES20.GL_FLOAT, false, 0, texCoords)
            GLES20.glEnableVertexAttribArray(positionAttr)
            GLES20.glEnableVertexAttribArray(texCoordAttr)
            GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
            GLES20.glDisableVertexAttribArray(positionAttr)
            GLES20.glDisableVertexAttribArray(texCoordAttr)
            GLES20.glDepthMask(true)
            GLES20.glEnable(GLES20.GL_DEPTH_TEST)
        }

        private fun shader(type: Int, source: String): Int = GLES20.glCreateShader(type).also {
            GLES20.glShaderSource(it, source)
            GLES20.glCompileShader(it)
        }

        companion object {
            private const val VERTEX = "attribute vec4 a_Position;\nattribute vec2 a_TexCoord;\nvarying vec2 v_TexCoord;\n" +
                "void main() { gl_Position = a_Position; v_TexCoord = a_TexCoord; }\n"
            private const val FRAGMENT = "#extension GL_OES_EGL_image_external : require\nprecision mediump float;\n" +
                "varying vec2 v_TexCoord;\nuniform samplerExternalOES sTexture;\n" +
                "void main() { gl_FragColor = texture2D(sTexture, v_TexCoord); }\n"

            private fun floats(values: FloatArray): FloatBuffer =
                ByteBuffer.allocateDirect(values.size * 4).order(ByteOrder.nativeOrder()).asFloatBuffer().apply {
                    put(values)
                    position(0)
                }
        }
    }

    companion object {
        const val TAG = "EmbodiedCamera"
        private const val REQUEST_CAMERA = 7
        private const val PREFS = "camera"
        private const val PREF_FACING = "facing"
    }
}

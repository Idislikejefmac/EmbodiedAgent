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
import android.view.OrientationEventListener
import android.view.Surface
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.TextView
import com.google.ar.core.Config
import com.google.ar.core.Coordinates2d
import com.google.ar.core.Frame
import com.google.ar.core.Pose
import com.google.ar.core.Session
import com.google.ar.core.TrackingState
import com.google.ar.core.exceptions.NotYetAvailableException
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import java.util.concurrent.Executors
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10

/**
 * The Camera screen (card P1-01): an ARCore session with its camera preview. While it is open, the brain's
 * `capture_image` commands are answered from the next camera frame (CameraHub): the CPU image is copied and closed
 * at once on the GL thread, then turned upright, shrunk to the size asked for (never enlarged), encoded as a JPEG
 * at quality 80 and stripped of metadata on a background thread. The still carries the camera pose (only while
 * tracking), the tracking state and the time of that same frame. Nothing is written to storage or the log.
 *
 * The screen shows the preview and its counters: frames, long gaps between frames (over 1.5 x the median),
 * tracking state and changes, stills sent, refusals, and camera images acquired and closed (they must match).
 * The activity handles rotation itself (no restart), so turning the phone never interrupts tracking.
 */
class CameraActivity : Activity(), GLSurfaceView.Renderer {
    private lateinit var surface: GLSurfaceView
    private lateinit var info: TextView
    private var session: Session? = null
    private var sensorOrientation = 90
    @Volatile private var deviceOrientation = 0
    private var orientationListener: OrientationEventListener? = null
    private val background = Background()
    private val encoder = Executors.newSingleThreadExecutor { r -> Thread(r, "still-encoder") }
    private var frameId = "arcore-0"
    private var viewW = 0
    private var viewH = 0
    private var geometryDirty = true
    private var problem = ""

    // ---- frame statistics (GL thread; read for display) ----
    @Volatile private var frames = 0L
    @Volatile private var longGaps = 0L
    @Volatile private var trackingChanges = 0L
    @Volatile private var tracking = "none"
    private var lastFrameNs = 0L
    private val gaps = ArrayDeque<Long>()
    private var lastShownMs = 0L
    private var lastProblemLogMs = 0L

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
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
        setContentView(FrameLayout(this).apply {
            addView(surface)
            addView(info, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT))
        })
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
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) return
        val s = session ?: createSession() ?: return
        try {
            s.resume()
        } catch (e: Exception) {
            showProblem("the camera could not start: ${e.javaClass.simpleName}")
            return
        }
        surface.onResume()
        orientationListener?.enable()
        geometryDirty = true
        CameraHub.setOpen(true)
    }

    override fun onPause() {
        super.onPause()
        CameraHub.setOpen(false)
        orientationListener?.disable()
        surface.onPause()
        session?.pause()
    }

    override fun onDestroy() {
        super.onDestroy()
        CameraHub.setOpen(false)
        session?.let { s -> runCatching { s.close() } }
        session = null
        encoder.shutdown()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        geometryDirty = true  // the display turned; the session keeps running
    }

    private fun createSession(): Session? = try {
        Session(this).also { s ->
            val config = Config(s)
            config.updateMode = Config.UpdateMode.BLOCKING
            config.focusMode = Config.FocusMode.AUTO
            s.configure(config)
            frameId = "arcore-${System.currentTimeMillis() / 1000}"  // a new session is a new world frame
            sensorOrientation = sensorOrientationOf(s.cameraConfig.cameraId)
            val size = s.cameraConfig.imageSize
            log("ARCore session: CPU image ${size.width}x${size.height}, sensor orientation $sensorOrientation, frame $frameId")
            session = s
        }
    } catch (e: Exception) {
        showProblem("ARCore session failed: ${e.javaClass.simpleName}: ${e.message}")
        null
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
        val state = CaptureMath.trackingName(frame.camera.trackingState.name)
        if (state != tracking) {
            if (tracking != "none") trackingChanges++
            tracking = state
        }
    }

    /** On the GL thread: copy the camera image of this frame and close it at once; encode elsewhere. */
    private fun capture(frame: Frame, request: CameraHub.Request) {
        val camera = frame.camera
        val trackingNow = CaptureMath.trackingName(camera.trackingState.name)
        val rotation = CaptureMath.rotationDegrees(sensorOrientation, deviceOrientation)
        val pose: FloatArray? = if (camera.trackingState == TrackingState.TRACKING) {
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
                CameraHub.Result.Still(request, jpeg, w, h, tsUs, pose, id, trackingNow, ready.toInt())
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
        val text = "Camera ${if (CameraHub.open) "running" else "stopped"}; tracking $tracking ($trackingChanges changes)\n" +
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
    }
}

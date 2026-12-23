package com.jmd.embodied.body

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import android.widget.Toast
import org.json.JSONObject
import java.util.concurrent.CopyOnWriteArrayList

/**
 * The session watchdog (card P1-05): applies [SessionRules] on this phone, with or without a brain. It reads the
 * battery every [Limits.SENSOR_PERIOD_MS] (sending a `battery` event when connected), and when a limit is reached
 * it sends `session_ended`, stops the link (microphone, wake lock, service), closes the Camera screen and says
 * why. All state is changed on the main thread.
 */
object Watchdog {
    private val main = Handler(Looper.getMainLooper())
    private val rules = SessionRules()
    private val listeners = CopyOnWriteArrayList<Listener>()
    private var context: Context? = null
    private var reading = SessionRules.Reading(null, false, null, null)
    private var readAtMs = 0L
    private var ticking = false
    /** True while the Camera screen's camera is running (or about to). Drives the banner. */
    val cameraOn: Boolean get() = cameraFlag.on
    private val cameraFlag = CameraFlag { listeners.forEach { it.onCameraChanged() } }
    @Volatile private var endsAtMs: Long? = null

    interface Listener {
        /** [cameraOn] changed. */
        fun onCameraChanged() {}
        fun onSessionEnded() {}
    }

    fun addListener(l: Listener) = listeners.add(l)
    fun removeListener(l: Listener) = listeners.remove(l)

    /** The link was started or stopped (any thread). */
    fun link(ctx: Context, on: Boolean) {
        val app = ctx.applicationContext
        main.post {
            context = app
            rules.link(on, SystemClock.elapsedRealtime())
            changed()
        }
    }

    /**
     * Main thread. Call with true before opening the camera: false back means a limit is already reached, the
     * session has been ended and the camera must not be opened.
     */
    fun camera(ctx: Context, on: Boolean): Boolean {
        context = ctx.applicationContext
        rules.camera(on, SystemClock.elapsedRealtime())
        cameraFlag.set(on)
        changed()
        return !on || rules.cameraOn
    }

    /** Debug builds only (DebugCommandReceiver): a shorter timer or lower temperature limit for one session. */
    fun tighten(timerMs: Long?, tempC: Double?) = main.post {
        rules.tighten(timerMs, tempC)
        changed()
    }

    /** get_status `session` data (any thread). */
    fun statusJson(): JSONObject {
        val end = endsAtMs
        val o = JSONObject().put("active", end != null)
        if (end != null) o.put("remaining_s", ((end - SystemClock.elapsedRealtime()) / 1000).coerceAtLeast(0))
        return o
    }

    fun read(ctx: Context): SessionRules.Reading {
        val b = ctx.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = b?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = b?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
        val tenths = b?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, Int.MIN_VALUE) ?: Int.MIN_VALUE
        return SessionRules.Reading(
            levelPct = if (level >= 0 && scale > 0) level * 100 / scale else null,
            charging = (b?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0) != 0,
            tempC = if (tenths == Int.MIN_VALUE) null else tenths / 10.0,
            thermal = ctx.getSystemService(PowerManager::class.java)?.currentThermalStatus,
        )
    }

    /** The fields get_status and the `battery` event share; a value that cannot be trusted is left out. */
    fun putReading(o: JSONObject, r: SessionRules.Reading): JSONObject {
        r.validLevelPct?.let { o.put("battery_pct", it) }
        o.put("charging", r.charging)
        r.validTempC?.let { o.put("temperature_c", it) }
        r.thermal?.let { o.put("thermal_status", it) }
        return o
    }

    private val tick = object : Runnable {
        override fun run() {
            ticking = false
            changed()
        }
    }

    /** Read if due, apply the rules, and keep ticking while a session runs. */
    private fun changed() {
        val now = SystemClock.elapsedRealtime()
        val ctx = context ?: return
        val start = rules.startMs
        if (start == null) {
            main.removeCallbacks(tick)
            ticking = false
            readAtMs = 0L
            endsAtMs = null
            return
        }
        endsAtMs = start + rules.timerMs
        if (readAtMs == 0L || now - readAtMs >= Limits.SENSOR_PERIOD_MS) {
            reading = read(ctx)
            readAtMs = now
            if (rules.linkOn) BrainLink.sendBattery(putReading(JSONObject(), reading))
        }
        val end = rules.check(now, reading)
        if (end != null) {
            end(ctx, end)
        } else if (!ticking) {
            ticking = true
            main.postDelayed(tick, Limits.SESSION_TICK_MS)
        }
    }

    private fun end(ctx: Context, end: SessionRules.End) {
        val words = rules.sentence(end)
        Log.w(BrainLink.TAG, words)
        rules.ended(SystemClock.elapsedRealtime())
        cameraFlag.set(false)  // tells the banner, so it goes and the screen may time out
        changed()  // nothing runs now: stops the tick
        BrainLink.endSession(end.code, words)
        listeners.forEach { it.onSessionEnded() }
        Toast.makeText(ctx, words, Toast.LENGTH_LONG).show()
        val manager = ctx.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel(CHANNEL, "Session ended", NotificationManager.IMPORTANCE_DEFAULT))
        val open = PendingIntent.getActivity(ctx, 2, Intent(ctx, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        manager.notify(NOTIFICATION_ID, Notification.Builder(ctx, CHANNEL)
            .setContentTitle("Embodied body")
            .setContentText(words)
            .setStyle(Notification.BigTextStyle().bigText(words))
            .setSmallIcon(android.R.drawable.stat_notify_error)
            .setContentIntent(open)
            .setAutoCancel(true)
            .build())
    }

    private const val CHANNEL = "session"
    private const val NOTIFICATION_ID = 2
}

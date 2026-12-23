package com.jmd.embodied.body

/**
 * The session rules (card P1-05), free of Android so they are unit tested. A session runs while the brain link is
 * started or the Camera screen's camera is on: it begins when the first of the two starts and is over when both
 * have stopped. A reconnect inside it does not restart the clock. Only a person on the phone can start a new one.
 * The brain has no command or event that changes these limits.
 */
class SessionRules {
    /** A battery reading; null means the phone did not say. [thermal] is PowerManager's thermal status. */
    data class Reading(val levelPct: Int?, val charging: Boolean, val tempC: Double?, val thermal: Int?) {
        /** [tempC] if it is plausible (a sensor with nothing to say often reads exactly 0), else null. */
        val validTempC: Double? get() = tempC?.takeIf { it > 0.0 && it <= Limits.BATTERY_TEMP_PLAUSIBLE_MAX_C }
        val validLevelPct: Int? get() = levelPct?.takeIf { it in 0..100 }
    }

    enum class End(val code: String) {
        TIMER("timer"), HOT("hot"), THERMAL("thermal"), BATTERY_LOW("battery_low"), TEMPERATURE_UNKNOWN("temperature_unknown")
    }

    var linkOn = false; private set
    var cameraOn = false; private set
    var startMs: Long? = null; private set
    var timerMs = Limits.SESSION_TIMER_MS; private set
    var tempMaxC = Limits.BATTERY_TEMP_MAX_C; private set
    private var unknownSinceMs: Long? = null

    fun link(on: Boolean, nowMs: Long) { linkOn = on; refresh(nowMs) }

    fun camera(on: Boolean, nowMs: Long) { cameraOn = on; refresh(nowMs) }

    /** Debug builds only: tighten the limits of this session (or the next). A second call never loosens the first. */
    fun tighten(timer: Long?, tempC: Double?) {
        if (timer != null) timerMs = minOf(timerMs, timer.coerceAtLeast(Limits.SESSION_TIMER_MIN_MS))
        if (tempC != null && !tempC.isNaN()) tempMaxC = minOf(tempMaxC, tempC.coerceAtLeast(0.0))
    }

    fun remainingMs(nowMs: Long): Long? = startMs?.let { (it + timerMs - nowMs).coerceAtLeast(0L) }

    /** Why the running session must end now, or null. Unknown temperature ends it after a grace time. */
    fun check(nowMs: Long, r: Reading): End? {
        val start = startMs ?: return null
        val temp = r.tempC
        // A high reading ends the session even if it is implausibly high: better safe.
        if (temp != null && temp >= tempMaxC) return End.HOT
        if (r.thermal != null && r.thermal >= Limits.THERMAL_END_STATUS) return End.THERMAL
        val level = r.validLevelPct
        if (level != null && level < Limits.BATTERY_MIN_PCT && !r.charging) return End.BATTERY_LOW
        if (r.validTempC == null) {
            val since = unknownSinceMs ?: nowMs.also { unknownSinceMs = it }
            if (nowMs - since >= Limits.SENSOR_GRACE_MS) return End.TEMPERATURE_UNKNOWN
        } else {
            unknownSinceMs = null
        }
        return if (nowMs - start >= timerMs) End.TIMER else null
    }

    /** The session was ended: nothing is running any more. */
    fun ended(nowMs: Long) {
        linkOn = false
        cameraOn = false
        refresh(nowMs)
    }

    private fun refresh(nowMs: Long) {
        if (linkOn || cameraOn) {
            if (startMs == null) startMs = nowMs
        } else if (startMs != null) {
            startMs = null
            unknownSinceMs = null
            timerMs = Limits.SESSION_TIMER_MS
            tempMaxC = Limits.BATTERY_TEMP_MAX_C
        }
    }

    /** What the phone says when it ends a session. */
    fun sentence(end: End): String = "Session ended: " + when (end) {
        End.TIMER -> "the ${duration(timerMs)} timer ran out."
        End.HOT -> "the battery reached the temperature limit (%.0f C).".format(tempMaxC)
        End.THERMAL -> "Android says the phone is too hot."
        End.BATTERY_LOW -> "the battery is under ${Limits.BATTERY_MIN_PCT} percent."
        End.TEMPERATURE_UNKNOWN -> "the battery temperature cannot be read."
    } + " Camera and microphone are off."

    private fun duration(ms: Long) = if (ms % 60_000 == 0L) "${ms / 60_000}-minute" else "${ms / 1000}-second"
}

/** Whether the camera is on, as the screens show it. Every change, whoever makes it, tells [changed]. */
class CameraFlag(private val changed: () -> Unit) {
    @Volatile var on = false; private set

    fun set(value: Boolean) {
        if (value == on) return
        on = value
        changed()
    }
}

/** The banner's words: what is on right now, nothing more. Null: no banner. */
object BannerText {
    fun of(cameraOn: Boolean, micOn: Boolean): String? = when {
        cameraOn && micOn -> "SESSION ACTIVE: camera and mic on"
        cameraOn -> "SESSION ACTIVE: camera on"
        micOn -> "SESSION ACTIVE: mic on"
        else -> null
    }
}

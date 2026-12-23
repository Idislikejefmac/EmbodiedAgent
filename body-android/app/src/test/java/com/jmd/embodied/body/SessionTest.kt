package com.jmd.embodied.body

import com.jmd.embodied.body.SessionRules.End
import com.jmd.embodied.body.SessionRules.Reading
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class SessionTest {
    private val cool = Reading(levelPct = 80, charging = false, tempC = 30.0, thermal = 0)

    private fun running() = SessionRules().apply { link(true, 1_000) }

    @Test fun nothing_is_checked_without_a_session() {
        assertNull(SessionRules().check(0, cool.copy(tempC = 99.0)))
    }

    @Test fun timer_ends_at_the_limit_and_a_reconnect_or_camera_does_not_restart_it() {
        val s = running()
        s.camera(true, 100_000)
        s.link(true, 200_000)
        s.camera(false, 300_000)
        assertNull(s.check(1_000 + Limits.SESSION_TIMER_MS - 1, cool))
        assertEquals(End.TIMER, s.check(1_000 + Limits.SESSION_TIMER_MS, cool))
    }

    @Test fun the_session_is_over_only_when_both_have_stopped() {
        val s = running()
        s.camera(true, 2_000)
        s.link(false, 3_000)
        assertEquals(1_000L, s.startMs)
        s.camera(false, 4_000)
        assertNull(s.startMs)
        s.camera(true, 5_000)
        assertEquals(5_000L, s.startMs)
    }

    @Test fun hot_thermal_and_low_battery_end_at_once() {
        assertEquals(End.HOT, running().check(2_000, cool.copy(tempC = Limits.BATTERY_TEMP_MAX_C)))
        assertEquals(End.HOT, running().check(2_000, cool.copy(tempC = 1000.0)))
        assertEquals(End.THERMAL, running().check(2_000, cool.copy(thermal = Limits.THERMAL_END_STATUS)))
        assertEquals(End.BATTERY_LOW, running().check(2_000, cool.copy(levelPct = Limits.BATTERY_MIN_PCT - 1)))
        assertNull(running().check(2_000, cool.copy(levelPct = 3, charging = true)))
        assertNull(running().check(2_000, cool.copy(levelPct = -1)))
    }

    @Test fun a_temperature_that_cannot_be_believed_ends_the_session_after_the_grace_time() {
        for (bad in listOf(null, 0.0, -5.0, Double.NaN)) {
            val s = running()
            val r = cool.copy(tempC = bad)
            assertNull(r.validTempC)
            assertNull(s.check(2_000, r))
            assertNull(s.check(2_000 + Limits.SENSOR_GRACE_MS - 1, r))
            assertEquals(End.TEMPERATURE_UNKNOWN, s.check(2_000 + Limits.SENSOR_GRACE_MS, r))
        }
        val s = running()
        s.check(2_000, cool.copy(tempC = null))
        s.check(30_000, cool)  // a good reading starts the grace time again
        assertNull(s.check(2_000 + Limits.SENSOR_GRACE_MS, cool.copy(tempC = null)))
    }

    @Test fun limits_can_be_tightened_never_loosened_and_return_after_the_session() {
        val s = running()
        s.tighten(Long.MAX_VALUE, 90.0)
        assertEquals(Limits.SESSION_TIMER_MS, s.timerMs)
        assertEquals(Limits.BATTERY_TEMP_MAX_C, s.tempMaxC, 0.0)
        s.tighten(60_000, 25.0)
        assertEquals(End.HOT, s.check(2_000, cool))
        s.ended(3_000)
        assertNull(s.startMs)
        assertEquals(Limits.SESSION_TIMER_MS, s.timerMs)
        assertEquals(Limits.BATTERY_TEMP_MAX_C, s.tempMaxC, 0.0)
        s.tighten(60_000, null)  // set while idle: it applies to the next session
        s.link(true, 10_000)
        assertNull(s.check(69_999, cool))
        assertEquals(End.TIMER, s.check(70_000, cool))
    }

    @Test fun a_second_tightening_never_loosens_the_first() {
        val s = running()
        s.tighten(60_000, 25.0)
        s.tighten(120_000, 35.0)
        assertEquals(60_000L, s.timerMs)
        assertEquals(25.0, s.tempMaxC, 0.0)
        s.tighten(null, Double.NaN)
        s.tighten(30_000, 20.0)
        assertEquals(30_000L, s.timerMs)
        assertEquals(20.0, s.tempMaxC, 0.0)
    }

    @Test fun the_banner_is_told_when_the_session_end_turns_the_camera_off() {
        val shown = mutableListOf<String?>()
        lateinit var flag: CameraFlag
        flag = CameraFlag { shown += BannerText.of(flag.on, micOn = false) }
        flag.set(true)
        flag.set(true)
        flag.set(false)  // Watchdog.end
        flag.set(false)  // then the Camera screen's own onPause
        assertEquals(listOf("SESSION ACTIVE: camera on", null), shown)
    }

    @Test fun every_end_has_words_and_the_banner_says_only_what_is_on() {
        for (e in End.entries) assertNotNull(SessionRules().sentence(e))
        assertEquals("SESSION ACTIVE: camera and mic on", BannerText.of(true, true))
        assertEquals("SESSION ACTIVE: camera on", BannerText.of(true, false))
        assertEquals("SESSION ACTIVE: mic on", BannerText.of(false, true))
        assertNull(BannerText.of(false, false))
    }
}

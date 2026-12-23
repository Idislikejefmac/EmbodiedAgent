package com.jmd.embodied.body

import android.content.Context
import android.graphics.Color
import android.view.Gravity
import android.view.View
import android.view.WindowInsets
import android.widget.TextView

/**
 * The banner at the top of every screen (card P1-05), shown exactly while the camera or the microphone is on.
 * While it shows it also keeps the screen on; hidden, the screen times out as usual.
 */
class SessionBanner(context: Context) : TextView(context), BrainLink.Listener, Watchdog.Listener {
    init {
        textSize = 16f
        gravity = Gravity.CENTER
        setTextColor(Color.WHITE)
        setBackgroundColor(Color.rgb(200, 20, 20))
        keepScreenOn = true  // Android ignores it while the view is not visible
        setOnApplyWindowInsetsListener { v, insets ->
            v.setPadding(PAD, insets.getInsets(WindowInsets.Type.systemBars()).top + PAD, PAD, PAD)
            insets
        }
        show()
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        BrainLink.addListener(this)
        Watchdog.addListener(this)
        show()
    }

    override fun onDetachedFromWindow() {
        BrainLink.removeListener(this)
        Watchdog.removeListener(this)
        super.onDetachedFromWindow()
    }

    private fun show() {
        val words = BannerText.of(Watchdog.cameraOn, BrainLink.micLive)
        text = words.orEmpty()
        visibility = if (words == null) View.GONE else View.VISIBLE
    }

    override fun onMic(live: Boolean, muted: Boolean, note: String) { post { show() } }
    override fun onCameraChanged() { post { show() } }
    override fun onState(state: BrainLink.State, detail: String) {}
    override fun onLog(line: String) {}

    private companion object {
        const val PAD = 12
    }
}

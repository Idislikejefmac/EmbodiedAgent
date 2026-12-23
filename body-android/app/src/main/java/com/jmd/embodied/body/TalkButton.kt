package com.jmd.embodied.body

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Color
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.widget.Button

/**
 * The big hold-to-talk button (P2-02 step 6), the same one on the main screen and the Camera screen. Held, it only
 * marks the microphone audio as push-to-talk ([BrainLink.setPtt]); it never opens the microphone. It lets go by
 * itself when its window loses focus or it leaves the screen, and its activity calls [release] in onPause, so a
 * hold never outlives the screen. Green only while the microphone is really live ([TalkLook]); the look changes in
 * the same places as the hold (and when the microphone changes while held), so the two cannot disagree.
 */
class TalkButton(context: Context) : Button(context), BrainLink.Listener {
    private val hold = TalkHold(BrainLink::setPtt)
    private var micLive = BrainLink.micLive

    init {
        isAllCaps = false
        textSize = 28f
        height = (Limits.TALK_BUTTON_HEIGHT_DP * resources.displayMetrics.density).toInt()
        setTextColor(Color.WHITE)
        show()
    }

    @SuppressLint("ClickableViewAccessibility")  // performClick is called on ACTION_UP
    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                hold.press()
                isPressed = true
                show()
                performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
            }
            MotionEvent.ACTION_UP -> {
                release()
                performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY_RELEASE)
                performClick()
            }
            MotionEvent.ACTION_CANCEL -> release()
        }
        return true
    }

    /** Let go, whatever the finger is doing; a new press is needed to talk again. */
    fun release() {
        hold.release()
        isPressed = false
        show()
    }

    override fun onWindowFocusChanged(hasWindowFocus: Boolean) {
        super.onWindowFocusChanged(hasWindowFocus)
        if (!hasWindowFocus) release()
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        BrainLink.addListener(this)
        micLive = BrainLink.micLive
        show()
    }

    override fun onDetachedFromWindow() {
        BrainLink.removeListener(this)
        release()
        super.onDetachedFromWindow()
    }

    private fun show() {
        val look = TalkLook.of(hold.held, micLive)
        text = look.label
        setBackgroundColor(look.argb)
    }

    override fun onMic(live: Boolean, muted: Boolean, note: String) {
        post { micLive = live; show() }
    }

    override fun onState(state: BrainLink.State, detail: String) {}
    override fun onLog(line: String) {}
}

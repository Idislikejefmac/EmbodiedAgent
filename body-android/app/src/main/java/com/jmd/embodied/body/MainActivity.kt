package com.jmd.embodied.body

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.os.Bundle
import android.text.InputType
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/**
 * P0-05 link screen: brain host:port setting, Connect and Stop, a link-state indicator, the echo test and the
 * Poke button (P0-07: sends a `poke` event; the brain answers by speaking through the phone).
 * The link starts only when Connect is pressed. Test hooks for adb live in the debug-only
 * DebugCommandReceiver (src/debug), not here.
 */
class MainActivity : Activity(), BrainLink.Listener {
    private lateinit var status: TextView
    private lateinit var target: EditText
    private lateinit var logView: TextView
    private lateinit var notice: TextView
    private lateinit var micButton: Button
    private var talkButton: Button? = null
    private var micLive = false
    private var muted = false
    private var talkHeld = false
    private var micPermitted: Boolean? = null  // as last seen; the permission can be granted in Settings too
    private val lines = ArrayDeque<String>()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val pad = 32
        status = TextView(this).apply { textSize = 28f; setPadding(0, 0, 0, pad) }
        target = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            hint = "brain host:port"
        }
        val connect = Button(this).apply { text = "Save and connect"; setOnClickListener { saveAndConnect() } }
        val stop = Button(this).apply { text = "Stop"; setOnClickListener { LinkService.stop(this@MainActivity) } }
        val poke = Button(this).apply {
            text = "Poke"
            setOnClickListener { BrainLink.poke() }  // one event per 3 s at most; says in the log if it was not sent
        }
        muted = LinkSettings.loadMuted(this)
        // The one microphone control: red and ON exactly while the recorder is open, grey and OFF otherwise.
        // Tapping it while ON switches the microphone off (and blocks it); tapping while OFF blocks or allows.
        micButton = Button(this).apply {
            textSize = 20f
            isAllCaps = false
            setPadding(pad, pad, pad, pad)
            setOnClickListener {
                muted = if (micLive) true else !muted
                BrainLink.setMuted(this@MainActivity, muted)
            }
        }
        // Push-to-talk: big, and unmistakable while held (green, not the red of the microphone button), but
        // green only while the microphone is really live; held while it is off, it says so in grey.
        // The look changes in the same branches that call setPtt (and when the microphone changes while held),
        // so look and state cannot disagree.
        val talkHeight = (Limits.TALK_BUTTON_HEIGHT_DP * resources.displayMetrics.density).toInt()
        val talk = Button(this).apply {
            isAllCaps = false
            textSize = 28f
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, talkHeight)
                .apply { topMargin = pad; bottomMargin = pad }
            showTalkLook(this, false)
            setOnTouchListener { v, e ->
                when (e.actionMasked) {
                    MotionEvent.ACTION_DOWN -> {
                        BrainLink.setPtt(true); v.isPressed = true; showTalkLook(this, true)
                        v.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
                    }
                    MotionEvent.ACTION_UP -> {
                        BrainLink.setPtt(false); v.isPressed = false; showTalkLook(this, false)
                        v.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY_RELEASE)
                        v.performClick()
                    }
                    MotionEvent.ACTION_CANCEL -> { BrainLink.setPtt(false); v.isPressed = false; showTalkLook(this, false) }
                }
                true
            }
        }
        talkButton = talk
        val micNote = TextView(this).apply {
            textSize = 13f
            text = "The microphone runs only while the brain is connected and asks to listen. Its sound goes to " +
                "the brain on your laptop and is not saved on this phone. The button above is red and says ON whenever it is running."
        }
        val echoButton = Button(this).apply {
            text = "Echo test (1,000 x 100 kB)"
            setOnClickListener { BrainLink.runEcho(1000, 100 * 1024) }
        }
        val arCheck = Button(this).apply {
            text = "ARCore check"
            setOnClickListener { startActivity(Intent(this@MainActivity, ArCheckActivity::class.java)) }
        }
        val camera = Button(this).apply {
            text = "Camera (the brain may take stills while it is open)"
            setOnClickListener { startActivity(Intent(this@MainActivity, CameraActivity::class.java)) }
        }
        logView = TextView(this).apply { textSize = 13f; setPadding(0, pad, 0, 0) }
        notice = TextView(this).apply { textSize = 14f; setTextColor(Color.rgb(190, 30, 30)) }
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 48, 48, 48)
            addView(TextView(this@MainActivity).apply { text = "Embodied body: brain link"; textSize = 20f })
            addView(status)
            addView(notice)
            addView(target)
            addView(connect)
            addView(camera)  // a main action: near Connect, so it is on screen without scrolling
            addView(stop)
            addView(poke)
            addView(micButton)
            if (MicFactory.BUILT) {
                addView(talk)
                addView(micNote)
            }
            addView(echoButton)
            addView(arCheck)
            addView(logView)
        }
        setContentView(ScrollView(this).apply { addView(column) })

        val (host, port) = LinkSettings.load(this)
        target.setText("$host:$port")
        BrainLink.addListener(this)
        onState(BrainLink.state, BrainLink.detail)
        onEcho(BrainLink.echoRunning)
        onMic(BrainLink.micLive, muted, BrainLink.micNote)
        BrainLink.showMicState(this)
    }

    override fun onResume() {
        super.onResume()
        showNotificationNotice()
        // Granted (or taken away) in Android's Settings while we were away: let the link offer audio_in now,
        // not only after Stop and Connect.
        if (MicFactory.BUILT) {
            val now = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
            val before = micPermitted
            micPermitted = now
            if (before != null && before != now) BrainLink.micPermissionChanged()
        }
    }

    override fun onPause() {
        BrainLink.setPtt(false)  // a held button must not stay held when the screen goes away
        talkButton?.let { it.isPressed = false; showTalkLook(it, false) }
        super.onPause()
    }

    /** See [TalkLook]: green LISTENING only while held and the microphone is live. */
    private fun showTalkLook(b: Button, held: Boolean) {
        talkHeld = held
        val look = TalkLook.of(held, micLive)
        b.text = look.label
        b.setBackgroundColor(look.argb)
        b.setTextColor(Color.WHITE)
    }

    override fun onMic(live: Boolean, muted: Boolean, note: String) = runOnUiThread {
        micLive = live
        this.muted = muted
        micButton.text = "${if (live) "MICROPHONE ON" else "MICROPHONE OFF"}\n$note"
        micButton.setBackgroundColor(if (live) Color.rgb(200, 20, 20) else Color.rgb(120, 120, 120))
        micButton.setTextColor(Color.WHITE)
        micButton.isEnabled = MicFactory.BUILT
        talkButton?.let { showTalkLook(it, talkHeld) }  // the microphone went on or off while the button is held
    }

    override fun onDestroy() {
        BrainLink.removeListener(this)
        super.onDestroy()
    }

    /** Without the notification permission the link still runs, but its notification (and Stop action) is
     * hidden; say so on screen, where the Stop button still works. */
    private fun showNotificationNotice() {
        val denied = checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        notice.text = if (denied) "Notifications are off: while the link runs there is no status notification. " +
            "Use Stop here (or Settings > Apps > Embodied body > Force stop)." else ""
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        showNotificationNotice()
        if (requestCode == REQUEST_CONNECT) {
            // Whatever was answered, connect: the link works without either permission (no status
            // notification, no microphone). Started here, after the answer, so the service can hold the
            // microphone from its first moment if that was granted.
            LinkService.connect(this)
            BrainLink.micPermissionChanged()
        }
    }

    private fun saveAndConnect() {
        val parsed = LinkSettings.parse(target.text.toString())
        if (parsed == null) {
            onLog("not a host:port: ${target.text}")
            return
        }
        LinkSettings.save(this, parsed.first, parsed.second)
        val wanted = mutableListOf(Manifest.permission.POST_NOTIFICATIONS)  // for the link notification
        if (MicFactory.BUILT) wanted += Manifest.permission.RECORD_AUDIO  // explained on screen (the note under Mute)
        val missing = wanted.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (missing.isNotEmpty()) {
            requestPermissions(missing.toTypedArray(), REQUEST_CONNECT)  // connects when answered
            return
        }
        LinkService.connect(this)
    }

    override fun onState(state: BrainLink.State, detail: String) = runOnUiThread {
        val (label, color) = when (state) {
            BrainLink.State.CONNECTED -> "connected" to Color.rgb(0, 140, 60)
            BrainLink.State.CONNECTING -> "connecting..." to Color.rgb(200, 130, 0)
            BrainLink.State.WAITING -> "disconnected, retrying" to Color.rgb(190, 30, 30)
            BrainLink.State.NOT_PAIRED -> "not paired" to Color.rgb(150, 0, 150)
            BrainLink.State.STOPPED -> "stopped" to Color.GRAY
        }
        status.text = "$label\n$detail"
        status.setTextColor(color)
    }

    /** Keep the screen on only while an echo test runs. */
    override fun onEcho(running: Boolean) = runOnUiThread {
        if (running) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    override fun onLog(line: String) = runOnUiThread {
        lines.addFirst(line)
        while (lines.size > 20) lines.removeLast()
        logView.text = lines.joinToString("\n")
    }

    private companion object {
        const val REQUEST_CONNECT = 1
    }
}

/**
 * The brain address and the pairing token, in app-private SharedPreferences (allowBackup is off).
 * Default address 127.0.0.1:8765 (adb reverse). Cleartext ws:// is allowed only to 127.0.0.1 and localhost
 * (res/xml/network_security_config.xml), so a direct WiFi address needs that file changed and a rebuild.
 */
object LinkSettings {
    private const val PREFS = "link"
    private const val AUTH_PREFS = "link_auth"

    fun load(ctx: Context): Pair<String, Int> {
        val p = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        return (p.getString("host", "127.0.0.1") ?: "127.0.0.1") to p.getInt("port", 8765)
    }

    fun save(ctx: Context, host: String, port: Int) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString("host", host).putInt("port", port).apply()
    }

    /** The microphone mute switch; remembered so a muted phone stays muted after a restart. */
    fun loadMuted(ctx: Context): Boolean = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean("mic_muted", false)

    fun saveMuted(ctx: Context, muted: Boolean) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean("mic_muted", muted).commit()
    }

    fun loadToken(ctx: Context): ByteArray? =
        LinkAuth.parseToken(ctx.getSharedPreferences(AUTH_PREFS, Context.MODE_PRIVATE).getString("token", null))

    fun saveToken(ctx: Context, token: ByteArray) {
        ctx.getSharedPreferences(AUTH_PREFS, Context.MODE_PRIVATE).edit().putString("token", LinkAuth.hex(token)).commit()
    }

    fun clearToken(ctx: Context) {
        ctx.getSharedPreferences(AUTH_PREFS, Context.MODE_PRIVATE).edit().remove("token").commit()
    }

    /** "host:port" with a plain hostname or IPv4 address and a port 1 to 65535. */
    fun parse(s: String): Pair<String, Int>? {
        val m = Regex("^([A-Za-z0-9.-]{1,253}):(\\d{1,5})$").matchEntire(s.trim()) ?: return null
        val port = m.groupValues[2].toInt()
        return if (port in 1..65535) m.groupValues[1] to port else null
    }
}

package com.jmd.embodied.body

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioRecordingConfiguration
import android.media.AudioTimestamp
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.os.Process
import android.util.Log

/** Debug builds only (src/debug): the real microphone. See Mic.kt for why release builds have none. */
object MicFactory {
    const val BUILT = true

    /** True when capture can work now: the permission is granted and the phone has a microphone. */
    fun usable(context: Context): Boolean =
        context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED &&
            context.packageManager.hasSystemFeature(PackageManager.FEATURE_MICROPHONE)

    fun create(context: Context): MicSource? = if (usable(context)) AudioRecordMic(context.applicationContext) else null
}

/**
 * 16 kHz mono 16-bit capture with the VOICE_COMMUNICATION source, which asks the phone for its echo canceller
 * and noise suppressor (plan, "Audio architecture decision"). Samples go only to [MicSource.start]'s callback:
 * nothing is written to storage and no sample values are logged.
 */
class AudioRecordMic(private val context: Context) : MicSource {
    private val lock = Any()
    private var record: AudioRecord? = null
    private var echo: AcousticEchoCanceler? = null
    private var noise: NoiseSuppressor? = null
    private var watcher: AudioManager.AudioRecordingCallback? = null
    @Volatile private var running = false

    @SuppressLint("MissingPermission")  // checked on the first line
    override fun start(onChunk: (ByteArray, Long) -> Unit, onEnd: (String) -> Unit, onSilenced: (Boolean) -> Unit): MicInfo {
        check(MicFactory.usable(context)) { "the microphone permission is not granted" }
        val rate = Limits.AUDIO_IN_SAMPLE_RATE_HZ
        val min = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        check(min > 0) { "16 kHz mono capture is not supported by this phone ($min)" }
        val size = maxOf(min, Limits.AUDIO_IN_CHUNK_BYTES * Limits.AUDIO_IN_RECORD_BUFFER_CHUNKS)
        val rec = AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, rate, AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT, size)
        try {
            check(rec.state == AudioRecord.STATE_INITIALIZED) { "the recorder did not initialise" }
            val aecOn = effect(AcousticEchoCanceler.isAvailable()) {
                AcousticEchoCanceler.create(rec.audioSessionId)?.also { it.enabled = true; echo = it }?.enabled
            }
            val nsOn = effect(NoiseSuppressor.isAvailable()) {
                NoiseSuppressor.create(rec.audioSessionId)?.also { it.enabled = true; noise = it }?.enabled
            }
            rec.startRecording()
            check(rec.recordingState == AudioRecord.RECORDSTATE_RECORDING) {
                "the recorder did not start (is another app using the microphone?)"
            }
            // The phone's own word on whether it is silencing this recorder (it gives silence, not an error,
            // when it blocks the microphone). The samples cannot tell: the noise suppressor also gives zeros.
            val session = rec.audioSessionId
            val watch = object : AudioManager.AudioRecordingCallback() {
                override fun onRecordingConfigChanged(configs: List<AudioRecordingConfiguration>) {
                    configs.firstOrNull { it.clientAudioSessionId == session }?.let { onSilenced(it.isClientSilenced) }
                }
            }
            rec.registerAudioRecordingCallback({ it.run() }, watch)
            synchronized(lock) { record = rec; watcher = watch }
            if (rec.activeRecordingConfiguration?.isClientSilenced == true) onSilenced(true)
            running = true
            Thread({ loop(rec, onChunk, onEnd) }, "mic-capture").start()
            return MicInfo(aecOn, nsOn, "recorder started: $rate Hz mono 16-bit, VOICE_COMMUNICATION, buffer $size bytes; " +
                "echo canceller ${word(aecOn)}, noise suppressor ${word(nsOn)}")
        } catch (e: RuntimeException) {
            release(rec)
            throw e
        }
    }

    /** false when the phone has no such effect; otherwise whether it ended up enabled (null if it would not say). */
    private fun effect(available: Boolean, enable: () -> Boolean?): Boolean? {
        if (!available) return false
        return try {
            enable() ?: false
        } catch (e: RuntimeException) {
            Log.w(BrainLink.TAG, "mic: an audio effect could not be enabled: ${e.javaClass.simpleName}")
            null
        }
    }

    private fun word(on: Boolean?) = when (on) { true -> "on"; false -> "not available"; null -> "unknown" }

    private fun loop(rec: AudioRecord, onChunk: (ByteArray, Long) -> Unit, onEnd: (String) -> Unit) {
        Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
        val rate = Limits.AUDIO_IN_SAMPLE_RATE_HZ
        val chunk = Limits.AUDIO_IN_CHUNK_BYTES
        val stamp = AudioTimestamp()
        var frames = 0L
        var firstUs = -1L
        var why: String? = null
        try {
            while (running) {
                val buf = ByteArray(chunk)
                var got = 0
                while (got < chunk && running) {
                    val n = rec.read(buf, got, chunk - got)
                    if (n <= 0) {
                        if (running) why = "the recorder stopped giving audio (read returned $n)"
                        running = false
                    } else {
                        got += n
                    }
                }
                if (got < chunk) break
                if (firstUs < 0) {
                    // The time of sample 0: from the recorder's own clock if it will say, else from now.
                    firstUs = if (rec.getTimestamp(stamp, AudioTimestamp.TIMEBASE_BOOTTIME) == AudioRecord.SUCCESS) {
                        stamp.nanoTime / 1000 - stamp.framePosition * 1_000_000L / rate
                    } else {
                        Protocol.nowUs() - Limits.AUDIO_IN_CHUNK_FRAMES * 1_000_000L / rate
                    }
                }
                onChunk(buf, firstUs + frames * 1_000_000L / rate)
                frames += Limits.AUDIO_IN_CHUNK_FRAMES
            }
        } catch (e: RuntimeException) {
            why = "capture failed: ${e.javaClass.simpleName}"
        } finally {
            running = false
            release(rec)
            why?.let(onEnd)
        }
    }

    override fun stop() {
        running = false
        val rec = synchronized(lock) { record } ?: return
        try {
            rec.stop()  // makes a read that is waiting return, so the capture thread ends and releases
        } catch (e: IllegalStateException) {
            // already stopped or released
        }
    }

    private fun release(rec: AudioRecord) {
        synchronized(lock) {
            if (record === rec) record = null
            try { watcher?.let(rec::unregisterAudioRecordingCallback) } catch (e: RuntimeException) { /* gone already */ }
            watcher = null
            try { echo?.release() } catch (e: RuntimeException) { /* gone already */ }
            try { noise?.release() } catch (e: RuntimeException) { /* gone already */ }
            echo = null
            noise = null
            try { rec.release() } catch (e: RuntimeException) { /* gone already */ }
        }
    }
}

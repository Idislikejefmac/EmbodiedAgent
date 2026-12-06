package com.jmd.embodied.body

import android.content.Context

/**
 * Release builds have no microphone: no capture code and no permission (P2-02). The real one is in src/debug
 * until on-screen pairing exists (protocol/v0.md section 10).
 */
object MicFactory {
    const val BUILT = false

    fun usable(context: Context): Boolean = false

    fun create(context: Context): MicSource? = null
}

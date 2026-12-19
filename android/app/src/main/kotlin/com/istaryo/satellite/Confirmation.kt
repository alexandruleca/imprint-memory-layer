package com.istaryo.satellite

/** Bind a single biometric callback to one immutable action. A late success
 * after cancellation, backgrounding or a second prompt cannot authorize it. */
internal class Confirmation {
    private var pending: Any? = null

    fun request(action: () -> Unit): (() -> Unit)? {
        if (pending != null) return null
        val token = Any()
        pending = token
        return {
            if (pending === token) {
                pending = null
                action()
            }
        }
    }

    fun cancel() { pending = null }
}

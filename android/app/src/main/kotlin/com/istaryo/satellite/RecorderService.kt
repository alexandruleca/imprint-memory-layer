package com.istaryo.satellite

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.drawable.Icon
import android.media.MediaRecorder
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import org.json.JSONObject

/** How the phone records a meeting: mono Opus in WebM, which the laptop
 * transcribes as the room alone, about 14 MB an hour (ADR 0518). */
internal object RecordingFormat {
    const val SAMPLE_RATE = 48_000
    const val CHANNELS = 1
    const val BIT_RATE = 32_000
}

/** Records a meeting with the microphone, also with the screen off, straight
 * into the recording's folder; stopping hands it to sync (ADR 0518). The
 * Activity starts it while visible, after the microphone was allowed. */
class RecorderService : Service() {
    private val main = Handler(Looper.getMainLooper())
    private var recorder: MediaRecorder? = null
    private var recording: String? = null
    private var started = 0L
    private var starting = false
    private var stopAsked = false
    private var wake: PowerManager.WakeLock? = null

    override fun onBind(intent: Intent?) = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            START -> begin(intent.getStringExtra(TITLE).orEmpty(), intent.getBooleanExtra(CONSENT, false))
            STOP -> end()
            else -> if (recorder == null && !starting) stopSelf()
        }
        return START_NOT_STICKY
    }

    private fun begin(title: String, consent: Boolean) {
        try {
            startForeground(ID, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
        } catch (error: RuntimeException) {
            // No microphone permission, or not started from the visible app.
            Log.e(TAG, "Recording could not start (${error.javaClass.simpleName})")
            stopSelf()
            return
        }
        if (recorder != null || starting) return
        starting = true
        Satellite.background.execute {
            val begun = try {
                JSONObject(Satellite.python(this).callAttr("begin_recording", title, consent).toString())
            } catch (error: Exception) {
                Log.e(TAG, "Recording could not start (${error.javaClass.simpleName})")
                null
            }
            main.post { if (begun == null) done() else record(begun) }
        }
    }

    private fun record(begun: JSONObject) {
        starting = false
        recording = begun.getString("id")
        val media = if (Build.VERSION.SDK_INT >= 31) MediaRecorder(this) else @Suppress("DEPRECATION") MediaRecorder()
        try {
            media.setAudioSource(MediaRecorder.AudioSource.MIC)
            media.setOutputFormat(MediaRecorder.OutputFormat.WEBM)
            media.setAudioEncoder(MediaRecorder.AudioEncoder.OPUS)
            media.setAudioChannels(RecordingFormat.CHANNELS)
            media.setAudioSamplingRate(RecordingFormat.SAMPLE_RATE)
            media.setAudioEncodingBitRate(RecordingFormat.BIT_RATE)
            media.setMaxFileSize(begun.getLong("limit"))
            media.setOutputFile(begun.getString("path"))
            media.setOnInfoListener { _, what, _ ->
                if (what == MediaRecorder.MEDIA_RECORDER_INFO_MAX_FILESIZE_REACHED) end()
            }
            media.setOnErrorListener { _, _, _ -> end() }
            media.prepare()
            media.start()
        } catch (error: Exception) {
            Log.e(TAG, "The microphone could not record (${error.javaClass.simpleName})")
            media.release()
            finish(0.0)
            return
        }
        recorder = media
        started = SystemClock.elapsedRealtime()
        wake = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "istaryo:recording")
            .apply { acquire(MAX_RECORDING_MS) }
        Log.i(TAG, "Recording started")
        if (stopAsked) end()
    }

    private fun end() {
        if (starting) {
            stopAsked = true
            return
        }
        val media = recorder ?: return done()
        recorder = null
        val seconds = (SystemClock.elapsedRealtime() - started) / 1000.0
        try {
            media.stop()
        } catch (_: RuntimeException) {
            // Stopped before the first audio was written: nothing to keep.
        }
        media.release()
        wake?.let { if (it.isHeld) it.release() }
        wake = null
        Log.i(TAG, "Recording stopped after ${seconds.toInt()} s")
        finish(seconds)
    }

    private fun finish(seconds: Double) {
        val id = recording ?: return done()
        recording = null
        Satellite.background.execute {
            try {
                val ended = JSONObject(Satellite.python(this).callAttr("end_recording", id, seconds).toString())
                if (ended.has("error")) Log.w(TAG, "Recording removed: nothing was recorded")
                else Exchange.soon(applicationContext)
            } catch (error: Exception) {
                Log.e(TAG, "Recording could not stop (${error.javaClass.simpleName})")
            }
            main.post { done() }
        }
    }

    private fun done() {
        starting = false
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        // Android ends the service: keep what was recorded.
        if (recorder != null) end()
        super.onDestroy()
    }

    private fun notification(): Notification {
        val channel = NotificationChannel(CHANNEL, "Meeting recording", NotificationManager.IMPORTANCE_LOW)
        getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        val stop = PendingIntent.getService(this, 0, Intent(this, RecorderService::class.java).setAction(STOP),
            PendingIntent.FLAG_IMMUTABLE)
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        // The meeting's title stays off the lock screen.
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("Recording a meeting")
            .setContentText("Istaryo is using the microphone")
            .setUsesChronometer(true)
            .setWhen(System.currentTimeMillis())
            .setOngoing(true)
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null as Icon?, "Stop", stop).build())
            .build()
    }

    companion object {
        const val START = "com.istaryo.satellite.RECORD"
        const val STOP = "com.istaryo.satellite.STOP_RECORDING"
        const val TITLE = "title"
        const val CONSENT = "consent"
        private const val ID = 2
        private const val CHANNEL = "recording"
        private const val TAG = "Istaryo"
        private const val MAX_RECORDING_MS = 12 * 60 * 60 * 1000L
    }
}

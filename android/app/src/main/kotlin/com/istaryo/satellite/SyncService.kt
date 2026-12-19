package com.istaryo.satellite

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.res.AssetManager
import android.util.Log
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.FileNotFoundException
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

class DashboardAssets(private val assets: AssetManager) {
    fun read(path: String): ByteArray? = try {
        assets.open(path.removePrefix("_next/")).use { it.readBytes() }
    } catch (_: FileNotFoundException) {
        null
    }
}

internal object Satellite {
    val executor = Executors.newSingleThreadExecutor()
    private var module: PyObject? = null

    @Synchronized
    fun python(context: Context): PyObject {
        module?.let { return it }
        if (!Python.isStarted()) Python.start(AndroidPlatform(context.applicationContext))
        val bridge = Python.getInstance().getModule("istaryo_satellite")
        bridge.callAttr("setup", context.filesDir.absolutePath, PairKeys())
        module = bridge
        return bridge
    }
}

class SyncService : Service() {
    // Both lifecycle operations run on Satellite.executor.
    private var active: PyObject? = null

    override fun onBind(intent: Intent?) = null

    override fun onCreate() {
        super.onCreate()
        val channel = NotificationChannel("sync", "Device sync", NotificationManager.IMPORTANCE_LOW)
        getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        startForeground(1, Notification.Builder(this, channel.id)
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle("Istaryo")
            .setContentText("Syncing with paired devices")
            .build())
        Satellite.executor.execute {
            try {
                val module = Satellite.python(this)
                module.callAttr("foreground", true)
                active = module
            } catch (error: Exception) {
                Log.e("Istaryo", "Sync could not start (${error.javaClass.simpleName})")
                stopSelf()
            }
        }
        val periodic = PeriodicWorkRequestBuilder<SyncWorker>(15, TimeUnit.MINUTES)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .build()
        WorkManager.getInstance(this).enqueueUniquePeriodicWork("sync", ExistingPeriodicWorkPolicy.KEEP, periodic)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int) = START_NOT_STICKY

    override fun onDestroy() {
        Satellite.executor.execute { active?.callAttr("foreground", false) }
        super.onDestroy()
    }
}

class SyncWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result = try {
        Satellite.python(applicationContext).callAttr("periodic")
        Result.success()
    } catch (error: Exception) {
        Log.w("Istaryo", "Periodic sync failed (${error.javaClass.simpleName})")
        Result.retry()
    }
}

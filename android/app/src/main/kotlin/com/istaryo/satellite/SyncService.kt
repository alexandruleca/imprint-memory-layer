package com.istaryo.satellite

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.content.res.AssetManager
import android.util.Log
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.ForegroundInfo
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.FileNotFoundException
import java.util.TimeZone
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
    // The recorder and the alarms, which must not wait behind a dashboard opening.
    val background = Executors.newSingleThreadExecutor()
    private var module: PyObject? = null

    @Synchronized
    fun python(context: Context): PyObject {
        module?.let { return it }
        val app = context.applicationContext
        if (!Python.isStarted()) Python.start(AndroidPlatform(app))
        val bridge = Python.getInstance().getModule("istaryo_satellite")
        bridge.callAttr("setup", context.filesDir.absolutePath, PairKeys(), AlarmHost(app), TimeZone.getDefault().id)
        module = bridge
        return bridge
    }

    fun syncChannel(context: Context): String {
        val channel = NotificationChannel("sync", "Device sync", NotificationManager.IMPORTANCE_LOW)
        context.getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        return channel.id
    }
}

/** An exchange as soon as a network allows, tried again until one completes:
 * a stopped recording's upload or an alert marked done (ADRs 0518, 0519). */
internal object Exchange {
    fun soon(context: Context) {
        val request = OneTimeWorkRequestBuilder<SyncWorker>()
            .setInputData(workDataOf(SyncWorker.SECONDS to 540, SyncWorker.RETRY to true))
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        // A newer request replaces one waiting to retry; one already running keeps its own hold on sync.
        WorkManager.getInstance(context).enqueueUniqueWork("exchange", ExistingWorkPolicy.REPLACE, request)
    }
}

class SyncService : Service() {
    // Both lifecycle operations run on Satellite.executor.
    private var active: PyObject? = null

    override fun onBind(intent: Intent?) = null

    override fun onCreate() {
        super.onCreate()
        startForeground(1, Notification.Builder(this, Satellite.syncChannel(this))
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
        val finished = Satellite.python(applicationContext).callAttr("periodic", inputData.getInt(SECONDS, 120)).toBoolean()
        if (finished || !inputData.getBoolean(RETRY, false)) Result.success() else Result.retry()
    } catch (error: Exception) {
        Log.w("Istaryo", "Periodic sync failed (${error.javaClass.simpleName})")
        Result.retry()
    }

    // An expedited request runs as a foreground service below Android 12.
    override fun getForegroundInfo() = ForegroundInfo(3,
        Notification.Builder(applicationContext, Satellite.syncChannel(applicationContext))
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle("Istaryo")
            .setContentText("Syncing with paired devices")
            .build(),
        ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)

    companion object {
        const val SECONDS = "seconds"
        const val RETRY = "retry"
    }
}

package com.istaryo.satellite

import android.app.Activity
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.util.concurrent.Executors

/**
 * The spike's only screen (T-cx0ya). It starts Python, points Istaryo's sync
 * core at the app's private storage, pairs with a laptop from a share code and
 * runs the paired-sync worker, then shows the Board and Notes it holds.
 *
 * adb drives it with extras, so measurements need no taps:
 *   am start -n com.istaryo.satellite/.MainActivity --es code ws://10.0.2.2:8430/<room>-<pin>
 *   am start -n com.istaryo.satellite/.MainActivity --es task "A Task made on the phone"
 *   am start -n com.istaryo.satellite/.MainActivity --ez dump true   (also: modules, tls, bench, profile, exchange)
 *
 * Only a debuggable build reads them. The Activity is exported, so in any
 * other build an app on the phone could pair it with a laptop of its own.
 */
class MainActivity : Activity() {
    private val main = Handler(Looper.getMainLooper())
    private val python = Executors.newSingleThreadExecutor()
    private lateinit var status: TextView
    private var bridge: PyObject? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Log.i(TAG, "ISTARYO_KT ${System.currentTimeMillis() / 1000.0} on_create")
        setContentView(layout())
        python.execute {
            val started = System.currentTimeMillis()
            if (!Python.isStarted()) Python.start(AndroidPlatform(this))
            Log.i(TAG, "ISTARYO_KT ${System.currentTimeMillis() / 1000.0} python_started ms=${System.currentTimeMillis() - started}")
            val module = Python.getInstance().getModule("istaryo_satellite")
            module.callAttr("setup", filesDir.absolutePath)
            bridge = module
            handle(intent)
            module.callAttr("start_worker")
            refreshForever()
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        python.execute { handle(intent) }
    }

    /** Runs on the Python thread: the share code, a Task to create, a dump. */
    private fun handle(intent: Intent?) {
        val module = bridge ?: return
        intent ?: return
        if ((applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) == 0) return
        try {
            intent.getStringExtra("code")?.let { module.callAttr("pair", it) }
            intent.getStringExtra("task")?.let { module.callAttr("create_task", it) }
            if (intent.getBooleanExtra("exchange", false)) module.callAttr("exchange_now")
            if (intent.getBooleanExtra("dump", false)) module.callAttr("dump")
            if (intent.getBooleanExtra("modules", false)) module.callAttr("modules")
            if (intent.getBooleanExtra("tls", false)) module.callAttr("tls_check")
            if (intent.getBooleanExtra("bench", false)) module.callAttr("bench")
            if (intent.getBooleanExtra("profile", false)) module.callAttr("profile")
        } catch (error: Exception) {
            Log.e(TAG, "ISTARYO_KT failed: $error")
            show("Failed: ${error.message}")
        }
        for (extra in listOf("code", "task", "exchange", "dump", "modules", "tls", "bench", "profile")) intent.removeExtra(extra)
    }

    private fun refreshForever() {
        val module = bridge ?: return
        val runnable = object : Runnable {
            override fun run() {
                python.execute {
                    val text = try {
                        module.callAttr("summary").toString()
                    } catch (error: Exception) {
                        "Summary failed: ${error.message}"
                    }
                    show(text)
                }
                main.postDelayed(this, REFRESH_MS)
            }
        }
        main.post(runnable)
    }

    private fun show(text: String) = main.post { status.text = text }

    private fun layout(): LinearLayout {
        val padding = (16 * resources.displayMetrics.density).toInt()
        val code = EditText(this).apply { hint = "Share code from istaryo sync serve --remember" }
        val title = EditText(this).apply { hint = "New Task title" }
        status = TextView(this).apply { text = "Starting Python…" }
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(padding, padding, padding, padding)
            addView(code)
            addView(Button(this@MainActivity).apply {
                text = "Pair"
                setOnClickListener {
                    val value = code.text.toString().trim()
                    python.execute { bridge?.callAttr("pair", value) }
                }
            })
            addView(title)
            addView(Button(this@MainActivity).apply {
                text = "Create Task"
                setOnClickListener {
                    val value = title.text.toString().trim()
                    if (value.isNotEmpty()) python.execute { bridge?.callAttr("create_task", value) }
                }
            })
            addView(ScrollView(this@MainActivity).apply { addView(status) })
        }
    }

    companion object {
        private const val TAG = "IstaryoSpike"
        private const val REFRESH_MS = 15_000L
    }
}

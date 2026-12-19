package com.istaryo.satellite

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.hardware.biometrics.BiometricManager.Authenticators
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.Bundle
import android.os.CancellationSignal
import android.view.Gravity
import android.view.View
import android.view.WindowInsets
import android.view.WindowManager
import android.webkit.JsPromptResult
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts.RequestPermission
import com.chaquo.python.PyObject
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import org.json.JSONObject

class MainActivity : ComponentActivity() {
    private val gate = Confirmation()
    private var signal: CancellationSignal? = null
    private var dashboard: PyObject? = null
    private var web: WebView? = null
    private var generation = 0
    private var scanned: String? = null
    private lateinit var frame: FrameLayout
    private lateinit var unlock: Button
    private val scanner = registerForActivityResult(ScanContract()) { scan ->
        scanned = scan.contents
        if (scan.originalIntent?.getBooleanExtra("MISSING_CAMERA_PERMISSION", false) == true)
            notice("Allow camera access to scan or enter the code by hand.")
    }
    // A recording waiting for the microphone permission: its title and the page's prompt.
    private var recordAsked: Pair<String, JsPromptResult>? = null
    private val microphone = registerForActivityResult(RequestPermission()) { granted ->
        val (title, result) = recordAsked ?: return@registerForActivityResult
        recordAsked = null
        if (granted) startRecorder(title)
        result.confirm(if (granted) "" else "Allow the microphone to record a meeting.")
    }
    private val notifications = registerForActivityResult(RequestPermission()) {}

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        frame = FrameLayout(this)
        frame.setOnApplyWindowInsetsListener { view, insets ->
            val area = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.ime() or
                WindowInsets.Type.displayCutout())
            view.setPadding(area.left, area.top, area.right, area.bottom)
            WindowInsets.CONSUMED
        }
        unlock = Button(this).apply {
            setText(R.string.unlock)
            setOnClickListener { authenticate("Unlock Istaryo", ::open) }
        }
        frame.addView(unlock, FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
        setContentView(frame)
    }

    override fun onStart() {
        super.onStart()
        authenticate("Unlock Istaryo", ::open)
    }

    override fun onStop() {
        generation++
        gate.cancel()
        recordAsked = null
        signal?.cancel()
        signal = null
        web?.let { frame.removeView(it); it.destroy() }
        web = null
        dashboard?.let { Satellite.executor.execute { it.callAttr("close") } }
        dashboard = null
        stopService(Intent(this, SyncService::class.java))
        unlock.visibility = View.VISIBLE
        unlock.isEnabled = true
        super.onStop()
    }

    private fun authenticate(title: String, allowed: () -> Unit, denied: () -> Unit = {}) {
        val accept = gate.request(allowed) ?: return denied()
        val attempt = CancellationSignal()
        signal = attempt
        BiometricPrompt.Builder(this)
            .setTitle(title)
            .setAllowedAuthenticators(Authenticators.BIOMETRIC_STRONG or Authenticators.DEVICE_CREDENTIAL)
            .build().authenticate(attempt, mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    if (signal !== attempt) return
                    signal = null
                    accept()
                }
                override fun onAuthenticationError(code: Int, message: CharSequence) {
                    if (signal !== attempt) return
                    signal = null
                    gate.cancel()
                    notice(message.toString())
                    denied()
                }
            })
    }

    private fun open() {
        unlock.isEnabled = false
        startForegroundService(Intent(this, SyncService::class.java))
        val current = generation
        val code = scanned
        scanned = null
        Satellite.executor.execute {
            try {
                val server = Satellite.python(this).callAttr("open_dashboard", DashboardAssets(assets))
                val url = server.callAttr("url").toString()
                runOnUiThread {
                    if (current != generation) {
                        Satellite.executor.execute { server.callAttr("close") }
                    } else {
                        dashboard = server
                        showDashboard(url)
                        askForNotifications()
                        if (code != null) Satellite.executor.execute {
                            try {
                                server["pairing"]!!.callAttr("start", code)
                            } catch (_: Exception) {
                                runOnUiThread { notice("Scan a fresh share code from Devices and sync.") }
                            }
                        }
                    }
                }
            } catch (_: Exception) {
                runOnUiThread {
                    if (current == generation) {
                        unlock.isEnabled = true
                        notice("Could not start Istaryo. Unlock to retry.")
                    }
                }
            }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun showDashboard(url: String) {
        val page = url.substringBefore('#')
        val origin = page.removeSuffix("satellite/")
        unlock.visibility = View.GONE
        web = WebView(this).apply {
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.javaScriptEnabled = true
            settings.setSupportMultipleWindows(false)
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
                override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                    if (request.url.toString().startsWith(origin)) return null
                    return WebResourceResponse("text/plain", "utf-8", null)
                }
            }
            // No JavascriptInterface visible in untrusted Artifact frames.
            webChromeClient = object : WebChromeClient() {
                override fun onJsPrompt(view: WebView, url: String, message: String, value: String?,
                                        result: JsPromptResult): Boolean {
                    if (web !== view || url.substringBefore('#') != page || view.url?.substringBefore('#') != page) {
                        result.cancel()
                    } else if (message == "scan") {
                        result.confirm("")
                        scanner.launch(ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE)
                            .setOrientationLocked(false).setBeepEnabled(false).setPrompt("Scan the code on your laptop"))
                    } else if (message == "agent" && value != null) {
                        confirmAction(view, value, result)
                    } else if (message == "record" && value != null) {
                        record(value, result)
                    } else if (message == "stop-recording") {
                        startService(Intent(this@MainActivity, RecorderService::class.java).setAction(RecorderService.STOP))
                        result.confirm("")
                    } else result.cancel()
                    return true
                }
            }
        }.also { frame.addView(it); it.loadUrl(url) }
    }

    private fun confirmAction(view: WebView, payload: String, result: JsPromptResult) {
        val op = runCatching { JSONObject(payload).getString("op") }.getOrNull()
        val title = when (op) {
            "answer" -> "Send this answer?"
            "message" -> "Send this message?"
            "stop" -> "Stop this run?"
            else -> return result.cancel()
        }
        authenticate(title, {
            Satellite.executor.execute {
                val response = try {
                    Satellite.python(this).callAttr("confirmed_action", payload).toString()
                } catch (_: Exception) {
                    """{"error":"Could not reach this agent."}"""
                }
                runOnUiThread { if (web === view) result.confirm(response) }
            }
        }, { result.cancel() })
    }

    /** The page asked to record; the meeting's consent was confirmed there (ADR 0518). */
    private fun record(payload: String, result: JsPromptResult) {
        val request = runCatching { JSONObject(payload) }.getOrNull()
        if (request == null || !request.optBoolean("consent") || recordAsked != null) return result.cancel()
        val title = request.optString("title")
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            startRecorder(title)
            result.confirm("")
        } else {
            recordAsked = title to result
            microphone.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    // Started while the app is visible, as a microphone foreground service must be.
    private fun startRecorder(title: String) = startForegroundService(Intent(this, RecorderService::class.java)
        .setAction(RecorderService.START).putExtra(RecorderService.TITLE, title).putExtra(RecorderService.CONSENT, true))

    /** Reminders ring as notifications (ADR 0519); set their alarm on each unlock. */
    private fun askForNotifications() {
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            notifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        val app = applicationContext
        Satellite.background.execute { runCatching { Alarms.refresh(app) } }
    }

    private fun notice(text: String) = Toast.makeText(this, text, Toast.LENGTH_LONG).show()
}

package dev.veyltrace.console

import android.Manifest
import android.app.Activity
import android.graphics.Color
import android.graphics.drawable.Drawable
import android.view.ViewGroup
import android.webkit.WebView
import android.widget.FrameLayout
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleOwner
import app.tauri.PermissionState
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.Permission
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import zxingcpp.BarcodeReader

@InvokeArg
class ScanArgs {
  var windowed: Boolean = true
}

/**
 * The Android QR scanner (#685): CameraX frames decoded on the phone by zxing-cpp (Apache-2.0). It
 * replaces tauri-plugin-barcode-scanner on Android, whose decoder, Google ML Kit, reports telemetry
 * through Google Play services; this one has no Play services, ML Kit or Firebase code and no
 * network code.
 *
 * It works like that plugin's "windowed" mode, which the console's overlay expects: the camera
 * preview goes behind the webview, and the webview is made transparent while scanning, so the
 * console draws its own viewfinder and Cancel button on top. `scan` resolves with `{content}` for
 * the first QR code read and rejects with "cancelled" when `cancel` (or a new scan) ends it. The
 * camera permission is the plugin's "camera" alias, asked through the built-in
 * `requestPermissions`; `scan` refuses without it. Commands are allowed only by
 * `capabilities/android.json`.
 */
@TauriPlugin(permissions = [Permission(strings = [Manifest.permission.CAMERA], alias = "camera")])
class ScannerPlugin(private val activity: Activity) : Plugin(activity) {
  private lateinit var webView: WebView
  private var previewView: PreviewView? = null
  private var provider: ProcessCameraProvider? = null
  private var executor: ExecutorService? = null
  private var savedBackground: Drawable? = null
  private var backgroundChanged = false
  private val gate = ScanGate<Invoke>()
  private val reader =
    BarcodeReader(
      BarcodeReader.Options().apply {
        formats = setOf(BarcodeReader.Format.QR_CODE)
        tryHarder = true
        tryRotate = true
      }
    )

  override fun load(webView: WebView) {
    super.load(webView)
    this.webView = webView
  }

  @Command
  fun scan(invoke: Invoke) {
    invoke.parseArgs(ScanArgs::class.java) // only windowed scanning exists; the console asks for it
    if (getPermissionState("camera") != PermissionState.GRANTED) {
      invoke.reject("the camera permission is not granted")
      return
    }
    val (token, replaced) = gate.begin(invoke)
    replaced?.reject("cancelled: a new scan started")
    activity.runOnUiThread { start(token) }
  }

  @Command
  fun cancel(invoke: Invoke) {
    val (idle, cancelled) = gate.cancel()
    activity.runOnUiThread { if (gate.isCurrent(idle)) stop() }
    cancelled?.reject("cancelled")
    invoke.resolve()
  }

  /** Open the camera for the scan holding [token] (UI thread); a scan already over does nothing. */
  private fun start(token: Long) {
    if (!gate.isCurrent(token)) return // cancelled or replaced before the UI thread got here
    stop()
    val view = PreviewView(activity)
    view.layoutParams =
      FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
    (webView.parent as ViewGroup).addView(view, 0) // behind the webview
    previewView = view
    savedBackground = webView.background
    backgroundChanged = true
    webView.setBackgroundColor(Color.TRANSPARENT)
    val analysis = Executors.newSingleThreadExecutor()
    executor = analysis
    val future = ProcessCameraProvider.getInstance(activity)
    future.addListener(
      {
        // The provider can arrive after this scan was cancelled (Cancel, Back, leaving the screen)
        // or replaced by a newer scan; stop() already ran then, so binding now would leave the
        // camera open with no preview and nothing to stop it, and a failure would reject the newer
        // scan (#685 review). Such a late provider is dropped: nothing was bound for this scan.
        if (!gate.isCurrent(token)) return@addListener
        try {
          val camera = future.get()
          provider = camera
          val preview = Preview.Builder().build()
          preview.surfaceProvider = view.surfaceProvider
          val frames =
            ImageAnalysis.Builder().setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST).build()
          frames.setAnalyzer(analysis) { image -> analyze(image, token) }
          camera.unbindAll()
          camera.bindToLifecycle(activity as LifecycleOwner, CameraSelector.DEFAULT_BACK_CAMERA, preview, frames)
        } catch (e: Exception) {
          fail(token, "the camera could not start: ${e.message}")
        }
      },
      ContextCompat.getMainExecutor(activity)
    )
  }

  private fun analyze(image: ImageProxy, token: Long) {
    val text =
      try {
        reader.read(image).firstOrNull { it.format == BarcodeReader.Format.QR_CODE }?.text
      } catch (e: Exception) {
        null
      } finally {
        image.close()
      }
    if (text.isNullOrEmpty()) return
    // Only while this scan is current: a frame left over from a cancelled or replaced scan answers
    // nothing, and above all not the newer scan's request (#685 review).
    val (idle, invoke) = gate.finish(token) ?: return
    activity.runOnUiThread { if (gate.isCurrent(idle)) stop() } // unless a newer scan already started
    invoke.resolve(JSObject().put("content", text))
  }

  /** The scan holding [token] failed (UI thread); a scan already over is left alone. */
  private fun fail(token: Long, message: String) {
    val (idle, invoke) = gate.finish(token) ?: return
    if (gate.isCurrent(idle)) stop()
    invoke.reject(message)
  }

  /** Stop the camera and give the webview its background back (UI thread). */
  private fun stop() {
    provider?.unbindAll()
    provider = null
    executor?.shutdown()
    executor = null
    previewView?.let { (it.parent as? ViewGroup)?.removeView(it) }
    previewView = null
    if (backgroundChanged) {
      if (savedBackground != null) webView.background = savedBackground else webView.setBackgroundColor(Color.WHITE)
      savedBackground = null
      backgroundChanged = false
    }
  }
}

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
import java.util.concurrent.atomic.AtomicReference
import zxingcpp.BarcodeReader

@InvokeArg
class ScanArgs {
  var windowed: Boolean = true
}

/**
 * The Android QR scanner (#685): CameraX frames decoded on the phone by zxing-cpp (Apache-2.0). It
 * replaces tauri-plugin-barcode-scanner on Android, whose decoder, Google ML Kit, reports telemetry
 * through Google Play services; this one has no Google code and sends nothing anywhere.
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
  private val pending = AtomicReference<Invoke?>(null)
  private var previewView: PreviewView? = null
  private var provider: ProcessCameraProvider? = null
  private var executor: ExecutorService? = null
  private var savedBackground: Drawable? = null
  private var backgroundChanged = false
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
    pending.getAndSet(invoke)?.reject("cancelled: a new scan started")
    activity.runOnUiThread { start() }
  }

  @Command
  fun cancel(invoke: Invoke) {
    val previous = pending.getAndSet(null)
    activity.runOnUiThread { stop() }
    previous?.reject("cancelled")
    invoke.resolve()
  }

  private fun start() {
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
        try {
          val camera = future.get()
          provider = camera
          val preview = Preview.Builder().build()
          preview.surfaceProvider = view.surfaceProvider
          val frames =
            ImageAnalysis.Builder().setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST).build()
          frames.setAnalyzer(analysis) { image -> analyze(image) }
          camera.unbindAll()
          camera.bindToLifecycle(activity as LifecycleOwner, CameraSelector.DEFAULT_BACK_CAMERA, preview, frames)
        } catch (e: Exception) {
          fail("the camera could not start: ${e.message}")
        }
      },
      ContextCompat.getMainExecutor(activity)
    )
  }

  private fun analyze(image: ImageProxy) {
    val text =
      try {
        reader.read(image).firstOrNull { it.format == BarcodeReader.Format.QR_CODE }?.text
      } catch (e: Exception) {
        null
      } finally {
        image.close()
      }
    if (text.isNullOrEmpty()) return
    val invoke = pending.getAndSet(null) ?: return
    activity.runOnUiThread { stop() }
    invoke.resolve(JSObject().put("content", text))
  }

  private fun fail(message: String) {
    val invoke = pending.getAndSet(null)
    stop()
    invoke?.reject(message)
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

package dev.veyltrace.console

import android.app.Activity
import android.content.Intent
import androidx.core.content.ContextCompat
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin

@InvokeArg
class WatchArgs {
  var host: String = ""
}

/**
 * Starts and stops [WatchService] for the Rust alert watcher (src/mobile.rs, #685). Called only from
 * Rust (`run_mobile_plugin`); the console has no permission for it.
 */
@TauriPlugin
class WatchPlugin(private val activity: Activity) : Plugin(activity) {
  @Command
  fun start(invoke: Invoke) {
    val args = invoke.parseArgs(WatchArgs::class.java)
    val intent = Intent(activity, WatchService::class.java).putExtra(WatchService.EXTRA_HOST, args.host)
    ContextCompat.startForegroundService(activity, intent)
    invoke.resolve(JSObject())
  }

  @Command
  fun stop(invoke: Invoke) {
    activity.stopService(Intent(activity, WatchService::class.java))
    invoke.resolve(JSObject())
  }
}

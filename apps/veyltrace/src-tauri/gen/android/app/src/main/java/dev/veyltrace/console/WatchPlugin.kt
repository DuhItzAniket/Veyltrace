package dev.veyltrace.console

import android.Manifest
import android.app.Activity
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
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

@InvokeArg
class NotifyArgs {
  /** From the event's key in Rust (`notification_id`), so it is stable across processes. */
  var id: Int = 0
  var title: String = ""
  var body: String = ""
}

/**
 * Starts and stops [WatchService] for the Rust alert watcher (src/mobile.rs, #685), and posts its
 * alert and verdict notifications. Called only from Rust (`run_mobile_plugin`); the console has no
 * permission for it.
 *
 * Notifications are posted here rather than through tauri-plugin-notification because that plugin
 * (2.8.1) cannot set a lock-screen public version: the text names services and root causes, so on
 * a locked screen the phone shows only "Veyltrace alert" (review of #685). The POST_NOTIFICATIONS
 * permission is still asked through that plugin.
 */
@TauriPlugin
class WatchPlugin(private val activity: Activity) : Plugin(activity) {
  companion object {
    private const val ALERT_CHANNEL = "veyltrace-alerts"
    private const val PUBLIC_TITLE = "Veyltrace alert"

    /** Alert ids are at least this; the foreground service's own id (7317) is below it. */
    private const val MIN_ALERT_ID = 10_000

    @Volatile private var channelReady = false
  }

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

  @Command
  fun notify(invoke: Invoke) {
    val args = invoke.parseArgs(NotifyArgs::class.java)
    val context = activity.applicationContext
    if (
      Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
        ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) !=
          PackageManager.PERMISSION_GRANTED
    ) {
      invoke.reject("notifications are not allowed")
      return
    }
    val manager = context.getSystemService(NotificationManager::class.java)
    ensureChannel(context, manager)
    val open = context.packageManager.getLaunchIntentForPackage(context.packageName)?.let {
      PendingIntent.getActivity(context, 0, it, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }
    // What a locked screen shows: the title only, no services, signal or root cause.
    val lockScreen = NotificationCompat.Builder(context, ALERT_CHANNEL)
      .setSmallIcon(context.applicationInfo.icon)
      .setContentTitle(PUBLIC_TITLE)
      .setContentIntent(open)
      .setAutoCancel(true)
      .build()
    val notification = NotificationCompat.Builder(context, ALERT_CHANNEL)
      .setSmallIcon(context.applicationInfo.icon)
      .setContentTitle(args.title)
      .setContentText(args.body)
      .setStyle(NotificationCompat.BigTextStyle().bigText(args.body))
      .setPriority(NotificationCompat.PRIORITY_DEFAULT)
      .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
      .setPublicVersion(lockScreen)
      .setContentIntent(open)
      .setAutoCancel(true)
      .build()
    // The id comes from the alert's or run's key, so a repeat replaces its own notification and a
    // restarted process never reuses an id of an older unread alert (#685 review).
    manager.notify(maxOf(args.id, MIN_ALERT_ID), notification)
    invoke.resolve(JSObject())
  }

  /** The alert channel, created once per process (Android keeps it, and the person's settings). */
  private fun ensureChannel(context: Context, manager: NotificationManager) {
    if (channelReady || Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
      return
    }
    if (manager.getNotificationChannel(ALERT_CHANNEL) == null) {
      val channel = NotificationChannel(ALERT_CHANNEL, "Alerts and diagnoses", NotificationManager.IMPORTANCE_DEFAULT)
      channel.description = "Veyltrace alerts and finished diagnoses from your paired server"
      channel.lockscreenVisibility = android.app.Notification.VISIBILITY_PRIVATE
      manager.createNotificationChannel(channel)
    }
    channelReady = true
  }
}

package dev.veyltrace.console

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat

/**
 * "Keep watching with the screen off" (#685). Android freezes an app soon after it leaves the
 * screen, which would stop the Rust alert watcher; a foreground service keeps the app's process,
 * and so its one open connection to the paired gateway, alive. It does no work itself and holds no
 * data: it only shows the permanent, silent notification Android requires while it runs.
 * START_NOT_STICKY: if Android ends the process anyway, it stays ended until the person opens the
 * app again (the watcher then resumes from its saved setting).
 */
class WatchService : Service() {
  companion object {
    const val EXTRA_HOST = "host"
    private const val CHANNEL = "veyltrace-watch"
    private const val NOTIFICATION_ID = 7317
  }

  override fun onBind(intent: Intent?): IBinder? = null

  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    val host = intent?.getStringExtra(EXTRA_HOST)?.takeIf { it.isNotBlank() } ?: "your Veyltrace server"
    val manager = getSystemService(NotificationManager::class.java)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
      val channel = NotificationChannel(CHANNEL, "Watching for alerts", NotificationManager.IMPORTANCE_MIN)
      channel.description = "Shown while Veyltrace keeps a connection open for alerts"
      channel.setShowBadge(false)
      manager.createNotificationChannel(channel)
    }
    val open = packageManager.getLaunchIntentForPackage(packageName)?.let {
      PendingIntent.getActivity(this, 0, it, PendingIntent.FLAG_IMMUTABLE)
    }
    val notification = NotificationCompat.Builder(this, CHANNEL)
      .setSmallIcon(applicationInfo.icon)
      .setContentTitle("Watching for Veyltrace alerts")
      .setContentText(host)
      .setOngoing(true)
      .setSilent(true)
      .setPriority(NotificationCompat.PRIORITY_MIN)
      .setContentIntent(open)
      .build()
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
      startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
    } else {
      startForeground(NOTIFICATION_ID, notification)
    }
    return START_NOT_STICKY
  }
}

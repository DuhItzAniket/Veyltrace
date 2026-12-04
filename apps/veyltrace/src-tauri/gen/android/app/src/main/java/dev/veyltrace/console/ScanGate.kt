package dev.veyltrace.console

/**
 * Which scan is current, and whose request a result or an error answers, for ScannerPlugin (#685
 * review). CameraX hands over its camera provider and decoded frames asynchronously, so a scan can
 * be cancelled or replaced by a newer one while that work is in flight. Every decision about it is
 * made here, under one lock, so the plugin only asks:
 * - [begin] makes a new request current and returns its token and the request it replaced;
 * - [cancel] leaves no scan current and returns the request to reject;
 * - [finish] hands the request to a result or an error only while that scan's token is current,
 *   so a frame or a failure from a cancelled or replaced scan never answers (or ends) a newer one;
 * - [isCurrent] says whether late work (binding the camera, tearing the preview down) still
 *   belongs to the scan that started it, so a cancelled scan never opens the camera.
 *
 * Generic over the request type and free of Android types, so the instrumented ScanGateTest drives
 * these exact decisions without a camera.
 */
class ScanGate<T : Any> {
  private var token = 0L
  private var request: T? = null

  /** A new scan for [request]: it becomes current. Returns its token and the request it replaced. */
  @Synchronized
  fun begin(request: T): Pair<Long, T?> {
    val replaced = this.request
    this.request = request
    token += 1
    return token to replaced
  }

  /** Cancel: no scan is current. Returns the idle token (see [isCurrent]) and the request to reject. */
  @Synchronized
  fun cancel(): Pair<Long, T?> {
    val cancelled = request
    request = null
    token += 1
    return token to cancelled
  }

  /**
   * The scan holding [scan] ends with a result or an error: returns the idle token and the request
   * to answer, or null when that scan was cancelled or replaced meanwhile (then nothing is answered).
   */
  @Synchronized
  fun finish(scan: Long): Pair<Long, T>? {
    if (scan != token) return null
    val answered = request ?: return null
    request = null
    token += 1
    return token to answered
  }

  /** Whether [token] (a scan's, or an idle one from [cancel] or [finish]) is still the latest. */
  @Synchronized fun isCurrent(token: Long): Boolean = token == this.token
}

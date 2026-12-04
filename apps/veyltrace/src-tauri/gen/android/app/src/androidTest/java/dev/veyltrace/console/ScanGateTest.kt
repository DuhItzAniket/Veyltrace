package dev.veyltrace.console

import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * The scanner's races (#685 review), driven through [ScanGate], which makes every decision
 * ScannerPlugin acts on: CameraX's provider and decoded frames arrive asynchronously, so a scan
 * cancelled or replaced meanwhile must never bind the camera, and its late frame or error must never
 * answer (or end) a newer scan. Requests are strings here; in the plugin they are Tauri invokes. The
 * plugin's own calls into the gate were checked on the phone (Cancel tapped before CameraX was ready,
 * no camera client left open).
 */
@RunWith(AndroidJUnit4::class)
class ScanGateTest {
  @Test
  fun aRunningScanIsCurrentAndItsResultAnswersIt() {
    val gate = ScanGate<String>()
    val (scan, replaced) = gate.begin("A")
    assertNull(replaced)
    assertTrue(gate.isCurrent(scan)) // the provider listener binds
    val (idle, answered) = gate.finish(scan)!!
    assertEquals("A", answered)
    assertTrue(gate.isCurrent(idle)) // nothing newer: the preview is torn down
    assertFalse(gate.isCurrent(scan))
  }

  @Test
  fun cancelBeforeTheProviderArrivesNeverBindsOrAnswers() {
    val gate = ScanGate<String>()
    val (scan, _) = gate.begin("A")
    val (_, cancelled) = gate.cancel() // Cancel, Back or leaving the screen, before CameraX is ready
    assertEquals("A", cancelled)
    assertFalse(gate.isCurrent(scan)) // the late provider is dropped: nothing binds
    assertNull(gate.finish(scan)) // a late error rejects nothing
  }

  @Test
  fun aReplacedScansLateFrameDoesNotAnswerTheNewScan() {
    // Scan A is decoding when scan B's invoke arrives: A's frame must not resolve B, and B's camera
    // must stay bound (the ordering the review's checker found).
    val gate = ScanGate<String>()
    val (a, _) = gate.begin("A")
    val (b, replaced) = gate.begin("B")
    assertEquals("A", replaced) // rejected as replaced
    assertNull(gate.finish(a)) // A's late frame answers nothing
    assertFalse(gate.isCurrent(a))
    assertTrue(gate.isCurrent(b)) // B's provider still binds
    assertEquals("B", gate.finish(b)!!.second)
  }

  @Test
  fun aResultThenANewScanKeepsTheNewCamera() {
    // A's result posts its teardown to the UI thread; if B starts first, that teardown is skipped.
    val gate = ScanGate<String>()
    val (a, _) = gate.begin("A")
    val (idle, _) = gate.finish(a)!!
    val (b, replaced) = gate.begin("B")
    assertNull(replaced) // A was already answered
    assertFalse(gate.isCurrent(idle)) // A's posted teardown does nothing
    assertTrue(gate.isCurrent(b))
  }

  @Test
  fun aCancelAfterAResultAnswersNothingTwice() {
    val gate = ScanGate<String>()
    val (a, _) = gate.begin("A")
    gate.finish(a)
    val (_, cancelled) = gate.cancel()
    assertNull(cancelled)
    assertNull(gate.finish(a))
  }

  @Test
  fun tokensAreNeverReused() {
    val gate = ScanGate<String>()
    val seen = HashSet<Long>()
    repeat(500) {
      val (scan, _) = gate.begin("r$it")
      assertTrue(seen.add(scan))
      val (idle, _) = gate.cancel()
      assertTrue(seen.add(idle))
    }
  }
}

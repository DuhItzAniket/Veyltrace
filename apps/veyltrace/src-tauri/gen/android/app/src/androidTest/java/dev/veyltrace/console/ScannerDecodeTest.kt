package dev.veyltrace.console

import android.graphics.Bitmap
import android.graphics.Color
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.google.zxing.BarcodeFormat
import com.google.zxing.EncodeHintType
import com.google.zxing.qrcode.QRCodeWriter
import com.google.zxing.qrcode.decoder.ErrorCorrectionLevel
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import zxingcpp.BarcodeReader

/**
 * The scanner's decoder on a real device (#685): a veyltrace_pair:2 payload, drawn as a QR code the
 * way the gateway draws it (error correction M, a quiet zone), decoded by the same zxing-cpp reader
 * and options ScannerPlugin uses. Java ZXing (test-only) draws the code; it is not in the APK.
 */
@RunWith(AndroidJUnit4::class)
class ScannerDecodeTest {
  private val payload =
    """{"code":"ABCDE-FGHJK","fp":"${"ab".repeat(32)}","url":"https://192.168.1.5:8443","veyltrace_pair":2}"""

  private fun qrBitmap(text: String, scale: Int): Bitmap {
    val hints = mapOf(EncodeHintType.ERROR_CORRECTION to ErrorCorrectionLevel.M, EncodeHintType.MARGIN to 4)
    val matrix = QRCodeWriter().encode(text, BarcodeFormat.QR_CODE, 0, 0, hints)
    val bitmap = Bitmap.createBitmap(matrix.width * scale, matrix.height * scale, Bitmap.Config.ARGB_8888)
    for (y in 0 until bitmap.height) {
      for (x in 0 until bitmap.width) {
        bitmap.setPixel(x, y, if (matrix.get(x / scale, y / scale)) Color.BLACK else Color.WHITE)
      }
    }
    return bitmap
  }

  private fun reader() =
    BarcodeReader(
      BarcodeReader.Options().apply {
        formats = setOf(BarcodeReader.Format.QR_CODE)
        tryHarder = true
        tryRotate = true
      }
    )

  @Test
  fun decodesAPairingPayload() {
    val results = reader().read(qrBitmap(payload, 6))
    assertEquals(1, results.size)
    assertEquals(BarcodeReader.Format.QR_CODE, results[0].format)
    assertEquals(payload, results[0].text)
  }

  @Test
  fun decodesARotatedSmallCode() {
    val src = qrBitmap(payload, 3)
    val turned = Bitmap.createBitmap(src.height, src.width, Bitmap.Config.ARGB_8888)
    for (y in 0 until src.height) for (x in 0 until src.width) turned.setPixel(src.height - 1 - y, x, src.getPixel(x, y))
    assertEquals(payload, reader().read(turned).single().text)
  }
}

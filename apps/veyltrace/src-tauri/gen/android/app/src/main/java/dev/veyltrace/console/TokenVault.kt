package dev.veyltrace.console

import java.io.IOException
import java.security.InvalidAlgorithmParameterException
import java.security.InvalidKeyException
import java.security.UnrecoverableKeyException
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** The vault's key: the Android Keystore's in the app ([VaultPlugin]), a plain key in the JVM tests. */
interface VaultKeys {
  /** The AES-256 key, generated on first use. */
  fun key(): SecretKey

  /** Delete the key, so the next [key] generates a new one. */
  fun delete()
}

/** Where the sealed token is kept: the app's private SharedPreferences in the app, a map in the tests. */
interface VaultStore {
  /** The IV and the ciphertext, or null when nothing is kept; throws when what is kept is damaged. */
  fun read(): Sealed?

  /** Keep [sealed] in place of what was there; false when it could not be written. */
  fun write(sealed: Sealed): Boolean

  /** Remove what is kept. */
  fun clear()
}

/** One sealed token: the GCM IV and the ciphertext with its 128-bit tag. */
class Sealed(val iv: ByteArray, val ciphertext: ByteArray)

/**
 * The phone's device token, sealed with AES-256-GCM (#685 Phase 3, decision 2; audit AND-16). Only
 * the ciphertext is stored; the key stays in [VaultKeys]. Free of Android types, so the JVM unit test
 * drives exactly this code with a software key, and the instrumented test with the Android Keystore.
 *
 * A token that cannot be opened (the Keystore lost or invalidated the key, which some phones do after
 * the lock screen changes, or the stored bytes are damaged) is not an error for the person: the vault
 * forgets the key and the ciphertext and answers "no token", so the app asks to pair again. The token
 * never appears in an exception message or a log line.
 */
class TokenVault(private val keys: VaultKeys, private val store: VaultStore) {
  companion object {
    private const val TRANSFORMATION = "AES/GCM/NoPadding"
    private const val TAG_BITS = 128

    /** Binds the ciphertext to its use, so bytes sealed for anything else never open as a token. */
    private val AAD = "veyltrace-device-token-v1".toByteArray(Charsets.UTF_8)
  }

  /** The kept token, or null when there is none or it can no longer be opened (then it is forgotten). */
  @Synchronized
  fun load(): String? {
    return try {
      val sealed = store.read() ?: return null
      val cipher = Cipher.getInstance(TRANSFORMATION)
      cipher.init(Cipher.DECRYPT_MODE, keys.key(), GCMParameterSpec(TAG_BITS, sealed.iv))
      cipher.updateAAD(AAD)
      String(cipher.doFinal(sealed.ciphertext), Charsets.UTF_8)
    } catch (e: Exception) {
      if (!isPermanent(e)) throw e // a busy Keystore: keep the token, try again at the next start
      forget()
      null
    }
  }

  /**
   * True when the kept token can never be opened again: the tag does not match (another key, damaged
   * bytes), the key is invalidated or unrecoverable (KeyPermanentlyInvalidatedException is an
   * InvalidKeyException), or the stored IV or Base64 is damaged. A KeyStoreException or a
   * ProviderException (the Keystore daemon busy or restarting) is not: forgetting then would make
   * the person pair again for a passing error (#685 Phase 3 review).
   */
  private fun isPermanent(e: Exception): Boolean =
    e is AEADBadTagException ||
      e is InvalidKeyException ||
      e is UnrecoverableKeyException ||
      e is InvalidAlgorithmParameterException ||
      e is IllegalArgumentException

  /**
   * Seal and keep [token] in place of any earlier one. An invalidated key cannot seal either: the vault
   * then starts again once with a new key. If that fails too, nothing is kept (never an older token).
   */
  @Synchronized
  fun save(token: String) {
    try {
      keep(seal(token))
    } catch (e: Exception) {
      try {
        keys.delete()
        keep(seal(token))
      } catch (again: Exception) {
        forget()
        throw again
      }
    }
  }

  private fun keep(sealed: Sealed) {
    if (!store.write(sealed)) throw IOException("the vault could not be written")
  }

  /** Forget the token and the key. */
  @Synchronized
  fun clear() {
    forget()
  }

  private fun seal(token: String): Sealed {
    val cipher = Cipher.getInstance(TRANSFORMATION)
    // No IV given: the provider makes a fresh random one (the Keystore insists on it).
    cipher.init(Cipher.ENCRYPT_MODE, keys.key())
    cipher.updateAAD(AAD)
    val ciphertext = cipher.doFinal(token.toByteArray(Charsets.UTF_8))
    return Sealed(cipher.iv, ciphertext)
  }

  private fun forget() {
    store.clear()
    try {
      keys.delete()
    } catch (e: Exception) {
      // A key that cannot be deleted is replaced the next time a token is saved.
    }
  }
}

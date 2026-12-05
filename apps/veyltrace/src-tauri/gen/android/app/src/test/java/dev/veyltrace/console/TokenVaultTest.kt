package dev.veyltrace.console

import java.security.InvalidKeyException
import java.security.ProviderException
import java.io.IOException
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test

/**
 * [TokenVault]'s sealing and its failure paths on the JVM (#685 Phase 3, audit AND-16), with a
 * software AES-256 key in place of the Android Keystore's and a map in place of SharedPreferences. The
 * instrumented TokenVaultKeystoreTest runs the same class against the real Keystore on a phone.
 */
class TokenVaultTest {
  private class Keys : VaultKeys {
    var current: SecretKey? = null
    var deletes = 0
    /** Set to make every use of the key fail, as an invalidated Keystore key does. */
    var invalidated = false
    /** Set to make the next uses fail as a busy Keystore daemon does (a passing error). */
    var busy = false

    override fun key(): SecretKey {
      if (invalidated) throw InvalidKeyException("Key permanently invalidated")
      if (busy) throw ProviderException("Keystore busy")
      return current ?: KeyGenerator.getInstance("AES").apply { init(256) }.generateKey().also { current = it }
    }

    override fun delete() {
      deletes += 1
      current = null
      invalidated = false // a new key works again
    }
  }

  private class Store : VaultStore {
    var kept: Sealed? = null
    var writable = true

    override fun read(): Sealed? = kept

    override fun write(sealed: Sealed): Boolean {
      if (!writable) return false
      kept = sealed
      return true
    }

    override fun clear() {
      kept = null
    }
  }

  private val token = "dev_7Qe-9vXz0bL2kN4mP6rS8tU1wY3aC5eG7iK9oQ1sU3w"

  @Test
  fun aSavedTokenLoadsBackAndIsNotStoredInTheClear() {
    val keys = Keys()
    val store = Store()
    val vault = TokenVault(keys, store)
    assertNull(vault.load()) // nothing kept yet
    vault.save(token)
    val sealed = store.kept!!
    assertEquals(12, sealed.iv.size) // GCM's 96-bit IV
    assertEquals(token.length + 16, sealed.ciphertext.size) // plus the 128-bit tag
    assertFalse(String(sealed.ciphertext, Charsets.ISO_8859_1).contains(token))
    assertEquals(token, vault.load())
    assertEquals(token, TokenVault(keys, store).load()) // a new process, the same key
  }

  @Test
  fun everySaveUsesAFreshIv() {
    val store = Store()
    val vault = TokenVault(Keys(), store)
    vault.save(token)
    val first = store.kept!!
    vault.save(token)
    val second = store.kept!!
    assertFalse(first.iv.contentEquals(second.iv))
    assertFalse(first.ciphertext.contentEquals(second.ciphertext))
    assertEquals(token, vault.load())
  }

  @Test
  fun anInvalidatedKeyForgetsTheTokenSoTheAppPairsAgain() {
    val keys = Keys()
    val store = Store()
    val vault = TokenVault(keys, store)
    vault.save(token)
    keys.invalidated = true // e.g. the lock screen changed on a phone that invalidates keys then
    assertNull(vault.load())
    assertNull(store.kept)
    assertEquals(1, keys.deletes)
    assertNull(vault.load()) // and stays gone
    vault.save("new-token") // pairing again works with a new key
    assertEquals("new-token", vault.load())
  }

  @Test
  fun aPassingKeystoreErrorKeepsTheToken() {
    val keys = Keys()
    val store = Store()
    val vault = TokenVault(keys, store)
    vault.save(token)
    keys.busy = true // keystore2 busy or restarting: not a reason to make the person pair again
    assertThrows(ProviderException::class.java) { vault.load() }
    assertEquals(0, keys.deletes)
    keys.busy = false
    assertEquals(token, vault.load()) // the next start opens it
  }

  @Test
  fun aLostKeyOrDamagedBytesForgetTheToken() {
    val keys = Keys()
    val store = Store()
    val vault = TokenVault(keys, store)
    vault.save(token)
    keys.current = null // the Keystore entry is gone: a new key cannot open the old bytes
    assertNull(vault.load())
    assertNull(store.kept)

    vault.save(token)
    val sealed = store.kept!!
    val flipped = sealed.ciphertext.copyOf().also { it[0] = (it[0].toInt() xor 1).toByte() }
    store.kept = Sealed(sealed.iv, flipped)
    assertNull(vault.load()) // the GCM tag does not match
    assertNull(store.kept)
  }

  @Test
  fun bytesSealedForAnotherUseNeverOpenAsAToken() {
    val keys = Keys()
    val store = Store()
    val vault = TokenVault(keys, store)
    vault.save(token)
    val sealed = store.kept!!
    // The same key and IV without the vault's associated data: GCM refuses it.
    val cipher = Cipher.getInstance("AES/GCM/NoPadding")
    cipher.init(Cipher.DECRYPT_MODE, keys.current, GCMParameterSpec(128, sealed.iv))
    assertThrows(AEADBadTagException::class.java) { cipher.doFinal(sealed.ciphertext) }
  }

  @Test
  fun saveWithAnInvalidatedKeyStartsAgainWithANewKey() {
    val keys = Keys()
    val store = Store()
    val vault = TokenVault(keys, store)
    vault.save("old")
    keys.invalidated = true
    vault.save(token)
    assertEquals(1, keys.deletes)
    assertEquals(token, vault.load())
  }

  @Test
  fun aSaveThatCannotBeWrittenKeepsNoOlderToken() {
    val keys = Keys()
    val store = Store()
    val vault = TokenVault(keys, store)
    vault.save("old")
    store.writable = false
    assertThrows(IOException::class.java) { vault.save(token) }
    assertNull(store.kept) // never the older token in place of the new one
    store.writable = true
    assertNull(vault.load())
  }

  @Test
  fun clearForgetsTheTokenAndTheKey() {
    val keys = Keys()
    val store = Store()
    val vault = TokenVault(keys, store)
    vault.save(token)
    vault.clear()
    assertNull(store.kept)
    assertNull(keys.current)
    assertNull(vault.load())
  }

  @Test
  fun anyTextRoundTrips() {
    val vault = TokenVault(Keys(), Store())
    for (text in listOf("a", "ß-✓-日本", "x".repeat(4096))) {
      vault.save(text)
      assertEquals(text, vault.load())
    }
  }
}

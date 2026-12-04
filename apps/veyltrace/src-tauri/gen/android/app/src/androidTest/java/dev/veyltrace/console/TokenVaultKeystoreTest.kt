package dev.veyltrace.console

import android.content.Context
import android.security.keystore.KeyInfo
import android.security.keystore.KeyProperties
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.security.KeyStore
import javax.crypto.SecretKey
import javax.crypto.SecretKeyFactory
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

/**
 * The vault against the phone's real Android Keystore and SharedPreferences (#685 Phase 3, audit
 * AND-16): the token round-trips, only ciphertext reaches the preferences file, the key is not
 * exportable and needs no user authentication, and a token whose key is gone loads as null and is
 * forgotten. Uses its own alias and preferences file, never the app's.
 */
@RunWith(AndroidJUnit4::class)
class TokenVaultKeystoreTest {
  private val alias = "veyltrace-vault-test"
  private val prefsName = "veyltrace-vault-test"
  private val token = "dev_7Qe-9vXz0bL2kN4mP6rS8tU1wY3aC5eG7iK9oQ1sU3w"
  private lateinit var context: Context

  private fun vault() = TokenVault(KeystoreKeys(alias), PrefsStore(context, prefsName))

  private fun keyStore(): KeyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

  @Before
  fun setUp() {
    context = InstrumentationRegistry.getInstrumentation().targetContext
    vault().clear()
  }

  @After
  fun tearDown() {
    vault().clear()
    context.deleteSharedPreferences(prefsName)
  }

  @Test
  fun aTokenRoundTripsAndOnlyCiphertextIsStored() {
    vault().save(token)
    assertEquals(token, vault().load())
    val raw = context.getSharedPreferences(prefsName, Context.MODE_PRIVATE).all.values.joinToString("|")
    assertFalse(raw.contains(token))
    assertEquals(setOf("iv", "ciphertext"), context.getSharedPreferences(prefsName, Context.MODE_PRIVATE).all.keys)
  }

  @Test
  fun theKeyStaysInTheKeystoreAndNeedsNoPrompt() {
    vault().save(token)
    val key = keyStore().getKey(alias, null) as SecretKey
    assertNull(key.encoded) // the key material cannot be read out
    val info = SecretKeyFactory.getInstance(key.algorithm, "AndroidKeyStore").getKeySpec(key, KeyInfo::class.java) as KeyInfo
    assertEquals(256, info.keySize)
    assertFalse(info.isUserAuthenticationRequired)
    assertEquals(KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT, info.purposes)
  }

  @Test
  fun aTokenWhoseKeyIsGoneLoadsAsNullAndIsForgotten() {
    vault().save(token)
    keyStore().deleteEntry(alias) // as after a lock-screen change that invalidates keys
    assertNull(vault().load())
    assertTrue(context.getSharedPreferences(prefsName, Context.MODE_PRIVATE).all.isEmpty())
    vault().save("again")
    assertEquals("again", vault().load())
  }

  @Test
  fun clearRemovesTheKeyAndTheCiphertext() {
    vault().save(token)
    vault().clear()
    assertFalse(keyStore().containsAlias(alias))
    assertNull(vault().load())
  }
}

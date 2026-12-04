package dev.veyltrace.console

import android.app.Activity
import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import java.security.KeyStore
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import org.json.JSONObject

@InvokeArg
class VaultSaveArgs {
  var token: String = ""
}

/**
 * The phone's device token, kept out of the webview's storage (#685 Phase 3, decision 2; audit
 * AND-16). The console calls `load` once at start (`console/src/vault.ts`), then `save` and `clear`
 * whenever its connection changes; `capabilities/android.json` allows exactly these three commands,
 * and the plugin has no Rust side (src/mobile.rs registers it, build.rs names its commands).
 *
 * - `load` -> `{token: string | null}`: null when nothing is kept, or when the token can no longer be
 *   opened (the Keystore invalidated or lost the key): it is then forgotten, and the app asks to pair.
 * - `save {token}`: seal and keep it ("" clears). `clear`: forget the token and the key.
 *
 * The key is AES-256-GCM, generated inside the Android Keystore under [KEY_ALIAS] and never
 * exportable: the app can ask the Keystore to encrypt and decrypt with it, but no one can read it out,
 * not even the app, and it is never in a backup or a device-to-device transfer. Only the IV and the
 * ciphertext go to the app's private SharedPreferences ([PREFS], MODE_PRIVATE). The key needs no user
 * authentication (no fingerprint or PIN prompt per use): the app reads the token at every start and
 * must work without a prompt; the trade-off is that someone who can run code as the app on an unlocked
 * phone (root, a debugger on a debuggable build) can still have the token decrypted. It is never
 * logged, and an error never contains it.
 */
@TauriPlugin
class VaultPlugin(private val activity: Activity) : Plugin(activity) {
  companion object {
    const val KEY_ALIAS = "veyltrace-vault"
    const val PREFS = "veyltrace-vault"
  }

  private val vault by lazy { TokenVault(KeystoreKeys(KEY_ALIAS), PrefsStore(activity.applicationContext, PREFS)) }

  @Command
  fun load(invoke: Invoke) {
    try {
      val token: Any = vault.load() ?: JSONObject.NULL
      invoke.resolve(JSObject().put("token", token))
    } catch (e: Exception) {
      // A passing Keystore error: the token stays sealed; the console treats this start as unpaired.
      invoke.reject("the token could not be opened on this phone (${e.javaClass.simpleName})")
    }
  }

  @Command
  fun save(invoke: Invoke) {
    val args = invoke.parseArgs(VaultSaveArgs::class.java)
    try {
      if (args.token.isEmpty()) vault.clear() else vault.save(args.token)
      invoke.resolve(JSObject())
    } catch (e: Exception) {
      invoke.reject("the token could not be kept on this phone (${e.javaClass.simpleName})")
    }
  }

  @Command
  fun clear(invoke: Invoke) {
    vault.clear()
    invoke.resolve(JSObject())
  }
}

/** An AES-256-GCM key in the Android Keystore: generated there, used there, never exportable. */
class KeystoreKeys(private val alias: String) : VaultKeys {
  companion object {
    private const val PROVIDER = "AndroidKeyStore"
  }

  private fun keyStore(): KeyStore = KeyStore.getInstance(PROVIDER).apply { load(null) }

  override fun key(): SecretKey {
    (keyStore().getKey(alias, null) as? SecretKey)?.let {
      return it
    }
    val spec =
      KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
        .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
        .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
        .setKeySize(256)
        .setRandomizedEncryptionRequired(true)
        // No prompt per use: see VaultPlugin for the trade-off.
        .setUserAuthenticationRequired(false)
        .build()
    val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER)
    generator.init(spec)
    return generator.generateKey()
  }

  override fun delete() {
    val store = keyStore()
    if (store.containsAlias(alias)) store.deleteEntry(alias)
  }
}

/** The sealed token in the app's private SharedPreferences, as Base64 text. */
class PrefsStore(context: Context, name: String) : VaultStore {
  companion object {
    private const val IV = "iv"
    private const val CIPHERTEXT = "ciphertext"
  }

  private val prefs = context.getSharedPreferences(name, Context.MODE_PRIVATE)

  override fun read(): Sealed? {
    val iv = prefs.getString(IV, null) ?: return null
    val ciphertext = prefs.getString(CIPHERTEXT, null) ?: return null
    return Sealed(Base64.decode(iv, Base64.NO_WRAP), Base64.decode(ciphertext, Base64.NO_WRAP))
  }

  override fun write(sealed: Sealed): Boolean =
    prefs
      .edit()
      .putString(IV, Base64.encodeToString(sealed.iv, Base64.NO_WRAP))
      .putString(CIPHERTEXT, Base64.encodeToString(sealed.ciphertext, Base64.NO_WRAP))
      .commit()

  override fun clear() {
    prefs.edit().clear().commit()
  }
}

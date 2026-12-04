# Connect phones and other devices

> For anyone who wants to check Veyltrace from a phone, or run it on a server. Applies to v1.1.0, from a checkout, the desktop app or Docker. Checked against the gateway code on 4 Dec 2026 and the console and desktop app on 5 Dec 2026 (#685). The rules behind this page are in [SECURITY.md](../../SECURITY.md) and the [threat model](../security/threat-model.md).

Veyltrace runs on one computer: the **gateway**. Other devices, such as your phone, connect to it. Each device gets its own key (a *token*) when you pair it, and you can take that key away from one device without touching the others.

Three things are always true:
- Nothing is reachable from other devices until you turn it on.
- Other devices always connect over HTTPS. Plain HTTP works only on the computer itself.
- A device gets its token by using a **pairing code** once. The code works for 5 minutes. The token itself is never shown on a screen.

## 1. Which setup do you need?

| Setup | Use it when | What listens |
|---|---|---|
| **A. PC only** (the default) | you use Veyltrace on one computer | the computer only (`127.0.0.1`) |
| **B. PC plus phone** | you want to watch runs and get alerts on your phone, at home or through Tailscale | the computer for itself, plus an HTTPS port for your phone |
| **C. Server with Docker** | Veyltrace runs on a server, and you open it from other devices | one HTTPS port |

## 2. Setup A: PC only

There is nothing to do. The desktop app, or `uv run python -m veyltrace_gateway` from a checkout, listens only on `127.0.0.1`. No other device can reach it, and no token is needed on this computer.

Every program on this computer can still use it. If other people or programs you don't trust use this computer, turn the token on there too with `api.auth_required: true` in `config/gateway.yaml` ([SECURITY.md](../../SECURITY.md#loopback-by-default)).

## 3. Setup B: PC plus phone

Your computer keeps using Veyltrace as before. A second, HTTPS-only port opens for your phone. The first time, the gateway makes its own certificate. Your phone learns that certificate from the QR code and accepts no other, so no one on the network can pretend to be your computer.

### 3.1 With the desktop app

1. Put the computer and the phone on the same Wi-Fi, or on the same Tailscale network ([§5](#5-tailscale-reach-your-computer-from-anywhere)).
2. In the desktop app, choose **Engine > Listen on the local network**. The engine restarts.
3. On Windows, a Windows Firewall window may ask about Python. Allow it on **Private networks** ([§8](#8-windows-firewall)).
4. Choose **Engine > Pair a phone…**. The **Devices** page opens with a fresh code: a QR code, a code such as `ABCDE-FGHJK`, the address and the certificate's fingerprint. Later codes come from **Make a pairing code** under **Pair a device** on that page.
5. Pair the phone ([§4](#4-pair-a-device)) within 5 minutes.

Steps 2 and 4 can be one: if the network is still off, **Engine > Pair a phone…** first asks "Let phones reach this computer?", and **Listen on the network and pair** turns it on and then shows the code. The setup guide's **PC plus phone** choice (it opens on the first start; Settings > First-run guide opens it again) leads to the same place.

### 3.2 From a checkout

1. Start the gateway with the HTTPS port for other devices (8443 here; any free port works):

   ```sh
   uv run python -m veyltrace_gateway --allow-lan --lan-port 8443
   ```

   It prints the address devices use and the certificate's fingerprint, for example:
   `devices connect to https://192.168.1.20:8443; certificate SHA-256: AB12 CD34 …`
2. In a second terminal, make a pairing code:

   ```sh
   uv run python -m veyltrace_gateway pair --lan-port 8443
   ```

   It prints the code, the address, the certificate's fingerprint and a QR code.
3. Pair the phone ([§4](#4-pair-a-device)) within 5 minutes.

To keep the port without typing it each time, set `lan_port: 8443` under `api:` in `config/gateway.yaml`. You still start the gateway with `--allow-lan`.

## 4. Pair a device

### 4.1 Scan the QR code (best)

1. Open the Veyltrace app on the phone and open its **Connection** page: on the first start, the setup guide's **Scan or type a pairing code** button opens it; later, **Settings > Connection**. Tap **Scan QR code**. The app asks for the camera only now.
2. Point it at the QR code on the computer.
3. The phone is paired. It is listed in **Devices** on the computer under its name ([§4.4](#44-the-name-a-device-pairs-under)).

The QR code holds the code, the address and the certificate's fingerprint. It never holds the token. A photo of it is useless once the code is used or 5 minutes have passed.

### 4.2 Type the address and the code

Use this if the camera does not work.

1. On the phone's **Connection** page, under **Or type it in**, type the address (for example `https://192.168.1.20:8443`) and the code. Dashes, spaces and upper or lower case do not matter.
2. The phone shows the certificate's fingerprint in groups of 4 characters.
3. Compare it, group by group, with the fingerprint on the computer. You find it:
   - beside the code on the **Devices** page, or in the `pair` output (`Certificate:`);
   - in the gateway's start-up line (`certificate SHA-256:`);
4. Confirm only if every group matches. If any group differs, cancel: something on the network may be pretending to be your computer.

### 4.3 If pairing fails

- **"Wrong, expired or already used"** (`401 pairing_refused`): make a new code. A code works once, for 5 minutes.
- If you just made the code and it still fails, someone else may have used it first. Open **Devices**, revoke any device you don't recognise, and pair again.
- After 20 wrong codes, the gateway cancels every waiting code. Make a new one.

### 4.4 The name a device pairs under

The phone app pairs under the phone's model name, never the name you gave the phone in its settings (that name often holds your own name).

- **Android:** the maker and model the phone reports, made readable. The maker is left out when the model already names it, so a Motorola moto g35 5G pairs as "Moto g35 5G" and a Samsung SM-S911B as "Samsung SM-S911B".
- **iPhone and iPad:** "iPhone" or "iPad".
- If the phone reports no model, the name is "Android phone" or "iPhone".

You can change the name before you pair: the **Connection** page shows it in the field **This device's name** before you scan or type the code, and the certificate step ([§4.2](#42-type-the-address-and-the-code)) shows it again. A browser pairs as "Browser on" and its system, for example "Browser on Windows".

If two devices have the same name, **Devices** on the computer adds the first characters of each one's id, for example "Moto g35 5G · b7e4", so you can tell which one to revoke. To give a device another name later, use **Rename** in **Devices** or **Settings** on the computer ([§7](#7-see-your-devices-and-revoke-a-lost-phone)); the device stays paired.

### 4.5 Where the token is kept

The gateway keeps only a hash of each device's token, never the token. Each device keeps its own:

- **A browser:** in that browser's storage for the gateway's address, with the address and the pinned certificate.
- **The Android app:** encrypted, with a key held in the phone's Android Keystore. The key cannot be copied off the phone, so a copy of the app's storage alone does not reveal the token. An app running as Veyltrace on an unlocked phone could still have it decrypted. If the phone discards the key (some phones do when the screen lock changes), the app asks you to pair again.
- **The iPhone app** (not built yet): in the app's own storage.
- **Phone alerts:** while they are on, the alert watcher keeps its own copy of the token in the app's private files.

The **Connection** page never shows a token. Under **Advanced: access token**, a saved one reads **Token saved**, with a **Replace** button. **Settings > Privacy** lists what this device keeps; in a browser or the phone app, **Forget this connection…** there removes the address, the token and the pinned certificate from this device. The gateway still lists the device until you revoke it ([§7](#7-see-your-devices-and-revoke-a-lost-phone)).

## 5. Tailscale: reach your computer from anywhere

[Tailscale](https://tailscale.com/) links your devices into a private network. The free Personal plan is enough. Install it on the computer and the phone, and sign in to the same account on both. There are two ways to use it.

### 5.1 Way 1: the HTTPS port on the Tailscale address (works with the desktop app)

The phone pins the certificate, exactly as on Wi-Fi.

1. Set up [§3](#3-setup-b-pc-plus-phone) first.
2. Find the computer's Tailscale address: run `tailscale ip -4` (it starts with `100.`), or look in the Tailscale app.
3. In `config/gateway.yaml` (desktop app: `<app data>/config/gateway.yaml`, [live setup §2](live-setup.md#2-turn-live-mode-on)), set the address devices pair with, using the same port:

   ```yaml
   api:
     public_url: "https://100.x.y.z:8443"   # your computer's Tailscale address and the HTTPS port
   ```

4. Restart the gateway (desktop app: Engine > Restart engine), then pair ([§4](#4-pair-a-device)).

This computer keeps working without a token. With the HTTPS port on, `public_url` names that port, which always needs a token, and the desktop app's own window on `127.0.0.1` stays open, as in [§3](#3-setup-b-pc-plus-phone). Only a `public_url` that is not loopback **with no HTTPS port** (a proxy or forwarder in front of `127.0.0.1`, as in [§5.2](#52-way-2-tailscale-serve-for-a-checkout-or-a-server)) turns the token on for this computer too.

> **Warning:** while the HTTPS port is on, never point a reverse proxy or other forwarder at the gateway's plain port on `127.0.0.1` (8000 from a checkout; the desktop app picks its own). That port is this computer's open window, and `public_url` does not turn its token on when the HTTPS port exists. That port checks only the name in each request's `Host` header. Any request that reaches it naming `127.0.0.1`, `localhost` or `[::1]` gets full control of the gateway without pairing:
> - A reverse proxy that rewrites the name to `127.0.0.1` (nginx's default `proxy_pass http://127.0.0.1:8000`) does this for everyone who reaches the proxy.
> - A raw TCP or SSH forward keeps the name the client used. It does this only for clients that use a loopback address themselves: `ssh -L 9000:127.0.0.1:8000 <this computer>`, run on another computer, makes that computer's browser send `127.0.0.1:9000`. A client that reaches such a forward by a network name or address (`192.168.1.20`, a Tailscale address) is refused (`400 invalid_host`).
> - `tailscale serve` sends its `ts.net` name, which the gateway refuses until you add it to `allowed_hosts`, and that turns the token on.
>
> Point the proxy at the HTTPS port (8443 here) instead, or add the proxy's name to `allowed_hosts` as in [§5.2](#52-way-2-tailscale-serve-for-a-checkout-or-a-server), which turns the token on for this computer too.

From a checkout you can skip the config: `uv run python -m veyltrace_gateway pair --lan-port 8443 --url https://100.x.y.z:8443`.

### 5.2 Way 2: `tailscale serve` (for a checkout or a server)

Tailscale gives the gateway a real HTTPS certificate on a `ts.net` name. The gateway itself stays on `127.0.0.1`, and the phone checks the certificate the normal way, with no pin.

1. In the Tailscale admin console, turn on MagicDNS and HTTPS certificates.
2. Start the gateway as usual, without `--allow-lan`.
3. Forward the gateway's port with `tailscale serve` (for example `tailscale serve --bg 8000`; the exact form depends on your Tailscale version, see its documentation). It prints a name such as `https://mypc.tail1234.ts.net`.
4. In `config/gateway.yaml`, add that name and set it as the pairing address:

   ```yaml
   api:
     allowed_hosts: ["127.0.0.1", "localhost", "[::1]", "mypc.tail1234.ts.net"]
     public_url: "https://mypc.tail1234.ts.net"
   ```

5. Restart the gateway and run `uv run python -m veyltrace_gateway pair`.

Know before you choose this way:
- A name in `allowed_hosts`, and a `public_url` that is not loopback while there is no HTTPS port (as here), each turn the token on for **this computer too**: the gateway cannot tell whether `tailscale serve` or a proxy carries other devices' requests to `127.0.0.1`. Your own browser on this computer then needs a pairing as well.
- Every device reaches the gateway through Tailscale on this computer, so the gateway sees them all as one address. They share one set of rate limits ([§10](#10-troubleshooting), 429).

## 6. Setup C: a server with Docker

The files are in `deploy/docker/`: a `Dockerfile`, a `compose.yaml` and a README with the details. The container, named `veyltrace`, runs:

```sh
python -m veyltrace_gateway --host 0.0.0.0 --port 8443 --allow-lan
```

The data folder (`VEYLTRACE_DATA=/data`) is on a Docker volume, so runs, paired devices and the certificate survive a restart or an update.

1. Build and start it, from the repository's folder:

   ```sh
   docker compose -f deploy/docker/compose.yaml up -d --build
   ```

   The log (`docker compose -f deploy/docker/compose.yaml logs -f veyltrace`) shows the certificate's fingerprint on the first start.

   `compose.yaml` publishes the port on the server's own `127.0.0.1` only, so at first only the server itself can reach it. To let your phone and other computers in, change `"127.0.0.1:8443:8443"` in `compose.yaml` to the server's LAN or Tailscale address, for example `"192.168.1.20:8443:8443"`, and run the `up -d` command again (`deploy/docker/README.md`, "Open the port to your network"). **Docker's published ports bypass the server's firewall:** Docker adds its own rules ahead of ufw and firewalld, so a firewall that allows only SSH does not stop them. Choose the address you publish on with that in mind.
2. Make a pairing code inside the container. Put your server's name or LAN address in the URL:

   ```sh
   docker exec -it veyltrace python -m veyltrace_gateway pair --host 0.0.0.0 --port 8443 --url https://<server name or address>:8443
   ```

   - `--host` and `--port` tell `pair` which port the server uses, so the code carries that port's certificate fingerprint. Without them, the phone cannot pin the certificate.
   - `--url` is the address your phone uses. Without it, the code would carry the container's internal address, which your phone cannot reach.
3. Pair the phone ([§4](#4-pair-a-device)).

**Codes made in the console.** The console's Devices page makes codes with the gateway's own idea of its address. To make that address right, set `api.public_url` (for example `https://myserver.lan:8443`) in a config folder mounted into the container, as `deploy/docker/README.md` ("Pairing URL in the console") describes.

**A browser on another computer.** Open the server's address. The browser warns that the certificate is not trusted, because the server made it itself. Open the certificate details in the browser, and compare its SHA-256 fingerprint with the one `pair` printed before you continue. Safari on a Mac, iPhone or iPad may refuse the certificate even after you accept the warning: Apple requires a server certificate to be valid for 825 days or less, and the gateway's own certificate is valid for 5 years (*not tested*). Use another browser there, or the phone app, which pins the certificate and is not affected. To manage devices from that browser, pair it as an admin:

```sh
docker exec veyltrace python -m veyltrace_gateway pair --host 0.0.0.0 --port 8443 --url https://<server name or address>:8443 --admin --json
```

Open **Settings > Connection** in that browser, paste the value of `"pair"` from that line into the **Pairing text** field (card **Paste pairing text**) and press **Use pairing text**.

**Notes.**
- Deleting the volume deletes the certificate too. The next start makes a new one, and every device must pair again.
- On Docker Desktop, the server may see every device under one address, so they share one set of rate limits.
- Never forward the server's port to the internet. Use Tailscale ([§5](#5-tailscale-reach-your-computer-from-anywhere)) to reach it from outside.

## 7. See your devices, and revoke a lost phone

**In the console:** open **Devices** (or **Settings**, which lists them too). Each device shows its name, when it was last seen, and **Rename** and **Revoke** buttons. On the desktop app's own window, and on any admin device, you can rename and revoke. Other phones cannot. A rename changes only the name in the list (up to 64 characters); the device keeps its token. "Token paired before v1.1" has no name of its own: pair that device again to name it.

**On the gateway computer**, or with `docker exec veyltrace python -m veyltrace_gateway …` on a Docker server:

```sh
uv run python -m veyltrace_gateway devices                     # list: id, scope, paired, last seen, name
uv run python -m veyltrace_gateway devices revoke <device_id>  # the 16-character id from the list
uv run python -m veyltrace_gateway devices rename <device_id> Kitchen tablet  # a new name
```

A revoked phone is refused on its very next request, also while the gateway runs. Its alerts stop: the app stops watching, and on Android the foreground service and its "Watching" notification go away. Other devices keep working. To use that phone again, pair it again.

**Lost or stolen phone:** revoke it at once. Then open `gateway/audit.log` in the data folder (desktop app: File > Open data folder; Docker: the `/data` volume) to see what it did: each line has the time, the event (for example `diagnose_requested` or `auth_failed`), the address and the device. `uv run python -m veyltrace_gateway audit verify` says whether a line was edited or removed between two kept lines. It also notices a deleted middle file (say `audit.2.log`) or every older file deleted. It cannot tell whether the oldest files were deleted (from `audit.5.log` down), lines were cut from the end of `audit.log`, or `audit.log` itself was deleted, so copy the log somewhere safe if it matters. Older lines are in `audit.1.log` … `audit.5.log` beside it.

**Upgrading from v1.0.** A phone paired with v1.0 still has its old token, which keeps working. It appears in Devices as "Token paired before v1.1". The address now starts with `https://`, so pair each phone again, then revoke "Token paired before v1.1".

## 8. Windows Firewall

When the gateway first listens for other devices, Windows may ask whether Python (`python.exe`) may communicate on networks.
- Tick **Private networks** and allow it. Do not tick Public networks: those are cafés, airports and other networks you don't control.
- Your home Wi-Fi must be set as a Private network in Windows (Settings > Network & internet > your Wi-Fi > Network profile type).
- If you blocked it by mistake: Windows Security > Firewall & network protection > Allow an app through firewall, find `python.exe`, and tick Private.

Veyltrace never changes your firewall for you. These are your choices to make.

## 9. Phone alerts

The phone can tell you when the alert watcher fires and when a live run is done. This needs live mode on the gateway ([live setup](live-setup.md)).

**How it works.** There is no push service. The app itself keeps one connection open to the gateway's live event stream and shows a notification:
- when an alert fires;
- when a live run is done, with its verdict and the leading service.

On Android 13 and later, the phone asks for permission to show notifications when you turn alerts on.

**When alerts arrive.**

| Phone | App open or recently used | Screen off, app in the background |
|---|---|---|
| Android | yes | only with **Keep watching with the screen off** turned on |
| iOS | yes | no |

- **Keep watching with the screen off** (Android, off by default) keeps the app running with a permanent, silent notification. Android stops apps in the background within minutes otherwise.
- **iOS** shows alerts only while the app is open. Background alerts on iOS would need Apple's push service, which Veyltrace does not use.

**Battery.** While watching, the phone holds one idle HTTPS connection. The gateway sends a short keep-alive line every 25 s (`live.events_keepalive_s`), so the phone notices a dead connection. On a Moto g35 (Android 15) the app used about 0.16 mAh in 8 minutes of watching with the screen off, including two alerts and a verdict lookup: roughly 1.2 mAh an hour, under 1% of a 4,600 mAh battery a day (*estimate*: Android's own `batterystats` power model over one 8-minute run on 4 Dec 2026, not a current measurement).

**Limits.**
- An alert that fires while the phone has no connection may arrive late, or not at all.
- Restarting the gateway empties its list of live events.
- Some phones' battery savers stop background apps anyway, foreground service or not. On the Moto g35 we tested, Motorola's background cleaner closed Veyltrace about 90 seconds after the screen went off, which also removed its notifications; with Veyltrace set to **Battery: Unrestricted** (Settings > Apps > Veyltrace > App battery usage), it kept watching for more than 5 minutes with the screen off and both the alert and the verdict arrived. If alerts stop with the screen off, set Veyltrace to Unrestricted.
- If the phone is revoked (or its token is refused), alerts stop: the app stops watching and saves watching as off, and on Android the foreground service and its "Watching" notification go away. Pair the phone again, then turn alerts back on.
- Alerts are a convenience, not a pager. For anything that must wake someone, keep your existing alerting.

## 10. Troubleshooting

| What you see | Why | What to do |
|---|---|---|
| The phone says the certificate changed, or refuses to connect after it worked | the gateway made a new certificate (its data folder was reset, the files in `gateway/tls/` were deleted, or the Docker volume is new) | pair again ([§4](#4-pair-a-device)), then revoke the old entry in Devices |
| `429 rate_limited`, "too many requests" | too many pairing tries, wrong tokens, or changes from one address in a short time | wait; the answer says how many seconds (`Retry-After`), usually under a minute. Behind `tailscale serve` or Docker Desktop all devices share one limit |
| `401 pairing_refused` | the code is wrong, expired (5 minutes) or used | make a new code ([§4.3](#43-if-pairing-fails)) |
| `401 unauthorized` on a paired phone | the phone was revoked, or lost its token (app data cleared; on some Android phones, after the screen lock changed, because the Android app keeps its token sealed with a key that the phone's Keystore can then discard) | pair again |
| `403 admin_required` | this device may not pair or revoke devices | use the computer, or a device paired with `pair --admin` |
| `pair` says "is plain HTTP off this machine", or the phone refuses an `http://` address | plain HTTP works only on the computer itself | use the `https://` address the gateway prints |
| The gateway does not start: "is not loopback and plain HTTP binds loopback only" | `api.tls_auto` is `false` and there is no certificate | set `api.tls_auto: true`, or set `api.tls_cert` and `api.tls_key` |
| The gateway does not start: "cannot listen for other devices on 0.0.0.0:8443" | another program uses that port | choose another `--lan-port`, and pair again |
| `pair` warns "is a loopback address" | the gateway was not started for other devices | start it with `--allow-lan --lan-port 8443` (or set `api.public_url`), and pass the same `--lan-port` to `pair` |
| The phone cannot reach the address at all | the firewall blocks it, the devices are on different networks, or the Wi-Fi keeps devices apart (guest networks often do) | [§8](#8-windows-firewall); same Wi-Fi or Tailscale; not a guest network |
| A browser on another computer warns about the certificate | the gateway made the certificate itself | compare the browser's SHA-256 fingerprint with the one `pair` printed; continue only if they match |
| Safari (Mac, iPhone, iPad) will not open the gateway even after you accept the warning | Apple may refuse a certificate valid for more than 825 days; the gateway's own is valid for 5 years (*not tested*) | use another browser, or the phone app |
| Your own browser or window on the gateway computer gets `401 unauthorized` | `api.allowed_hosts` holds an address that is not loopback, or `api.public_url` does while there is no HTTPS port (`--lan-port`), so the token is on for this computer too | pair it ([§4](#4-pair-a-device)), or turn the HTTPS port on so `public_url` names it ([§5.1](#51-way-1-the-https-port-on-the-tailscale-address-works-with-the-desktop-app)) |
| A Docker server cannot be reached from the phone, but works on the server itself | `compose.yaml` publishes the port on `127.0.0.1` only | publish it on the server's LAN or Tailscale address ([§6](#6-setup-c-a-server-with-docker)) |
| The gateway says "no device is paired yet" | normal on a fresh server or after revoking every device | run `pair` |

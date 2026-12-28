# Getting started

This page takes you from a stock Mirror to a signed-in LumenOS settings site.

![The Mirror running LumenOS](images/face-idle.png)

## What you need

- A lululemon Mirror.
- A Linux PC.
- A USB cable from the PC to the Mirror.
- Your Wi-Fi name and password. The Mirror joins this network during install.

## 1. Install LumenOS with lemonshatter

[lemonshatter](https://github.com/ril3y/lemonshatter) is the desktop app that installs LumenOS. It walks you through each step on screen. In short:

1. **Connect.** Plug in the USB cable and follow the app's instructions to put the Mirror in USB mode.
2. **Back up.** The app saves a full copy of the Mirror's original software to your PC, then verifies it. Keep this backup. You need it to restore the Mirror later.
3. **Mirror settings.** Enter your Wi-Fi network, the time zone and, if you want SSH, your public key. The app makes a unique password for this Mirror. Copy it somewhere safe. You use it to sign in to the settings site.
4. **Install.** Review what will happen, then let the app install LumenOS.

See the lemonshatter docs for details and troubleshooting.

## 2. First boot

When the Mirror starts, it joins your Wi-Fi and shows a **Set up this mirror** card. The card shows:

- the settings address, for example `https://192.168.1.196:8443`
- a QR code for the same address
- the last characters of the Mirror's certificate fingerprint

Tip: reserve the Mirror's IP address in your router, so the address stays the same.

## 3. Open the settings site

On a phone or computer on the same Wi-Fi, open the address from the card, or scan the QR code.

## 4. Accept the certificate warning

Your browser warns that the connection isn't private. That is expected.

The Mirror makes its own certificate when it is installed. No public authority signs it, so your browser doesn't recognize it. The connection is still encrypted, and it stays on your home network.

To check you reached your own Mirror:

1. Open the certificate details from the browser warning.
2. Compare the end of the SHA-256 fingerprint with the characters on the Mirror's setup card.
3. If they match, continue to the site. If they don't, stop.

## 5. Sign in

![Sign-in page](images/owner/sign-in.png)

Enter the Mirror password from lemonshatter and select **Sign in**. There is no default password.

After your first sign-in the setup card leaves the Mirror's screen. To show it again, go to [Display](guide/display.md).

## Next steps

- [Home](guide/home.md): check that the Mirror's display is connected.
- [Display](guide/display.md): pick the text size and temperature units.
- [Face](guide/face.md): arrange the clock, weather and other widgets.
- [Schedules](guide/schedules.md): set a sleep time.
- [Services](guide/services.md) and [Camera & microphone](guide/camera-and-microphone.md): turn on motion sensing.
- [Agents](guide/agents.md) and [Connect](guide/connect.md): let an AI agent show cards on the Mirror.

The full list is in the [guide](guide/README.md).

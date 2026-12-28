# Voice

Say "Hey Lumen" and ask a question. The Mirror shows a listening card, sends what you said to your agent, and the agent answers on the Mirror.

![Voice page](../images/owner/voice.png)

## Before you start

You need an agent that accepts voice requests (a voice bridge) on your network. The Mirror only listens for the wake word. Your agent does the rest.

## Turn on Hey Lumen

1. In [Camera & microphone](camera-and-microphone.md), set the microphone to **Allowed**.
2. Back here, enter the **Agent address (voice bridge)**. Use `https://` to an IP address, or `http://` to an IP address on your home network. Host names aren't accepted.
3. Optional: enter the **Agent token**. It's stored on the Mirror and never shown again.
4. Select **Turn on Hey Lumen**.

## Settings

- **Sensitivity threshold**: lower wakes more easily, and by mistake more often. The default is 0.3.
- **Wait for speech (seconds)**: how long it waits for you to start talking after "Hey Lumen".
- **End-of-speech pause (ms)**: how much quiet ends your request.

## Privacy

What happens to sound on the Mirror:

- **While listening for the wake word**, the last 2 seconds of sound are kept in memory and constantly overwritten. Nothing is sent.
- **After "Hey Lumen"**, your request is held in memory and sent to the agent address. The Mirror then clears its copy, whether sending worked or not. A request that waits more than 5 seconds to send is dropped.
- **No recordings are written to disk** in normal use. The clearing is best effort: stray copies made by the software or the operating system (for example in swap) aren't guaranteed to be erased.
- **Logs:** the normal service does not intentionally log recordings or transcripts. Diagnostics include fixed status messages, wake scores and timings.

The settings site never turns on recording clips to disk. That only happens in a separate data-collection mode set up by hand on the Mirror.

After delivery, your agent or voice bridge decides what happens to your speech: whether it is transcribed, kept or sent on. Check its own settings.

If you use an `http://` agent address, the speech travels unencrypted across your network. That connection is separate from the HTTPS settings site, so the site's certificate doesn't protect it. Use `https://` if your bridge supports it.

The **Hey Lumen** card on the left shows whether it's on and when it last woke. Select **Refresh voice status** to check again.

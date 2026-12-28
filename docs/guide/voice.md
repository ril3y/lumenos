# Voice

Say "Hey Lumen" and ask a question. The Mirror shows a listening card, sends what you said to your agent, and the agent answers on the Mirror.

![Voice page](../images/owner/voice.png)

## Before you start

You need an agent that accepts voice requests (a voice bridge) on your network. The Mirror only listens for the wake word. Your agent does the rest.

## Turn on Hey Lumen

1. In [Camera & microphone](camera-and-microphone.md), set the microphone to **Allowed**.
2. Back here, enter the **Agent address (voice bridge)**. Use `https://` to an IP address, or `http://` to an IP address on your home network.
3. Optional: enter the **Agent token**. It's stored on the Mirror and never shown again.
4. Select **Turn on Hey Lumen**.

## Settings

- **Sensitivity threshold**: lower wakes more easily, and by mistake more often. The default is 0.3.
- **Wait for speech (seconds)**: how long it waits for you to start talking after "Hey Lumen".
- **End-of-speech pause (ms)**: how much quiet ends your request.

## Privacy

Speech goes to your agent only after the wake word, while the listening card is on screen. Nothing you say is stored on the Mirror.

The **Hey Lumen** card on the left shows whether it's on and when it last woke. Select **Refresh voice status** to check again.

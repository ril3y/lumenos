# Services

Services are the background programs on your Mirror, such as motion sensing and the backlight dimmer. Turn each one on or off here.

![Services page](../images/owner/services.png)

## Turn a service on or off

Each service has three modes:

- **Off**: stops the service.
- **Manual**: lets you start it yourself. It doesn't start at boot.
- **Automatic**: same as Manual, and it also starts at boot.

Select a mode, then use **Start**, **Stop** or **Restart**. Turning a service on asks for your Mirror password.

## The services

| Service | Group | Uses | What it does |
| --- | --- | --- | --- |
| Motion & presence | Presence | Camera | Notices someone in front of the Mirror. Motion pages, dimming and screen sleep follow it. |
| Backlight dimmer | Display | — | Dims the backlight using the presence signal. Restores brightness when stopped. |
| Ambient light sensor | Display | Camera | Estimates room light for brightness control. |
| Wake word | Voice | Microphone | Listens for "Hey Lumen". Set it up in [Voice](voice.md) first. |

A service that uses the camera or microphone can't start until you allow it in [Camera & microphone](camera-and-microphone.md).

## See details

Open **Details** under a service to see:

- **Starts at boot**
- **Switched on here**: Yes when the mode is Manual or Automatic.
- **Running since**
- **Uses**: the sensors it needs.

Stopping one service doesn't stop other services that use the same camera.

Select **Refresh** to update the list.

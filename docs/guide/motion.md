# Motion

Motion shows one page for a while when someone steps in front of the Mirror.

![Motion page](../images/owner/motion.png)

Motion shares the face draft. Changes stay a draft until you select **Save** (keeps them) or **Preview** (shows them on the Mirror for two minutes).

## Show a page when someone walks up

1. Pick a **Page**. Choose **None** to turn this off.
2. Select **Save**.

Choosing **Home** brings Home back over a scheduled page while someone is in front of the Mirror.

## Check the sensor

The status box shows whether motion sensing is running and when it last saw a signal. Select **Refresh motion status** to check again.

Saving here never turns the sensor on. To turn it on:

1. In [Camera & microphone](camera-and-microphone.md), make sure the camera is **Allowed**.
2. In [Services](services.md), set **Motion & presence** to **Automatic**.

## Known limitations

These are open issues in current releases:

- Motion may not wake the display in a dark room.
- **Motion & presence** can fail to start at boot before the camera delivers its first frames. If motion does nothing after the Mirror restarts, select **Restart** for it in [Services](services.md).

# Display

Display sets how big the Mirror's text is, which temperature units it uses, and when the screen turns off.

![Display page](../images/owner/display.png)

## Change the text size or units

1. Pick a **Text size**: Compact, Default, Large or Extra large.
2. Pick **Temperature units**: Fahrenheit or Celsius.
3. Check the sample below the menus.
4. Select **Save settings**.

Larger text shows fewer lines per page. Text never shrinks to fit.

## Turn the screen off when nobody is there

1. Enter the number of seconds in **Screen off after no motion**.
2. Select **Save settings**.

This needs two services running: **Backlight dimmer** and **Motion & presence**. Turn them on in [Services](services.md).

Known limitations in current releases:

- In a dark room, motion may not wake the screen again.
- **Motion & presence** can fail to start at boot before the camera sends frames. Restart it in [Services](services.md).

For a nightly sleep time, use [Schedules](schedules.md) instead.

## Show the setup card again

The setup card shows the Mirror's address and QR code on the glass. It hides after your first sign-in.

- Check **Show setup card on the mirror** to bring it back. It saves right away.
- The card only shows while the Mirror is idle. Agent cards, voice and sleep take priority.

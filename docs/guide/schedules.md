# Schedules

Schedules sets when the Mirror sleeps and when other face pages show. It uses the Mirror's own clock.

![Schedules page](../images/owner/schedules.png)

Schedules shares the face draft. Changes stay a draft until you select **Save** (keeps them) or **Preview** (shows them on the Mirror for two minutes).

## Set a sleep time

1. Check **Let the face sleep at night**.
2. Set **From** and **To**.
3. Select the **Days** it applies to.
4. Optional: check **Wake when someone is in front**.
5. Select **Save**.

Good to know:

- Sleep turns off the backlight. It needs the backlight service running. Check in [Services](services.md).
- With **Wake when someone is in front**, motion wakes the screen for a while, then it sleeps again. This needs the **Motion & presence** service.
- Overnight times belong to the day they start. Friday 22:30–6:30 runs into Saturday morning.

Known limitations in current releases:

- **Wake when someone is in front** may not wake the screen in a dark room.
- If **Motion & presence** failed to start at boot, motion can't wake the screen. Restart it in [Services](services.md).
- **Preview** on the Face page doesn't wake a sleeping screen.

## Show a page at certain times

1. Add the page in [Face](face.md) first.
2. Come back here and select **Add page time**.
3. Set which page shows, and when.
4. Select **Save**.

Home shows the rest of the time. When two page times overlap, the higher one in the list wins. A face holds up to twelve page times.

## Check the week

**The week at a glance** shows each day from 0:00 to 24:00, with sleep and each page in its own pattern.

The line at the top tells you what the Mirror is showing now and when it sleeps next.

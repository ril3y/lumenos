# Updates

Updates checks for new LumenOS releases over Wi-Fi and installs them. Only signed releases are installed.

![Updates page](../images/owner/updates.png)

The page has three parts: **Mirror display software**, **Operating system** and **Apps**.

## Automatic updates

Scheduled updates install automatically, for both the display software and the operating system:

- The Mirror checks once a day, at a time that varies.
- If a check finds a signed update inside the **Automatic install hours**, it installs it without asking. An operating system update restarts the Mirror.
- Outside those hours it only records that an update is available and waits for a later check.

The default window is 02–05, Mirror local time. The settings site has no switch to turn automatic installs off yet. Separate on/off switches are planned.

## Update the display software

The display software draws the face and cards.

Opening **Updates** checks the display software and then the operating system by itself. Each tile shows **Checking…** and then the result. A part checked in the last five minutes isn't checked again; select **Check now** to check anyway.

To update now:

1. Open **Updates** and wait for the check, or select **Check now**.
2. If a newer release is found, select **Install now**.

The display restarts. The settings site stays available. If the new version isn't healthy, the updater tries to roll back.

## Update the operating system

1. Open **Updates** and wait for the check, or select **Check now**.
2. Read **Changes in** to see what the release changes.
3. Select **Install and restart**.

The Mirror downloads the new system next to the current one, checks every byte, then restarts to try it. If the new system isn't healthy, it rolls back to the old one.

> Read the note on this page before you install. **Not yet qualified** means no hardware-qualification evidence is published for this build: no published result shows its trial boots and automatic rollback passing on Mirror hardware. It doesn't mean the build was never tested. Only install if you can recover the Mirror with lemonshatter.

## What the fields mean

- **Installed**: the version running now.
- **Available**: the newest version you can install, or *Up to date*.
- **Last checked**: when the Mirror last looked for updates.
- **Install layout**: A/B means the Mirror keeps two copies of the system and switches between them.
- **Hardware qualification**: *Passed* or *Not yet qualified*. See the note above.
- **What was updated**: the kernel and system versions from the last install.

The Mirror never downgrades.

Known limitation: if you run a test build that's newer than the release channel, **Available** shows *Up to date*. The page doesn't tell you that your build is ahead of the channel.

## Apps

App updates will appear here when app installation is available. It isn't yet.

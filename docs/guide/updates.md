# Updates

Updates checks for new LumenOS releases over Wi-Fi and installs them. Only signed releases are installed.

![Updates page](../images/owner/updates.png)

The page has three parts: **Mirror display software**, **Operating system** and **Apps**.

## Update the display software

The display software draws the face and cards. It updates on its own during the **Automatic install hours**.

To update now:

1. Select **Check now**.
2. If a newer release is found, select **Install now**.

The display restarts. The settings site stays available. If the new version isn't healthy, the updater tries to roll back.

## Update the operating system

1. Select **Check now**.
2. Read **Changes in** to see what the release changes.
3. Select **Install and restart**.

The Mirror downloads the new system next to the current one, checks every byte, then restarts to try it. If the new system isn't healthy, it rolls back to the old one.

> Read the yellow note on this page before you install. If it says the Mirror is **Not yet qualified**, automatic rollback hasn't been tested on your hardware yet. Only install if you can recover the Mirror with lemonshatter.

## What the fields mean

- **Installed**: the version running now.
- **Available**: the newest version you can install, or *Up to date*.
- **Last checked**: when the Mirror last looked for updates.
- **Install layout**: A/B means the Mirror keeps two copies of the system and switches between them.
- **What was updated**: the kernel and system versions from the last install.

The Mirror never downgrades. If you run a test build that's newer than the release channel, it says so and waits.

## Apps

App updates will appear here when app installation is available. It isn't yet.

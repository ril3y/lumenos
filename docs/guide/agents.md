# Agents

An agent is a program, such as an AI assistant, that shows cards on your Mirror. Each agent needs its own key.

![Agents page](../images/owner/agents.png)

## Create a key

1. Under **Add an agent key**, enter a **Key name** that tells you which agent uses it.
2. Optional: enter **Expiry days**. Leave it blank for a key that never expires.
3. Choose **Permissions**. Give only what the agent needs.
4. Select **Create key**.
5. The page shows **Save this key now**. Copy the key into the agent's private token file.
6. Select **Copy agent setup** and give that text to the agent. It has the address and certificate, but no key.
7. Select **I saved it — hide key**.

The key is shown once and hides itself after a minute. Anyone with the key can use its permissions.

## Permissions

- **Show cards and notifications**: the agent can draw cards on the Mirror. It can't run code or change settings.
- **Read display capabilities**: the agent can see what the Mirror can show and whether the display is reporting. It gets no camera or microphone access.

## Revoke a key

Select **Revoke** next to the key. The agent loses access, and anything it is showing is cleared.

Each key in the list shows its permissions, when it was created, when it was last used, and when it expires.

Next: [Connect](connect.md) has everything else the agent needs.

# Face

The face is what the Mirror shows when no agent card is on screen: the clock, weather, forecast and so on. Here you arrange it.

![Face editor](../images/owner/face.png)

Your changes are a draft in your browser until you select **Preview** or **Save**:

- **Preview** shows the draft on the Mirror for two minutes, then the saved face comes back.
- **Save** makes the draft the Mirror's face.

## How the editor is laid out

- **Page tabs** at the top. Every face has a **Home** page. Add more with **+ Add page**.
- **The glass** on the left: a preview of the Mirror. Each dashed box holds one or more widgets.
- **The side panel** on the right, with four tabs: **Box**, **Widgets**, **Theme** and **History**.

## Move or resize a box

1. Select a box on the glass, or in the list on the **Box** tab.
2. Drag it, or drag its handles to resize.
3. Or type exact numbers in **x**, **y**, **w** and **h**.
4. Select **Save**.

Keyboard: Tab moves between boxes. Arrows nudge 8 px. Shift+arrows move one column. Alt+arrows resize. Delete removes. Ctrl+Z undoes.

## Change the widgets in a box

Select the box. On the **Box** tab:

- **Show**: all widgets top to bottom, or one at a time in a cycle.
- **↑ / ↓**: change the order.
- **Remove**: take a widget out of the box.
- **Move to**: send a widget to another box, or to a new box.
- Some widgets have options, such as the clock's size and 12- or 24-hour format, or the date's long or short style.
- **Visibility**: show the box always, or only when someone is in front of the Mirror.

## Add a widget

![Widgets tab](../images/owner/face-widgets.png)

1. Open the **Widgets** tab.
2. Click a widget to add it to the selected box, or drag it onto the glass.

Each widget can appear once per page. Three items are special:

- **Agent foreground**: where agents' cards appear.
- **Toast area**: where agent notifications appear.
- **Keep clear**: an empty zone, for example where your face is when you stand in front of the Mirror. It draws nothing.

## Pick colors and font

![Theme tab](../images/owner/face-theme.png)

On the **Theme** tab:

- **Scheme**: Scene follows day, sunset and night. Warm, Cool, Amber and Mono are fixed. Custom lets you pick your own.
- **Colours on black**: the text, secondary text and accent colors, with a contrast check for each.
- **Font** and **Clock weight**. Only bundled fonts are available.
- **Tint the glass faintly**: adds a background tint.

## Add a page

1. Select **+ Add page**.
2. Name it in the page name field.
3. Arrange its boxes.
4. Select **Save**.

Use **Move left**, **Move right** and **Duplicate** to manage pages. Home shows whenever no schedule or motion rule applies. To show other pages, use [Schedules](schedules.md) or [Motion](motion.md).

## Check your layout before saving

The controls above the glass change the preview only:

- **Text size**: preview a size. **Check all four** shows every size.
- **Sample**: typical data, the longest strings, or no data.
- **Mirror**: awake or asleep.
- **Presence**: someone present, absent or unknown.
- **Agents**: none, 3 notifications, a main card, or a full-screen card.
- **Play cycles**: runs widgets that cycle.

Select **Preview** to see the draft on the real Mirror for two minutes. A newer preview replaces the old one. Saving, reverting or resetting ends it.

Preview doesn't wake a sleeping display. If the screen is off, wake it first, or the preview won't be visible.

## Undo a saved change

![History tab](../images/owner/face-history.png)

The **History** tab lists the last ten saved faces.

- **Revert to saved**: drop unsaved changes.
- **Reset to default**: go back to the default face.

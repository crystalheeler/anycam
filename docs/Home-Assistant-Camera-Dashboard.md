# AnyCam cameras on a Home Assistant dashboard (4.4.0)

AnyCam 4.4.0 adds its cameras to Home Assistant by itself. This page says where to find
them and how to put them on a dashboard.

## 1. Check that the cameras are in Home Assistant

1. Open AnyCam. If a bar says **Restart Home Assistant**, press it and confirm.
2. In Home Assistant, go to **Settings › Devices & services › Integrations**.
3. Open **AnyCam**. Each AnyCam card is one device. A device has these entities:
   - a camera (the card's name);
   - **Motion**, one **<zone> motion** for each detection zone, **Recording**;
   - **Online** and **Logged in** (under Diagnostic);
   - a **Record on motion** switch;
   - **Events** (motion started, recording saved, camera offline).

## 2. Make a Cameras dashboard or view

Either add a view to a dashboard that you already edit, or make a new dashboard:

1. Go to **Settings › Dashboards**. Press **+ Add dashboard**.
2. Choose **New dashboard from scratch**. Set the title to **Cameras**. Press **Create**.
3. Open **Cameras** in the sidebar.

## 3. Add the AnyCam cards

With the dashboard open:

1. Press the pencil (**Edit dashboard**) at the top right.
2. Press **+ Add card**. Search for **AnyCam camera**.
3. Choose the camera entity. Press **Save**.
4. Do steps 2 and 3 for each camera. Press **Done**.

Faster: in edit mode, open the menu (⋮) › **Raw configuration editor**, and paste one entry
per camera into the view's `cards:` list:

```yaml
views:
  - title: Cameras
    path: cameras
    cards:
      - type: custom:anycam-card
        entity: camera.front_door
      - type: custom:anycam-card
        entity: camera.garage
```

Use your own camera entity IDs. They are on the AnyCam integration page.

## What the AnyCam card shows

- **A camera with a login:** live video, through AnyCam's copy of the stream.
- **A camera with no login:** AnyCam's own card for that camera, with its login prompt.
  Only administrators see the prompt; other users see a picture that says the camera needs a login.

The plain **Picture entity** card also works with AnyCam's cameras, but it never shows the
login prompt.

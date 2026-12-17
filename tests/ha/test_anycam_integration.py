"""F12 (4.4.0): AnyCam's integration in a real Home Assistant (D10, D11).

A fake AnyCam add-on answers on 127.0.0.1, as the real one does on the Pi.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
import pytest

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from pytest_homeassistant_custom_component.common import MockConfigEntry

DOMAIN = "anycam"
TOKEN = "t" * 40


def cam(cid, key, name, status="ready", **kw):
    base = {"id": cid, "key": key, "name": name, "brand": "Hikvision", "model": "PTZ",
            "status": status, "logged_in": status == "ready", "has_stream": status == "ready",
            "armed": False, "recording": False, "motion": False, "zones": [], "zones_active": [],
            "online": True}
    base.update(kw)
    return base


class FakeAnyCam:
    """The add-on's /api/ha routes, with a way to push state and events."""

    def __init__(self):
        self.state = {"integration": "1.0.0", "ingress_path": "/api/hassio_ingress/abc",
                      "cameras": [cam("c1", "aabbccddee01", "Porch", zones=["Driveway"]),
                                  cam("c2", "id-c2", "Garage", status="needs_credentials")]}
        self.sockets: list[web.WebSocketResponse] = []
        self.posts: list[tuple[str, dict]] = []
        self.headers: list[dict] = []
        self.runner = None
        self.port = 0

    def _auth(self, request):
        self.headers.append(dict(request.headers))
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            raise web.HTTPUnauthorized()

    async def state_h(self, request):
        self._auth(request)
        return web.json_response(self.state)

    async def ws_h(self, request):
        self._auth(request)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.sockets.append(ws)
        await ws.send_json({"type": "state", **self.state})
        async for _ in ws:
            pass
        return ws

    async def stream_h(self, request):
        self._auth(request)
        cid = request.match_info["cid"]
        return web.json_response({"url": f"rtsp://anycam:pw@127.0.0.1:28554/{cid}" if cid == "c1" else None})

    async def snap_h(self, request):
        self._auth(request)
        return web.Response(body=b"\xff\xd8" + request.match_info["cid"].encode(), content_type="image/jpeg")

    async def post_h(self, request):
        self._auth(request)
        body = await request.json()
        self.posts.append((request.path, body))
        if request.path.startswith("/api/ha/rename/"):
            # as AnyCam does: the card takes the name, and the next state carries it
            cid = request.match_info["cid"]
            for c in self.state["cameras"]:
                if c["id"] == cid:
                    c["name"] = body["name"]
            await self.push({"type": "state", **self.state})
        return web.json_response({"ok": True})

    async def start(self):
        app = web.Application()
        app.router.add_get("/api/ha/state", self.state_h)
        app.router.add_get("/api/ha/ws", self.ws_h)
        app.router.add_get("/api/ha/stream/{cid}", self.stream_h)
        app.router.add_get("/api/ha/snapshot/{cid}", self.snap_h)
        app.router.add_post("/api/ha/rename/{cid}", self.post_h)
        app.router.add_post("/api/ha/arm/{cid}", self.post_h)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]

    async def stop(self):
        if self.runner is None:         # already stopped by the test
            return
        for ws in self.sockets:
            await ws.close()
        await self.runner.cleanup()
        self.runner = None

    async def push(self, msg):
        for ws in list(self.sockets):
            if not ws.closed:
                await ws.send_json(msg)


async def wait_for(hass, cond, timeout=5.0):
    for _ in range(int(timeout / 0.05)):
        await hass.async_block_till_done()
        if cond():
            return True
        await asyncio.sleep(0.05)
    return cond()


@pytest.fixture
async def anycam(socket_enabled):
    fake = FakeAnyCam()
    await fake.start()
    yield fake
    await fake.stop()


async def setup_entry(hass: HomeAssistant, fake: FakeAnyCam) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, title="AnyCam",
                            data={"host": "127.0.0.1", "port": fake.port, "token": TOKEN})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await wait_for(hass, lambda: len(fake.sockets) == 1)
    return entry


def device(hass, key):
    """The AnyCam device with this key, on every Home Assistant version."""
    reg = dr.async_get(hass)
    return next((d for e in hass.config_entries.async_entries(DOMAIN)
                 for d in dr.async_entries_for_config_entry(reg, e.entry_id)
                 if (DOMAIN, key) in d.identifiers), None)


def entity_id(hass, domain, unique_id):
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)


# ── discovery: no form ───────────────────────────────────────────────────────
async def test_discovery_makes_the_entry_with_no_form(hass: HomeAssistant) -> None:
    info = HassioServiceInfo(config={"host": "127.0.0.1", "port": 8099, "token": TOKEN},
                             name="AnyCam", slug="local_camera_discovery", uuid="1234")
    with patch("custom_components.anycam.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_HASSIO}, data=info)
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"host": "127.0.0.1", "port": 8099, "token": TOKEN}
    again = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_HASSIO}, data=info)
    assert again["type"] is FlowResultType.ABORT and again["reason"] == "already_configured"
    user = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert user["type"] is FlowResultType.ABORT and user["reason"] == "discovery_only"


async def test_no_anycam_retries_later(hass: HomeAssistant, socket_enabled) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN,
                            data={"host": "127.0.0.1", "port": 9, "token": TOKEN})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


# ── D10: the entities match the cards ────────────────────────────────────────
async def test_each_card_becomes_a_device_with_its_entities(hass: HomeAssistant, anycam) -> None:
    await setup_entry(hass, anycam)
    cam_id = entity_id(hass, "camera", "aabbccddee01-camera")
    assert cam_id == "camera.porch"
    st = hass.states.get(cam_id)
    assert st.attributes["friendly_name"] == "Porch"
    assert st.attributes["logged_in"] is True
    assert st.attributes["anycam_id"] == "c1"
    assert st.attributes["ingress_path"] == "/api/hassio_ingress/abc"
    garage = hass.states.get(entity_id(hass, "camera", "id-c2-camera"))
    assert garage.attributes["logged_in"] is False
    for domain, uid in [("binary_sensor", "aabbccddee01-motion"), ("binary_sensor", "aabbccddee01-recording"),
                        ("binary_sensor", "aabbccddee01-online"), ("binary_sensor", "aabbccddee01-logged-in"),
                        ("binary_sensor", "aabbccddee01-zone-driveway"), ("switch", "aabbccddee01-record"),
                        ("event", "aabbccddee01-events")]:
        assert entity_id(hass, domain, uid), uid
    dev = device(hass, "aabbccddee01")
    assert dev.name == "Porch" and dev.manufacturer == "Hikvision"
    # the integration tells AnyCam its version, so AnyCam can end its restart notice
    manifest = json.loads((Path(__file__).parent / "custom_components" / "anycam" / "manifest.json").read_text())
    assert anycam.headers[0].get("X-AnyCam-Integration") == manifest["version"]


async def test_stream_and_picture_come_from_anycam(hass: HomeAssistant, anycam) -> None:
    from homeassistant.components.camera import async_get_image, async_get_stream_source
    await setup_entry(hass, anycam)
    assert await async_get_stream_source(hass, "camera.porch") == "rtsp://anycam:pw@127.0.0.1:28554/c1"
    img = await async_get_image(hass, "camera.porch")
    assert img.content == b"\xff\xd8c1"
    garage = entity_id(hass, "camera", "id-c2-camera")
    assert await async_get_stream_source(hass, garage) is None


# ── D11: state, events, the switch ───────────────────────────────────────────
async def test_motion_zone_and_events_follow_anycam(hass: HomeAssistant, anycam) -> None:
    await setup_entry(hass, anycam)
    motion = entity_id(hass, "binary_sensor", "aabbccddee01-motion")
    zone = entity_id(hass, "binary_sensor", "aabbccddee01-zone-driveway")
    assert hass.states.get(motion).state == "off"
    anycam.state["cameras"][0].update(motion=True, recording=True, zones_active=["Driveway"])
    await anycam.push({"type": "state", **anycam.state})
    assert await wait_for(hass, lambda: hass.states.get(motion).state == "on")
    assert hass.states.get(zone).state == "on"
    ev = entity_id(hass, "event", "aabbccddee01-events")
    await anycam.push({"type": "event", "camera": "c1", "key": "aabbccddee01", "event": "recording_saved",
                       "data": {"file": "/media/anycam/a.mp4",
                                "media_content_id": "media-source://media_source/local/anycam/a.mp4"}})
    assert await wait_for(hass, lambda: hass.states.get(ev).attributes.get("event_type") == "recording_saved")
    assert hass.states.get(ev).attributes["media_content_id"].endswith("anycam/a.mp4")


async def test_switch_arms_the_camera(hass: HomeAssistant, anycam) -> None:
    await setup_entry(hass, anycam)
    sw = entity_id(hass, "switch", "aabbccddee01-record")
    await hass.services.async_call("switch", "turn_on", {"entity_id": sw}, blocking=True)
    assert ("/api/ha/arm/c1", {"enabled": True}) in anycam.posts


async def test_offline_anycam_makes_entities_unavailable(hass: HomeAssistant, anycam) -> None:
    await setup_entry(hass, anycam)
    for ws in anycam.sockets:
        await ws.close()
    assert await wait_for(hass, lambda: hass.states.get("camera.porch").state == "unavailable")


# ── names both ways; cards and zones that go ─────────────────────────────────
async def test_rename_in_anycam_renames_the_device(hass: HomeAssistant, anycam) -> None:
    await setup_entry(hass, anycam)
    anycam.state["cameras"][0]["name"] = "Front porch"
    await anycam.push({"type": "state", **anycam.state})
    reg = dr.async_get(hass)
    assert await wait_for(hass, lambda: device(hass, "aabbccddee01").name == "Front porch")
    assert await wait_for(hass, lambda: hass.states.get("camera.porch").attributes["friendly_name"] == "Front porch")


async def test_device_rename_in_ha_renames_the_card(hass: HomeAssistant, anycam) -> None:
    await setup_entry(hass, anycam)
    reg = dr.async_get(hass)
    dev = device(hass, "aabbccddee01")
    reg.async_update_device(dev.id, name_by_user="Side door")
    assert await wait_for(hass, lambda: ("/api/ha/rename/c1", {"name": "Side door"}) in anycam.posts)
    assert await wait_for(hass, lambda: reg.async_get(dev.id).name == "Side door")
    assert reg.async_get(dev.id).name_by_user is None


async def test_camera_rename_in_ha_renames_the_card(hass: HomeAssistant, anycam) -> None:
    await setup_entry(hass, anycam)
    reg = er.async_get(hass)
    reg.async_update_entity("camera.porch", name="Patio")
    assert await wait_for(hass, lambda: ("/api/ha/rename/c1", {"name": "Patio"}) in anycam.posts)
    assert reg.async_get("camera.porch").name is None
    assert await wait_for(hass, lambda: device(hass, "aabbccddee01").name == "Patio")


async def test_removed_card_and_zone_take_their_entities(hass: HomeAssistant, anycam) -> None:
    await setup_entry(hass, anycam)
    zone = entity_id(hass, "binary_sensor", "aabbccddee01-zone-driveway")
    assert zone
    anycam.state["cameras"][0]["zones"] = []
    anycam.state["cameras"] = anycam.state["cameras"][:1]
    await anycam.push({"type": "state", **anycam.state})
    reg = dr.async_get(hass)
    assert await wait_for(hass, lambda: device(hass, "id-c2") is None)
    assert await wait_for(hass, lambda: entity_id(hass, "binary_sensor", "aabbccddee01-zone-driveway") is None)
    assert entity_id(hass, "camera", "aabbccddee01-camera")


async def test_new_card_adds_a_device(hass: HomeAssistant, anycam) -> None:
    await setup_entry(hass, anycam)
    anycam.state["cameras"].append(cam("c3", "aabbccddee03", "Shed"))
    await anycam.push({"type": "state", **anycam.state})
    assert await wait_for(hass, lambda: entity_id(hass, "camera", "aabbccddee03-camera") is not None)


async def test_unload(hass: HomeAssistant, anycam) -> None:
    entry = await setup_entry(hass, anycam)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


# ── 4.4.4: AnyCam uninstalled, the integration offers to remove itself ───────
from types import SimpleNamespace

from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

ISSUE = "addon_removed"
CLEANUP = "custom_components.anycam.cleanup"


def issue(hass):
    return ir.async_get(hass).async_get_issue(DOMAIN, ISSUE)


def fake_folder(tmp_path: Path) -> Path:
    """A stand-in for custom_components/anycam, so a test never deletes the real copy."""
    folder = tmp_path / "custom_components" / "anycam"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text("{}")
    (tmp_path / "custom_components" / "other").mkdir()
    return folder


def unreachable_entry(hass) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN,
                            data={"host": "127.0.0.1", "port": 9, "token": TOKEN})
    entry.add_to_hass(hass)
    return entry


async def test_uninstalled_anycam_raises_the_repair_issue(hass: HomeAssistant, socket_enabled) -> None:
    entry = unreachable_entry(hass)
    with patch(f"{CLEANUP}.addon_installed", return_value=False):
        await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    found = issue(hass)
    assert found is not None and found.is_fixable and found.severity is ir.IssueSeverity.WARNING


@pytest.mark.parametrize("installed", [True, None])
async def test_stopped_or_unknown_raises_no_issue(hass: HomeAssistant, socket_enabled, installed) -> None:
    entry = unreachable_entry(hass)
    with patch(f"{CLEANUP}.addon_installed", return_value=installed):
        await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert issue(hass) is None


async def test_connected_anycam_clears_the_issue(hass: HomeAssistant, anycam) -> None:
    ir.async_create_issue(hass, DOMAIN, ISSUE, is_fixable=True,
                          severity=ir.IssueSeverity.WARNING, translation_key=ISSUE)
    await setup_entry(hass, anycam)
    assert issue(hass) is None


async def test_watch_finds_anycam_gone_while_running(hass: HomeAssistant, anycam) -> None:
    with patch(f"{CLEANUP}.CHECK_EVERY_S", 0.05), \
         patch(f"{CLEANUP}.addon_installed", return_value=False):
        await setup_entry(hass, anycam)
        assert issue(hass) is None              # connected: never asks
        await anycam.stop()
        assert await wait_for(hass, lambda: issue(hass) is not None)


async def test_supervisor_list_decides(hass: HomeAssistant) -> None:
    from custom_components.anycam import cleanup
    assert cleanup.is_anycam_slug("2589d87f_camera_discovery")
    assert cleanup.is_anycam_slug("local_camera_discovery")
    assert not cleanup.is_anycam_slug("core_samba")
    # 4.7.0 (F14): the AnyCam (Beta) add-on counts as AnyCam
    assert cleanup.is_anycam_slug("2589d87f_camera_discovery_beta")
    assert not cleanup.is_anycam_slug("x_camera_discovery_betas")
    assert not cleanup.is_anycam_slug("x_camera_discovery2")

    def client(slugs=None, fail=False):
        async def listing():
            if fail:
                raise RuntimeError("no Supervisor")
            return [SimpleNamespace(slug=s) for s in slugs]
        return SimpleNamespace(addons=SimpleNamespace(list=listing))

    async def ask(c, hassio=True):
        with patch(f"{CLEANUP}._is_hassio", return_value=hassio), \
             patch("homeassistant.components.hassio.get_supervisor_client", return_value=c):
            return await cleanup.addon_installed(hass)

    assert await ask(client(["core_samba", "2589d87f_camera_discovery"])) is True
    assert await ask(client(["core_samba"])) is False
    assert await ask(client(["core_samba", "2589d87f_camera_discovery_beta"])) is True
    assert await ask(client(fail=True)) is None
    assert await ask(client(["core_samba"]), hassio=False) is None


async def start_fix(hass, hass_client):
    assert await async_setup_component(hass, "repairs", {})
    await hass.async_block_till_done()       # repairs finds anycam's repairs.py
    client = await hass_client()
    resp = await client.post("/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": ISSUE})
    assert resp.status == 200, await resp.text()
    data = await resp.json()
    assert data["step_id"] == "confirm"
    return client, data["flow_id"]


async def test_fix_removes_entries_and_files(hass: HomeAssistant, hass_client, tmp_path, socket_enabled) -> None:
    folder = fake_folder(tmp_path)
    (folder.parent / ".anycam-new").mkdir()
    entry = unreachable_entry(hass)
    with patch(f"{CLEANUP}.FOLDER", folder), patch(f"{CLEANUP}.addon_installed", return_value=False), \
         patch("custom_components.anycam.repairs.persistent_notification.async_create") as notice:
        await hass.config_entries.async_setup(entry.entry_id)
        assert issue(hass) is not None
        client, flow_id = await start_fix(hass, hass_client)
        resp = await client.post(f"/api/repairs/issues/fix/{flow_id}", json={})
        assert (await resp.json())["type"] == "create_entry"
        await hass.async_block_till_done()
    assert hass.config_entries.async_entries(DOMAIN) == []
    assert not folder.exists() and not (folder.parent / ".anycam-new").exists()
    assert (folder.parent / "other").is_dir()             # nothing else is touched
    assert issue(hass) is None
    notice.assert_called_once()
    assert notice.call_args.kwargs["notification_id"] == "anycam_removed"


async def test_fix_stops_when_anycam_is_back(hass: HomeAssistant, hass_client, tmp_path, socket_enabled) -> None:
    folder = fake_folder(tmp_path)
    entry = unreachable_entry(hass)
    with patch(f"{CLEANUP}.FOLDER", folder), patch(f"{CLEANUP}.addon_installed", return_value=True):
        await hass.config_entries.async_setup(entry.entry_id)   # installed but stopped: retries
        # the issue was raised earlier; AnyCam was installed again before the press
        ir.async_create_issue(hass, DOMAIN, ISSUE, is_fixable=True,
                              severity=ir.IssueSeverity.WARNING, translation_key=ISSUE)
        client, flow_id = await start_fix(hass, hass_client)
        resp = await client.post(f"/api/repairs/issues/fix/{flow_id}", json={})
        data = await resp.json()
    assert data["type"] == "abort" and data["reason"] == "addon_back"
    assert folder.is_dir() and hass.config_entries.async_entries(DOMAIN) == [entry]


async def test_remove_refuses_any_other_folder(hass: HomeAssistant, tmp_path) -> None:
    from custom_components.anycam import cleanup
    wrong = tmp_path / "config" / "anycam"
    wrong.mkdir(parents=True)
    assert await cleanup.async_remove_integration(hass, wrong) is False
    assert wrong.is_dir()

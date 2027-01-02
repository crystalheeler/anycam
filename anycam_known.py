"""5.0.0-rc19: a camera AnyCam knows, found at a new network address.

CrystalHeeler, 2027-01-02: AnyCam asks, it never restores by itself. When a scan
makes a card for a device whose MAC address AnyCam knows from another address,
one message on the home page covers all its cameras: Restore settings or Start
fresh. One notification for each device goes to the phones, when the scan finds
it. Until the answer nothing changes.

  Restore settings  the names, the motion, recording and zone settings, motion
                    detection on or off, the "lost video" alert choice, and the
                    place on the page. Old cards that are still there are replaced.
  Start fresh       everything stays as it is, old cards too, and AnyCam does not
                    ask again for this device at this address.

A recorder shows its channels only after its password is entered, so its message
asks for that first. While an old card still gets video the camera has not moved
(one MAC address can have two addresses): no message.

What was known is kept with the question in known_cameras.json, so that it cannot
be lost while the question is open. It comes from the old cards, the removed cards
(which keep their settings since 5.0.0-rc19), and the copies of the motion settings
(anycam_backup.py) for cards that were removed before that.

anycam_scan.py imports this file, so it must not import it back.
"""
import asyncio
import json
import logging
import re
import time
from pathlib import Path

import aiohttp
from aiohttp import web

import anycam_backup
import anycam_feed
import anycam_motion
from anycam_host import read_store, write_store

log = logging.getLogger("anycam")

# Taken from camera_discovery.py at start-up (anycam_host.bind).
NEEDS = ('CAMERAS', 'DATA_DIR', 'REMOVED_CAMERAS', '_SNAP', '_card_key', '_stop_removed',
         'card_places', 'cards_put_back', 'save_cameras', 'self_slug')

TAG = "anycam_known_"
PICTURE_FRESH_S = 30.0          # an old card with a picture this new still gets video

_STATE: dict = {"offers": {}, "answered": {}, "loaded": False}   # answered: MAC -> address
_LOCK = asyncio.Lock()
_TASKS: set = set()


def _known_file() -> Path:
    return Path(DATA_DIR) / "known_cameras.json"


def _known_load() -> None:
    """Read the open questions once. Blocking (small file)."""
    if _STATE["loaded"]:
        return
    _STATE["loaded"] = True
    data = read_store(_known_file())
    if not isinstance(data, dict):
        return
    offers, answered = data.get("offers"), data.get("answered")
    for mac, o in (offers.items() if isinstance(offers, dict) else []):
        if isinstance(o, dict) and o.get("ip") and isinstance(o.get("items"), list):
            _STATE["offers"][str(mac)] = o
    if isinstance(answered, dict):
        _STATE["answered"].update({str(k): str(v) for k, v in answered.items()})


async def _known_save() -> None:
    text = json.dumps({"offers": _STATE["offers"], "answered": _STATE["answered"]}, indent=1)
    try:
        await asyncio.to_thread(write_store, _known_file(), text)
    except OSError as ex:
        log.warning(f"Known camera: could not save {_known_file().name}: {ex}")


# ── What AnyCam knows about a device ─────────────────────────────────────────
def own_name(name: object, old: dict) -> str:
    """The name worth giving back, or "" when AnyCam made it from the address or the brand."""
    name = str(name or "").strip()
    ip, brand = str(old.get("ip") or ""), str(old.get("manufacturer") or old.get("brand") or "")
    made = {"", ip, str(old.get("hostname") or ""), brand, f"{brand} ch{old.get('channel') or ''}"}
    if name in made or (ip and name.startswith(ip + ":")):
        return ""
    return name


def kept_settings(camera_id: str, cam: dict) -> dict:
    """What a removed card keeps besides its details, for the day it comes back elsewhere."""
    return {"entry": anycam_motion._settings_entry(camera_id, cam),
            "alert": anycam_feed.alert_choice(camera_id), "at": time.time()}


def _item(cam: dict, kept: dict) -> dict:
    return {"id": cam.get("id") or "", "key": cam.get("key") or _card_key(cam), "channel": str(cam.get("channel") or ""),
            "port": str(cam.get("port") or ""), "name": own_name(cam.get("name"), cam),
            "entry": kept.get("entry"), "alert": kept.get("alert") or "global"}


def _from_copy(entry: dict, ip: str) -> dict:
    port = entry["key"].split("#")[0].rpartition(":")[2]
    return {**_item({**entry, "ip": ip, "port": port}, {"entry": entry}),
            "alert": anycam_feed.alert_choice(str(entry.get("id") or ""))}


def _worth(item: dict) -> bool:
    return bool(item["name"] or item["entry"] or item["alert"] != "global")


def _copies_of(mac: str, copies: list[dict]) -> dict[str, tuple[float, dict]]:
    """address -> (when last saved, {(channel, port): item}) from the copies, newest first."""
    out: dict[str, tuple[float, dict]] = {}
    for copy in copies:
        for entry in copy["cameras"]:
            if anycam_backup.normal_mac(entry.get("mac")) != mac:
                continue
            ip = entry["key"].split("#")[0].rpartition(":")[0]
            items = out.setdefault(ip, (copy["saved"].timestamp(), {}))[1]
            item = _from_copy(entry, ip)
            items.setdefault((item["channel"], item["port"]), item)
    return out


def remembered(mac: str, ip: str, copies: list[dict]) -> tuple[str, list[dict]] | None:
    """(the address before, its cameras) of a device now at `ip`; None when it has not moved."""
    cards = [c for c in list(CAMERAS.values())
             if c.get("ip") != ip and anycam_backup.normal_mac(c.get("mac_addr")) == mac]
    if cards:
        at = _STATE["answered"].get(mac)
        was = at if any(c["ip"] == at for c in cards) else cards[-1]["ip"]
        return was, [_item(c, kept_settings(c["id"], c)) for c in cards if c["ip"] == was]
    gone: dict[str, list[dict]] = {}
    for c in REMOVED_CAMERAS.values():
        if c.get("ip") and anycam_backup.normal_mac(c.get("mac_addr")) == mac:
            gone.setdefault(c["ip"], []).append(c)
    saved = _copies_of(mac, copies)
    last = {addr: when for addr, (when, _items) in saved.items()}
    for addr, cams in gone.items():
        last[addr] = max([last.get(addr, 0.0)] + [(c.get("kept") or {}).get("at") or 0.0 for c in cams])
    if not last:
        return None
    was = max(last, key=last.get)
    if was == ip:
        return None                     # its newest settings are from this very address
    items = dict(saved.get(was, (0.0, {}))[1])
    for c in gone.get(was, []):
        key = (str(c.get("channel") or ""), str(c.get("port") or ""))
        if c.get("kept"):
            items[key] = _item(c, c["kept"])
        else:                           # removed before 5.0.0-rc19: its settings are in a copy
            old = items.get(key) or {}
            items[key] = _item(c, {"entry": old.get("entry"),
                                   "alert": anycam_feed.alert_choice(c["id"])})
    return was, list(items.values())


# ── The question ─────────────────────────────────────────────────────────────
def _gets_video(camera_id: str) -> bool:
    shot = (_SNAP.get(camera_id) or {}).get("frame_time") or 0
    return anycam_feed.receiving(camera_id) or bool(shot and time.monotonic() - shot < PICTURE_FRESH_S)


def _still_there(mac: str, ip: str) -> bool:
    """An old card of this device, at another address, gets video: it has not moved."""
    return any(_gets_video(cid) for cid, c in list(CAMERAS.items())
               if c.get("ip") != ip and anycam_backup.normal_mac(c.get("mac_addr")) == mac)


def _cards(mac: str, offer: dict) -> list[dict]:
    return [c for c in list(CAMERAS.values()) if c.get("ip") == offer["ip"]
            and anycam_backup.normal_mac(c.get("mac_addr")) in ("", mac)]


def _pairs(mac: str, offer: dict) -> list[tuple[dict, dict]]:
    """(new card, what is known of it): the same channel, and the same port when two share it."""
    out, used = [], set()
    for cam in _cards(mac, offer):
        if cam.get("status") == "needs_credentials":
            continue
        same = [i for i in offer["items"] if not i.get("done") and id(i) not in used
                and i["channel"] == str(cam.get("channel") or "")]
        hit = [i for i in same if i["port"] == str(cam.get("port") or "")]
        item = hit[0] if hit else same[0] if len(same) == 1 else None
        if item is not None:
            used.add(id(item))
            out.append((cam, item))
    return out


def _device(items: list[dict]) -> str:
    """"Front yard", or "Front yard and 4 more"."""
    names = [i["name"] or (i.get("entry") or {}).get("name") or i["id"] for i in items]
    return names[0] + (f" and {len(names) - 1} more" if len(names) > 1 else "")


def view() -> list[dict]:
    """The open questions, for the page."""
    out = []
    for mac, offer in _STATE["offers"].items():
        cards = _cards(mac, offer)
        if not cards or _still_there(mac, offer["ip"]):
            continue
        pairs = _pairs(mac, offer)
        login = not pairs and any(c.get("status") == "needs_credentials" for c in cards)
        if not pairs and not login:
            continue                    # a recorder's channels are still being read
        items = [i for _c, i in pairs] or [i for i in offer["items"] if not i.get("done")]
        out.append({"id": mac, "ip": offer["ip"], "was": offer["was"], "login": login,
                    "names": [_device([i]) for i in items],
                    "cameras": [c["id"] for c, _i in pairs],
                    "watched": _watched(items) and not (pairs and all(
                        anycam_motion._motion_state(c["id"])["enabled"] for c, _i in pairs)),
                    "old_cards": sum(len(_old_cards(mac, offer, i)) for i in items)})
    return out


async def found(new_ids: list[str], macs: dict[str, str] | None = None) -> None:
    """A scan made these cards. Ask about each device AnyCam knows from another address."""
    try:
        async with _LOCK:
            await _found(new_ids, macs or {})
    except (OSError, ValueError, KeyError, TypeError) as ex:     # never the scan's problem
        log.warning(f"Known camera: the check after the scan failed: {type(ex).__name__}: {ex}")


async def _found(new_ids: list[str], macs: dict[str, str]) -> None:
    await asyncio.to_thread(_known_load)
    devices: dict[str, str] = {}
    for cid in new_ids:
        cam = CAMERAS.get(cid) or {}
        mac = anycam_backup.normal_mac(cam.get("mac_addr") or macs.get(cam.get("ip") or ""))
        if mac and cam.get("ip"):
            devices[mac] = cam["ip"]
    copies = None
    for mac, ip in devices.items():
        offer = _STATE["offers"].get(mac)
        if _STATE["answered"].get(mac) == ip or (offer and offer["ip"] == ip) or _still_there(mac, ip):
            continue
        if offer:                       # it moved again before the answer: what was known still counts
            was, items = offer["was"] if offer["was"] != ip else offer["ip"], offer["items"]
        else:
            if copies is None:
                copies = await asyncio.to_thread(anycam_backup.read_folder, anycam_motion._settings_copy_dir())
            known = remembered(mac, ip, copies)
            if known is None:
                continue
            was, items = known[0], [i for i in known[1] if _worth(i)]
        if not items:
            continue
        items = json.loads(json.dumps(items))       # a copy of its own: the old card may still change
        _STATE["offers"][mac] = {"ip": ip, "was": was, "items": items}
        await _known_save()
        log.info(f"Known camera: {_device(items)} ({mac}) was at {was} and is now at {ip}; "
                 f"asking whether to restore the settings")
        login = any(c.get("status") == "needs_credentials" for c in _cards(mac, _STATE["offers"][mac]))
        task = asyncio.get_running_loop().create_task(_tell(mac, items, login))
        _TASKS.add(task)
        task.add_done_callback(_TASKS.discard)


def _watched(items: list[dict]) -> bool:
    return any((i["entry"] or {}).get("armed") for i in items)


def phone_text(items: list[dict], login: bool) -> tuple[str, str]:
    them = "them" if len(items) > 1 else "it"
    return (f"AnyCam: {_device(items)} found at a new address",
            (f"Motion detection is off on {them} until you choose Restore settings in AnyCam."
             if _watched(items) else "Open AnyCam to restore the settings.")
            + (" Enter the password there first." if login else ""))


async def _tell(mac: str, items: list[dict], login: bool) -> None:
    """One notification on every phone and tablet with the Home Assistant app."""
    title, message = phone_text(items, login)
    try:
        services = await anycam_feed.phones()
        panel = "/app/" + await self_slug()
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as ex:
        log.warning(f"Known camera: no notification: {type(ex).__name__}: {ex}")
        return
    log.info(f"Known camera: \"{title}\", phones: {', '.join(services) or 'none'}")
    data = {"tag": TAG + re.sub(r"\W", "_", mac), "url": panel, "clickAction": panel}
    for svc in services:
        try:
            await anycam_motion._ha_api("POST", f"services/notify/{svc}",
                                        {"title": title, "message": message, "data": data})
        except (aiohttp.ClientError, asyncio.TimeoutError) as ex:
            log.warning(f"Known camera: notify.{svc} failed: {ex}")


# ── The answer ───────────────────────────────────────────────────────────────
def _old_cards(mac: str, offer: dict, item: dict) -> list[str]:
    """The cards this camera still has at its addresses before; never one that gets video."""
    return [cid for cid, c in list(CAMERAS.items())
            if c.get("ip") != offer["ip"] and anycam_backup.normal_mac(c.get("mac_addr")) == mac
            and (cid == item["id"] or (str(c.get("channel") or "") == item["channel"]
                                       and str(c.get("port") or "") == item["port"]))
            and not _gets_video(cid)]


async def _restore(mac: str, offer: dict, cam: dict, item: dict) -> list[str]:
    """Give one new card what its old one had, and take the old card away."""
    cid, problems = cam["id"], []
    if item["name"]:
        cam["name"] = item["name"]
    cam["user_saved"] = True
    if item["entry"]:
        problems = await anycam_motion._restore_apply(cid, item["entry"])
    await asyncio.to_thread(anycam_feed.set_alert, cid, item["alert"])
    item["done"] = True
    for old in _old_cards(mac, offer, item):
        CAMERAS.pop(old)
        await _stop_removed(old)
        anycam_motion._motion_state(old)["enabled"] = False     # it lives on in the new card
        log.info(f"Known camera: the old card {old} is replaced by {cid}")
    log.info(f"Known camera: settings of {_device([item])} restored to {cid}"
             + (f", with problems: {'; '.join(problems)}" if problems else ""))
    return problems


async def answer(mac: str, restore: bool, only: list[str] | None = None) -> dict | None:
    """Restore settings (all its cameras, or `only` these) or Start fresh. None: no such question."""
    async with _LOCK:
        await asyncio.to_thread(_known_load)
        offer = _STATE["offers"].get(mac)
        if offer is None:
            return None
        done, problems, moved = [], {}, {}
        if restore:
            places = card_places()              # before the old cards go
            for cam, item in _pairs(mac, offer):
                if only is not None and cam["id"] not in only:
                    continue
                bad = await _restore(mac, offer, cam, item)
                done.append(cam["id"])
                moved[item.get("key") or ""] = _card_key(cam)
                if bad:
                    problems[cam["id"]] = bad
            if done:
                cards_put_back(places, moved)
                save_cameras()
                await asyncio.to_thread(anycam_motion._motion_save)
        else:
            log.info(f"Known camera: start fresh with {_device(offer['items'])} at {offer['ip']}")
        if not restore or (done and not _pairs(mac, offer)):
            _STATE["offers"].pop(mac)
            _STATE["answered"][mac] = offer["ip"]
        await _known_save()
        return {"restored": done, "problems": problems}


async def api_known(request: web.Request) -> web.Response:
    """GET /api/known: the open questions.
    POST {"id", "action": "restore" | "fresh", "cameras": [ids]}: the answer; no
    "cameras" means all of them."""
    if request.method == "POST":
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"error": "JSON body required"}, status=400)
        body = body if isinstance(body, dict) else {}
        action, only = body.get("action"), body.get("cameras")
        if action not in ("restore", "fresh") or not isinstance(body.get("id"), str):
            return web.json_response({"error": "id and action (restore or fresh) required"}, status=400)
        if only is not None and (action == "fresh" or not isinstance(only, list)
                                 or not all(isinstance(c, str) for c in only)):
            return web.json_response({"error": "cameras must be a list of camera ids"}, status=400)
        try:
            result = await answer(body["id"], action == "restore", only)
        except OSError as ex:
            log.warning(f"Known camera: could not save the answer: {ex}")
            return web.json_response({"error": f"could not save: {ex}"}, status=500)
        if result is None:
            return web.json_response({"error": "already answered"}, status=404)
        return web.json_response({**result, "offers": view()})
    await asyncio.to_thread(_known_load)
    return web.json_response({"offers": view()})


def add_known_routes(app: web.Application) -> None:
    app.router.add_get("/api/known", api_known)
    app.router.add_post("/api/known", api_known)

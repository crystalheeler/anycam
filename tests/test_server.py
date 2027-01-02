"""Server-side behaviour tests for AnyCam.

Runs the REAL functions and handlers from camera_discovery.py against
stand-ins: a fake go2rtc that reproduces the behaviour read from go2rtc
v1.9.14's source, fake ffmpeg processes, and a fake Home Assistant API.
No camera, no ffmpeg and no network are needed.

Run:  python tests/test_server.py        (or tests/run_tests.py for everything)
Exit code 0 = every check passed.
"""
import asyncio
import collections
import hashlib
import importlib.util
import json
import logging
import os
import re
import sys
import textwrap
import time
from pathlib import Path
from urllib.parse import parse_qs

import tempfile

REPO = Path(__file__).resolve().parent.parent
SCRATCH = Path(tempfile.mkdtemp(prefix="anycam-tests-"))   # files the tests write
os.environ["INGRESS_PATH"] = "/api/hassio_ingress/TESTTOKEN"

sys.path.insert(0, str(REPO))            # camera_discovery imports its sibling files
from anycam_modules import MODULES


def repo_source() -> str:
    """The add-on's Python source, every file joined."""
    return "\n".join((REPO / m).read_text(encoding="utf-8") for m in MODULES)


spec = importlib.util.spec_from_file_location("cd", REPO / "camera_discovery.py")
_main = importlib.util.module_from_spec(spec)
spec.loader.exec_module(_main)
_PARTS = [_main] + [sys.modules[Path(m).stem] for m in MODULES[1:] if Path(m).stem in sys.modules]


class _AddOn:
    """The add-on's files seen as one namespace, as before the module split.

    Reading finds a name in whichever file defines it. Writing replaces it in
    every file that holds it, so a test's stand-in reaches every caller: a
    function that moved to another file looks the name up in that file.
    """

    def __getattr__(self, name):
        for part in _PARTS:
            if name in vars(part):
                return vars(part)[name]
        raise AttributeError(name)

    def __setattr__(self, name, value):
        for part in [p for p in _PARTS if name in vars(p)] or [_main]:
            setattr(part, name, value)


cd = _AddOn()

import aiohttp
from aiohttp import web, WSMsgType
from aiohttp.test_utils import make_mocked_request
from cryptography.fernet import Fernet

cd._FERNET = Fernet(Fernet.generate_key())   # never touch /data/secret.key
# 3.0.1: the scan and the add-on's first-start settings write runtime.json;
# keep it in the scratch folder, never in /data (C:\data on Windows).
cd.DATA_DIR = SCRATCH


async def _disk_ok(path):
    return True


REAL_DISK_ALLOWED = cd.disk_recording_allowed       # C37: tested in test_430 with a fake disk
cd.disk_recording_allowed = _disk_ok
# B96 moved the motion explanations (one picture, passing light, ...) to DEBUG;
# the checks read them, so the tests run with DEBUG on. A check of a level
# turns it off for itself.
cd._level_filter.debug_until = float("inf")
cd.RUNTIME_FILE = SCRATCH / "runtime.json"
cd.REMOVED_FILE = SCRATCH / "removed_cameras.json"   # 3.7.5-rc2.0
cd.GATE_DIR = SCRATCH / "gate"     # 3.8.1 (C26): the connection gate's records, fresh per run
cd.SETTINGS_COPY_DIR = SCRATCH / "settings"   # 3.8.3 (C27): never /media on this PC


def _scene_jpegs():
    """A textured 704x480 scene, and the same scene with a person-sized
    block covering 8% of it, as real JPEGs (the 2.6.6 detector decodes)."""
    import io as _io, random as _r
    from PIL import Image as _I, ImageDraw as _D
    _r.seed(3)
    img = _I.new("RGB", (704, 480), (90, 110, 80))
    d = _D.Draw(img)
    for _ in range(400):
        x, y = _r.randrange(704), _r.randrange(480); r = _r.randrange(5, 60)
        d.rectangle([x, y, x + r, y + r // 2], fill=tuple(_r.randrange(40, 220) for _ in range(3)))

    def enc(i):
        b = _io.BytesIO(); i.save(b, "JPEG", quality=45); return b.getvalue()
    busy = img.copy(); _D.Draw(busy).rectangle([300, 120, 400, 390], fill=(30, 30, 40))
    return enc(img), enc(busy)


SCENE, SCENE_PERSON = _scene_jpegs()

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"  [{detail}]" if detail and not cond else ""))


class LogCapture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


CAP = LogCapture()
cd.log.addHandler(CAP)
cd.log.setLevel(logging.DEBUG)

TRICKY_PASS = "p@ss&w+rd #50% x"
BIG = os.urandom(5 * 1024 * 1024)   # larger than aiohttp's 4 MiB default


def camera(**kw):
    base = {"id": "cam1", "ip": "10.0.0.33", "port": 554,
            "stream_codec": "hevc",
            "stream_url": "rtsp://10.0.0.33:554/Streaming/Channels/101",
            "credentials": cd.encrypt_creds("admin", TRICKY_PASS),
            "stream_profiles": [
                {"url": "rtsp://10.0.0.33:554/Streaming/Channels/101",
                 "stream_codec": "hevc"},
                {"url": "rtsp://10.0.0.33:554/Streaming/Channels/102",
                 "stream_codec": "mjpeg"},
            ]}
    base.update(kw)
    return base


# ── A. pure functions ─────────────────────────────────────────────────────────
def test_pure():
    print("\n[A] pure functions")
    raw = cd._go2rtc_config()
    conf = json.loads(raw)
    check("config is inline JSON (starts with '{')", raw.startswith("{"))
    check("config: exact module allowlist (B47/B49: ffmpeg and exec; 4.6.0, C21: mjpeg)",
          conf["app"]["modules"] == ["api", "ws", "rtsp", "webrtc", "mp4", "mjpeg", "ffmpeg", "exec"],
          str(conf["app"]["modules"]))
    check("config: echo/expr absent; exec only behind the API password (local_auth)",
          not {"echo", "expr"} & set(conf["app"]["modules"]) and conf["api"]["local_auth"] is True)
    check("config: API on 127.0.0.1:28984",
          conf["api"]["listen"] == "127.0.0.1:28984", conf["api"]["listen"])
    check("config: RTSP server on 127.0.0.1 only, with a password (3.3.0, C4)",
          conf["rtsp"]["listen"] == "127.0.0.1:28554" and conf["rtsp"]["username"] == "anycam"
          and len(conf["rtsp"]["password"]) >= 24, str(conf["rtsp"]))
    check("config: WebRTC on :28555", conf["webrtc"]["listen"] == ":28555")
    check("config: log level warn", conf["log"]["level"] == "warn")

    a = cd._go2rtc_stream_name("10.0.0.33:554", 0)
    b = cd._go2rtc_stream_name("10_1_1_33_554", 0)
    check("stream name deterministic", a == cd._go2rtc_stream_name("10.0.0.33:554", 0))
    check("stream name URL-safe", all(c.isalnum() or c == "_" for c in a), a)
    check("punctuation-only id difference does not collide", a != b, f"{a} vs {b}")

    url, codec, reason = cd._go2rtc_profile_source(camera(), 0)
    check("profile 0 (HEVC RTSP) eligible", url is not None and reason == "ok", reason)
    check("profile 0 URL carries credentials",
          url is not None and url.startswith("rtsp://admin:") and "@10.0.0.33" in url, str(url))
    url, codec, reason = cd._go2rtc_profile_source(camera(), 1)
    check("profile 1 (MJPEG) rejected", url is None and "MJPEG" in reason, reason)
    url, _, reason = cd._go2rtc_profile_source(camera(), 5)
    check("out-of-range profile rejected", url is None, reason)
    url, _, reason = cd._go2rtc_profile_source(camera(), -1)
    check("negative profile rejected", url is None, reason)
    url, _, reason = cd._go2rtc_profile_source(camera(display="webrtc"), 0)
    check("non-RTSP display type rejected", url is None, reason)
    url, _, reason = cd._go2rtc_profile_source(
        camera(stream_profiles=[{"url": "http://10.0.0.22/video.mjpg", "stream_codec": "h264"}]), 0)
    check("HTTP profile rejected", url is None, reason)
    legacy = camera(stream_profiles=[], stream_url="rtsp://10.0.0.73:8765/live",
                    sub_stream_url="rtsp://10.0.0.73:8765/sub", sub_stream_codec="h264")
    url0, _, r0 = cd._go2rtc_profile_source(legacy, 0)
    url1, _, r1 = cd._go2rtc_profile_source(legacy, 1)
    check("pre-stream_profiles camera: main resolves",
          url0 is not None and url0.endswith("@10.0.0.73:8765/live#backchannel=0"), str(url0))
    check("pre-stream_profiles camera: sub resolves",
          url1 is not None and url1.endswith("@10.0.0.73:8765/sub#backchannel=0"), str(url1))


# ── fake go2rtc ───────────────────────────────────────────────────────────────
class FakeGo2rtc:
    def __init__(self):
        self.puts, self.patches, self.gets = [], [], 0
        self.registered = {}
        self.ws_srcs = []
        self.ws_closed = asyncio.Event()
        self.put_status, self.put_body = 400, "config file disabled"
        self.runner = None

    async def api(self, request):
        return web.json_response({"version": "fake"})

    async def streams(self, request):
        # Go semantics: url.ParseQuery turns '+' into ' ', like parse_qs.
        # raw_query_string: the bytes on the wire. query_string is already
        # percent-decoded by yarl, and decoding it again double-decodes.
        raw = request.rel_url.raw_query_string
        q = {k: v[0] for k, v in parse_qs(raw).items()}
        # 3.8.2 (B65): go2rtc 1.9.14 internal/streams/handlers.go Validate, on
        # every source added through the API. 3.8.1's gate source failed it.
        if request.method in ("PUT", "PATCH") and q.get("src"):
            src = q["src"]
            if src.split(":", 1)[0] in ("exec", "echo", "expr"):
                return web.Response(status=400, text="streams: source from insecure producer")
            if any(c.isspace() for c in src):
                return web.Response(status=400, text="streams: source with spaces may be insecure")
        if request.method == "PUT":
            self.puts.append((raw, q.get("name"), q.get("src")))
            self.registered[q["name"]] = q["src"]      # created before persisting
            return web.Response(status=self.put_status, text=self.put_body)
        if request.method == "PATCH":
            self.patches.append((q.get("name"), q.get("src")))
            self.registered[q["name"]] = q["src"]
            return web.Response(status=200)
        self.gets += 1
        return (web.json_response({}) if q.get("src") in self.registered
                else web.Response(status=404))

    async def ws(self, request):
        ws = web.WebSocketResponse(max_msg_size=0)
        await ws.prepare(request)
        self.ws_srcs.append(request.query.get("src"))
        await ws.send_str(json.dumps({"type": "mse", "value": "avc1.640029"}))
        await ws.send_bytes(BIG)
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                await ws.send_str(json.dumps({"type": "echo", "value": msg.data}))
        self.ws_closed.set()
        return ws

    async def start(self):
        app = web.Application()
        app.router.add_get("/api", self.api)
        app.router.add_route("*", "/api/streams", self.streams)
        app.router.add_get("/api/ws", self.ws)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", 28984).start()

    async def stop(self):
        await self.runner.cleanup()


# ── B. registration against fake go2rtc ───────────────────────────────────────
async def test_register(fake):
    print("\n[B] stream registration")
    cd._GO2RTC_STREAMS.clear(); cd._GO2RTC_STREAM_CAM.clear()
    src, _, _ = cd._go2rtc_profile_source(camera(), 0)
    ok = await cd._go2rtc_register("s1", src, "cam1")
    check("register succeeds despite HTTP 400 'config file disabled'", ok)
    check("used PUT for a new stream", len(fake.puts) == 1)
    raw_q, name, got_src = fake.puts[-1]
    check("go2rtc receives the source URL byte-exact (password with @ & + # % space)",
          got_src == src, f"sent={src!r} got={got_src!r}")
    check("'&' in password did not split the query", "&" not in raw_q.split("&src=", 1)[1])
    naive = parse_qs("name=s1&src=" + src)
    check("control: an unencoded src WOULD be corrupted by Go's parser",
          naive.get("src", [""])[0] != src)
    check("verified with a GET after PUT", fake.gets >= 1)
    n_puts, n_gets = len(fake.puts), fake.gets
    ok = await cd._go2rtc_register("s1", src, "cam1")
    check("re-register with same source is a no-op",
          ok and len(fake.puts) == n_puts and fake.gets == n_gets)
    ok = await cd._go2rtc_register("s1", src + "?changed=1", "cam1")
    check("changed source uses PATCH", ok and len(fake.patches) == 1)
    check("allowlist + camera map updated",
          cd._GO2RTC_STREAMS.get("s1", "").endswith("changed=1")
          and cd._GO2RTC_STREAM_CAM.get("s1") == "cam1")
    fake.put_status, fake.put_body = 400, "streams: wrong source"
    ok = await cd._go2rtc_register("s2", "rtsp://bad", "cam1")
    check("a real 400 error is reported as failure", ok is False)
    check("failed stream not added to allowlist", "s2" not in cd._GO2RTC_STREAMS)
    fake.put_status, fake.put_body = 400, "config file disabled"


# ── C. api_go2rtc_focus ───────────────────────────────────────────────────────
async def test_focus_api(fake):
    print("\n[C] /api/go2rtc/focus")
    cd.CAMERAS.clear(); cd.CAMERAS["cam1"] = camera()
    cd._GO2RTC_READY = True

    async def call(path, cam_id):
        req = make_mocked_request("GET", path, match_info={"camera_id": cam_id})
        resp = await cd.api_go2rtc_focus(req)
        return resp.status, json.loads(resp.body)

    st, body = await call("/api/go2rtc/focus/cam1?profile=0", "cam1")
    check("eligible profile -> ok with stream name",
          st == 200 and body["ok"] and body["stream"].startswith("anycam_"), str(body))
    check("reported codec is hevc", body.get("codec") == "hevc")
    st, body = await call("/api/go2rtc/focus/cam1?profile=1", "cam1")
    check("MJPEG profile -> ok:false with reason",
          st == 200 and not body["ok"] and "MJPEG" in body["reason"], str(body))
    st, body = await call("/api/go2rtc/focus/nope?profile=0", "nope")
    check("unknown camera -> 404", st == 404 and not body["ok"])
    st, body = await call("/api/go2rtc/focus/cam1?profile=x", "cam1")
    check("non-integer profile -> 400", st == 400)
    cd._GO2RTC_READY = False
    st, body = await call("/api/go2rtc/focus/cam1?profile=0", "cam1")
    check("go2rtc not ready -> ok:false", not body["ok"] and "not running" in body["reason"])
    cd._GO2RTC_READY = True
    # 2.6.4: live view is always on. No option exists, and the API answers
    # with no environment setting at all.
    check("2.6.4: the Live View option is gone (no CFG_GO2RTC)", not hasattr(cd, "CFG_GO2RTC"))
    check("2.6.4: GO2RTC_LIVE_VIEW is not set in this test", "GO2RTC_LIVE_VIEW" not in os.environ)
    st, body = await call("/api/go2rtc/focus/cam1?profile=0", "cam1")
    check("2.6.4: live view offered with no option set", st == 200 and body["ok"], str(body))


# ── D. WebSocket proxy, end to end ────────────────────────────────────────────
async def start_proxy_app():
    app = web.Application()
    app.router.add_get("/go2rtc/ws", cd.handle_go2rtc_ws)
    app.router.add_get("/go2rtc/video-rtc.js", cd.handle_go2rtc_player_js)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return runner, port


async def test_proxy(fake):
    print("\n[D] WebSocket proxy")
    cd.CAMERAS.clear(); cd.CAMERAS["cam1"] = camera()
    cd._GO2RTC_READY = True
    cd._GO2RTC_STREAMS.clear(); cd._GO2RTC_STREAM_CAM.clear()
    cd._GO2RTC_STREAMS["live1"] = "rtsp://x"; cd._GO2RTC_STREAM_CAM["live1"] = "cam1"
    runner, port = await start_proxy_app()
    base = f"http://127.0.0.1:{port}"
    try:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(f"{base}/go2rtc/ws?src=live1", max_msg_size=0) as ws:
                m1 = await asyncio.wait_for(ws.receive(), 5)
                check("relays go2rtc's first JSON message",
                      m1.type == WSMsgType.TEXT and json.loads(m1.data)["type"] == "mse")
                m2 = await asyncio.wait_for(ws.receive(), 10)
                check("relays a 5 MiB binary frame intact (above aiohttp's 4 MiB default)",
                      m2.type == WSMsgType.BINARY
                      and hashlib.sha256(m2.data).digest() == hashlib.sha256(BIG).digest(),
                      f"type={m2.type} len={len(m2.data) if m2.type == WSMsgType.BINARY else '-'}")
                await ws.send_str('{"type":"webrtc/offer","value":"v=0"}')
                m3 = await asyncio.wait_for(ws.receive(), 5)
                check("relays browser -> go2rtc and the answer back",
                      m3.type == WSMsgType.TEXT
                      and json.loads(m3.data)["value"] == '{"type":"webrtc/offer","value":"v=0"}')
            check("proxy asked go2rtc for the right stream", fake.ws_srcs[-1] == "live1")
            await asyncio.wait_for(fake.ws_closed.wait(), 5)
            check("closing the browser socket closes the upstream socket", fake.ws_closed.is_set())

            async with s.get(f"{base}/go2rtc/ws?src=not_registered") as r:
                check("unregistered stream name -> 404, never proxied", r.status == 404)
            async with s.get(f"{base}/go2rtc/ws?src=") as r:
                check("empty stream name -> 404", r.status == 404)

            async with s.get(f"{base}/go2rtc/video-rtc.js") as r:
                check("player JS: 404 when not installed (no /www on this host)", r.status == 404)
            cd.GO2RTC_PLAYER_JS = REPO / "www" / "video-rtc.js"
            cd._GO2RTC_PLAYER_BYTES = None
            async with s.get(f"{base}/go2rtc/video-rtc.js") as r:
                body = await r.read()
                check("player JS served with a JavaScript MIME type",
                      r.status == 200 and r.content_type == "text/javascript", r.content_type)
                check("player JS body is the vendored file",
                      body == (REPO / "www" / "video-rtc.js").read_bytes())

        await fake.stop()   # go2rtc down
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(f"{base}/go2rtc/ws?src=live1") as ws:
                m = await asyncio.wait_for(ws.receive(), 5)
                err = json.loads(m.data) if m.type == WSMsgType.TEXT else {}
                check("go2rtc unreachable -> explicit error message to the browser",
                      err.get("type") == "error" and err.get("value", "").startswith("anycam:"),
                      str(err))
                m = await asyncio.wait_for(ws.receive(), 5)
                check("...then the socket closes",
                      m.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.CLOSING))
    finally:
        await runner.cleanup()


# ── E. focus engine state machine ─────────────────────────────────────────────
class FakeProc:
    def __init__(self):
        self.returncode = None
        self.killed = False

    def kill(self):
        self.killed = True


async def test_focus_engine():
    print("\n[E] focus engine")
    started = []

    async def fake_snap_loop(camera_id, url, camera_, native_res=False):
        started.append((camera_id, native_res))
        await asyncio.sleep(1000)

    real_snap_loop = cd.snap_loop
    cd.snap_loop = fake_snap_loop
    try:
        cd.CAMERAS.clear(); cd.CAMERAS["cam1"] = camera()

        async def enter(engine="go2rtc"):
            q = "?engine=go2rtc" if engine == "go2rtc" else ""
            req = make_mocked_request("POST", "/snap/focus/cam1" + q,
                                      match_info={"camera_id": "cam1"})
            return await cd.handle_focus_set(req)

        async def leave():
            return await cd.handle_focus_clear(make_mocked_request("DELETE", "/snap/focus"))

        def reset():
            cd._SNAP.clear(); cd._MOTION.clear(); started.clear()
            cd._FOCUSED_CAMERA = None; cd._FOCUS_ENGINE = None

        # E1: motion off, live thumbnail ffmpeg
        reset()
        st = cd._snap_state("cam1")
        task = asyncio.create_task(asyncio.sleep(1000)); proc = FakeProc()
        st["task"], st["proc"] = task, proc
        await enter()
        check("E1 go2rtc enter: focus + engine recorded",
              cd._FOCUSED_CAMERA == "cam1" and cd._FOCUS_ENGINE == "go2rtc")
        check("E1 motion off: thumbnail ffmpeg killed", proc.killed)
        check("E1 motion off: flag set for the loop to consume",
              st.get("focus_leave_kill") is True)
        check("E1 task not cancelled (EOF path must consume the flag)", not task.cancelled())
        check("E1 no native-res loop started", not started)
        task.cancel()

        # E2: motion off, task alive but no live ffmpeg
        reset()
        st = cd._snap_state("cam1")
        task = asyncio.create_task(asyncio.sleep(1000))
        st["task"], st["proc"] = task, None
        await enter()
        await asyncio.sleep(0)
        check("E2 no live ffmpeg: task cancelled instead", task.cancelled())
        check("E2 no live ffmpeg: NO flag left behind (Bug A shape)",
              "focus_leave_kill" not in st)

        # E3: motion armed, loop running -> untouched
        reset()
        cd._MOTION["cam1"] = {"enabled": True}
        st = cd._snap_state("cam1")
        task = asyncio.create_task(asyncio.sleep(1000)); proc = FakeProc()
        st["task"], st["proc"] = task, proc
        await enter()
        check("E3 motion armed: thumbnail ffmpeg NOT killed", not proc.killed)
        check("E3 motion armed: no flag set", "focus_leave_kill" not in st)
        check("E3 motion armed: task untouched", not task.done())
        task.cancel()

        # E4: motion armed, loop NOT running -> started like handle_snapshot does
        reset()
        cd._MOTION["cam1"] = {"enabled": True}
        before = time.monotonic()
        await enter()
        await asyncio.sleep(0)
        st = cd._SNAP.get("cam1", {})
        check("E4 motion armed, loop stopped: thumbnail loop started",
              started == [("cam1", False)], str(started))
        check("E4 poll timestamp stamped so it is not idled out at once",
              cd._snap_last_access.get("cam1", 0) >= before)
        if st.get("task"):
            st["task"].cancel()

        # E5: leave after go2rtc -> nothing killed, stale flag dropped
        reset()
        await enter()
        st = cd._snap_state("cam1")
        st["focus_leave_kill"] = True             # simulate an unconsumed flag
        proc = FakeProc(); st["proc"] = proc
        await leave()
        check("E5 go2rtc leave: focus + engine cleared",
              cd._FOCUSED_CAMERA is None and cd._FOCUS_ENGINE is None)
        check("E5 go2rtc leave: unconsumed flag dropped", "focus_leave_kill" not in st)
        check("E5 go2rtc leave: nothing killed", not proc.killed)

        # E6: 4.6.0 (C21): the classic engine is gone; an open without
        # ?engine= (an older page) takes the go2rtc path too
        reset()
        await enter(engine="legacy")
        await asyncio.sleep(0)
        check("E6 4.6.0 (C21): no engine named: go2rtc path", cd._FOCUS_ENGINE == "go2rtc")
        check("E6 4.6.0 (C21): no full-size loop started", not started, str(started))
        await leave()
        check("E6 leave: focus cleared", cd._FOCUSED_CAMERA is None)
    finally:
        cd.snap_loop = real_snap_loop
        await asyncio.sleep(0)


# ── G. 2.6.5 Enhanced View changes (server side and page) ────────────────────
async def test_265():
    print("\n[G] 2.6.5 Enhanced View")

    async def fake_snap_loop(camera_id, url, camera_, native_res=False):
        await asyncio.sleep(1000)

    real_snap_loop = cd.snap_loop
    cd.snap_loop = fake_snap_loop
    try:
        cd.CAMERAS.clear(); cd.CAMERAS["cam1"] = camera()
        cd._SNAP.clear(); cd._MOTION.clear()
        cd._FOCUSED_CAMERA = None; cd._FOCUS_ENGINE = None
        st = cd._snap_state("cam1")
        st["frame"], st["frame_time"], st["frame_count"] = b"\xff\xd8thumb\xff\xd9", time.monotonic(), 500
        await cd.handle_focus_set(make_mocked_request(
            "POST", "/snap/focus/cam1", match_info={"camera_id": "cam1"}))
        check("G1 4.6.0 (C21): the adaptive ladder state is gone",
              not hasattr(cd, "_FOCUS_ADAPTIVE") and not hasattr(cd, "_build_focus_ladder"))
        _src = repo_source()
        check("G1 3.0.0-rc1.0: manual-tier endpoints, their flag and the old stream endpoint are gone",
              not any(x in _src for x in ("handle_focus_set_tier", "handle_focus_profiles",
                                          "/snap/focus/tier", "/snap/focus/profiles",
                                          "tier_change_kill", "manual_override",
                                          "def handle_stream(", '"/stream/{camera_id}"')))
        r = await cd.handle_snapshot(make_mocked_request(
            "GET", "/snapshot/cam1?focus=1", match_info={"camera_id": "cam1"}))
        check("G2 4.6.0 (C21): a poll for the camera in Enhanced View gets its last picture",
              r.status == 200 and r.headers.get("X-Frame-Source") == "focus"
              and "X-Focus-Frames" not in r.headers and "X-Step-Res" not in r.headers,
              f"{r.status} {dict(r.headers)}")
        if st.get("task"):
            st["task"].cancel()
    finally:
        cd.snap_loop = real_snap_loop
        cd._FOCUSED_CAMERA = None; cd._FOCUS_ENGINE = None
        await asyncio.sleep(0)

    html = cd.build_html()
    check("G4 Resolution, Frame Rate and Auto controls removed",
          not any(k in html for k in ("focus-res-sel", "focus-fps-sel", "focusResetAuto()",
                                      ">Auto<", "focus-ctrl-group")))
    check("G4 3.0.1 (C20): the Classic button is gone", "focusUseClassic" not in html
          and 'id="focus-classic-grp"' not in html and ">Classic</button>" not in html)
    check("G4 'decoded on this device' text removed", "decoded on this device" not in html)
    check("G4 loading message in the overlay",
          'id="focus-loading"' in html and "Loading feed, please wait" in html)
    check("G4 landscape CSS rendered with single braces",
          "#focus-overlay.focus-landscape #focus-bar{display:none}" in html)
    check("G4 card placeholder says Loading feed", "<span>Loading feed, please wait…</span>" in html
          and "<span>Connecting...</span>" not in html)
    check("G4 card: Stream unavailable only after 90 s", "const SNAP_UNAVAILABLE_MS = 90000;" in html)
    check("G4 live view waits 15 s (3.7.2, B40)", "const GO2RTC_FIRST_FRAME_MS = 15000;" in html)


# ── H. 2.6.5 motion detection ────────────────────────────────────────────────
async def test_motion():
    print("\n[H] 2.6.5 motion detection")
    started_rec, stopped_rec, loops = [], [], []

    async def fake_start(camera_id, camera_, url):
        started_rec.append(camera_id)
        cd._motion_state(camera_id)["recording"] = True

    async def fake_stop(camera_id):
        stopped_rec.append(camera_id)
        cd._motion_state(camera_id)["recording"] = False

    async def fake_snap_loop(camera_id, url, camera_, native_res=False):
        loops.append(camera_id)
        await asyncio.sleep(1000)

    real = (cd._start_recording, cd._stop_recording, cd.snap_loop, cd.MOTION_FILE)
    cd._start_recording, cd._stop_recording, cd.snap_loop = fake_start, fake_stop, fake_snap_loop
    cd.MOTION_FILE = SCRATCH / "motion_test.json"
    if cd.MOTION_FILE.exists():
        cd.MOTION_FILE.unlink()
    try:
        cd.CAMERAS.clear(); cd.CAMERAS["cam1"] = camera()
        cd._SNAP.clear(); cd._MOTION.clear()
        cd._FOCUSED_CAMERA = None; cd._FOCUS_ENGINE = None
        small, big = SCENE, SCENE_PERSON
        cd.MOTION_COMPARE_S = 0.0   # compare every frame in the test
        cd.MOTION_REF_S = 0.0

        # H1 detection on any frame source
        cd._motion_on_frame("cam1", small)
        check("H1 unarmed: nothing happens", not cd._MOTION)
        ms = cd._motion_state("cam1"); ms["enabled"] = True
        cd._motion_on_frame("cam1", small); cd._motion_on_frame("cam1", small)
        await asyncio.sleep(0)
        check("H1 armed, same picture: no recording", not started_rec)
        cd._motion_on_frame("cam1", big)
        await asyncio.sleep(0)
        check("H1 armed, a person covers 8% of the picture: recording starts", started_rec == ["cam1"])
        ms["last_motion"] = time.monotonic() - (cd.CFG_MOTION_COOL + cd.CFG_MOTION_PAD + 1)
        cd._motion_on_frame("cam1", big)
        await asyncio.sleep(0)
        check("H1 quiet past cooldown + padding: recording stops", stopped_rec == ["cam1"])
        cd._motion_reset_prev("cam1")
        check("H1 reset clears the comparison history", len(ms["refs"]) == 0)

        # H7 the detector itself (2.6.6)
        from PIL import ImageEnhance as _E, Image as _I
        import io as _io

        def enc(i):
            b = _io.BytesIO(); i.save(b, "JPEG", quality=45); return b.getvalue()
        base = _I.open(_io.BytesIO(SCENE)).convert("RGB")
        a = cd._motion_thumb(SCENE)
        f = lambda j: cd._motion_diff(a, cd._motion_thumb(j))[0]
        check("H7 same picture: 0% changed", f(SCENE) == 0.0)
        check("H7 30% brighter: under 1% changed (brightness cancelled)",
              f(enc(_E.Brightness(base).enhance(1.3))) < 0.01)
        check("H7 40% more contrast: under 1% changed", f(enc(_E.Contrast(base).enhance(1.4))) < 0.01)
        check("H7 person block: 6 to 10% changed", 0.06 <= f(SCENE_PERSON) <= 0.10, f"{f(SCENE_PERSON):.3f}")
        check("H7 not a JPEG: no crash, no picture", cd._motion_thumb(b"\xff\xd8garbage") is None)
        check("H7 scale: level 1 = 74%, 63 = 5.0%, 100 = 1%",
              [round(74 * (1 / 74) ** ((lv - 1) / 99), 1) for lv in (1, 63, 100)] == [74.0, 5.0, 1.0])
        import random as _rnd
        _g = _rnd.Random(5)
        px = bytes(_g.randrange(256) for _ in a[0])   # an unrelated picture
        m = sum(px) / len(px)
        fake = (px, m, (sum((v - m) ** 2 for v in px) / len(px)) ** 0.5)
        check("H7 unrelated picture: change spread over more than 75% of the picture",
              cd._motion_diff(a, fake)[1] > 0.75, str(cd._motion_diff(a, fake)))
        check("H7 person block: change spread over 25% or less",
              cd._motion_diff(a, cd._motion_thumb(SCENE_PERSON))[1] <= 0.25,
              str(cd._motion_diff(a, cd._motion_thumb(SCENE_PERSON))))
        check("H7 over 75% changed at once: a light change, not motion",
              cd._motion_judge("cam1", a, fake)[0] == "light")
        check("H7 person over the threshold: motion",
              cd._motion_judge("cam1", a, cd._motion_thumb(SCENE_PERSON))[0] == "motion")

        # H2 keeper
        started_rec.clear(); stopped_rec.clear(); loops.clear()
        ms["recording"] = True; ms["last_motion"] = 0.0
        real_sleep = asyncio.sleep

        async def one_pass(_):
            raise asyncio.CancelledError
        # Run exactly one keeper pass: first sleep returns, second cancels.
        calls = {"n": 0}

        async def sleep_once(t):
            calls["n"] += 1
            if calls["n"] > 1:
                raise asyncio.CancelledError
            await real_sleep(0)
        cd.asyncio.sleep = sleep_once
        try:
            await cd._motion_keeper()
        except asyncio.CancelledError:
            pass
        finally:
            cd.asyncio.sleep = real_sleep
        await real_sleep(0)
        check("H2 keeper stops a recording with no frames arriving (B1)", stopped_rec == ["cam1"])
        check("H2 keeper starts the loop of an armed camera", loops == ["cam1"])
        cd._SNAP["cam1"]["task"].cancel()

        class DeadProc:
            returncode = 1
        ms["recording"], ms["proc"] = True, DeadProc()
        calls["n"] = 0; cd.asyncio.sleep = sleep_once
        try:
            await cd._motion_keeper()
        except asyncio.CancelledError:
            pass
        finally:
            cd.asyncio.sleep = real_sleep
        check("H2 keeper clears a recording whose ffmpeg died", not ms["recording"] and ms["proc"] is None)
        await real_sleep(0)
        if cd._SNAP.get("cam1", {}).get("task"):
            cd._SNAP["cam1"]["task"].cancel()   # the loop this pass restarted

        loops.clear(); cd._SNAP.clear()
        cd._FOCUSED_CAMERA, cd._FOCUS_ENGINE = "cam1", "go2rtc"
        cd._motion_ensure_loop("cam1")
        await real_sleep(0)
        check("H2 live view: loop started beside go2rtc", loops == ["cam1"],
              f"loops={loops} task={cd._SNAP.get('cam1', {}).get('task')}")
        cd._SNAP["cam1"]["task"].cancel()
        cd._FOCUSED_CAMERA = None; cd._FOCUS_ENGINE = None

        # H3 toggle + persistence
        cd._MOTION.clear(); cd._SNAP.clear(); loops.clear()

        async def toggle():
            r = await cd.api_motion_toggle(make_mocked_request(
                "POST", "/api/cameras/cam1/motion", match_info={"camera_id": "cam1"}))
            return json.loads(r.body)
        r = await toggle()
        await real_sleep(0)
        check("H3 arm: loop started at once", r["motion_enabled"] and loops == ["cam1"])
        check("H3 arm: saved", json.loads(cd.MOTION_FILE.read_text())["armed"] == ["cam1"])
        cd._MOTION.clear()
        cd._motion_load()
        check("H3 restart: armed state restored", cd._motion_armed("cam1"))
        cd._SNAP["cam1"]["task"].cancel()
        r = await toggle()
        check("H3 disarm: saved", not r["motion_enabled"]
              and json.loads(cd.MOTION_FILE.read_text())["armed"] == [])
        cd.MOTION_FILE.write_text('{"armed": ["gone_cam"]}')
        cd._MOTION.clear(); cd._motion_load()
        check("H3 restore skips a camera that no longer exists", not cd._MOTION)
    finally:
        cd._start_recording, cd._stop_recording, cd.snap_loop, cd.MOTION_FILE = real
        cd._FOCUSED_CAMERA = None; cd._FOCUS_ENGINE = None
        await asyncio.sleep(0)

    # H4 the real HTTP snapshot loop (the Lorex path), against a local server
    frames = [SCENE, SCENE, SCENE_PERSON, SCENE_PERSON]
    served = {"n": 0}
    cd.MOTION_COMPARE_S = 0.0
    cd.MOTION_REF_S = 0.0

    async def snap(request):
        body = frames[min(served["n"], len(frames) - 1)]
        served["n"] += 1
        return web.Response(body=body, content_type="image/jpeg")
    app = web.Application(); app.router.add_get("/snap.jpg", snap)
    runner = web.AppRunner(app); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    port = site._server.sockets[0].getsockname()[1]
    seen = []
    real_hook = cd._motion_on_frame
    cd._motion_on_frame = lambda cid, f: (seen.append(len(f)), real_hook(cid, f))
    real_start = cd._start_recording
    rec = []

    async def fake_start2(camera_id, camera_, url):
        rec.append(camera_id)
        cd._motion_state(camera_id)["recording"] = True
    cd._start_recording = fake_start2
    try:
        cd.CAMERAS.clear()
        cam = camera(); cam["id"] = "lorex"; cam["http_snap_url"] = f"http://127.0.0.1:{port}/snap.jpg"
        cam["credentials"] = None
        cd.CAMERAS["lorex"] = cam
        cd._SNAP.clear(); cd._MOTION.clear()
        cd._motion_state("lorex")["enabled"] = True
        cd._snap_last_access["lorex"] = time.monotonic() - 120   # nobody watching
        task = asyncio.create_task(cd.http_snap_loop("lorex", cam))
        await asyncio.sleep(4.5)
        check("H4 http loop: armed camera keeps polling with no viewer",
              not task.done() and served["n"] >= 4, f"served={served['n']} done={task.done()}")
        check("H4 http loop: every frame goes through motion detection", len(seen) >= 4, str(seen))
        await asyncio.sleep(0.1)
        check("H4 http loop: a person in the picture starts a recording (Lorex path)", rec == ["lorex"], str(rec))
        cd._motion_state("lorex")["enabled"] = False
        await asyncio.sleep(2.5)
        check("H4 http loop: disarmed and idle → stops", task.done())
        if not task.done():
            task.cancel()
    finally:
        cd._motion_on_frame = real_hook
        cd._start_recording = real_start
        await runner.cleanup()

    # H6 set-state toggle and the all-cameras endpoint, through a real server
    from aiohttp.test_utils import TestServer, TestClient
    real_loop = cd.snap_loop

    async def idle_loop(camera_id, url, camera_, native_res=False):
        await asyncio.sleep(1000)
    cd.snap_loop = idle_loop
    cd.MOTION_FILE = SCRATCH / "motion_test.json"
    app2 = web.Application()
    app2.router.add_post("/api/cameras/{camera_id}/motion", cd.api_motion_toggle)
    app2.router.add_get("/api/motion", cd.api_motion_all)
    client = TestClient(TestServer(app2)); await client.start_server()
    try:
        cd.CAMERAS.clear(); cd.CAMERAS["cam1"] = camera(); cd.CAMERAS["cam2"] = camera()
        cd._MOTION.clear(); cd._SNAP.clear()
        r = await (await client.get("/api/motion")).json()
        check("H6 nothing armed: empty map", r == {}, str(r))
        await client.post("/api/cameras/cam1/motion", json={"enabled": True})
        await client.post("/api/cameras/cam1/motion", json={"enabled": True})
        check("H6 'enabled: true' twice stays armed (no blind flip)", cd._motion_armed("cam1"))
        r = await (await client.get("/api/motion")).json()
        check("H6 all-cameras map shows cam1 armed, cam2 absent",
              r == {"cam1": {"enabled": True, "recording": False}}, str(r))
        await client.post("/api/cameras/cam1/motion", json={"enabled": False})
        check("H6 'enabled: false' disarms", not cd._motion_armed("cam1"))
        await client.post("/api/cameras/cam1/motion")
        check("H6 no body keeps the old flip", cd._motion_armed("cam1"))
        for st in cd._SNAP.values():
            if st.get("task"):
                st["task"].cancel()
    finally:
        await client.close()
        cd.snap_loop = real_loop
        cd.MOTION_FILE = real[3]

    src = repo_source()
    check("H5 recording ffmpeg stderr is drained", 'asyncio.create_task(_drain_stderr(proc, f"REC:{camera_id}"))' in src)
    check("H5 all four idle stops keep the loop while it is the motion detector",
          src.count("and not _motion_uses_snapshots(camera_id)") == 4,
          str(src.count("and not _motion_uses_snapshots(camera_id)")))


# ── I. 2.6.6 live cards: which stream a card plays ───────────────────────────
async def test_cards():
    print("\n[I] 2.6.6 live cards")
    from urllib.parse import unquote
    lorex = camera(id="lorex7", ip="192.168.50.217", stream_codec="hevc", stream_width=3840,
                   stream_url="rtsp://192.168.50.217:554/cam/realmonitor?channel=7&subtype=0",
                   stream_profiles=[])
    html = cd.build_html()
    check("B5 community placeholder filled: empty endpoint, box hidden",
          'const COMMUNITY_ENDPOINT = "";' in html and "___COMMUNITY___" not in html)
    import re as _re
    left = sorted(set(_re.findall(r"___[A-Z_]+___", html)))
    check("B5 no build placeholder left anywhere in the page", not left, str(left))
    cd.COMMUNITY_ENDPOINT = "https://x.test/</script><b>"
    try:
        check("B5 an endpoint cannot close the script block",
              "</script><b>" not in cd.build_html().split("<script>", 1)[1].rsplit("</script>", 1)[0])
    finally:
        cd.COMMUNITY_ENDPOINT = ""
    url, codec, reason = cd._go2rtc_card_source(lorex)
    check("I1 Lorex channel (only a 3840-wide main known): the DVR sub-stream",
          url and url.endswith("/cam/realmonitor?channel=7&subtype=1#backchannel=0") and reason == "ok", str(url))
    check("I1 ... with the camera password added", url and TRICKY_PASS in unquote(url))
    hik = camera(stream_width=2560,
                 stream_profiles=[{"url": "rtsp://10.0.0.33:554/Streaming/Channels/101",
                                   "stream_codec": "hevc", "stream_width": 2560},
                                  {"url": "rtsp://10.0.0.33:554/Streaming/Channels/102",
                                   "stream_codec": "mjpeg", "stream_width": 704}])
    url, codec, reason = cd._go2rtc_card_source(hik)
    check("I2 Hikvision (2560 main, MJPEG sub): snapshots, with the reason",
          url is None and "2560 wide" in reason, reason)
    oak = camera(id="oak", ip="192.168.50.73", stream_codec="h264",
                 stream_url="rtsp://192.168.50.73:8765/stream", stream_width=1280, stream_profiles=[])
    url, codec, reason = cd._go2rtc_card_source(oak)
    check("I3 Oak-D (1280 H.264, one stream): plays its main stream",
          url and url.endswith("192.168.50.73:8765/stream#backchannel=0") and codec == "h264", str(url))
    two = camera(stream_profiles=[{"url": "rtsp://10.0.0.9:554/main", "stream_codec": "h264", "stream_width": 3840},
                                  {"url": "rtsp://10.0.0.9:554/sub", "stream_codec": "h264", "stream_width": 640}])
    url, _, _ = cd._go2rtc_card_source(two)
    check("I4 main 3840 + sub 640: the sub-stream", url and url.endswith("/sub#backchannel=0"), str(url))
    check("I5 card and Enhanced View use different go2rtc names",
          cd._go2rtc_stream_name("lorex7", 0, kind="c") != cd._go2rtc_stream_name("lorex7", 0)
          and cd._go2rtc_stream_name("lorex7", 0, kind="c").endswith("_c0"))
    check("I6 non-Dahua URL gets no invented sub-stream",
          cd._dahua_sub_stream("rtsp://10.0.0.33/Streaming/Channels/101") is None)
    ready = cd._GO2RTC_READY
    cd._GO2RTC_READY = False
    try:
        cd.CAMERAS.clear(); cd.CAMERAS["lorex7"] = lorex
        r = await cd.api_go2rtc_card(make_mocked_request(
            "GET", "/api/go2rtc/card/lorex7", match_info={"camera_id": "lorex7"}))
        check("I7 go2rtc not running: the card is told to use snapshots for now",
              json.loads(r.body) == {"ok": False, "reason": "go2rtc is not running", "retry": True})
    finally:
        cd._GO2RTC_READY = ready


# ── K. 2.6.6 tuning line ─────────────────────────────────────────────────────
async def test_tuning_line():
    print("\n[K] 2.6.6 tuning line (DEBUG since B96), the 15-minute line (B96)")
    cd._MOTION.clear()
    ms = cd._motion_state("cam1"); ms["enabled"] = True
    real_until = cd._level_filter.debug_until
    cd._level_filter.debug_until = time.time() + 3600      # B96: the minute line is DEBUG
    CAP.lines.clear()
    t0 = 1000.0
    cd._motion_report_peak("cam1", ms, t0)            # starts the minute
    for pct in (0.4, 12.3, 3.0):
        cd._motion_note_peak("cam1", pct, False)
    cd._motion_note_peak("cam1", 90.0, True)          # a light change: not the peak
    cd._motion_report_peak("cam1", ms, t0 + 30)
    check("K1 nothing logged before the minute is up", not any("largest change" in l for l in CAP.lines))
    cd._motion_report_peak("cam1", ms, t0 + 61)
    line = next((l for l in CAP.lines if "largest change" in l), "")
    check("K2 minute report: largest change, threshold, comparisons, light count",
          "12.3% of the picture" in line and "would record at sensitivity" in line
          and "4 comparisons" in line and "1 light change(s) ignored" in line, line)
    check("K3 counters reset for the next minute", ms["peak_pct"] == 0.0 and ms["peak_n"] == 0)
    CAP.lines.clear()
    cd._motion_note_peak("cam1", 0.1, False)
    level = []
    real_debug, real_info = cd.log.debug, cd.log.info
    cd.log.debug = lambda m, *a, **k: level.append(("debug", m))
    cd.log.info = lambda m, *a, **k: level.append(("info", m))
    try:
        cd._motion_report_peak("cam1", ms, t0 + 125)
    finally:
        cd.log.debug, cd.log.info = real_debug, real_info
    check("K4 a still scene reports at DEBUG, not INFO", level and level[0][0] == "debug", str(level))
    check("K5 the keeper calls the report for armed cameras",
          "_motion_report_peak(camera_id, ms, now_m)" in repo_source())

    # B96: one INFO line per camera every 15 minutes; the minute lines are DEBUG
    cd._level_filter.debug_until = 0.0
    cd._MOTION.clear()
    ms = cd._motion_state("cam1"); ms["enabled"] = True
    CAP.lines.clear()
    t0 = 5000.0
    cd._motion_report_peak("cam1", ms, t0)
    for minute in range(1, 16):
        cd._motion_note_peak("cam1", 2.0 if minute != 7 else 6.4, False)
        cd._motion_note_peak("cam1", 80.0, True)
        if minute == 3:
            cd._motion_count(ms, "rec"); cd._motion_count(ms, "passing", 2)
        cd._motion_report_peak("cam1", ms, t0 + minute * 60 + 1)
    lines = [l for l in CAP.lines if "Motion [cam1]" in l]
    summary = [l for l in lines if "last 15 min:" in l]
    check("K6 B96 with DEBUG off, 15 minutes of motion give one line, not 15",
          len(lines) == 1 and len(summary) == 1, str(lines[:3]))
    line = summary[0] if summary else ""
    check("K6 ... it holds the comparisons, the largest change, the recordings and why the rest did not record",
          "30 comparisons" in line and "largest change 6.4%" in line and "1 recording(s)" in line
          and "15 light change(s)" in line and "2 passing light(s)" in line, line)
    check("K6 ... the next 15 minutes start from zero", ms["q15"].get("n", 0) == 0 and "rec" not in ms["q15"])
    CAP.lines.clear()
    for minute in range(16, 31):
        cd._motion_report_peak("cam1", ms, t0 + minute * 60 + 1)
    line = next((l for l in CAP.lines if "last 15 min:" in l), "")
    check("K7 a camera with no comparisons still reports, so a stopped detector shows",
          "0 comparisons" in line and "no recording" in line, line)
    cd._level_filter.debug_until = real_until


# ── L. 2.6.6 per-camera recording settings ──────────────────────────────────
async def test_cam_settings():
    print("\n[L] 2.6.6 per-camera recording settings")
    from aiohttp.test_utils import TestServer, TestClient
    real = (cd.MOTION_FILE, cd.CFG_MOTION_GLOBAL)
    cd.MOTION_FILE = SCRATCH / "motion_test.json"
    if cd.MOTION_FILE.exists():
        cd.MOTION_FILE.unlink()
    cd.CFG_MOTION_GLOBAL = False
    cd._MOTION.clear(); cd._MOTION_CFG.clear()
    cd.CAMERAS.clear(); cd.CAMERAS["ch7"] = camera(id="ch7"); cd.CAMERAS["ch4"] = camera(id="ch4")
    app = web.Application()
    app.router.add_route("*", "/api/cameras/{camera_id}/motion/settings", cd.api_motion_settings)
    client = TestClient(TestServer(app)); await client.start_server()
    url = "/api/cameras/ch7/motion/settings"
    try:
        d = await (await client.get(url)).json()
        check("L1 defaults: 63, cooldown 5, tail 3, 30s, /media/anycam, the classic engine (4.0.0)",
              d["settings"] == {"level": 63, "cooldown": 5, "tail": 3, "clip": "30s",
                                "path": "/media/anycam", "engine": "classic"} and not d["custom"],
              str(d["settings"]))
        r = await client.post(url, json={"level": 90, "cooldown": 8, "tail": 2, "clip": "1min",
                                         "path": "/media/driveway"})
        d = await r.json()
        check("L2 save: the camera's own values", r.status == 200 and d["custom"]
              and d["settings"]["level"] == 90 and d["settings"]["path"] == "/media/driveway")
        check("L2 other cameras keep the defaults", cd._motion_cfg("ch4")["level"] == 63)
        cfg = cd._motion_cfg("ch7")
        check("L3 effective: threshold from level 90, file length 60 s",
              abs(cfg["area_pct"] - 1.54) < 0.01 and cfg["clip_s"] == 60, str(cfg))
        for bad, why in (({"path": "/data/x"}, "outside /media"),
                         ({"path": "/media/../etc"}, "climbs out of /media"),
                         ({"level": 0}, "level 0"), ({"level": 101}, "level 101"),
                         ({"clip": "7s"}, "unknown length"), ({"cooldown": "x"}, "not a number")):
            r = await client.post(url, json={**cd.MOTION_DEFAULTS, **bad})
            check(f"L4 rejected: {why}", r.status == 400, str(r.status))
        check("L4 a rejected save changes nothing", cd._motion_cfg("ch7")["level"] == 90)
        saved = json.loads(cd.MOTION_FILE.read_text())
        check("L5 saved to motion.json", saved["cameras"]["ch7"]["path"] == "/media/driveway")
        cd._MOTION_CFG.clear(); cd._motion_load()
        check("L5 restored after a restart", cd._motion_cfg("ch7")["level"] == 90)
        d = await (await client.delete(url)).json()
        check("L6 Defaults button: back to defaults", not d["custom"] and d["settings"]["level"] == 63)
        cd.CFG_MOTION_GLOBAL = True
        cd._MOTION_CFG["ch7"] = {"level": 90}
        d = await (await client.get(url)).json()
        check("L7 global on: the Configuration tab's values win",
              d["global"] and d["settings"]["level"] == cd.CFG_MOTION_LEVEL
              and d["settings"]["path"] == cd.CFG_RECORDINGS)
        r = await client.post(url, json=cd.MOTION_DEFAULTS)
        check("L7 global on: saving a camera is refused", r.status == 409)
        cd.CFG_MOTION_GLOBAL = False
        # the live reading, in slider units
        ms = cd._motion_state("ch7"); ms["enabled"] = True
        ms["peak_pct"] = 3.0
        d = await (await client.get(url)).json()
        check("L8 live reading: a 3% movement records at 75 or higher",
              d["armed"] and d["peak_level"] == 75, str(d.get("peak_level")))
        check("L8 inverse of the scale", [cd._motion_level_for_pct(p) for p in (74, 5.0, 1.0, 0.5)]
              == [1, 63, 100, 101])
    finally:
        await client.close()
        cd.MOTION_FILE, cd.CFG_MOTION_GLOBAL = real
        cd._MOTION_CFG.clear()

    # cooldown and tail per camera
    cd._MOTION_CFG["ch7"] = {"cooldown": 20, "tail": 5}
    ms = cd._motion_state("ch7"); now = time.monotonic()
    ms["last_motion"] = now - 22
    check("L9 per-camera cooldown + tail: not quiet at 22 s (20 + 5)", not cd._motion_quiet("ch7", ms, now))
    ms["last_motion"] = now - 26
    check("L9 ... quiet at 26 s", cd._motion_quiet("ch7", ms, now))
    cd._MOTION_CFG.clear()
    src = repo_source()
    check("L10 recording uses the camera's folder and file length",
          'cam_dir  = await _ensure_cam_dir(camera, Path(cfg["path"]))' in src
          and 'file_s = 2 * cfg["clip_s"]' in src and '"-segment_time", str(file_s),' in src)
    html = cd.build_html()
    check("L11 card: cog opens the settings; Test Stream gone",
          "openCamSettings(" in html and "card-cog" in html and "Test Stream" not in html
          and "testStream" not in html)
    check("L11 slider: 1 to 100, value shown as it moves",
          '<input type="range" id="cs-level" min="1" max="100" step="1" oninput="csLevelShow()">' in html
          and 'id="cs-level-val"' in html)
    check("C49 the PTZ text is in the Zones title bar, and the old one is gone",
          html.index("<h4>Zones</h4>") < html.index("NOT FOR USE WITH PTZ CAMERAS") < html.index('id="cs-zones"')
          and "If the camera turns" not in html)
    check("C49 Local Storage Path, Global Settings next to Remote Storage, Defaults asks first",
          '<label for="cs-path">Local Storage Path</label>' in html
          and html.index('onclick="openGlobalSettings()"') < html.index('onclick="openUpload(_csCamId)"')
          and 'id="cs-reset" onclick="csResetAsk(true)"' in html and "Are you sure?" in html)
    check("C49 no style of the old cog menu is left",
          not any(x in html for x in ("cs-section", "cs-ends", "cs-slider", "cs-label", 'class="cs-zone"')))
    check("L12 Identity starts with protocol, IP and port",
          "rows.push(['Protocol'" in html and html.index("rows.push(['Protocol'") < html.index("rows.push(['IP address'")
          < html.index("rows.push(['Port'") < html.index("rows.push(['Manufacturer'"))
    check("L13 test-stream endpoint removed",   # 3.6.0: /api/upload/test is the upload test, not it
          "handle_stream_test" not in src and "/test\"" not in src.replace('"/api/upload/test"', ""))

    # L14 file names: _partNN only for a split event
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        one = {"clip_base": "motion-20261001-120000", "clip_path": d / "motion-20261001-120000-part01.mp4"}
        (d / "motion-20261001-120000-part01.mp4").write_bytes(b"x")
        cd._motion_finish_files("ch7", one)
        check("L14 one file: renamed without the part suffix",
              (d / "motion-20261001-120000.mp4").exists()
              and not (d / "motion-20261001-120000-part01.mp4").exists()
              and one["clip_path"].name == "motion-20261001-120000.mp4")
        three = {"clip_base": "motion-20261001-130000", "clip_path": d / "motion-20261001-130000-part01.mp4"}
        for n in (1, 2, 3):
            (d / f"motion-20261001-130000-part0{n}.mp4").write_bytes(b"x")
        cd._motion_finish_files("ch7", three)
        check("L14 a split event keeps part01 to part03",
              all((d / f"motion-20261001-130000-part0{n}.mp4").exists() for n in (1, 2, 3))
              and not (d / "motion-20261001-130000.mp4").exists())
        CAP.lines.clear()
        cd._motion_finish_files("ch7", {"clip_base": "motion-x", "clip_path": d / "motion-x-part01.mp4"})
        check("L14 no file written: a warning, no crash", any("no file was written" in l for l in CAP.lines))
    html = cd.build_html()
    check("L15 Identity opens from an info icon after the name, not a <details> box",
          "toggleIdentity(" in html and "card-info-btn" in html and "<details class=\"id-section\"" not in html
          and html.index("'</span>'", html.index('class="card-name"')) < html.index("card-info-btn", html.index('class="card-name"')))
    check("L16 lock sits at the end of the button row",
          "'<span class=\"card-lock\">' + credBdg + '</span>'" in html
          and html.index("cardActions(cam, clearBtn, notCamBtn)") < html.index("card-lock\">' + credBdg"))
    check("L17 cards keep their own height (no stretched gaps)", "align-content:start;align-items:start}" in html)


# ── M. 2.6.6 live-stream detection and pre-roll ──────────────────────────────
def ts_pkt(pid, key=False, tag=0):
    """One 188-byte MPEG-TS packet; key marks a video keyframe start."""
    if key:
        head = bytes([0x47, 0x40 | (pid >> 8), pid & 0xFF, 0x30, 1, 0x40])
    else:
        head = bytes([0x47, pid >> 8, pid & 0xFF, 0x10])
    body = tag.to_bytes(4, "big")
    return head + body + b"\xff" * (188 - len(head) - len(body))


def ts_tag(pkt):
    off = 6 if pkt[3] & 0x20 else 4
    return int.from_bytes(pkt[off:off + 4], "big")


async def test_preroll():
    print("\n[M] 2.6.6 live-stream detection and 3 s pre-roll")
    # M1 the buffer on its own
    real_pre = cd.MOTION_PREROLL_S
    buf = cd._TsBuffer()
    V, PAT, PMT = cd.TS_VIDEO_PID, 0, cd.TS_PMT_PID
    data = b""
    t = 0.0
    for sec in range(10):                       # a keyframe every 2 s, 1 packet per 0.5 s
        for q in range(4):
            key = (sec % 2 == 0 and q == 0)
            chunk = (ts_pkt(PAT, tag=sec) + ts_pkt(PMT, tag=sec)) if key else b""
            chunk += ts_pkt(V, key=key, tag=sec * 10 + q)
            # odd-sized pieces: packets must survive being split across reads
            for piece in (chunk[:50], chunk[50:]):
                buf.feed(piece, t)
            t += 0.5
    # now t = 20.0; keyframes at 0,4,8,12,16 (sec 0,2,4,6,8 at t = 2*sec)
    pre = buf.preroll()
    pkts = [pre[i:i + 188] for i in range(0, len(pre), 188)]
    first_video = next(p for p in pkts if ((p[1] & 0x1F) << 8 | p[2]) == V)
    check("M1 pre-roll starts with PAT and PMT", ((pkts[0][1] & 0x1F) << 8 | pkts[0][2]) == PAT
          and ((pkts[1][1] & 0x1F) << 8 | pkts[1][2]) == PMT)
    check("M1 ... then a keyframe", first_video[5] & 0x40 and first_video[3] & 0x20)
    check("M1 the newest keyframe at least 3 s old (t=16 at now 20)",
          ts_tag(first_video) == 80 and abs(buf.preroll_seconds(t) - 4.0) < 1e-6,
          f"tag={ts_tag(first_video)} pre={buf.preroll_seconds(t)}")
    # 3.9.0 (C30): the buffer keeps MOTION_BUF_KEEP_S, so a recording right after a
    # headlight pause can start before the pause. 3.9.0-rc2.0: 17.25 s (the 12 s
    # pause and the 1.25 s look), so all 5 keyframe groups of the 20 s stay
    check("M1 nothing older than the 17.25 s window is kept; a longer pre-roll starts earlier",
          abs(cd.MOTION_BUF_KEEP_S - 17.25) < 1e-6 and len(buf.gops) == 5 and ts_tag(next(p for p in (lambda x: [x[i:i + 188] for i in range(0, len(x), 188)])(
              buf.preroll(10.0)) if ((p[1] & 0x1F) << 8 | p[2]) == V)) == 40
          and abs(buf.preroll_seconds(t, 10.0) - 12.0) < 1e-6, f"{len(buf.gops)}")
    check("M1 every packet came through whole", len(pre) % 188 == 0 and not buf.rest)

    # M2 the pipeline, with stand-in ffmpeg processes
    cd.MOTION_PREROLL_S = 0.3
    real_ref, real_exec = cd.MOTION_REF_S, cd.asyncio.create_subprocess_exec
    cd.MOTION_REF_S = 0.05
    real_src = (cd._motion_detect_source, cd._motion_record_source)
    cd._motion_detect_source = lambda cam: "rtsp://det"
    cd._motion_record_source = lambda cam: "rtsp://main"
    sent_at, writers, feeders = {}, [], []
    phase = {"person": False}
    # 2.6.7: the detector reads yuv420p: grey picture, then colour planes.
    colour = bytes([148]) * (2 * 64 * 48 // 4)
    scene, person = (cd._motion_thumb(SCENE)[0] + colour,
                     cd._motion_thumb(SCENE_PERSON)[0] + colour)

    class Stdin:
        def __init__(self, proc):
            self.proc, self.data, self.closed = proc, bytearray(), False

        def write(self, b):
            self.data += b

        async def drain(self):
            pass

        def close(self):
            self.closed = True
            self.proc.returncode = 0
            self.proc.done.set()

        def is_closing(self):
            return self.closed

        @property
        def transport(self):
            return self

        def get_write_buffer_size(self):
            return 0

    class Proc:
        def __init__(self):
            self.returncode, self.done = None, asyncio.Event()
            self.stdout, self.stderr = asyncio.StreamReader(), asyncio.StreamReader()
            self.stderr.feed_eof()
            self.stdin = Stdin(self)

        def kill(self):
            if self.returncode is None:
                self.returncode = -9
                self.stdout.feed_eof()
                self.done.set()

        async def wait(self):
            await self.done.wait()
            return self.returncode

    async def feed_detector(proc):
        n = 0
        while proc.returncode is None:
            # 2.6.7: a real stream is never byte-identical picture to picture;
            # exact repeats are ignored as ffmpeg duplicates.
            f = bytearray(person if phase["person"] else scene)
            f[n % 3072] ^= 1
            n += 1
            proc.stdout.feed_data(bytes(f))
            await asyncio.sleep(0.02)

    async def feed_buffer(proc):
        n = 0
        while proc.returncode is None:
            key = n % 5 == 0                          # a keyframe every 0.1 s
            sent_at[n] = time.monotonic()
            chunk = (ts_pkt(PAT) + ts_pkt(PMT)) if key else b""
            proc.stdout.feed_data(chunk + ts_pkt(V, key=key, tag=n))
            n += 1
            await asyncio.sleep(0.02)

    async def fake_exec(*args, **kw):
        p = Proc()
        if "rawvideo" in args:
            feeders.append(asyncio.create_task(feed_detector(p)))
        elif "pipe:1" in args:
            feeders.append(asyncio.create_task(feed_buffer(p)))
        else:
            writers.append((args, p))
        return p
    cd.asyncio.create_subprocess_exec = fake_exec
    import tempfile
    tmp = tempfile.mkdtemp()
    try:
        cd.CAMERAS.clear(); cd.CAMERAS["cam9"] = camera(id="cam9", stream_codec="hevc")
        cd._MOTION.clear(); cd._MOTION_CFG.clear()
        cd._MOTION_CFG["cam9"] = {"cooldown": 1, "tail": 0, "path": tmp}
        ms = cd._motion_state("cam9"); ms["enabled"] = True
        cd._motion_ensure_pipelines("cam9")
        await asyncio.sleep(0.8)
        check("M2 detector watching the live stream", ms.get("detector_live") is True)
        check("M2 buffer holding the main stream", ms.get("buffer_live") is True)
        check("M2 snapshot loops not needed while live", not cd._motion_uses_snapshots("cam9"))
        phase["person"] = True
        await asyncio.sleep(0.4)
        trig = ms.get("last_motion")
        check("M3 a person in the live stream starts a recording", ms["recording"] and len(writers) == 1)
        args, w = writers[0]
        check("M3 writer copies the stream, tags H.265 as hvc1, splits into parts",
              "-c" in args and "copy" in args and "hvc1" in args and "segment" in args)
        got = bytes(w.stdin.data)
        pk = [got[i:i + 188] for i in range(0, len(got), 188)]
        vids = [p for p in pk if ((p[1] & 0x1F) << 8 | p[2]) == V]
        first = vids[0]
        first_t = sent_at[ts_tag(first)]
        check("M3 the file starts with PAT, PMT, then a keyframe",
              ((pk[0][1] & 0x1F) << 8 | pk[0][2]) == PAT and first[5] & 0x40)
        check("M3 ... from before the motion, by at least the pre-roll",
              trig - first_t >= cd.MOTION_PREROLL_S - 0.03, f"{trig - first_t:.3f}s")
        n_before = len(got)
        await asyncio.sleep(0.3)
        check("M3 live packets keep flowing into the recording", len(w.stdin.data) > n_before)
        tags = [ts_tag(p) for p in [bytes(w.stdin.data)[i:i + 188]
                for i in range(0, len(w.stdin.data), 188)]
                if ((p[1] & 0x1F) << 8 | p[2]) == V]
        check("M3 no packet lost or repeated at the hand-over",
              tags == list(range(tags[0], tags[0] + len(tags))), f"{tags[:3]}...{tags[-3:]}")
        phase["person"] = False
        await asyncio.sleep(1.6)
        check("M4 quiet past cooldown: the writer's input is closed, recording ends",
              w.stdin.closed and not ms["recording"] and ms.get("rec") is None)
        ms["enabled"] = False
        await cd._motion_stop_pipelines("cam9")
        check("M5 disarmed: detector and buffer stopped",
              not ms.get("det_task") and not ms.get("buf_task") and not ms.get("detector_live"))
    finally:
        for f in feeders:
            f.cancel()
        await asyncio.gather(*feeders, return_exceptions=True)
        cd.asyncio.create_subprocess_exec = real_exec
        cd._motion_detect_source, cd._motion_record_source = real_src
        cd.MOTION_PREROLL_S, cd.MOTION_REF_S = real_pre, real_ref
        cd._MOTION.clear(); cd._MOTION_CFG.clear()

    lorex = camera(id="l7", stream_width=3840, stream_profiles=[],
                   stream_url="rtsp://192.168.50.217:554/cam/realmonitor?channel=7&subtype=0")
    check("M6 Lorex: detection watches the subtype=1 sub-stream, recording copies subtype=0",
          cd._motion_detect_source(lorex).endswith("channel=7&subtype=1")
          and cd._motion_record_source(lorex).endswith("channel=7&subtype=0"))
    hik = camera(stream_width=2560, stream_profiles=[
        {"url": "rtsp://10.0.0.33:554/Streaming/Channels/101", "stream_codec": "hevc", "stream_width": 2560},
        {"url": "rtsp://10.0.0.33:554/Streaming/Channels/102", "stream_codec": "mjpeg", "stream_width": 704}])
    check("M6 Hikvision: detection may use the MJPEG sub-stream",
          cd._motion_detect_source(hik).endswith("/Channels/102"))


# ── J. 2.6.6 B9 and B10 ──────────────────────────────────────────────────────
async def test_b9_b10():
    print("\n[J] 2.6.6 B9 (child pid warning) and B10 (startup order)")

    class P:
        def __init__(self, exits_after):
            self.returncode, self.killed, self._t = None, False, exits_after

        def kill(self):
            self.killed = True
            self.returncode = -9

        async def wait(self):
            if self.returncode is None:
                await asyncio.sleep(self._t)
                self.returncode = 0
            return self.returncode

    exited = P(0.05)                 # ffmpeg after EOF: gone within 50 ms
    await cd._stop_proc(exited, exited_grace=1.0)
    check("B9 exiting ffmpeg is waited for, never signalled", not exited.killed and exited.returncode == 0)
    hung = P(100)                    # still running
    await cd._stop_proc(hung, exited_grace=0.1)
    check("B9 a running ffmpeg is still killed after the grace", hung.killed)
    live = P(100)
    await cd._stop_proc(live)
    check("B9 no grace: killed at once", live.killed)

    import inspect
    src = inspect.getsource(cd.main)
    check("B10 web server starts before the hardware probe",
          src.index("TCPSite(runner") < src.index("await _probe_hw_decoders()"))
    check("B10 go2rtc starts before the web server",
          src.index("_go2rtc_supervisor()") < src.index("TCPSite(runner"))
    check("B10 probe flag set even if the probe fails", "finally:\n        _HW_PROBED.set()" in src)

    launched = []
    real_exec = cd.asyncio.create_subprocess_exec

    async def fake_exec(*a, **k):
        launched.append(a[0])
        raise OSError("test: no ffmpeg")
    cd.asyncio.create_subprocess_exec = fake_exec
    cd._HW_PROBED.clear()
    cd.CAMERAS.clear(); cd.CAMERAS["cam1"] = camera()
    cd._SNAP.clear(); cd._snap_last_access["cam1"] = time.monotonic()
    try:
        task = asyncio.create_task(cd.snap_loop("cam1", "rtsp://x/1", cd.CAMERAS["cam1"]))
        await asyncio.sleep(0.3)
        check("B10 snap loop waits for the hardware probe", not launched and not task.done())
        cd._HW_PROBED.set()
        await asyncio.sleep(0.5)
        check("B10 ... then starts ffmpeg", "ffmpeg" in launched, str(launched))
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    finally:
        cd.asyncio.create_subprocess_exec = real_exec
        cd._HW_PROBED.set()

    ready = cd._GO2RTC_READY
    cd._GO2RTC_READY = False
    try:
        r = await cd.api_go2rtc_card(make_mocked_request(
            "GET", "/api/go2rtc/card/cam1", match_info={"camera_id": "cam1"}))
        check("B10 go2rtc still starting: the card is told to retry", json.loads(r.body).get("retry") is True)
    finally:
        cd._GO2RTC_READY = ready


# ── N. 2.6.7 night boost ─────────────────────────────────────────────────────
async def test_night():
    import datetime as dt
    print("\n[N] 2.6.7 night boost")
    utc = dt.timezone.utc

    def hm(ts):
        return dt.datetime.fromtimestamp(ts, utc).strftime("%H:%M")

    def near(ts, h, m, tol=4):
        t = dt.datetime.fromtimestamp(ts, utc)
        return abs((t.hour * 60 + t.minute) - (h * 60 + m)) <= tol

    d = dt.date(2026, 6, 21)
    ev = cd._sun_events_utc(51.5074, -0.1278, d)                 # London
    check("N1 London 2026-06-21: sunrise 03:43, sunset 20:21 UTC (+/- 4 min)",
          near(ev["sunrise"], 3, 43) and near(ev["sunset"], 20, 21),
          f"{hm(ev['sunrise'])} {hm(ev['sunset'])}")
    ev = cd._sun_events_utc(-33.8688, 151.2093, d)               # Sydney, winter
    check("N1 Sydney: sunset 06:54 UTC, sunrise 21:00 UTC (+/- 4 min)",
          near(ev["sunset"], 6, 54) and near(ev["sunrise"], 21, 0),
          f"{hm(ev['sunrise'])} {hm(ev['sunset'])}")
    ev = cd._sun_events_utc(39.74, -104.99, dt.date(2026, 12, 21))   # Denver, winter
    check("N1 Denver 2026-12-21: sunrise 14:19, sunset 23:39 UTC (+/- 4 min)",
          near(ev["sunrise"], 14, 19) and near(ev["sunset"], 23, 39),
          f"{hm(ev['sunrise'])} {hm(ev['sunset'])}")
    ev = cd._sun_events_utc(69.65, 18.96, d)                     # Tromso, midnight sun
    check("N1 polar day: no sunrise or sunset", ev == {"sunrise": None, "sunset": None}, str(ev))

    check("N2 colour measure: grey planes = 0", cd._motion_chroma(bytes([128]) * 1536) == 0)
    # 5.0.0-rc11: the fast comparison gives what the cell-by-cell one gave
    def cells_plain(prev, curr):
        (pa, ma, sa), (ca, mc, sc) = prev, curr
        gw, gh = cd._grid_of(len(ca))
        limit, areas, out = cd.MOTION_PIXEL_DELTA / sa, [0] * 16, bytearray(len(ca))
        for i, (a, c) in enumerate(zip(pa, ca)):
            if abs((c - mc) / sc - (a - ma) / sa) > limit:
                out[i] = 1
                areas[(i // gw * 4 // gh) * 4 + (i % gw * 4 // gw)] += 1
        least = cd.MOTION_REGION_CHANGED * (gw // 4) * (gh // 4)
        return out, sum(out) / len(ca), sum(1 for k in areas if k >= least) / 16
    import random as _random
    rnd, wrong = _random.Random(11), []
    for grid in ((64, 48), (128, 96)):
        for mid, wide, how in ((128, 40, "part"), (20, 3, "part"), (250, 30, "noise"), (90, 1, "flat"),
                               (0, 0, "noise"), (60, 60, "darker"), (200, 10, "same")):
            one = bytes(min(255, max(0, int(rnd.gauss(mid, wide)))) for _ in range(grid[0] * grid[1]))
            two = {"part": lambda: bytes(rnd.randrange(256) if i % grid[0] < 9 else v for i, v in enumerate(one)),
                   "noise": lambda: bytes(rnd.randrange(256) for _ in one), "flat": lambda: bytes([77]) * len(one),
                   "darker": lambda: bytes(max(0, v - 50) for v in one), "same": lambda: one}[how]()
            pair = cd._motion_thumb_gray(one), cd._motion_thumb_gray(two)
            mean = sum(one) / len(one)
            spread = max((sum((v - mean) ** 2 for v in one) / len(one)) ** 0.5, 1.0)
            if (cd._motion_cells(*pair) != cells_plain(*pair) or pair[0][1] != mean
                    or abs(pair[0][2] - spread) > 1e-9):
                wrong.append((grid, mid, how))
    check("LA19 the fast picture comparison gives exactly the cell-by-cell result", not wrong, str(wrong))
    check("N2 colour measure: +-20 off neutral = 20",
          cd._motion_chroma(bytes([148, 108]) * 768) == 20)
    import io as _io
    from PIL import Image as _I
    b = _io.BytesIO(); _I.open(_io.BytesIO(SCENE)).convert("L").convert("RGB").save(b, "JPEG")
    grey, colourful = cd._motion_jpeg_chroma(b.getvalue()), cd._motion_jpeg_chroma(SCENE)
    check("N2 snapshot path: a black-and-white JPEG reads as night",
          grey is not None and grey <= cd.NIGHT_CHROMA_MAX, f"{grey}")
    check("N2 snapshot path: a colour JPEG reads as day",
          colourful is not None and colourful >= cd.DAY_CHROMA_MIN, f"{colourful}")
    check("N2 snapshot path: a broken JPEG gives None", cd._motion_jpeg_chroma(b"junk") is None)

    cd._MOTION.clear(); cd._MOTION_CFG.clear(); cd._HA_LOCATION.clear()
    cd._MOTION_CFG["n1"] = {"level": 80}
    ms = cd._motion_state("n1"); ms["enabled"] = True
    day_area = cd._motion_area_now("n1")
    for t in range(0, 30):
        cd._motion_night_observe("n1", 0.5, 100.0 + t)
    check("N3 black-and-white for 29 s: still day", not ms.get("night"))
    cd._motion_night_observe("n1", 9.0, 130.0)                  # one colour frame
    cd._motion_night_observe("n1", 0.5, 131.0)
    cd._motion_night_observe("n1", 0.5, 150.0)
    check("N3 a colour frame restarts the 30 s hold", not ms.get("night"))
    cd._motion_night_observe("n1", 0.5, 161.5)
    check("N3 black-and-white held 30 s: night", ms.get("night") is True)
    check("N4 night: level 80 works at 95",
          abs(cd._motion_area_now("n1") - cd._motion_area_pct(95)) < 1e-9
          and abs(day_area - cd._motion_area_pct(80)) < 1e-9,
          f"{day_area:.2f}% -> {cd._motion_area_now('n1'):.2f}%")
    for t in range(0, 40):
        cd._motion_night_observe("n1", 3.7, 200.0 + t)          # between the thresholds
    check("N3 colour between the thresholds: no change", ms.get("night") is True)
    cd._motion_night_observe("n1", 8.0, 300.0)
    cd._motion_night_observe("n1", 8.0, 331.0)
    check("N3 colour held 30 s: day again", ms.get("night") is False)

    check("N5 scale past 100 continues: 115 = about 0.52%",
          abs(cd._motion_area_pct(115) - 0.52) < 0.01, f"{cd._motion_area_pct(115):.3f}")
    check("N5 floor 0.4%", cd._motion_area_pct(300) == cd.MOTION_AREA_FLOOR)
    check("N5 day: 0.65% is too small at any setting", cd._motion_level_for_pct(0.65) == 101)
    check("N5 night: 0.65% records from slider 95 (slider units)",
          cd._motion_level_for_pct(0.65, 15) == 95, str(cd._motion_level_for_pct(0.65, 15)))
    check("N5 unchanged in daytime: 5% at 63",
          cd._motion_level_for_pct(5.0) == cd._motion_level_for_pct(5.0, 0) <= 63)
    check("N5 night: 0.3% is under the floor", cd._motion_level_for_pct(0.3, 15) == 101)

    # tuning line and settings payload at night
    ms["night"], ms["chroma"] = True, 0.4
    CAP.lines.clear()
    cd._motion_report_peak("n1", ms, 1000.0)
    cd._motion_note_peak("n1", 0.65, False)
    cd._motion_report_peak("n1", ms, 1061.0)
    line = next((l for l in CAP.lines if "largest change" in l), "")
    check("N6 tuning line: slider units, night +15, colour value",
          "sensitivity 95 or higher" in line and "night +15" in line and "colour 0.4" in line, line)
    pay = cd._motion_settings_payload("n1")
    check("N6 cog payload: night, boost, slider-unit peak",
          pay["night"] is True and pay["night_boost"] == 15 and pay["peak_level"] == 95,
          str({k: pay.get(k) for k in ("night", "night_boost", "peak_level")}))

    # the expectation windows
    sent = []

    async def fake_notify(title, message, nid):
        sent.append((title, message, nid))
    real_notify = cd._ha_notify
    cd._ha_notify = fake_notify
    try:
        cd._HA_LOCATION.update(latitude=51.5074, longitude=-0.1278)
        cd._NIGHT_CHECKED.clear()
        sunset = cd._sun_events_utc(51.5074, -0.1278, d)["sunset"]
        now = sunset + cd.NIGHT_WINDOW_S + 5
        ms["night"], ms["night_note"] = False, None
        ms["observed_since"], ms["observed_last"] = sunset - 2 * 3600, now - 1
        await cd._night_expectation_check("n1", ms, sunset)          # inside the window
        check("N7 nothing reported inside the window", not sent)
        CAP.lines.clear()
        await cd._night_expectation_check("n1", ms, now)
        check("N7 no IR an hour after sunset: HA notification", len(sent) == 1
              and "sunset" in sent[0][1] and sent[0][2] == "anycam_night_n1_sunset", str(sent))
        check("N7 ... a log warning and a cog note",
              any("No switch to night mode" in l for l in CAP.lines) and ms["night_note"])
        await cd._night_expectation_check("n1", ms, now + 10)
        check("N7 reported once per camera and event", len(sent) == 1)
        cd._NIGHT_CHECKED.clear(); ms["night"] = True
        await cd._night_expectation_check("n1", ms, now)
        check("N7 switched as expected: no report, note cleared",
              len(sent) == 1 and ms["night_note"] is None)
        cd._NIGHT_CHECKED.clear(); ms["night"] = False
        ms["observed_since"] = sunset - 10
        await cd._night_expectation_check("n1", ms, now)
        check("N7 not watched through the window: no report", len(sent) == 1)
        cd._NIGHT_CHECKED.clear()
        ms["observed_since"], ms["observed_last"] = sunset - 2 * 3600, now - 600
        await cd._night_expectation_check("n1", ms, now)
        check("N7 not watched lately (detector down): no report", len(sent) == 1)
        sunrise = cd._sun_events_utc(51.5074, -0.1278, d)["sunrise"]
        now = sunrise + cd.NIGHT_WINDOW_S + 5
        cd._NIGHT_CHECKED.clear(); ms["night"] = True
        ms["observed_since"], ms["observed_last"] = sunrise - 2 * 3600, now - 1
        await cd._night_expectation_check("n1", ms, now)
        check("N7 still IR an hour after sunrise: reported",
              len(sent) == 2 and "sunrise" in sent[1][1], str(sent[-1:]))
        # a switch outside the windows is an info line, not a warning
        real_near = cd._near_sun_event
        cd._near_sun_event = lambda now: None
        CAP.lines.clear(); ms["night"] = False; ms["night_cand_t"] = None
        cd._motion_night_observe("n1", 0.3, 500.0)
        cd._motion_night_observe("n1", 0.3, 531.0)
        cd._near_sun_event = real_near
        check("N8 switch outside the windows: logged as unusual",
              any("outside the usual time" in l for l in CAP.lines), str(CAP.lines[-2:]))
    finally:
        cd._ha_notify = real_notify

    # Home Assistant location: retry every 5 min, then twice a day
    answers = [None, {"latitude": 40.0, "longitude": -105.0, "time_zone": "America/Denver"}]
    calls = []

    async def fake_api(method, path, payload=None):
        calls.append((method, path)); return answers.pop(0)
    real_api = cd._ha_api
    cd._ha_api = fake_api
    try:
        cd._HA_LOCATION.clear(); cd._HA_LOC_STATE["next"] = 0.0
        await cd._ha_location_refresh()
        check("N9 no answer: retry in 5 min", not cd._HA_LOCATION
              and 290 < cd._HA_LOC_STATE["next"] - time.monotonic() <= 300)
        await cd._ha_location_refresh()
        check("N9 no second call inside the 5 min", len(calls) == 1)
        cd._HA_LOC_STATE["next"] = 0.0
        await cd._ha_location_refresh()
        check("N9 location received; next refresh in 6 h (2.6.8)",
              cd._HA_LOCATION == {"latitude": 40.0, "longitude": -105.0}
              and 5.9 * 3600 < cd._HA_LOC_STATE["next"] - time.monotonic() <= 6 * 3600
              and calls[-1] == ("GET", "config"))
    finally:
        cd._ha_api = real_api
    os.environ.pop("SUPERVISOR_TOKEN", None)
    check("N9 no Supervisor token: no call", await cd._ha_api("GET", "config") is None)

    src = repo_source()
    cfg = (REPO / "config.yaml").read_text(encoding="utf-8")
    check("N10 config: homeassistant_api true", "homeassistant_api: true" in cfg)
    check("N10 page: cog shows mode and note", 'id="cs-mode"' in src and 'id="cs-night-note"' in src)
    check("N10 detector reads 64x48 yuv420p (4608 bytes a frame)",
          "format=yuv420p" in src and "luma + 2 * (luma // 4)" in src)
    check("N10 keeper runs the check and the location refresh",
          "await _night_expectation_check(camera_id, ms, time.time())" in src
          and "await _ha_location_refresh()" in src)
    cd._MOTION.clear(); cd._MOTION_CFG.clear(); cd._HA_LOCATION.clear()


# ── O. 2.6.7 light hold, single pictures, recording names ───────────────────
async def test_confirm():
    import random as _r
    print("\n[O] 2.6.7 light hold, single-picture changes, recording names")
    real_ref = cd.MOTION_REF_S
    cd.MOTION_REF_S = 1.0          # sections H and M shorten it and leave it so
    W, H = cd.MOTION_GRID
    rnd = _r.Random(11)
    base = bytearray(rnd.randrange(60, 200) for _ in range(W * H))

    def pic(blobs=(), noise=0):
        """The scene, plus bright blocks (x, y, w, h) in grid cells."""
        b = bytearray(base)
        for x, y, w, h in blobs:
            for yy in range(y, y + h):
                for xx in range(x, x + w):
                    b[yy * W + xx] = 255
        if noise:
            b[rnd.randrange(len(b))] ^= 1          # never byte-identical
        return cd._motion_thumb_gray(bytes(b))

    started = []

    async def fake_start(cid, cam, url):
        started.append(cid); cd._MOTION[cid]["recording"] = True
    real_start, real_url = cd._start_recording, cd.build_authenticated_url
    cd._start_recording = fake_start
    cd.build_authenticated_url = lambda cam: "rtsp://x"
    cd.CAMERAS.clear(); cd.CAMERAS["o1"] = {"id": "o1", "name": "Lorex / Dahua DVR/NVR Family ch4",
                                           "ip": "192.168.50.217", "channel": 4}
    level_1pct = 100                                  # 1% of the picture

    def fresh():
        cd._MOTION.clear(); cd._MOTION_CFG.clear(); started.clear()
        cd._MOTION_CFG["o1"] = {"level": level_1pct}
        ms = cd._motion_state("o1"); ms["enabled"] = True
        cd._motion_reset_prev("o1")
        return ms

    async def play(frames, burst=1):
        """Feed pictures as the live detector does; burst = how many arrive at once."""
        for k, f in enumerate(frames, start=1):
            cd._motion_feed("o1", f, 1000.0 + (k // burst) * 0.25 * burst, stream_t=k / 4)
            await asyncio.sleep(0)

    insect = [(10, 10, 20, 3)]                        # 60 cells = 2.0% of 3072
    quiet = lambda n: [pic(noise=1) for _ in range(n)]

    ms = fresh(); CAP.lines.clear()
    await play(quiet(8) + [pic(insect, 1)] + quiet(12))
    check("O1 an insect in one picture: not recorded", not started)
    singles = [l for l in CAP.lines if "in one picture only" in l]
    check("O1 ... logged once as a single-picture change (its echo 1 s later is silent)",
          len(singles) == 1, str(singles))
    for burst in (2, 3):
        ms = fresh()
        await play(quiet(8) + [pic(insect, 1)] + quiet(12), burst=burst)
        check(f"O2 pictures arriving {burst} at a time: still no echo, not recorded", not started)
    ms = fresh()
    await play(quiet(8) + [pic(insect, 1)] * 4 + quiet(8))     # one picture, sent 4 times
    check("O3 ffmpeg repeating the insect picture: not recorded", not started)

    # light hold: a whole-picture change, then the settling pictures after it
    def relit(gain, blob=()):
        b = bytes(min(255, int(v * gain) if i % 7 else 255 - v) for i, v in enumerate(base))
        bb = bytearray(b)
        for x, y, w, h in blob:
            for yy in range(y, y + h):
                for xx in range(x, x + w):
                    bb[yy * W + xx] = 0
        bb[rnd.randrange(len(bb))] ^= 1
        return cd._motion_thumb_gray(bytes(bb))
    walk = [pic([(5 + 4 * k, 20, 4, 10)], 1) for k in range(12)]   # 40 cells, 1.3%, moving
    ms = fresh()
    await play(quiet(8) + walk)
    check("O4 a person moving across 2 pictures in a row: recorded", started == ["o1"])
    ms = fresh()
    await play(quiet(8) + [pic([(5, 5, 12, 10)], 1)] + quiet(8))
    check("O5 one picture 6% changed (a cat dashing past): recorded one picture later",
          started == ["o1"])
    ms = fresh()
    await play(quiet(8) + [pic([(5, 5, 12, 10)], 1), relit(1.0)] + [relit(1.0) for _ in range(12)])
    check("O5 a big change followed by a light change (half-switched picture): not recorded",
          not started)

    ms = fresh(); CAP.lines.clear()
    after = [relit(1.0, [(30, 30, 4, 3)]) for _ in range(3)] + [relit(1.0) for _ in range(12)]
    await play(quiet(8) + after)
    check("O6 a light change, then settling changes inside 2 s: not recorded",
          not started and any("light change" in l for l in CAP.lines))
    ms = fresh()
    await play(quiet(8) + [relit(1.0) for _ in range(11)]
               + [relit(1.0, [(5 + 4 * k, 20, 4, 10)]) for k in range(12)])
    check("O7 a person after the 2 s hold: recorded", started == ["o1"])

    # snapshot path (no stream clock): one comparison a second, no confirmation
    ms = fresh()
    for k, f in enumerate([pic(noise=1), pic(noise=1), pic(insect, 1)]):
        cd._motion_feed("o1", f, 5000.0 + k)
        await asyncio.sleep(0)
    check("O8 snapshot cameras: one comparison a second, records without confirmation",
          started == ["o1"])
    cd._start_recording, cd.build_authenticated_url = real_start, real_url

    check("O9 name tag: Lorex DVR channel -> LorexCH4",
          cd._cam_file_tag({"name": "Lorex / Dahua DVR/NVR Family ch4", "channel": 4, "ip": "192.168.50.217"}) == "LorexCH4")
    check("O9 name tag: Hikvision -> Hikvision33",
          cd._cam_file_tag({"name": "Hikvision DS-2DE4A425IW-DE", "ip": "10.0.0.33"}) == "Hikvision33")
    check("O9 name tag: generic camera -> Camera73",
          cd._cam_file_tag({"name": "Generic IP Camera (192.168.50.73)", "ip": "192.168.50.73"}) == "Camera73",
          cd._cam_file_tag({"name": "Generic IP Camera (192.168.50.73)", "ip": "192.168.50.73"}))
    check("O9 name tag: no name -> Camera",
          cd._cam_file_tag({}) == "Camera")
    src = repo_source()
    check("O10 recordings start with the camera tag (4.1.1: the zone comes after it, dashes)",
          'base     = f"{_cam_file_tag(camera)}{zone_tag}-{ts}"' in src)
    check("O10 live detector passes the stream clock", "stream_t=frames / MOTION_DETECT_FPS" in src)
    cd._MOTION.clear(); cd._MOTION_CFG.clear(); cd.CAMERAS.clear()
    cd.MOTION_REF_S = real_ref


# ── P. 2.6.7 classic view and a camera that resets connections ──────────────
async def test_acd_classic():
    print("\n[P] 2.6.7 a camera that resets connections")
    # 4.6.0 (C21): P1 tested the classic view's own fallback, which is gone.
    conf = json.loads(cd._go2rtc_config())
    check("P0 4.6.0 (C21): go2rtc runs its mjpeg module, for the player's mjpeg mode",
          "mjpeg" in conf["app"]["modules"])
    board = {"id": "esp", "ip": "10.9.9.44", "stream_url": "rtsp://10.9.9.44:554/stream",
             "stream_codec": "mjpeg", "stream_width": 800, "stream_height": 600,
             "stream_profiles": [{"url": "rtsp://10.9.9.44:554/stream", "stream_codec": "",
                                  "stream_width": None, "stream_height": None}]}
    lv = cd._go2rtc_quality_levels(board)
    check("P0 ... a board's profile saved without details takes the camera's MJPEG, 800x600",
          lv[:1] == [{"profile": 0, "width": 800, "height": 600, "codec": "mjpeg"}], str(lv))
    check("P1 4.6.0 (C21): snap_loop takes no native_res",
          "native_res" not in __import__("inspect").signature(cd.snap_loop).parameters)
    ip = "10.9.9.22"
    check("P2 no cooldown in force: _acd_active is False", cd._acd_active(ip) is False
          and cd._acd_active("") is False)


# ── Q. 2.6.8 a wrong Home Assistant home location (C16) ─────────────────────
async def test_location_check():
    print("\n[Q] 2.6.8 wrong home location")
    ok = cd._ha_location_plausible
    check("Q1 Amsterdam (the default) with a time zone 7 hours away: wrong",
          ok(4.89, "America/New_York") is False and ok(4.89, "America/Chicago") is False)
    check("Q1 real pairs accepted: New York, Chicago, Amsterdam, Sydney, Honolulu",
          all([ok(-97.1, "America/New_York"), ok(-87.6, "America/Chicago"),
               ok(4.89, "Europe/Amsterdam"), ok(151.2, "Australia/Sydney"),
               ok(-157.8, "Pacific/Honolulu")]))
    check("Q1 wide zones accepted: western China, Spain",
          ok(75.9, "Asia/Shanghai") and ok(-8.5, "Europe/Madrid"))
    check("Q1 the date line: Fiji (178 E) and Samoa (-172) accepted",
          ok(178.4, "Pacific/Fiji") and ok(-171.8, "Pacific/Apia"))
    check("Q1 standard time, not summer time: Chicago is -6 all year",
          cd._tz_std_offset_h("America/Chicago") == -6.0)
    check("Q1 unknown zone name: falls back to the add-on's own zone, no crash",
          isinstance(cd._tz_std_offset_h("Bogus/Zone"), float)
          and isinstance(cd._tz_std_offset_h(None), float))

    answers = [{"latitude": 52.37, "longitude": 4.89, "time_zone": "America/New_York"},
               {"latitude": 52.37, "longitude": 4.89, "time_zone": "America/New_York"},
               {"latitude": 49.9, "longitude": -97.1, "time_zone": "America/New_York"}]

    async def fake_api(method, path, payload=None):
        return answers.pop(0)
    real_api = cd._ha_api
    cd._ha_api = fake_api
    cd._MOTION.clear(); cd._MOTION_CFG.clear()
    ms = cd._motion_state("q1"); ms["enabled"] = True
    try:
        cd._HA_LOCATION.clear(); cd._HA_LOCATION.update(latitude=1.0, longitude=1.0)
        cd._HA_LOC_STATE.update(next=0.0, mismatch=False)
        CAP.lines.clear()
        await cd._ha_location_refresh()
        warn = [l for l in CAP.lines if "does not match its time zone" in l]
        check("Q2 wrong location: check off (no location kept), one warning",
              not cd._HA_LOCATION and cd._HA_LOC_STATE["mismatch"] and len(warn) == 1, str(warn))
        check("Q2 ... no sunrise or sunset events, so no notifications",
              cd._sun_events_around(time.time()) == [])
        check("Q2 ... the cog panel shows the note",
              cd._motion_settings_payload("q1")["night_note"] == cd.HA_LOC_NOTE)
        check("Q2 ... asked again in 6 h",
              5.9 * 3600 < cd._HA_LOC_STATE["next"] - time.monotonic() <= 6 * 3600)
        cd._HA_LOC_STATE["next"] = 0.0
        await cd._ha_location_refresh()
        check("Q2 still wrong 6 h later: no second warning",
              len([l for l in CAP.lines if "does not match its time zone" in l]) == 1)
        cd._HA_LOC_STATE["next"] = 0.0
        await cd._ha_location_refresh()
        check("Q3 location corrected: check on again, note gone",
              cd._HA_LOCATION == {"latitude": 49.9, "longitude": -97.1}
              and not cd._HA_LOC_STATE["mismatch"]
              and cd._motion_settings_payload("q1")["night_note"] is None
              and len(cd._sun_events_around(time.time())) >= 4)
    finally:
        cd._ha_api = real_api
        cd._HA_LOCATION.clear(); cd._HA_LOC_STATE.update(next=0.0, mismatch=False)
        cd._MOTION.clear()
    src = repo_source()
    check("Q4 cog help no longer promises SFTP for 2.6.8; since 3.7.0-rc2.0 it points to Remote Storage",
          "SFTP, FTPS or FTP, use Remote Storage" in src and "planned for 2.6.8" not in src)


# ── R. 3.0.0-rc1.0 no credentials in any log line (E4) ──────────────────────
async def test_redaction():
    print("\n[R] 3.0.0-rc1.0 credentials never reach the log")
    r = cd._redact
    check("R1 user:password@ removed",
          r("open rtsp://admin:hunter2@10.0.0.33:554/ch1 ok") == "open rtsp://***@10.0.0.33:554/ch1 ok")
    check("R1 a password with @ and : in it leaves nothing behind",
          "p@ss" not in r("rtsp://admin:p@ss:w0rd@10.0.0.33/x") and "w0rd" not in r("rtsp://admin:p@ss:w0rd@10.0.0.33/x"))
    check("R1 query credentials removed, the rest kept",
          r("GET http://10.0.0.22/snap.jpg?chn=1&user=admin&password=hunter2&q=5")
          == "GET http://10.0.0.22/snap.jpg?chn=1&user=***&password=***&q=5")
    check("R1 usr= and pwd= (Hipcam style) removed",
          r("http://10.0.0.22/tmpfs/snap.jpg?usr=admin&pwd=s3cret") == "http://10.0.0.22/tmpfs/snap.jpg?usr=***&pwd=***")
    check("R1 two URLs on one line, and text after them, handled separately",
          r("a rtsp://u:p@h1/x | b rtsp://h2/y mail me@example.com")
          == "a rtsp://***@h1/x | b rtsp://h2/y mail me@example.com")
    check("R1 nothing to remove: unchanged",
          r("Motion [192.168.50.217_554_ch4]: 1.3% changed (threshold 1.0%)")
          == "Motion [192.168.50.217_554_ch4]: 1.3% changed (threshold 1.0%)")
    check("R2 _strip_creds: bounded to the host part",
          cd._strip_creds("rtsp://admin:p@ss@10.0.0.33/ch1") == "rtsp://10.0.0.33/ch1"
          and cd._strip_creds("rtsp://10.0.0.33/ch1 | note me@example.com") == "rtsp://10.0.0.33/ch1 | note me@example.com")

    import io as _io
    import logging as _logging
    stream = _io.StringIO()
    handler = _logging.StreamHandler(stream)
    handler.addFilter(cd._credential_filter)
    root = _logging.getLogger()
    root.addHandler(handler)
    cd._LOG_BUFFER.clear()
    try:
        cd.log.warning("ffmpeg: rtsp://admin:hunter2@10.0.0.33:554/ch1: Invalid data")
        cd.log.warning("snap %s failed", "http://10.0.0.22/s.jpg?user=admin&password=hunter2")
        _logging.getLogger("aiohttp.client").warning("Cannot connect to rtsp://root:hunter2@10.0.0.9/")
    finally:
        root.removeHandler(handler)
    out = stream.getvalue()
    check("R3 the filter covers AnyCam's lines, %-style arguments and library loggers",
          "hunter2" not in out and out.count("***") == 4, out)
    check("R3 the page's log panel (_LOG_BUFFER) is covered too",
          cd._LOG_BUFFER and not any("hunter2" in e["msg"] for e in cd._LOG_BUFFER))
    check("R3 every root handler carries the filter",
          all(cd._credential_filter in h.filters for h in root.handlers
              if type(h).__name__ in ("StreamHandler", "_BufHandler")),
          str([(type(h).__name__, len(h.filters)) for h in root.handlers]))


# ── S. 3.0.0-rc1.3 probe_http_identity restored (B19) ───────────────────────
async def test_http_identity():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    print("\n[S] 3.0.0-rc1.3 HTTP identity check restored")

    def serve(server_header, body):
        class Handler(BaseHTTPRequestHandler):
            server_version, sys_version = server_header, ""

            def do_GET(self):
                data = body.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv

    loop = asyncio.get_running_loop()
    cam = serve("Hipcam RealServer/V1.0", "<html><head><title>Microseven Cameras</title></head></html>")
    plain = serve("nginx", "<html><head><title>Welcome</title></head><body>It works.</body></html>")
    try:
        r = await loop.run_in_executor(None, cd.probe_http_identity, "127.0.0.1", cam.server_port, 2)
        check("S1 a Microseven web page: identified as a camera, brand from CAMERA_DB",
              r["is_camera"] is True and "Hipcam" in r["manufacturer"]
              and "Hipcam" in r["server"] and "Microseven" in r["title"], str(r)[:200])
        r2 = await loop.run_in_executor(None, cd.probe_http_identity, "127.0.0.1", plain.server_port, 2)
        check("S2 an ordinary web page: not a camera, no brand",
              r2["is_camera"] is False and r2["manufacturer"] == "" and r2["server"].startswith("nginx"),
              str(r2)[:200])
        check("S3 the wrapper probe_http_for_camera works again",
              cd.probe_http_for_camera("127.0.0.1", cam.server_port, 2) is True
              and cd.probe_http_for_camera("127.0.0.1", plain.server_port, 2) is False)
    finally:
        cam.shutdown(); plain.shutdown()
    r3 = await loop.run_in_executor(None, cd.probe_http_identity, "127.0.0.1", 9, 1)
    check("S4 nothing listening: an empty result, no error",
          r3["is_camera"] is False and r3["title"] == "" and r3["manufacturer"] == "", str(r3)[:120])
    import ast as _ast
    src = repo_source()
    fns = {n.name: n for n in _ast.parse(src).body
           if isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef))}
    fp = _ast.get_source_segment(src, fns["_rtsp_options_fingerprint"])
    check("S5 _rtsp_options_fingerprint ends at its return; no unreachable code after it",
          fp.rstrip().endswith("return result") and "Fetch HTTP pages" not in fp)


# ── T. 3.0.0-rc1.4 empty-page text (B21) ────────────────────────────────────
async def test_empty_text():
    print("\n[T] 3.0.0-rc1.4 empty-page text")
    html = cd.build_html()
    check("T1 the page has both texts; the scanning one starts hidden",
          '<p id="empty-idle">No cameras found.<br>Open <strong>Scans</strong> and click <strong>Rescan Entire System</strong>' in html
          and '<p id="empty-scanning" style="display:none">No Cameras Found Yet</p>' in html)
    check("T1 the scan status poll sets the text", "_setEmptyText(running);" in html)


# ── U. 3.0.0-rc1.4 the scan ──────────────────────────────────────────────────
# The scan had no tests. These run the REAL run_scan and _probe_host_port; only
# the functions that touch the network are stand-ins (ARP, multicast discovery,
# nmap, and the single-port probers).
class _Swap:
    """Replace add-on functions for a test, and put them back after."""

    def __init__(self, **stubs):
        self.stubs = stubs

    def __enter__(self):
        self.real = {k: getattr(cd, k) for k in self.stubs}
        for k, v in self.stubs.items():
            setattr(cd, k, v)
        return self

    def __exit__(self, *exc):
        for k, v in self.real.items():
            setattr(cd, k, v)


async def test_scan():
    print("\n[U] 3.0.0-rc1.4 the scan")
    calls = {"probe": [], "nmap": [], "identity": [], "fp": [], "find": [], "saved": 0, "onvif": []}

    def nmap(ips):
        calls["nmap"].append(list(ips))
        return [
            {"ip": "10.0.0.22", "hostname": "cam22", "mac_addr": "", "mac_vendor": "",
             "open_ports": [{"port": 554, "service": "rtsp", "product": ""}]},
            {"ip": "10.0.0.33", "hostname": "cam33", "mac_addr": "", "mac_vendor": "",
             "open_ports": [{"port": 80, "service": "http", "product": ""},
                            {"port": 554, "service": "rtsp", "product": ""},
                            {"port": 8000, "service": "http", "product": ""}]},
            {"ip": "10.0.0.50", "hostname": "printer", "mac_addr": "", "mac_vendor": "",
             "open_ports": [{"port": 80, "service": "http", "product": "HP printer httpd"}]},
        ]

    async def probe(ip, port, hostname, initial, prev, verdict, reason, loop, host_meta=None):
        calls["probe"].append((ip, port, initial, verdict, bool(host_meta.get("host_skip_layer1_alt"))))

        def card(proto, status, url=""):
            return {"id": f"{ip}_{port}", "ip": ip, "hostname": hostname, "port": port,
                    "protocol": proto, "stream_url": url, "name": hostname, "status": status,
                    "user_saved": False}
        if (ip, port) == ("10.0.0.22", 554):
            return card("RTSP", "ready", "rtsp://10.0.0.22:554/11")
        if (ip, port) == ("10.0.0.33", 554):
            host_meta["rtsp_speaker_confirmed"] = True
            return card("RTSP", "needs_credentials")
        if ip == "10.0.0.33":
            return card("HTTP", "needs_credentials")
        return None

    def identity(ip, port, timeout=5):
        calls["identity"].append((ip, port))
        return {"is_camera": True, "title": "", "server": "Hipcam RealServer/V1.0",
                "manufacturer": "Hipcam/Microseven", "notes": ""}

    def fingerprint(host, port):
        calls["fp"].append((host, port))
        return {"error": "refused", "looks_like_rtsp": False}

    def find(ip, port, username="", password="", host_meta=None, **kw):
        calls["find"].append((ip, port))
        return None

    def onvif_first(url, timeout=6):            # 3.8.0-rc1.0 (B54)
        calls["onvif"].append(url)
        return ("login", []) if "10.0.0.70" in url else ("none", [])

    def saved():
        calls["saved"] += 1

    world = _Swap(
        get_local_subnet=lambda: "10.0.0.0/26", get_default_gateway=lambda: "10.0.0.1",
        discover_live_hosts=lambda subnet: {"10.0.0.1", "10.0.0.22", "10.0.0.33", "10.0.0.50",
                                            "10.0.0.60", "172.30.32.1", "169.254.1.1"},
        onvif_discover=lambda timeout: [
            {"ip": "10.0.0.33", "name": "CAM33", "onvif_scopes": "",
             "xaddrs": "http://10.0.0.33/onvif/device_service"},
            {"ip": "10.0.0.70", "name": "IPCAM", "onvif_scopes": "",
             "xaddrs": "http://10.0.0.70:8080/onvif/device_service"}],
        ssdp_discover=lambda timeout: [], mdns_discover=lambda timeout: [],
        broad_nmap_scan=lambda ips: [], focused_nmap_scan=nmap, _probe_host_port=probe,
        probe_http_identity=identity, _rtsp_options_fingerprint=fingerprint,
        find_rtsp_path=find, onvif_probe_no_login=onvif_first, save_cameras=saved)
    keep = (dict(cd.CAMERAS), set(cd.BLACKLIST), cd.SCAN_OPTIONS.get("broad_sweep"))
    cd.CAMERAS.clear(); cd.BLACKLIST.clear(); cd.BLACKLIST.add("10.0.0.33_8000")
    cd.CAMERAS["manual_1"] = {"id": "manual_1", "ip": "10.0.0.99", "user_saved": True,
                              "status": "ready", "protocol": "RTSP", "port": 554}
    cd.CAMERAS["stale_1"] = {"id": "stale_1", "ip": "10.0.0.98", "user_saved": False,
                             "status": "ready", "protocol": "RTSP", "port": 554}
    cd.SCAN_OPTIONS["broad_sweep"] = False
    try:
        with world:
            await cd.run_scan()
        cams = cd.CAMERAS
        check("U1 the port scan gets every live host, sorted; not the gateway, Docker or link-local addresses",
              calls["nmap"] == [["10.0.0.22", "10.0.0.33", "10.0.0.50", "10.0.0.60", "10.0.0.70"]],
              str(calls["nmap"]))
        check("U2 each open port is probed; the RTSP port first; a blacklisted port is skipped",
              [c[:2] for c in calls["probe"]] == [("10.0.0.22", 554), ("10.0.0.33", 554),
                                                  ("10.0.0.33", 80), ("10.0.0.50", 80)],
              str(calls["probe"]))
        check("U2 after the RTSP port answers, the host's other ports skip the RTSP path walk",
              calls["probe"][2] == ("10.0.0.33", 80, "HTTP", "camera", True)
              and calls["probe"][1][4] is False, str(calls["probe"][1:3]))
        check("U2 a printer is classified before it is probed",
              calls["probe"][3][3] == "not_camera", str(calls["probe"][3]))
        check("U3 result: saved cameras stay, unsaved old cards go, new cards arrive",
              sorted(cams) == ["10.0.0.22_554", "10.0.0.33_554", "10.0.0.70_onvif", "manual_1"],
              str(sorted(cams)))
        check("U3 one card per device: the HTTP card of a device with an RTSP card is dropped",
              "10.0.0.33_80" not in cams and cams["10.0.0.33_554"]["status"] == "needs_credentials")
        check("U4 a device found by both the port scan and ONVIF: its card gets the ONVIF address",
              cams["10.0.0.33_554"].get("onvif") is True
              and cams["10.0.0.33_554"]["xaddrs"] == "http://10.0.0.33/onvif/device_service")
        o = cams["10.0.0.70_onvif"]
        check("U5 a device found by ONVIF only: a card that asks for a password",
              o["protocol"] == "ONVIF" and o["status"] == "needs_credentials"
              and o["requires_credentials"] is True and o["verdict_reason"] == "ONVIF asks for a login")
        check("U5 ... B54 + 3.8.0-rc2: one ONVIF request without a login, and one RTSP realm "
              "fingerprint; no web page, no path search",
              calls["identity"] == [] and calls["fp"] == [("10.0.0.70", 554)] and calls["find"] == []
              and calls["onvif"] == ["http://10.0.0.33/onvif/media",
                                     "http://10.0.0.70:8080/onvif/media"],
              f"fp={calls['fp']} onvif={calls['onvif']}")
        st = cd.SCAN_STATE
        check("U6 the scan ends: not running, 100%, counts in the message, cameras saved once",
              st["running"] is False and st["progress"] == 100 and st["stage"] == 0
              and st["message"] == "Scan complete — 4 device(s), 2 streaming." and calls["saved"] == 1,
              str({k: st[k] for k in ("running", "progress", "message")}))
        check("U6 the host list for the port scanner: probed hosts, then silent ones",
              [h["ip"] for h in cd.ARP_HOSTS] == ["10.0.0.22", "10.0.0.33", "10.0.0.50",
                                                 "10.0.0.60", "10.0.0.70"])
        check("U6 the waiting list of new cards is empty again", cd.PENDING_CAMERAS is None)

        def boom(subnet):
            raise RuntimeError("no network")
        real_error = cd.log.error
        cd.log.error = lambda *a, **k: None          # the scan logs the failure with its trace
        try:
            with _Swap(get_local_subnet=lambda: "10.0.0.0/26", get_default_gateway=lambda: "10.0.0.1",
                       discover_live_hosts=boom, onvif_discover=lambda t: [], ssdp_discover=lambda t: [],
                       mdns_discover=lambda t: [], save_cameras=saved):
                await cd.run_scan()
        finally:
            cd.log.error = real_error
        check("U7 a failure inside the scan: reported in the status, the scan is not left running",
              cd.SCAN_STATE["running"] is False and cd.SCAN_STATE["message"] == "Scan error: no network"
              and cd.PENDING_CAMERAS is None, cd.SCAN_STATE["message"])
        check("U7 ... and the saved camera is still there", "manual_1" in cd.CAMERAS)
    finally:
        cd.CAMERAS.clear(); cd.CAMERAS.update(keep[0])
        cd.BLACKLIST.clear(); cd.BLACKLIST.update(keep[1])
        cd.SCAN_OPTIONS["broad_sweep"] = keep[2]
        cd.SCAN_STATE.update(running=False, progress=0, message="Idle. Click Scan to begin.")

    # ── U16 3.8.0-rc3 (B55): skip confident non-cameras, keep camera-MAC and
    #    multicast devices ───────────────────────────────────────────────────
    b55 = []

    async def b55_probe(ip, port, hostname, initial, prev, verdict, reason, loop, host_meta=None):
        b55.append(ip)
        return None

    def b55_nmap(ips):
        return [
            {"ip": "10.0.0.31", "hostname": "cam", "mac_addr": "28:57:BE:00:00:01", "mac_vendor": "",
             "open_ports": [{"port": 554, "service": "rtsp", "product": ""}]},          # camera OUI (Hikvision)
            {"ip": "10.0.0.32", "hostname": "pc", "mac_addr": "00:1A:A0:00:00:01", "mac_vendor": "",
             "open_ports": [{"port": 80, "service": "http", "product": ""}]},            # non-camera OUI (Dell)
            {"ip": "10.0.0.33", "hostname": "prn", "mac_addr": "", "mac_vendor": "",
             "open_ports": [{"port": 9100, "service": "jetdirect", "product": ""},       # printer port
                            {"port": 80, "service": "http", "product": ""}]},
            {"ip": "10.0.0.34", "hostname": "odd", "mac_addr": "00:1A:A0:00:00:02", "mac_vendor": "",
             "open_ports": [{"port": 8080, "service": "http", "product": ""}]},          # non-camera OUI but ONVIF
        ]
    keep2 = (dict(cd.CAMERAS), set(cd.BLACKLIST), cd.SCAN_OPTIONS.get("broad_sweep"))
    cd.CAMERAS.clear(); cd.BLACKLIST.clear(); cd.REMOVED_CAMERAS.clear()
    cd.SCAN_OPTIONS["broad_sweep"] = False
    with _Swap(get_local_subnet=lambda: "10.0.0.0/26", get_default_gateway=lambda: "10.0.0.1",
               discover_live_hosts=lambda s: {"10.0.0.31", "10.0.0.32", "10.0.0.33", "10.0.0.34"},
               onvif_discover=lambda t: [{"ip": "10.0.0.34", "name": "X", "onvif_scopes": "",
                                          "xaddrs": "http://10.0.0.34/onvif/device_service"}],
               ssdp_discover=lambda t: [], mdns_discover=lambda t: [], broad_nmap_scan=lambda i: [],
               focused_nmap_scan=b55_nmap, _probe_host_port=b55_probe,
               onvif_probe_no_login=lambda *a, **k: ("none", []),
               find_rtsp_path=lambda *a, **k: None, save_cameras=lambda: None):
        await cd.run_scan()
    check("U16 B55: a camera-MAC host is probed; a non-camera-MAC host and a printer-port host are not",
          "10.0.0.31" in b55 and "10.0.0.32" not in b55 and "10.0.0.33" not in b55, str(b55))
    check("U16 ... a non-camera MAC that answers ONVIF is still probed (multicast overrides the MAC skip)",
          "10.0.0.34" in b55, str(b55))
    cd.CAMERAS.clear(); cd.CAMERAS.update(keep2[0])
    cd.BLACKLIST.clear(); cd.BLACKLIST.update(keep2[1]); cd.REMOVED_CAMERAS.clear()
    cd.SCAN_OPTIONS["broad_sweep"] = keep2[2]
    cd.SCAN_STATE.update(running=False, progress=0, message="Idle. Click Scan to begin.")

    # ── the port prober ──────────────────────────────────────────────────────
    fp_ok = {"looks_like_rtsp": True, "status": 401, "server_header": "", "auth_realm": "Login",
             "auth_scheme": "Digest", "public_methods": ["OPTIONS", "DESCRIBE"], "elapsed_ms": 5}

    async def port(port_no, initial, verdict, w, ip="10.0.0.22"):
        order = []

        async def details(url, *a, **k):
            order.append("details")
            return {}
        meta = {"ip": ip, "hostname": "cam"}
        with _Swap(
                find_rtsp_path=lambda i, p, username="", password="", host_meta=None, **k:
                    (order.append("find") or w.get("rtsp")),
                probe_rtmp=lambda i, p: (order.append("rtmp") or w.get("rtmp", False)),
                probe_mjpeg_http=lambda i, p, u, pw: (order.append("mjpeg") or w.get("mjpeg")),
                probe_hls=lambda i, p, u, pw: (order.append("hls") or w.get("hls")),
                probe_webrtc=lambda i, p: (order.append("webrtc") or w.get("webrtc")),
                probe_ws_rtsp=lambda i, p: (order.append("ws") or w.get("ws")),
                _rtsp_options_fingerprint=lambda h, p: (order.append("fp") or w.get("fp", {"error": "refused"})),
                get_local_ip=lambda: "10.0.0.24", probe_stream_details=details):
            cam = await cd._probe_host_port(ip, port_no, "cam", initial, {}, verdict, "",
                                            asyncio.get_running_loop(), host_meta=meta)
        return cam, order, meta

    cam, order, meta = await port(554, "RTSP", "camera", {"rtsp": "rtsp://10.0.0.22:554/11", "fp": fp_ok})
    check("U8 RTSP port, a stream opens without a password: a ready card",
          cam["id"] == "10.0.0.22_554" and cam["protocol"] == "RTSP" and cam["status"] == "ready"
          and cam["stream_url"] == "rtsp://10.0.0.22:554/11" and cam["requires_credentials"] is False
          and order == ["fp", "find", "details"], f"{cam and cam.get('status')} {order}")
    check("U8 ... the fingerprint marks the host as an RTSP speaker for its other ports",
          meta.get("rtsp_speaker_confirmed") is True and meta.get("rtsp_auth_realm") == "Login"
          and meta.get("rtsp_public_methods") == "OPTIONS,DESCRIBE", str(meta))
    cam, order, meta = await port(554, "RTSP", "camera", {"rtsp": None, "fp": fp_ok})
    check("U9 RTSP port, no stream without a password: a card that asks for one",
          cam["status"] == "needs_credentials" and cam["requires_credentials"] is True
          and cam["stream_url"] == "" and order == ["fp", "find"], f"{cam and cam.get('status')} {order}")
    cam, order, _ = await port(80, "HTTP", "camera", {"mjpeg": "http://10.0.0.22:80/video.mjpg"})
    check("U10 web port with an MJPEG stream: a ready MJPEG card, found first",
          cam["protocol"] == "MJPEG" and cam["status"] == "ready" and cam["display"] == "mjpeg"
          and order == ["mjpeg", "details"], f"{cam and cam.get('protocol')} {order}")
    cam, order, _ = await port(8080, "HTTP", "unknown", {"hls": "http://10.0.0.22:8080/live.m3u8"})
    check("U10 web port with an HLS stream: a ready HLS card",
          cam["protocol"] == "HLS" and cam["display"] == "hls" and order == ["mjpeg", "hls", "details"])
    cam, order, _ = await port(80, "HTTP", "camera", {})
    check("U11 web port of a camera, no stream found: every prober tried in order, then a password card",
          cam["protocol"] == "HTTP" and cam["status"] == "needs_credentials"
          and order == ["mjpeg", "hls", "find", "webrtc", "ws"], f"{cam and cam.get('status')} {order}")
    cam, order, _ = await port(80, "HTTP", "not_camera", {})
    check("U11 the same on a device that is not a camera: no card", cam is None, str(cam))
    cam, order, _ = await port(1935, "RTMP", "camera", {"rtmp": True})
    check("U12 RTMP port: a ready RTMP card", cam["protocol"] == "RTMP" and cam["status"] == "ready"
          and cam["stream_url"] == "rtmp://10.0.0.22:1935/live/stream" and order == ["rtmp"])

    # ── the scan API ─────────────────────────────────────────────────────────
    app = web.Application()
    app.router.add_post("/api/scan/cancel", cd.api_scan_cancel)
    app.router.add_get("/api/scan/status", cd.api_scan_status)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.get(base + "/api/scan/status") as r:
                body = await r.json()
            check("U13 status: the scan state as JSON", r.status == 200 and body["running"] is False
                  and "message" in body and "progress" in body, str(body)[:120])
            async with sess.post(base + "/api/scan/cancel") as r:
                check("U13 cancel with no scan running: refused", r.status == 400)
    finally:
        await runner.cleanup()

    # ── 3.0.0-rc1.5 (B22): Cancel stops the scan ────────────────────────────
    probed, identity_calls = [], []
    gate = asyncio.Event()

    async def slow_probe(ip, port, hostname, initial, prev, verdict, reason, loop, host_meta=None):
        probed.append((ip, port))
        if len(probed) == 1:
            gate.set()                         # the test presses Cancel now
            await asyncio.sleep(0.05)
        return None

    two_hosts = lambda ips: [
        {"ip": "10.0.0.22", "hostname": "a", "mac_addr": "", "mac_vendor": "",
         "open_ports": [{"port": 554, "service": "rtsp", "product": ""},
                        {"port": 80, "service": "http", "product": ""}]},
        {"ip": "10.0.0.33", "hostname": "b", "mac_addr": "", "mac_vendor": "",
         "open_ports": [{"port": 554, "service": "rtsp", "product": ""}]}]
    req = make_mocked_request("POST", "/api/scan/cancel")
    with _Swap(get_local_subnet=lambda: "10.0.0.0/26", get_default_gateway=lambda: "10.0.0.1",
               discover_live_hosts=lambda subnet: {"10.0.0.22", "10.0.0.33"},
               onvif_discover=lambda t: [{"ip": "10.0.0.70", "name": "X", "onvif_scopes": "",
                                          "xaddrs": "http://10.0.0.70/onvif/device_service"}],
               ssdp_discover=lambda t: [], mdns_discover=lambda t: [], broad_nmap_scan=lambda i: [],
               focused_nmap_scan=two_hosts, _probe_host_port=slow_probe,
               probe_http_identity=lambda *a, **k: identity_calls.append(a) or {},
               save_cameras=lambda: None):
        cd.SCAN_STATE["running"] = True        # api_scan sets this before it starts the task
        task = asyncio.create_task(cd.run_scan())
        await gate.wait()
        r = await cd.api_scan_cancel(req)
        await task
    check("U14 Cancel during the port probing: answered 'cancelling'",
          r.status == 200 and json.loads(r.body)["status"] == "cancelling")
    check("U14 ... no port is probed after it, and no ONVIF-only device",
          probed == [("10.0.0.22", 554)] and identity_calls == [], str(probed))
    check("U14 ... the scan ends and says it was cancelled",
          cd.SCAN_STATE["running"] is False
          and cd.SCAN_STATE["message"].startswith("Scan cancelled"), cd.SCAN_STATE["message"])
    check("U14 ... and the next scan starts with the flag cleared", cd.SCAN_CANCELLED is False)

    nmap_called = []

    def slow_arp(subnet):
        cd.SCAN_CANCELLED = True               # Cancel pressed during discovery
        return {"10.0.0.22"}
    with _Swap(get_local_subnet=lambda: "10.0.0.0/26", get_default_gateway=lambda: "10.0.0.1",
               discover_live_hosts=slow_arp, onvif_discover=lambda t: [], ssdp_discover=lambda t: [],
               mdns_discover=lambda t: [], focused_nmap_scan=lambda ips: nmap_called.append(ips) or [],
               save_cameras=lambda: None):
        await cd.run_scan()
    check("U15 Cancel during discovery: no port scan, and the status says cancelled",
          nmap_called == [] and cd.SCAN_STATE["message"] == "Scan cancelled"
          and cd.SCAN_STATE["running"] is False, cd.SCAN_STATE["message"])
    cd.SCAN_STATE.update(running=False, progress=0, message="Idle. Click Scan to begin.")


# ── V. 3.0.0-rc1.5 the manufacturer database and brand identification ───────
# Written before these functions left camera_discovery.py (build plan E1).
async def test_brand():
    print("\n[V] 3.0.0-rc1.5 manufacturer database and brand identification")
    check("V1 a MAC address in any form gives its OUI key",
          cd._oui_key("1c-c3-16-aa-bb-cc") == "1C:C3:16" and cd._oui_key("1C:C3:16:AA:BB:CC") == "1C:C3:16"
          and cd._oui_key("") == "" and cd._oui_key("1c:c3") == "")
    saved_db = dict(cd._OUI_DB)
    cd._OUI_DB.clear()
    cd._OUI_DB.update({"AA:00:01": "Microseven Inc", "AA:00:02": "Cisco Systems, Inc",
                       "AA:00:03": "Acme Widgets"})
    try:
        check("V2 lookup_oui: the downloaded table first",
              cd.lookup_oui("aa:00:01:12:34:56") == "Microseven Inc")
        check("V2 ... then the built-in camera and non-camera lists",
              cd.lookup_oui("28:57:BE:00:00:01") == "(known camera manufacturer)"
              and cd.lookup_oui("00:00:0C:00:00:01") == "(known non-camera device)")
        check("V2 ... an unknown or bad address gives nothing",
              cd.lookup_oui("02:00:00:00:00:01") == "" and cd.lookup_oui("x") == "")
        check("V3 oui_is_camera: a vendor that matches a camera alias",
              cd.oui_is_camera("AA:00:01:00:00:00") is True)
        check("V3 ... a vendor with a non-camera word", cd.oui_is_camera("AA:00:02:00:00:00") is False)
        check("V3 ... the built-in lists when the vendor is unknown",
              cd.oui_is_camera("28:57:BE:00:00:01") is True and cd.oui_is_camera("00:00:0C:00:00:01") is False)
        check("V3 ... nothing known: None",
              cd.oui_is_camera("AA:00:03:00:00:00") is None and cd.oui_is_camera("") is None)
    finally:
        cd._OUI_DB.clear(); cd._OUI_DB.update(saved_db)

    cache = SCRATCH / "oui_cache.json"
    cache.write_text(json.dumps({"AB:CD:EF": "Test Vendor"}))
    import urllib.request as _ur
    real = (cd.OUI_CACHE_FILE, cd.DATA_DIR, cd._OUI_DB_LOADED, dict(cd._OUI_DB), _ur.urlopen)
    cd.OUI_CACHE_FILE, cd.DATA_DIR, cd._OUI_DB_LOADED = cache, SCRATCH, False
    cd._OUI_DB.clear()
    fetched = []

    class _Resp:
        def __init__(self, body):
            self.body = body

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    csv_text = ("Registry,Assignment,Organization Name,Organization Address\n"
                "MA-L,0A0B0C,Example Cameras Ltd,Somewhere\nMA-L,bad,Short,x\nMA-L\n")
    _ur.urlopen = lambda req, timeout=30: (fetched.append(req.full_url), _Resp(csv_text.encode()))[1]
    try:
        cd.load_oui_db()
        check("V4 load_oui_db reads the cache file",
              cd._OUI_DB.get("AB:CD:EF") == "Test Vendor" and cd._OUI_DB_LOADED is True)
        cache.write_text(json.dumps({"AB:CD:EF": "Changed"}))
        cd.load_oui_db()
        check("V4 ... once only", cd._OUI_DB["AB:CD:EF"] == "Test Vendor")
        await cd.refresh_oui_db()
        check("V5 refresh_oui_db: a cache under 30 days old is not downloaded again", fetched == [])
        os.utime(cache, (time.time() - 40 * 86400,) * 2)
        await cd.refresh_oui_db()
        check("V5 ... an old cache is downloaded from the IEEE address, parsed and saved",
              fetched == [cd.OUI_CSV_URL]
              and json.loads(cache.read_text()) == {"0A:0B:0C": "Example Cameras Ltd"}
              and cd._OUI_DB.get("0A:0B:0C") == "Example Cameras Ltd", f"{fetched} {cache.read_text()[:80]}")
        os.utime(cache, (time.time() - 40 * 86400,) * 2)

        def broken(req, timeout=30):
            raise OSError("test: offline")
        _ur.urlopen = broken
        CAP.lines.clear()
        await cd.refresh_oui_db()
        check("V5 ... a failed download keeps the old cache and says so",
              json.loads(cache.read_text()) == {"0A:0B:0C": "Example Cameras Ltd"}
              and any("OUI DB download failed" in l for l in CAP.lines))
    finally:
        cd.OUI_CACHE_FILE, cd.DATA_DIR, cd._OUI_DB_LOADED = real[0], real[1], real[2]
        cd._OUI_DB.clear(); cd._OUI_DB.update(real[3])
        _ur.urlopen = real[4]

    check("V6 identify_manufacturer: the bare brand name picks the camera entry, not the NVR",
          (cd.identify_manufacturer("Hikvision web") or {}).get("name") == "Hikvision")
    check("V6 ... a series name picks the NVR entry",
          (cd.identify_manufacturer("hikvision DS-7608 turbo hd") or {}).get("name") == "Hikvision NVR")
    check("V6 ... a short keyword needs word boundaries",
          cd._kw_matches("acti", "interactive printer") is False and cd._kw_matches("acti", "acti camera") is True)
    check("V6 ... nothing known: None", cd.identify_manufacturer("hp laserjet") is None)
    check("V6 the keyword table holds each entry once per keyword",
          [e["name"] for e in cd._DB_ENTRIES_BY_KEY["hikvision"]] == ["Hikvision", "Hikvision NVR"]
          and "microseven" in cd._DB_MANUFACTURERS)

    cam = {"manufacturer": "Hikvision", "mac_vendor": "Microseven Inc"}
    e = cd._identify_camera_brand(cam)
    check("V7 _identify_camera_brand: a brand already set is kept",
          e["name"] == "Hikvision" and cam["manufacturer"] == "Hikvision")
    e = cd._identify_camera_brand(cam, force=True)
    check("V7 ... force=True identifies it again, from the OUI vendor",
          e["name"] == "Hipcam/Microseven" and cam["manufacturer"] == "Hipcam/Microseven")
    cam = {"rtsp_auth_realm": "Login to " + "0123456789abcdef" * 2, "page_title": "Hikvision"}
    check("V7 ... an RTSP realm match wins over the page text",
          cd._identify_camera_brand(cam)["name"] == "Lorex / Dahua DVR-NVR Family"
          and cam["manufacturer"] == "Lorex / Dahua DVR-NVR Family")
    cam = {"name": "webcam"}
    check("V7 ... the generic entry sets no brand",
          cd._identify_camera_brand(cam) is None and "manufacturer" not in cam, str(cam))
    check("V7 ... nothing to go on: None", cd._identify_camera_brand({}) is None)
    check("V7 the throttle comes from the brand",
          cd._brand_throttle_seconds({"mac_vendor": "Microseven Inc"}) == 5.0
          and cd._brand_throttle_seconds({"name": "Hikvision"}) == 0.0)


# ── W. 3.0.0-rc1.5 the page builder ─────────────────────────────────────────
async def test_page_builder():
    print("\n[W] 3.0.0-rc1.5 the page builder")
    html = cd.build_html()
    check("W1 a complete document", html.startswith("<!DOCTYPE html>") and html.rstrip().endswith("</html>"))
    check("W1 every placeholder filled",
          not any(p in html for p in ("___BASE___", "___UNRESTRICTED___",
                                      "___ADAPTIVE_QUALITY___", "___COMMUNITY___"))
          and "CFG_ADAPTIVE_QUALITY" not in html)
    check("W1 the page script is in the page, with the ingress path",
          f"const BASE = '{os.environ['INGRESS_PATH']}';" in html
          and cd._JS[-300:] in html and cd._JS[2000:2300] in html)
    check("W1 CSS braces are single", "*,*::before,*::after{box-sizing:border-box" in html
          and "{{" not in html)
    real = (cd.CFG_UNRESTRICTED_BROWSER, cd.COMMUNITY_ENDPOINT, cd.HTML, cd.build_html)
    try:
        cd.CFG_UNRESTRICTED_BROWSER = True
        cd.COMMUNITY_ENDPOINT = "https://x.example/</script>"
        h2 = cd.build_html()
        check("W2 the settings reach the script",
              "const CFG_UNRESTRICTED_BROWSER = true;" in h2
              and "const STORAGE_UNRESTRICTED = true;" in h2)
        check("W2 the community address is a JSON string with < escaped",
              'const COMMUNITY_ENDPOINT = "https://x.example/\\u003c/script>";' in h2)
        builds = []

        def counting():
            builds.append(1)
            return "<html>built</html>"
        cd.build_html, cd.HTML = counting, None
        r1 = await cd.handle_index(make_mocked_request("GET", "/"))
        r2 = await cd.handle_index(make_mocked_request("GET", "/"))
        check("W3 handle_index builds the page once and serves it as HTML",
              builds == [1] and r1.text == r2.text == "<html>built</html>"
              and r1.content_type == "text/html")
    finally:
        (cd.CFG_UNRESTRICTED_BROWSER, cd.COMMUNITY_ENDPOINT,
         cd.HTML, cd.build_html) = real
        cd.HTML = None


# ── X. 3.0.0-rc1.5 the Enhanced View engine (more than C, E and G) ──────────
async def test_focus_more():
    print("\n[X] 3.0.0-rc1.5 Enhanced View engine")
    started = []

    async def fake_snap_loop(camera_id, url, camera_, native_res=False):
        started.append((camera_id, native_res))
        await asyncio.sleep(1000)
    with _Swap(snap_loop=fake_snap_loop):
        cd.CAMERAS.clear(); cd.CAMERAS["cam1"] = camera()
        cd._SNAP.clear(); cd._MOTION.clear()
        cd._FOCUSED_CAMERA = None; cd._FOCUS_ENGINE = None
        r = await cd.handle_focus_set(make_mocked_request(
            "POST", "/snap/focus/nope", match_info={"camera_id": "nope"}))
        check("X1 unknown camera: 404 and no focus", r.status == 404 and cd._FOCUSED_CAMERA is None)
        # 4.6.0 (C21): one engine. An open without ?engine= starts no full-size loop.
        st = cd._snap_state("cam1")
        await cd.handle_focus_set(make_mocked_request(
            "POST", "/snap/focus/cam1", match_info={"camera_id": "cam1"}))
        await asyncio.sleep(0)
        check("X2 4.6.0 (C21): entry is the go2rtc engine, no full-size loop",
              cd._FOCUS_ENGINE == "go2rtc" and started == [], str(started))
        await cd.handle_focus_clear(make_mocked_request("DELETE", "/snap/focus"))

        # The motion file reads the focus state.
        cd._MOTION["cam1"] = {"enabled": True}
        await cd.handle_focus_set(make_mocked_request(
            "POST", "/snap/focus/cam1?engine=go2rtc", match_info={"camera_id": "cam1"}))
        await asyncio.sleep(0)
        cd._SNAP["cam1"]["task"].cancel(); await asyncio.sleep(0)
        started.clear()
        cd._motion_ensure_loop("cam1")
        await asyncio.sleep(0)
        check("X3 Enhanced View on: motion restarts the armed camera's thumbnail loop",
              started == [("cam1", False)], str(started))
        for s_ in cd._SNAP.values():
            if s_.get("task"):
                s_["task"].cancel()
        await cd.handle_focus_clear(make_mocked_request("DELETE", "/snap/focus"))
        cd._MOTION.clear()
        check("X4 ... focus cleared", cd._FOCUSED_CAMERA is None and cd._FOCUS_ENGINE is None)
        r = await cd.handle_focus_clear(make_mocked_request("DELETE", "/snap/focus"))
        check("X5 leaving with nothing in focus is harmless", r.status == 200)


# ── Y. 3.0.0-rc1.5 the snapshot loop ────────────────────────────────────────
# The real snap_loop, http_snap_loop and handle_snapshot, with stand-in ffmpeg
# processes and a local HTTP camera. Written before the move (build plan E1).
class FakeFfmpeg:
    """A stand-in ffmpeg: writes its chunks to stdout, then ends."""

    def __init__(self, chunks=(), stderr=b"", rc=1):
        self.stdout, self.stderr = asyncio.StreamReader(), asyncio.StreamReader()
        for c in chunks:
            self.stdout.feed_data(c)
        self.stdout.feed_eof()
        if stderr:
            self.stderr.feed_data(stderr)
        self.stderr.feed_eof()
        self.returncode, self.pid, self.killed, self._rc = None, 4321, False, rc

    def kill(self):
        self.killed, self.returncode = True, -9

    async def wait(self):
        if self.returncode is None:
            self.returncode = self._rc
        return self.returncode


def jpeg(tag: bytes) -> bytes:
    return b"\xff\xd8" + tag + b"\xff\xd9"


def opt(args, flag):
    """The value after a flag in an ffmpeg argument list, or None."""
    return args[args.index(flag) + 1] if flag in args else None


async def run_snap(cid, cam, makers, native_res=False, timeout=15):
    """Run the real snap_loop. makers[i]() gives the i-th ffmpeg (the last
    one repeats). Returns the argument list of every ffmpeg start."""
    import random as _rnd
    launches, seen = [], []

    async def fake_exec(*a, **k):
        launches.append(a)
        return makers[min(len(launches), len(makers)) - 1]()
    real = (cd.asyncio.create_subprocess_exec, _rnd.uniform, cd._motion_on_frame)
    cd.asyncio.create_subprocess_exec = fake_exec
    _rnd.uniform = lambda a, b: 0.0                     # no waiting between restarts
    cd._motion_on_frame = lambda c, f: seen.append(f)
    cd._HW_PROBED.set()
    try:
        state = cd._snap_state(cid)
        task = asyncio.create_task(cd.snap_loop(cid, cd.build_authenticated_url(cam), cam))
        state["task"] = task
        await asyncio.wait_for(task, timeout=timeout)
    finally:
        cd.asyncio.create_subprocess_exec, _rnd.uniform, cd._motion_on_frame = real
    return launches, seen


async def test_snapshot_loop():
    print("\n[Y] 3.0.0-rc1.5 the snapshot loop")
    cd._FOCUSED_CAMERA = None; cd._FOCUS_ENGINE = None
    cd._MOTION.clear(); cd._SNAP.clear()
    cid = "cam1"
    nobody = lambda: cd._snap_last_access.__setitem__(cid, time.monotonic() - 100)

    # Y1 card view: arguments, frames, the idle stop
    cam = camera(stream_codec="h264", stream_width=1920)
    cd.CAMERAS.clear(); cd.CAMERAS[cid] = cam
    nobody()
    CAP.lines.clear()
    launches, seen = await run_snap(cid, cam, [
        lambda: FakeFfmpeg([b"junk" + jpeg(b"one")[:3], jpeg(b"one")[3:] + jpeg(b"two")])])
    a, st = launches[0], cd._SNAP[cid]
    check("Y1 card view: one ffmpeg, RTSP over TCP, the camera URL with its password",
          len(launches) == 1 and a[0] == "ffmpeg" and opt(a, "-rtsp_transport") == "tcp"
          and opt(a, "-i") == cd.build_authenticated_url(cam), str(a))
    check("Y1 ... thumbnail filter for H.264, JPEG quality 5, to a pipe",
          opt(a, "-vf") == "fps=10,scale=640:-2,format=yuvj420p" and opt(a, "-q:v") == "5"
          and a[-1] == "pipe:1" and opt(a, "-fflags") == "+nobuffer" and opt(a, "-flags") == "low_delay"
          and "-threads" not in a and "-skip_frame" not in a and "-probesize" not in a)
    check("Y1 ... JPEGs split across reads are joined; every frame is stored and checked for motion",
          st["frame"] == jpeg(b"two") and st["frame_count"] == 2 and st["current_run_frames"] == 2
          and seen == [jpeg(b"one"), jpeg(b"two")])
    check("Y1 ... nobody watching: no restart, and the loop clears its state",
          st["task"] is None and st["proc"] is None
          and any("after exit — not restarting" in l for l in CAP.lines))

    # Y2 the settings that change the arguments
    real_cfg = cd.CFG_LOW_LATENCY
    try:
        cd.CFG_LOW_LATENCY = True
        cam = camera(stream_codec="hevc", stream_width=3840, preferred_transport="udp",
                     needs_fflags_discardcorrupt=True)
        cd.CAMERAS[cid] = cam; cd._SNAP.clear(); nobody()
        launches, _ = await run_snap(cid, cam, [lambda: FakeFfmpeg([jpeg(b"a")])])
        a = launches[0]
        check("Y2 3.0.1 (B20): 4K H.265 card: keyframes only, 480 wide",
              opt(a, "-vf") == "scale=480:-2,format=yuvj420p" and opt(a, "-skip_frame") == "nokey"
              and a.index("-skip_frame") < a.index("-i"), str(a))
        check("Y2 low latency, UDP, discard corrupt",
              opt(a, "-probesize") == "32" and opt(a, "-rtsp_transport") == "udp"
              and opt(a, "-fflags") == "+nobuffer+discardcorrupt", str(a))
        check("Y2 3.0.1 (C11): no thread limit, and never the broken non-reference skip",
              "-threads" not in a and "nonref" not in a, str(a))
        cd.CFG_LOW_LATENCY = False
        cam = camera(stream_codec="hevc", stream_width=1920)
        cd.CAMERAS[cid] = cam; cd._SNAP.clear(); nobody()
        launches, _ = await run_snap(cid, cam, [lambda: FakeFfmpeg([jpeg(b"a")])])
        check("Y2 3.0.1 (C11): H.265 card at its own cap, 8 fps (Low FPS Mode is gone)",
              opt(launches[0], "-vf") == "fps=8,scale=640:-2,format=yuvj420p")
    finally:
        cd.CFG_LOW_LATENCY = real_cfg

    # Y3 4.6.0 (C21): the classic view's full-size loop is gone (P1, G1)

    # Y4 a camera that sends nothing: transport flip at 3, codec cleared at 5
    cam = camera(stream_codec="h264")
    # (5.0.0-rc2: a card shows it until the last start; unwatched, it is not tried again)
    cd.CAMERAS[cid] = cam; cd._SNAP.clear()
    cd._snap_last_access[cid] = time.monotonic()
    CAP.lines.clear()
    launches, _ = await run_snap(cid, cam, [FakeFfmpeg] * 8 + [lambda: (nobody(), FakeFfmpeg([jpeg(b"z")]))[1]])
    tr = [opt(a, "-rtsp_transport") for a in launches]
    check("Y4 three empty runs on TCP, then UDP, once per session",
          tr == ["tcp"] * 3 + ["udp"] * 6 and cam["preferred_transport"] == "udp", str(tr))
    check("Y4 five more empty runs clear the stored codec", cam["stream_codec"] == ""
          and cam["stream_profiles"][0]["stream_codec"] == "")
    check("Y4 restarts counted", cd._SNAP[cid]["restart_count"] == 8)
    cam = camera(stream_codec="h264")
    cd.CAMERAS[cid] = cam; cd._SNAP.clear(); nobody()
    launches, _ = await run_snap(cid, cam, [FakeFfmpeg])
    check("Y4 5.0.0-rc2 (DS10): nobody watches a camera that sends nothing: one start, no more",
          len(launches) == 1, str(len(launches)))

    # Y5 the focus-leave flag ends the loop without a restart
    cam = camera(stream_codec="h264")
    cd.CAMERAS[cid] = cam; cd._SNAP.clear()
    cd._snap_last_access[cid] = time.monotonic()
    cd._snap_state(cid)["focus_leave_kill"] = True
    launches, _ = await run_snap(cid, cam, [lambda: FakeFfmpeg([jpeg(b"k")])])
    check("Y5 focus-leave kill: no restart, flag consumed",
          len(launches) == 1 and "focus_leave_kill" not in cd._SNAP[cid])

    # Y6 which path: HTTP snapshots or ffmpeg
    http_calls = []

    async def fake_http(c, cam_):
        http_calls.append(c)
    with _Swap(http_snap_loop=fake_http):
        cam = camera(stream_codec="h264", http_snap_url="http://10.0.0.33/snap.jpg")
        cd.CAMERAS[cid] = cam; cd._SNAP.clear(); nobody()
        launches, _ = await run_snap(cid, cam, [lambda: FakeFfmpeg([jpeg(b"h")])])
        check("Y6 a snapshot URL and an unconfirmed RTSP stream: HTTP snapshots",
              http_calls == [cid] and launches == [])
        cam["rtsp_probe_ok"] = True; cd._SNAP.clear(); nobody()
        launches, _ = await run_snap(cid, cam, [lambda: FakeFfmpeg([jpeg(b"h")])])
        check("Y6 ... a confirmed RTSP stream: ffmpeg", http_calls == [cid] and len(launches) == 1)

    # Y7 hardware decode: tried first, software after a failed start
    real_hw = (cd.CFG_HW_DECODE, list(cd._HW_DECODER_CANDIDATES))
    cd.CFG_HW_DECODE = True
    try:
        cam = camera()
        cd.CAMERAS[cid] = cam; cd._SNAP.clear(); nobody()
        cd._HW_UNAVAILABLE.discard("hevc_drm")
        launches, _ = await run_snap(cid, cam, [FakeFfmpeg, lambda: FakeFfmpeg([jpeg(b"s")])])
        check("Y7 H.265 starts on the hardware decoder",
              opt(launches[0], "-hwaccel") == "drm"
              and launches[0].index("-hwaccel") < launches[0].index("-i"), str(launches[0]))
        check("Y7 ... no picture from it: software at once, failure counted",
              len(launches) == 2 and "-hwaccel" not in launches[1]
              and cd._SNAP[cid]["hw_session_fails"] == {"hevc_drm": 1})

        # AH1 3.7.0 (B11): ffmpeg could not open the decoder and went on in software
        class LateFfmpeg(FakeFfmpeg):
            def __init__(self):
                super().__init__((), stderr=b"[hevc @ 0x1] Failed to open media device "
                                            b"/dev/media0: Operation not permitted\n")
                self.stdout = asyncio.StreamReader()

                async def later():
                    await asyncio.sleep(0.05)
                    self.stdout.feed_data(jpeg(b"s")); self.stdout.feed_eof()
                asyncio.get_event_loop().create_task(later())
        cd._SNAP.clear(); nobody(); CAP.lines.clear()
        await run_snap(cid, cam, [LateFfmpeg])
        check("AH1 B11: a picture decoded in software is not logged as hardware decode",
              any("decoded in SOFTWARE" in l and "/dev/media0: Operation not permitted" in l
                  for l in CAP.lines)
              and not any("hw first frame" in l for l in CAP.lines), str(CAP.lines[-6:]))
    finally:
        cd.CFG_HW_DECODE = real_hw[0]

    # Y8 4.6.0 (C21): the quality ladder is gone (G1)

    # Y9 3.0.1 (C11): the removed options are gone from every file
    gone = ("low_fps_mode", "skip_nonref", "limit_threads", "stagger_polling", "fast_stream_start")
    texts = {f: (REPO / f).read_text(encoding="utf-8") for f in ("config.yaml", "run.sh", "translations/en.yaml")}
    check("Y9 3.0.1 (C11): the five removed options are in no manifest, start script or translation",
          not [(f, o) for f, t in texts.items() for o in gone if o in t])
    check("Y9 ... and their code is gone", not any(n in repo_source() for n in (
        "CFG_LOW_FPS", "CFG_SKIP_NONREF", "CFG_LIMIT_THREADS", "CFG_STAGGER_POLL",
        "CFG_FAST_STREAM_START", "_hw_preheater", "proc_hw")))

    # Y10 ffmpeg's error output
    cd.CAMERAS.clear(); cd.CAMERAS[cid] = camera()
    saves = []
    with _Swap(save_cameras=lambda: saves.append(1)):
        CAP.lines.clear()
        err = (b"deprecated pixel format used\n"
               b"[rtsp] rtsp://admin:hunter2@10.0.0.33/x: Multi-layer HEVC coding is not implemented\n")
        await cd._drain_stderr(FakeFfmpeg(stderr=err), f"SNAP:{cid}")
        line = next((l for l in CAP.lines if "ffmpeg stderr" in l), "")
        check("Y10 stderr logged without the password or the pixel-format noise",
              "Multi-layer HEVC" in line and "hunter2" not in line and "deprecated" not in line, line)
        c = cd.CAMERAS[cid]
        check("Y10 H.265+ seen: badge, discard-corrupt flag, saved",
              c.get("hevc_plus_warning") is True and c.get("needs_fflags_discardcorrupt") is True
              and c.get("clean_runs_since_fflags") == 0 and saves == [1])
        c.update(hevc_plus_warning=False, hevc_plus_noise_confirmed=True, clean_runs_since_fflags=4)
        await cd._drain_stderr(FakeFfmpeg(stderr=err), f"SNAP:{cid}")
        check("Y10 ... known noise: no badge, the clean-run count restarts",
              c["hevc_plus_warning"] is False and c["clean_runs_since_fflags"] == 0 and saves == [1])
        await cd._drain_stderr(FakeFfmpeg(stderr=b"hevc_drm: Could not find a valid device\n"), "SNAP:x")
        check("Y10 a missing hardware device is marked unavailable", "hevc_drm" in cd._HW_UNAVAILABLE)
        cd._HW_UNAVAILABLE.discard("hevc_drm")

    # Y11 the H.265+ fallback
    probed = []

    def fake_probe(url, u="", p="", timeout=6, label=""):
        probed.append((url, u, p))
        return url.endswith("/Streaming/Channels/102")
    with _Swap(probe_rtsp=fake_probe):
        cam = camera(sub_stream_url=None)
        got = await cd._try_hevc_plus_fallback(cid, cam, cam["stream_url"])
        check("Y11 H.265+ fallback: the Hikvision sub-stream path, with the password",
              got == cd.build_authenticated_url(cam).replace("/101", "/102")
              and probed[-1][1:] == ("admin", TRICKY_PASS), str(got))
        cam = camera(stream_url="rtsp://10.0.0.33:554/other")
        check("Y11 ... no known path: None",
              await cd._try_hevc_plus_fallback(cid, cam, cam["stream_url"]) is None)

    # Y12 handle_snapshot
    started = []

    async def frame_loop(camera_id, url, camera_, native_res=False):
        started.append(url)
        await asyncio.sleep(0.05)
        s = cd._snap_state(camera_id)
        s["frame"], s["frame_time"] = jpeg(b"card"), time.monotonic()
        await asyncio.sleep(1000)

    def snap_req(c):
        return make_mocked_request("GET", f"/snapshot/{c}", match_info={"camera_id": c})
    with _Swap(snap_loop=frame_loop):
        cd.CAMERAS.clear(); cd._SNAP.clear()
        cd.CAMERAS[cid] = camera()
        cd.CAMERAS["info"] = camera(id="info", display="info")
        cd.CAMERAS["nourl"] = camera(id="nourl", stream_url="")
        check("Y12 unknown camera 404, not streamable 400, no URL 503",
              (await cd.handle_snapshot(snap_req("nope"))).status == 404
              and (await cd.handle_snapshot(snap_req("info"))).status == 400
              and (await cd.handle_snapshot(snap_req("nourl"))).status == 503)
        r = await cd.handle_snapshot(snap_req(cid))
        check("Y12 first poll starts the loop and waits for its first picture",
              r.status == 200 and r.body == jpeg(b"card") and r.content_type == "image/jpeg"
              and started == [cd.build_authenticated_url(cd.CAMERAS[cid])]
              and r.headers["Cache-Control"] == "no-cache, no-store, must-revalidate")
        await cd.handle_snapshot(snap_req(cid))
        check("Y12 a running loop is not started twice", len(started) == 1)
        cd._SNAP[cid]["task"].cancel()

        st = cd._snap_state(cid)
        cd._FOCUSED_CAMERA = cid
        try:
            st["frame"] = None
            check("Y12 in focus, no picture yet: 204", (await cd.handle_snapshot(snap_req(cid))).status == 204)
            st.update(frame=jpeg(b"f"), frame_count=7)
            h = (await cd.handle_snapshot(snap_req(cid))).headers
            check("Y12 in focus: the last picture, its source and count, no classic headers (4.6.0)",
                  h["X-Frame-Source"] == "focus" and h["X-Frame-Count"] == "7"
                  and not any(k in h for k in ("X-Step-Res", "X-Step-FPS", "X-Focus-Frames",
                                               "X-Stream-Status", "X-Snap-Mode", "X-Quality-Switch")),
                  str(dict(h)))
        finally:
            cd._FOCUSED_CAMERA = None

    # Y13 status and log endpoints
    cd._SNAP.clear()
    st = cd._snap_state(cid)
    st.update(frame=b"12345", frame_time=time.monotonic(), frame_count=9, restart_count=2,
              proc=FakeProc())
    st["proc"].pid = 99
    body = json.loads((await cd.handle_snap_status(make_mocked_request("GET", "/snap/status"))).body)
    check("Y13 /snap/status: one entry per camera",
          body[cid]["running"] is True and body[cid]["pid"] == 99 and body[cid]["frame_count"] == 9
          and body[cid]["frame_bytes"] == 5 and body[cid]["restarts"] == 2, str(body))
    saved_buf = list(cd._LOG_BUFFER)
    cd._LOG_BUFFER.clear()
    now = time.time()        # 4.4.1: the icon counts only the last hour
    cd._LOG_BUFFER.extend([{"level": "warning", "msg": "w", "t": now - 20},
                           {"level": "error", "msg": "e", "t": now - 10}])
    try:
        body = json.loads((await cd.api_logs(make_mocked_request("GET", f"/api/logs?since={now - 15}"))).body)
        check("Y13 /api/logs: entries after 'since', worst level of the last 50",
              body["status"] == "error" and [e["msg"] for e in body["entries"]] == ["e"])
        cd._LOG_BUFFER[:] = [{"level": "warning", "msg": "w", "t": now - 20}]
        body = json.loads((await cd.api_logs(make_mocked_request("GET", "/api/logs"))).body)
        check("Y13 ... warnings only: warning", body["status"] == "warning" and len(body["entries"]) == 1)
    finally:
        cd._LOG_BUFFER[:] = saved_buf

    # Y14 http_snap_loop: Digest login and Reolink query-string login
    big = jpeg(b"P" * 400)
    hits = []

    async def digest(request):
        auth = request.headers.get("Authorization", "")
        hits.append(auth.split(" ", 1)[0])
        if not auth.startswith("Digest "):
            return web.Response(status=401, headers={
                "WWW-Authenticate": 'Digest realm="cam", nonce="n1", qop="auth", opaque="o1"'})
        f = dict(x.split("=", 1) for x in auth[7:].replace('"', "").split(", "))
        ha1 = hashlib.md5(f"admin:cam:{TRICKY_PASS}".encode()).hexdigest()
        ha2 = hashlib.md5(f"GET:{f['uri']}".encode()).hexdigest()
        want = hashlib.md5(f"{ha1}:n1:{f['nc']}:{f['cnonce']}:auth:{ha2}".encode()).hexdigest()
        ok = f["response"] == want and f["uri"] == "/snap.jpg" and f["opaque"] == "o1"
        return web.Response(body=big if ok else b"", status=200 if ok else 403)

    async def query(request):
        hits.append(dict(request.query))
        ok = request.query.get("user") == "admin" and request.query.get("password") == "pw1"
        return web.Response(body=big if ok else b"", status=200 if ok else 401)
    app = web.Application()
    app.router.add_get("/snap.jpg", digest)
    app.router.add_get("/cgi-bin/api.cgi", query)
    runner = web.AppRunner(app); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        cd._SNAP.clear(); cd._MOTION.clear()
        cam = camera(http_snap_url=f"http://127.0.0.1:{port}/snap.jpg")
        cd.CAMERAS[cid] = cam; nobody()
        await asyncio.wait_for(cd.http_snap_loop(cid, cam), 10)
        check("Y14 Digest camera: Basic first, then a correct Digest answer; the picture stored",
              hits[-2:] == ["Basic", "Digest"] and cd._SNAP[cid]["frame"] == big, str(hits))
        hits.clear(); cd._SNAP.clear()
        cam = camera(http_snap_url=f"http://127.0.0.1:{port}/cgi-bin/api.cgi?cmd=Snap&channel=0",
                     http_snap_auth_mode="query_params", credentials=cd.encrypt_creds("admin", "pw1"))
        cd.CAMERAS[cid] = cam; nobody()
        await asyncio.wait_for(cd.http_snap_loop(cid, cam), 10)
        check("Y14 query-string camera: user and password in the address",
              hits and hits[0].get("cmd") == "Snap" and cd._SNAP[cid]["frame"] == big, str(hits))
    finally:
        await runner.cleanup()
        cd.CAMERAS.clear(); cd._SNAP.clear()


# ── Z. 3.0.0-rc1.5 password entry ───────────────────────────────────────────
# The real api_set_credentials and its helpers. Stand-ins replace only the
# functions that touch the network: ONVIF calls, the RTSP walkers, ffprobe.
class JsonReq:
    """A request whose body is the given value (an exception: unreadable)."""

    def __init__(self, data=None, match=None):
        self.data, self.match_info = data, match or {}

    async def json(self):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


async def test_credentials():
    print("\n[Z] 3.0.0-rc1.5 password entry")
    import re as _re
    calls = {"validate": [], "find": [], "find_kw": [], "probe": [], "waits": [], "onvif_snap": []}

    def validate(ip, port, urls, user, pw, timeout, meta=None, label="", reconnect_wait_s=0.0):
        calls["validate"].append((port, list(urls), label))
        return {u: (bool(_re.search(r"channel=[23]&subtype=0|channel=2&subtype=1", u))
                    if "realmonitor" in u
                    else not u.endswith(("/13", "/h264major", "/h264minor", "/11")))
                for u in urls}

    details = {}

    async def ffprobe(url, proto):
        calls["probe"].append(url)
        for key, d in details.items():
            if key in url:
                return dict(d)
        return {}

    async def wait(ip, secs, label=""):
        calls["waits"].append((secs, label))

    def find(ip, port, user, pw, cam=None, **kw):
        calls["find"].append((ip, port))
        calls["find_kw"].append(kw)
        if cam is not None and find.rejected:
            cam["login_rejected"] = True        # the walker's login rule fired
            return None
        url = find.result.get(port)
        if url and cam is not None and find.second.get(port):
            cam["walk_found"] = [url, find.second[port]]
        return url
    find.result, find.second, find.rejected = {}, {}, False

    profiles = [{"token": "P1", "name": "main", "onvif_width": 2560, "onvif_height": 1440,
                 "onvif_encoding": "H264"},
                {"token": "P2", "name": "sub", "onvif_width": 640, "onvif_height": 360,
                 "onvif_encoding": "H264"},
                {"token": "P3", "name": "dup", "onvif_width": 640, "onvif_height": 360,
                 "onvif_encoding": "H264"}]
    stubs = dict(
        onvif_get_profiles=lambda media, u, p: [dict(x) for x in onvif_get_profiles.ret],
        onvif_get_stream_uri=lambda media, tok, u, p: f"rtsp://10.0.0.40:554/{tok}",
        onvif_get_snapshot_uri=lambda *a: calls["onvif_snap"].append(a) or "",
        _validate_rtsp_urls_single_socket=validate, probe_stream_details=ffprobe,
        _throttle_wait_if_needed=wait, find_rtsp_path=find, save_cameras=lambda: None,
        probe_mjpeg_http=lambda ip, port, u, p: f"http://{ip}:{port}/video",
        probe_hls=lambda ip, port, u, p: None,
        probe_rtsp=lambda url, u="", p="", timeout=6.0, label="": url.endswith("/13"),
        probe_rtmp=lambda ip, port: True)

    class onvif_get_profiles:
        ret = profiles

    async def set_creds(data):
        r = await cd.api_set_credentials(JsonReq(data))
        return r.status, json.loads(r.body)

    with _Swap(**stubs):
        cd.CAMERAS.clear()
        st, _ = await set_creds(ValueError("bad"))
        st2, _ = await set_creds({"camera_id": "nope", "username": "u", "password": "p"})
        check("Z1 unreadable body 400, unknown camera 404", st == 400 and st2 == 404)

        # Z2 ONVIF: profiles, one-socket check, ranking, the codec correction
        old_id = "10.0.0.40_onvif"
        cd.CAMERAS[old_id] = {"id": old_id, "ip": "10.0.0.40", "port": 80, "protocol": "ONVIF",
                              "onvif": True, "xaddrs": "http://10.0.0.40:80/onvif/device_service",
                              "name": "Front", "manufacturer": "Hikvision", "mac_addr": "02:00:00:00:00:40"}
        details.clear()
        details.update({"P2": {"stream_codec": "h264", "stream_width": 640, "stream_height": 360},
                        "P3": {"stream_codec": "h264", "stream_width": 640, "stream_height": 360},
                        "@10.0.0.40:554/P1": {"stream_codec": "hevc"}})
        st, body = await set_creds({"camera_id": old_id, "username": "admin", "password": TRICKY_PASS})
        new_id = "10.0.0.40_onvif_P1"
        c = cd.CAMERAS.get(new_id, {})
        check("Z2 ONVIF: accepted; the card moves to the main profile's id",
              st == 200 and body == {"status": "ok", "channels": 1} and old_id not in cd.CAMERAS and c, str(body))
        check("Z2 ... all profile addresses checked on one socket at the RTSP port, not port 80",
              calls["validate"][0][0] == 554 and len(calls["validate"][0][1]) == 3)
        check("Z2 ... largest first; the duplicate sub-stream dropped",
              c.get("stream_url") == "rtsp://10.0.0.40:554/P1" and c.get("sub_stream_url") == "rtsp://10.0.0.40:554/P2"
              and [p["_url_key"] for p in c.get("stream_profiles", [])] == ["stream_url", "sub_stream_url"])
        check("Z2 ... ONVIF size used where ffprobe had none; identity kept; password stored encrypted",
              c.get("stream_width") == 2560 and c.get("manufacturer") == "Hikvision"
              and c.get("mac_addr") == "02:00:00:00:00:40"
              and cd.decrypt_creds(c["credentials"]) == ("admin", TRICKY_PASS)
              and TRICKY_PASS not in json.dumps(c))
        check("Z2 ... snapshot address from the camera table, no ONVIF call for it",
              c.get("http_snap_url") == "http://10.0.0.40/ISAPI/Streaming/channels/101/picture"
              and calls["onvif_snap"] == [])
        check("Z2 ... before the correction: the codec ONVIF reported", c.get("stream_codec") == "H264")
        await asyncio.sleep(1.4)
        check("Z2 ... ffprobe with the password corrects it", c.get("stream_codec") == "hevc"
              and c["stream_profiles"][0]["stream_codec"] == "hevc", str(c.get("stream_codec")))

        # Z3 ONVIF with no profiles: direct RTSP, port 554 before the stored port
        onvif_get_profiles.ret = []
        cid = "10.0.0.41_onvif"
        cd.CAMERAS[cid] = {"id": cid, "ip": "10.0.0.41", "port": 80, "protocol": "ONVIF", "onvif": True,
                           "xaddrs": "http://10.0.0.41:80/onvif/device_service", "name": "Side"}
        calls["find"].clear()
        find.result = {554: "rtsp://10.0.0.41:554/Streaming/Channels/101"}
        details.clear(); details["10.0.0.41"] = {"stream_codec": "h264", "stream_width": 1920,
                                                 "stream_height": 1080}
        st, body = await set_creds({"camera_id": cid, "username": "admin", "password": "pw"})
        c = cd.CAMERAS[cid]
        check("Z3 no ONVIF profiles: direct RTSP on 554 first",
              st == 200 and calls["find"] == [("10.0.0.41", 554)], str(calls["find"]))
        check("Z3 ... card ready with one profile and the probed details",
              c["status"] == "ready" and c["stream_url"] == "rtsp://10.0.0.41:554/Streaming/Channels/101"
              and len(c["stream_profiles"]) == 1 and c["stream_width"] == 1920
              and body["stream_url"] == c["stream_url"] and body["dvr_enumeration_pending"] is False)
        check("Z3 ... ffprobe got the address with the password", "admin:pw@10.0.0.41" in calls["probe"][-1])

        # Z4 rate-limited camera: table probe, locked streams, pacing
        cid = "10.0.0.42_554"
        cd.CAMERAS[cid] = {"id": cid, "ip": "10.0.0.42", "port": 554, "protocol": "RTSP",
                           "name": "Garage", "mac_vendor": "Microseven Inc",
                           "locked_streams": [{"path": "/13", "realm": "r"}, {"path": "/11"}, {"path": "/14"}]}
        find.result = {554: "rtsp://10.0.0.42:554/11"}
        find.second = {554: "rtsp://10.0.0.42:554/12"}
        details.clear()
        details.update({"/12": {"stream_codec": "h264", "stream_width": 640, "stream_height": 352},
                        "/13": {"stream_codec": "h264", "stream_width": 1280, "stream_height": 720},
                        "/11": {"stream_codec": "hevc", "stream_width": 2560, "stream_height": 1440}})
        calls["waits"].clear(); calls["validate"].clear()
        st, body = await set_creds({"camera_id": cid, "username": "admin", "password": TRICKY_PASS})
        c = cd.CAMERAS[cid]
        check("Z4 rate-limited camera: the card says it is waiting, then ready",
              st == 200 and c["status"] == "ready" and "Camera rate-limited" in c.get("status_text", ""))
        labels = [l for _, l in calls["waits"]]
        check("Z4 ... the main ffprobe and each locked-stream check wait out the 5 s cooldown",
              all(s == 5.0 for s, _ in calls["waits"]) and labels[0] == "non-ONVIF ffprobe"
              and {"locked-stream-validate 1", "locked-stream-details 1",
                   "locked-stream-validate 3"} <= set(labels), str(calls["waits"]))
        check("Z4 3.8.0-rc1.0 (B54): the sub-stream comes from the walk, its ffprobe waits out the "
              "cooldown; no second pass over the brand paths",
              labels[1] == "sub-stream ffprobe" and not any(l.startswith("db_probe") for l in labels)
              and calls["validate"] == []
              and any("admin:p%40ss&w+rd%20%2350%25%20x@10.0.0.42:554/12" in u for u in calls["probe"]),
              str(labels))
        check("Z4 ... the walk: brand paths first, asking for 2 streams",
              calls["find_kw"][-1] == {"want_streams": 2, "path_set": "brand"}, str(calls["find_kw"][-1:]))
        check("Z4 ... main kept, the walk's sub-stream added, one locked stream confirmed",
              c["stream_url"] == "rtsp://10.0.0.42:554/11" and c["sub_stream_url"].endswith("10.0.0.42:554/12")
              and [a["path"] for a in c["additional_streams"]] == ["/13"]
              and [p.get("stream_width") for p in c["stream_profiles"]] == [2560, 640, 1280])
        check("Z4 ... locked list kept when not entered from its badge",
              len(c["locked_streams"]) == 3)
        find.second = {}
        cd.CAMERAS[cid]["locked_streams"] = [{"path": "/14"}]
        st, _ = await set_creds({"camera_id": cid, "username": "admin", "password": TRICKY_PASS,
                                 "from_locked_streams_modal": True})
        check("Z4 ... entered from the badge: locked list cleared", cd.CAMERAS[cid]["locked_streams"] == [])

        # Z4d 3.8.0-rc1.1: the camera drops the connection after the main, so the
        # walk returns no sub (find.second empty). The fresh-connection DB probe
        # supplies it (the validate stub passes /12, not /11 or /13).
        cid4d = "10.0.0.44_554"
        cd.CAMERAS[cid4d] = {"id": cid4d, "ip": "10.0.0.44", "port": 554, "protocol": "RTSP",
                             "name": "Side", "mac_vendor": "Microseven Inc"}
        _keep_result, _keep_second = dict(find.result), dict(find.second)
        find.result = {554: "rtsp://10.0.0.44:554/11"}; find.second = {}
        details.clear()
        calls["validate"].clear()
        st, _ = await set_creds({"camera_id": cid4d, "username": "admin", "password": "pw"})
        c = cd.CAMERAS[cid4d]
        check("Z4d a camera that drops the connection after the main: the sub comes from a fresh "
              "DB probe (not the same-socket walk)",
              st == 200 and c["stream_url"] == "rtsp://10.0.0.44:554/11"
              and (c.get("sub_stream_url") or "").endswith("10.0.0.44:554/12")
              and any(l.startswith("db_probe") for _, _, l in calls["validate"]), str(c.get("sub_stream_url")))
        find.result, find.second = _keep_result, _keep_second

        # Z4e 3.8.0-rc3: an appliance card offers a login. A local RTSP stream
        # turns it into a ready camera; nothing reachable keeps it an appliance.
        cid4e = "10.0.0.45_appliance"
        _base4e = {"id": cid4e, "ip": "10.0.0.45", "port": 0, "protocol": "Appliance",
                   "display": "appliance", "status": "info", "name": "Litter box",
                   "info": "Camera built into an appliance; ..."}
        cd.CAMERAS[cid4e] = dict(_base4e)
        _kr, _ks = dict(find.result), dict(find.second)
        find.result = {554: "rtsp://10.0.0.45:554/stream"}; find.second = {}
        details.clear(); details["10.0.0.45"] = {"stream_codec": "h264", "stream_width": 1280, "stream_height": 720}
        st, _ = await set_creds({"camera_id": cid4e, "username": "admin", "password": "pw"})
        c = cd.CAMERAS[cid4e]
        check("Z4e appliance login: a local RTSP stream turns the appliance card into a ready camera",
              st == 200 and c.get("status") == "ready" and c.get("protocol") == "RTSP"
              and c.get("display") == "proxy" and c.get("stream_url") == "rtsp://10.0.0.45:554/stream",
              f"{st} {c.get('status')} {c.get('protocol')}")
        cd.CAMERAS[cid4e] = dict(_base4e)
        find.result = {}
        with _Swap(probe_mjpeg_http=lambda *a, **k: None, probe_hls=lambda *a, **k: None):
            st, body = await set_creds({"camera_id": cid4e, "username": "admin", "password": "pw"})
        check("Z4e ... nothing reachable: 401 and the card stays an appliance",
              st == 401 and cd.CAMERAS[cid4e]["display"] == "appliance"
              and "appliance" in body["error"].lower(), f"{st} {body}")
        find.result, find.second = _kr, _ks

        # Z5 wrong password
        find.result = {}
        cd.CAMERAS[cid].update(status="needs_credentials", locked_streams=[])
        cd.CAMERAS[cid].pop("status_text", None)
        st, body = await set_creds({"camera_id": cid, "username": "admin", "password": "wrong"})
        check("Z5 no stream found: 401, and the card back to its login form",
              st == 401 and body["error"] == "Could not connect with those credentials."
              and cd.CAMERAS[cid]["status"] == "needs_credentials" and "status_text" not in cd.CAMERAS[cid])
        calls["find"].clear(); find.rejected = True
        st, body = await set_creds({"camera_id": cid, "username": "admin", "password": "wrong"})
        find.rejected = False
        check("Z5 3.8.0-rc1.0 (B54): the camera rejects the login: one walk only, and the card says "
              "'Password rejected or camera locked.'",
              st == 401 and body["error"] == "Password rejected or camera locked."
              and calls["find"] == [("10.0.0.42", 554)] and "login_rejected" not in cd.CAMERAS[cid],
              f"{body} {calls['find']}")

        # Z6 MJPEG
        cd.CAMERAS["m"] = {"id": "m", "ip": "10.0.0.43", "port": 8080, "protocol": "MJPEG", "name": "m"}
        st, body = await set_creds({"camera_id": "m", "username": "u", "password": "p"})
        check("Z6 MJPEG camera: the HTTP stream found", st == 200
              and cd.CAMERAS["m"]["stream_url"] == "http://10.0.0.43:8080/video")

        # Z7 DVR: one card per populated channel, in the background
        started = []

        async def fake_snap_loop(camera_id, url, camera_, native_res=False):
            started.append(camera_id)
        cd.CAMERAS.clear(); cd._DVR_ENUM_DONE.clear()
        cid = "10.0.0.50_554"
        cd.CAMERAS[cid] = {"id": cid, "ip": "10.0.0.50", "port": 554, "protocol": "RTSP",
                           "name": "IP Camera", "rtsp_auth_realm": "Login to " + "ab" * 16}
        find.result = {554: "rtsp://10.0.0.50:554/cam/realmonitor?channel=1&subtype=0"}
        details.clear(); calls["validate"].clear()

        async def no_count(cam, u, p):     # 3.5.0 (D1): the DVR does not say
            return None
        with _Swap(snap_loop=fake_snap_loop, _dvr_channel_count=no_count):
            st, body = await set_creds({"camera_id": cid, "username": "admin", "password": "pw"})
            check("Z7 DVR: accepted, and the page told the channel list is coming",
                  st == 200 and body["dvr_enumeration_pending"] is True)
            req = JsonReq(match={"camera_id": cid})
            for _ in range(80):
                s = json.loads((await cd.api_dvr_enum_status(req)).body)
                if s["done"]:
                    break
                await asyncio.sleep(0.1)
            check("Z7 ... the status endpoint reports the populated channels",
                  s == {"done": True, "populated_channels": ["1", "2", "3"]}, str(s))
            enum_urls = [u for _, urls, label in calls["validate"] if label.startswith("channel-enum")
                         and not label.endswith("sub)") for u in urls]
            sub_urls = [u for _, urls, label in calls["validate"] if label.endswith("sub)") for u in urls]
            check("Z7 ... channels 2 to 16 walked, one address per socket",
                  len(enum_urls) == 15 and all(len(urls) == 1 for _, urls, l in calls["validate"]
                                               if l.startswith("channel-enum")))
            check("Z7 3.8.0-rc1.0 (B54): each populated channel, and the parent, gets its sub-stream checked",
                  sorted(u.split("channel=")[1] for u in sub_urls)
                  == ["1&subtype=1", "2&subtype=1", "3&subtype=1"], str(sub_urls))
            ch2 = cd.CAMERAS.get("10.0.0.50_554_ch2", {})
            check("Z7 ... a card per channel: its own snapshot, the parent's password, no password in the address",
                  ch2.get("http_snap_url") == "http://10.0.0.50/cgi-bin/snapshot.cgi?channel=2"
                  and ch2.get("credentials") == cd.CAMERAS[cid]["credentials"]
                  and ch2.get("stream_url") == "rtsp://10.0.0.50:554/cam/realmonitor?channel=2&subtype=0"
                  and ch2.get("name") == "Lorex / Dahua DVR-NVR Family ch2"
                  and "10.0.0.50_554_ch3" in cd.CAMERAS, str(ch2)[:200])
            check("Z7 ... the channel-2 card has its sub-stream, without the password; channel 3 has none",
                  ch2.get("sub_stream_url") == "rtsp://10.0.0.50:554/cam/realmonitor?channel=2&subtype=1"
                  and not cd.CAMERAS["10.0.0.50_554_ch3"].get("sub_stream_url"), str(ch2.get("sub_stream_url")))
            check("Z7 ... each new card starts its thumbnail loop; the parent is renamed for its channel",
                  sorted(started) == ["10.0.0.50_554_ch2", "10.0.0.50_554_ch3"]
                  and cd.CAMERAS[cid]["name"] == "Lorex / Dahua DVR-NVR Family ch1", str(started))
            n = len(cd.CAMERAS)
            await cd._enumerate_dvr_channels_after_auth(cid)
            check("Z7 ... a second run does nothing", len(cd.CAMERAS) == n)
            await cd._enumerate_dvr_channels_after_auth("gone")
            check("Z7 ... a deleted camera is marked done", "gone" in cd._DVR_ENUM_DONE)

        # AF1 3.5.0 (D1): the channels the DVR reports, not 16
        async def four(cam, u, p):
            return 4
        for k in [k for k in cd.CAMERAS if "_ch" in k]:
            del cd.CAMERAS[k]
        cd._DVR_ENUM_DONE.clear(); calls["validate"].clear()
        with _Swap(snap_loop=fake_snap_loop, _dvr_channel_count=four):
            await cd._enumerate_dvr_channels_after_auth(cid)
        enum_urls = [u for _, urls, label in calls["validate"] if label.startswith("channel-enum")
                     and not label.endswith("sub)") for u in urls]
        check("AF1 D1: a DVR that reports 4 channels: channels 2 to 4 walked, not 2 to 16",
              len(enum_urls) == 3 and cd.CAMERAS[cid].get("dvr_channels") == 4, str(len(enum_urls)))

        # Z8 clear credentials
        r = await cd.api_clear_credentials(JsonReq(match={"camera_id": "nope"}))
        check("Z8 clear credentials: unknown camera 404", r.status == 404)
        cd.CAMERAS["x"] = {"id": "x", "credentials": "c", "stream_url": "rtsp://u:p@10.0.0.9/1"}
        await cd.api_clear_credentials(JsonReq(match={"camera_id": "x"}))
        check("Z8 ... password and address password gone, card asks again",
              cd.CAMERAS["x"] == {"id": "x", "credentials": None, "stream_url": "rtsp://10.0.0.9/1",
                                  "requires_credentials": True, "status": "needs_credentials"})

        # Z9 add a camera by hand
        add = lambda d: cd.api_add_camera(JsonReq(d))
        r1, r2 = await add(ValueError()), await add({"ip": " "})
        check("Z9 add camera: unreadable 400, no address 400", r1.status == 400 and r2.status == 400)
        r = await add({"ip": "10.0.0.60", "port": 554, "rtsp_path": "/13", "username": "u", "password": "p"})
        c = cd.CAMERAS.get("10.0.0.60_554_manual", {})
        check("Z9 ... a given RTSP path that answers: saved ready, password encrypted",
              json.loads(r.body)["camera_id"] == "10.0.0.60_554_manual" and c.get("status") == "ready"
              and c.get("stream_url") == "rtsp://10.0.0.60:554/13" and cd.decrypt_creds(c["credentials"]) == ("u", "p"))
        find.result = {}
        r = await add({"ip": "10.0.0.61", "port": 554})
        check("Z9 ... nothing answers: 400 with the reason", r.status == 400
              and "Could not connect to 10.0.0.61:554 via RTSP" in json.loads(r.body)["error"])
        await add({"ip": "10.0.0.62", "port": 1935, "protocol": "rtmp"})
        await add({"ip": "10.0.0.63", "port": 8443, "protocol": "ws-rtsp"})
        check("Z9 ... RTMP gets its default path; WS-RTSP is an information card",
              cd.CAMERAS["10.0.0.62_1935_manual"]["stream_url"] == "rtmp://10.0.0.62:1935/live/stream"
              and cd.CAMERAS["10.0.0.63_8443_manual"]["status"] == "info"
              and cd.CAMERAS["10.0.0.63_8443_manual"]["display"] == "wsrtsp")
        r = await add({"ip": "10.0.0.64", "port": 443, "protocol": "WebRTC"})
        c = cd.CAMERAS.get("10.0.0.64_443_manual", {})
        check("Z9 3.0.1 (B23): WebRTC added by hand is an information card, named as the scan names it",
              r.status == 200 and c.get("protocol") == "WebRTC" and c.get("display") == "webrtc"
              and c.get("status") == "info", f"{r.status} {c}")

        # Z10 Deep Re-Probe
        rp = lambda c: cd.api_deep_reprobe(JsonReq(match={"camera_id": c}))
        check("Z10 Deep Re-Probe: unknown camera 404", (await rp("nope")).status == 404)
        cd.CAMERAS["d"] = {"id": "d", "ip": "10.0.0.70", "port": 554, "deep_reprobe_in_progress": True}
        check("Z10 ... one at a time: 409", (await rp("d")).status == 409)

        deep_kw = []

        def find_locked(ip, port, u, p, meta, **kw):
            deep_kw.append(kw)
            meta["locked_streams"] = [{"path": "/b"}]
            return find_locked.url
        find_locked.url = "rtsp://10.0.0.70:554/live"
        cd.CAMERAS["d"] = {"id": "d", "ip": "10.0.0.70", "port": 554, "early_bail_reason": "x",
                           "locked_streams": [{"path": "/a"}]}
        with _Swap(find_rtsp_path=find_locked):
            body = json.loads((await rp("d")).body)
        c = cd.CAMERAS["d"]
        check("Z10 3.8.0-rc1.0 (B54): one full walk (deep), the card ready, locked streams merged, "
              "the old walk state cleared",
              deep_kw == [{"deep": True}] and body["found_stream"] and body["outcome"] == "ready"
              and c["status"] == "ready" and [l["path"] for l in c["locked_streams"]] == ["/a", "/b"]
              and "early_bail_reason" not in c and c["deep_reprobe_in_progress"] is False
              and c["deep_reprobe_attempts"] == 1, f"{deep_kw} {body}")
        find_locked.url = None
        cd.CAMERAS["d"] = {"id": "d", "ip": "10.0.0.70", "port": 554,
                           "early_bail_reason": "layer1_consecutive_401s",
                           "early_bail_paths_remaining": ["/b"], "early_bail_at": datetime_now_iso()}
        deep_kw.clear()
        with _Swap(find_rtsp_path=find_locked):
            body = json.loads((await rp("d")).body)
        check("Z10 ... a card with an old early stop: the same full walk, no resume",
              deep_kw == [{"deep": True}] and body["outcome"] == "locked_streams:1", f"{deep_kw} {body}")

    # Z11 the stream table
    check("Z11 stream table: the OUI vendor finds the recipe",
          cd._match_stream_db_slug({"mac_vendor": "Microseven Inc"}) == "microseven"
          and cd._match_stream_db({"mac_vendor": "Microseven Inc"})["snap"] == "/tmpfs/snap.jpg")
    check("Z11 ... the longest keyword wins; nothing: None",
          cd._match_stream_db_slug({"server_header": "Hipcam RealServer/V1.0"}) == "microseven"
          and cd._match_stream_db_slug({"name": "Hikvision DS-2DE"}) == "hikvision"
          and cd._match_stream_db_slug({}) is None and cd._match_stream_db({}) is None)
    cd.CAMERAS.clear(); cd._DVR_ENUM_DONE.clear()


def datetime_now_iso():
    import datetime as _dt
    return _dt.datetime.utcnow().isoformat()



# ── AA. 3.0.1 ────────────────────────────────────────────────────────────────
async def test_301():
    print("\n[AA] 3.0.1")
    # B2: appliance cameras by MAC prefix
    check("AA1 B2: the iENSO block (28 bits) and Dreame are appliance cameras",
          (cd.appliance_camera("04:a1:6f:1a:2b:3c") or ("",))[0] == "Appliance camera (iENSO module)"
          and (cd.appliance_camera("00-AE-F7-AA-BB-01") or ("",))[0] == "Dreame robot vacuum"
          and cd.appliance_camera("04:A1:6F:20:00:01") is None and cd.appliance_camera("") is None)

    # B2 in the scan: every dropped host logged; an information card, or a note on a login card
    def live(subnet):
        cd.LIVE_HOST_MACS.clear()
        cd.LIVE_HOST_MACS.update({"10.0.0.40": "04:A1:6F:1A:2B:3C", "10.0.0.41": "00:AE:F7:AA:BB:01",
                                  "10.0.0.42": "02:11:22:33:44:55", "10.0.0.44": "04:A1:6F:10:00:09"})
        return {"10.0.0.40", "10.0.0.41", "10.0.0.42", "10.0.0.43", "10.0.0.44"}

    def nmap(ips):
        return [{"ip": "10.0.0.43", "hostname": "cam", "mac_addr": "", "mac_vendor": "",
                 "open_ports": [{"port": 554, "service": "rtsp", "product": ""}]},
                {"ip": "10.0.0.44", "hostname": "appl", "mac_addr": "04:A1:6F:10:00:09", "mac_vendor": "",
                 "open_ports": [{"port": 80, "service": "http", "product": ""}]}]

    async def probe(ip, port, hostname, initial, prev, verdict, reason, loop, host_meta=None):
        status = "ready" if ip == "10.0.0.43" else "needs_credentials"
        return {"id": f"{ip}_{port}", "ip": ip, "hostname": hostname, "port": port, "protocol": "RTSP",
                "stream_url": f"rtsp://{ip}:{port}/x", "status": status, "display": "proxy",
                "name": hostname, "verdict": "camera", "verdict_reason": "test",
                "requires_credentials": status != "ready", "user_saved": False}
    cd.CAMERAS.clear()
    CAP.lines.clear()
    with _Swap(get_local_subnet=lambda: "10.0.0.0/26", get_default_gateway=lambda: "10.0.0.1",
               discover_live_hosts=live, onvif_discover=lambda t: [], ssdp_discover=lambda t: [],
               mdns_discover=lambda t: [], broad_nmap_scan=lambda i: [], focused_nmap_scan=nmap,
               _probe_host_port=probe, save_cameras=lambda: None):
        await cd.run_scan()
    dropped = [l for l in CAP.lines if "No camera port open on" in l]
    check("AA2 B2: each live host without a camera port is named in the log, with its MAC",
          len(dropped) == 3 and any("10.0.0.42 (MAC 02:11:22:33:44:55" in l for l in dropped), str(dropped))
    a40, a41 = cd.CAMERAS.get("10.0.0.40_appliance", {}), cd.CAMERAS.get("10.0.0.41_appliance", {})
    check("AA2 ... an appliance camera with no open port gets an information card",
          a40.get("display") == "appliance" and a40.get("status") == "info"
          and a41.get("name") == "Dreame robot vacuum" and "Dreamehome" in a41.get("info", "")
          and "10.0.0.42_appliance" not in cd.CAMERAS, str(a40))
    c44 = cd.CAMERAS.get("10.0.0.44_80", {})
    check("AA2 ... an appliance camera that asks for a login keeps its login card, with a note",
          c44.get("status") == "needs_credentials" and "appliance" in (c44.get("device_notes") or "")
          and "10.0.0.44_appliance" not in cd.CAMERAS, str(c44))
    st = dict(cd.SCAN_STATE)
    check("AA3 B8: the scan reports its elapsed time and no time left at the end",
          st["progress"] == 100 and st["eta"] == 0 and st["elapsed"] > 0 and st["started_at"] > 0, str(st))
    check("AA3 ... and keeps each stage's time for the next estimate",
          len(cd.load_runtime().get("scan_stage_s", [])) == 4)

    # B8: progress from work done
    saved_rt = []
    with _Swap(load_runtime=lambda: {"scan_stage_s": [10, 10, 10, 10]},
               save_runtime=lambda d: saved_rt.append(d)):
        pr = cd._ScanProgress(broad=False)
        pr.start(1); pr.update(0.5)
        p1 = cd.SCAN_STATE["progress"]
        pr.start(3); pr.update(0.5)
        p3, eta3 = cd.SCAN_STATE["progress"], cd.SCAN_STATE["eta"]
        pr.finish(save=True)
    check("AA3 B8: progress follows the work done, from the last scan's stage times",
          p1 == 16 and p3 == 83 and eta3 == 5, f"{p1} {p3} {eta3}")
    check("AA3 ... the deeper scan counts only when it runs; the times are saved",
          pr.expect[3] == 0.0 and saved_rt and len(saved_rt[0]["scan_stage_s"]) == 4)
    cd.SCAN_STATE.update(running=False, progress=0, message="Idle. Click Scan to begin.")

    # B12: VAAPI only with a device a VAAPI driver opens
    real = (cd.VAAPI_DEVICE, cd.asyncio.create_subprocess_exec)
    try:
        cd.VAAPI_DEVICE = str(SCRATCH / "no-such-render-node")
        ok, why = await cd._vaapi_usable()
        check("AA4 B12: no render device: VAAPI not available", ok is False and "no " in why, why)
        dev = SCRATCH / "renderD128"; dev.write_bytes(b"")
        cd.VAAPI_DEVICE = str(dev)

        class P:
            def __init__(self, rc, err):
                self.returncode, self._err = rc, err

            async def communicate(self):
                return b"", self._err

        async def no_driver(*a, **k):
            return P(1, b"[AVHWDeviceContext] Failed to initialise VAAPI connection: -1 (unknown libva error).")

        async def driver(*a, **k):
            return P(0, b"")
        cd.asyncio.create_subprocess_exec = no_driver
        ok, why = await cd._vaapi_usable()
        check("AA4 ... a device but no VAAPI driver (a Pi 4): not available, with ffmpeg's reason",
              ok is False and "Failed to initialise VAAPI" in why, why)
        cd.asyncio.create_subprocess_exec = driver
        ok, why = await cd._vaapi_usable()
        check("AA4 ... a working driver: available", ok is True)
    finally:
        cd.VAAPI_DEVICE, cd.asyncio.create_subprocess_exec = real

    # B20 (3): a card is never shown a picture older than 10 s
    async def idle_loop(camera_id, url, camera_, native_res=False):
        await asyncio.sleep(1000)
    cid = "camb20"
    with _Swap(snap_loop=idle_loop):
        cd.CAMERAS.clear(); cd._SNAP.clear(); cd.CAMERAS[cid] = camera(id=cid)
        st = cd._snap_state(cid)
        st["frame"], st["frame_time"] = jpeg(b"old"), time.monotonic() - 20
        req = make_mocked_request("GET", f"/snapshot/{cid}", match_info={"camera_id": cid})
        r_old = await cd.handle_snapshot(req)
        st["frame_time"] = time.monotonic() - 2
        r_new = await cd.handle_snapshot(req)
        check("AA5 B20: a picture 20 s old is not shown (503); a 2 s old one is",
              r_old.status == 503 and r_new.status == 200, f"{r_old.status} {r_new.status}")
        if st.get("task"):
            st["task"].cancel()

    # B20 (4): on the snapshot path, the echo of an insect is not recorded
    starts = []

    async def fake_start(camera_id, camera_, url):
        starts.append(camera_id)
    w, h = cd.MOTION_GRID
    import random as _r
    rnd = _r.Random(7)
    calm = bytes(rnd.randrange(60, 200) for _ in range(w * h))
    bug = bytearray(calm)
    for y in range(4, 20):
        for x in range(4, 20):
            bug[y * w + x] = 255 - calm[y * w + x]
    A, B = cd._motion_thumb_gray(calm), cd._motion_thumb_gray(bytes(bug))

    def run(hold_until=None):
        cd._MOTION.clear()
        ms = cd._motion_state(cid); ms["enabled"] = True
        cd._motion_reset_prev(cid)
        CAP.lines.clear(); starts.clear()
        for t, pic in ((0.0, A), (1.0, A), (2.0, A), (3.0, B), (4.0, A)):
            if hold_until and t == 3.0:
                ms["light_until"] = 1000.0 + hold_until
            cd._motion_feed(cid, pic, 1000.0 + t)
    with _Swap(_start_recording=fake_start):
        cd.CAMERAS.clear(); cd.CAMERAS[cid] = camera(id=cid)
        run()
        await asyncio.sleep(0)
        rec1 = list(starts)
        # the insect picture itself is not judged (a light hold); the next
        # picture differs from it, but not from the picture before it
        run(hold_until=3.5)
        await asyncio.sleep(0)
        rec2 = list(starts)
    check("AA6 B20: a picture that differs from both pictures before it records",
          rec1 == [cid], str(rec1))
    check("AA6 ... a picture that differs only from an insect picture does not",
          rec2 == [] and any("changed against the last picture only" in l for l in CAP.lines),
          str(CAP.lines[-4:]))
    cd._MOTION.clear()

    # B20 (2): the detector's retry backs off from 10 s to 5 min
    delays = []
    real_sleep = asyncio.sleep

    async def fake_sleep(d, *a, **k):
        if d >= 1:
            delays.append(d)
            if len(delays) >= 6:
                cd._motion_state(cid)["enabled"] = False
        await real_sleep(0)

    async def no_ffmpeg(*a, **k):
        raise OSError("test: no ffmpeg")
    real_exec = cd.asyncio.create_subprocess_exec
    cd.asyncio.create_subprocess_exec = no_ffmpeg
    cd.asyncio.sleep = fake_sleep
    CAP.lines.clear()
    try:
        cd._MOTION.clear(); cd._motion_state(cid)["enabled"] = True
        await asyncio.wait_for(cd._motion_detector(cid, "rtsp://10.0.0.33/x"), 10)
    finally:
        cd.asyncio.sleep = real_sleep
        cd.asyncio.create_subprocess_exec = real_exec
    check("AA7 B20: detector retries at 10, 20, 40, 80, 160, then 300 s",
          delays == [10.0, 20.0, 40.0, 80.0, 160.0, 300.0], str(delays))
    check("AA7 ... with one warning, not one per retry",
          sum("live detection stopped" in l for l in CAP.lines) == 1)
    cd._MOTION.clear()

    # B26: the add-on's own ID for the log link
    asked = []

    async def sup(method, path, payload=None):
        asked.append((method, path))
        return {"slug": "5c53de3b_camera_discovery"}
    with _Swap(_supervisor_self=sup):
        cd._SELF_SLUG = None
        r1 = json.loads((await cd.api_self(make_mocked_request("GET", "/api/self"))).body)
        r2 = json.loads((await cd.api_self(make_mocked_request("GET", "/api/self"))).body)
    check("AA8 B26: the log link gets the add-on's own ID from the Supervisor, once",
          r1["slug"] == r2["slug"] == "5c53de3b_camera_discovery" and asked == [("GET", "info")])

    async def sup_none(method, path, payload=None):
        return None
    with _Swap(_supervisor_self=sup_none):
        cd._SELF_SLUG = None
        r3 = json.loads((await cd.api_self(make_mocked_request("GET", "/api/self"))).body)
    check("AA8 ... no Supervisor: the local ID", r3["slug"] == "local_camera_discovery")
    cd._SELF_SLUG = None
    check("AA8 ... the page asks for it", "/api/self" in repo_source() and "fetch(BASE + '/api/self')" in cd._JS)

    # F10: Show in Sidebar and Auto update, once
    posted = []

    async def sup_ok(method, path, payload=None):
        posted.append((method, path, payload))
        return {}
    rt = cd.load_runtime(); rt.pop("store_defaults_set", None); cd.save_runtime(rt)
    with _Swap(_supervisor_self=sup_ok):
        await cd._store_defaults_once()
        await cd._store_defaults_once()
    check("AA9 F10: on the first start, Show in Sidebar and Auto update are switched on, once",
          posted == [("POST", "options", {"ingress_panel": True, "auto_update": True})]
          and cd.load_runtime().get("store_defaults_set"), str(posted))
    rt = cd.load_runtime(); rt.pop("store_defaults_set", None); cd.save_runtime(rt)
    with _Swap(_supervisor_self=sup_none):
        await cd._store_defaults_once()
    check("AA9 ... a failed call sets no marker, so the next start tries again",
          not cd.load_runtime().get("store_defaults_set"))

    # C10: a browser without H.265 gets another stream for a card
    camx = {"id": "cx", "ip": "10.0.0.35", "credentials": None, "stream_url": "rtsp://10.0.0.35/main",
            "stream_profiles": [{"url": "rtsp://10.0.0.35/main", "stream_codec": "hevc", "stream_width": 1280},
                                {"url": "rtsp://10.0.0.35/sub", "stream_codec": "h264", "stream_width": 1920}]}
    u1, c1, _ = cd._go2rtc_card_source(camx)
    u2, c2, _ = cd._go2rtc_card_source(camx, h265=False)
    check("AA10 C10: a card plays its smallest stream; without H.265, the H.264 one",
          u1.endswith("/main#backchannel=0") and c1 == "hevc" and u2.endswith("/sub#backchannel=0") and c2 == "h264", f"{u1} {u2}")
    camx["stream_profiles"] = camx["stream_profiles"][:1]
    u3, c3, why = cd._go2rtc_card_source(camx, h265=False)
    check("AA10 ... only H.265: no live card, and the reason says why",
          u3 is None and "cannot play H.265" in why, why)
    cd.CAMERAS.clear()



# ── AB. 3.1.0 ────────────────────────────────────────────────────────────────
def mjpg(body: bytes) -> bytes:
    """A small, well-formed JPEG: start, one APP0 segment, picture data, end."""
    return b"\xff\xd8" + b"\xff\xe0\x00\x04ab" + b"\xff\xda\x00\x02" + body + b"\xff\xd9"


async def test_310():
    print("\n[AB] 3.1.0")
    from aiohttp.test_utils import TestServer, TestClient

    # C19: a computer plays a wide stream live; a phone does not
    wide = camera(id="w1", stream_profiles=[{"url": "rtsp://10.0.0.33:554/main",
                                             "stream_codec": "h264", "stream_width": 2560}])
    u_phone, _, why = cd._go2rtc_card_source(wide)
    u_pc, c_pc, _ = cd._go2rtc_card_source(wide, wide=True)
    check("AB1 C19: a 2560-wide stream: still pictures on a phone, live on a computer",
          u_phone is None and "small enough" in why and u_pc and u_pc.endswith("/main#backchannel=0") and c_pc == "h264")

    # C19: which cameras have an MJPEG stream for a live card
    m1 = camera(id="m1", protocol="MJPEG", stream_url="http://10.0.0.22:81/videostream.cgi",
                stream_profiles=[])
    m2 = camera(id="m2", sub_stream_url="http://admin:pw@10.0.0.22/mjpeg", sub_stream_codec="mjpeg",
                sub_stream_width=640)
    check("AB2 C19: an MJPEG camera's HTTP stream is found; an RTSP MJPEG profile is not",
          cd._mjpeg_source(m1) == "http://10.0.0.22:81/videostream.cgi"
          and cd._mjpeg_source(camera()) is None)
    check("AB2 ... a sub-stream URL loses its password",
          cd._mjpeg_source(m2) == "http://10.0.0.22/mjpeg")
    check("AB2 ... an information card has none",
          cd._mjpeg_source(dict(m1, display="appliance")) is None)

    async def no_refresh(camera_id, why):
        refreshed.append((camera_id, why))
        return False
    refreshed = []
    real_ready = cd.anycam_go2rtc._GO2RTC_READY
    try:
        with _Swap(_streams_refresh=no_refresh):
            cd.CAMERAS.clear(); cd.CAMERAS["m1"] = m1; cd.CAMERAS["w1"] = wide
            cd.anycam_go2rtc._GO2RTC_READY = False
            req = make_mocked_request("GET", "/api/go2rtc/card/m1", match_info={"camera_id": "m1"})
            r1 = json.loads((await cd.api_go2rtc_card(req)).body)
            cd.anycam_go2rtc._GO2RTC_READY = True
            req = make_mocked_request("GET", "/api/go2rtc/card/w1", match_info={"camera_id": "w1"})
            r2 = json.loads((await cd.api_go2rtc_card(req)).body)
            await asyncio.sleep(0)
    finally:
        cd.anycam_go2rtc._GO2RTC_READY = real_ready
    check("AB3 C19: an MJPEG card plays live through the add-on, also while go2rtc starts",
          r1.get("ok") and r1.get("kind") == "mjpeg" and r1.get("url") == "/api/mjpeg/m1/ws", str(r1))
    check("AB3 B25: a card that cannot use the saved streams has them read again",
          not r2.get("ok") and refreshed and refreshed[0][0] == "w1" and "small enough" in refreshed[0][1],
          str(refreshed))

    # C19: pictures cut from the byte stream
    a, b = mjpg(b"one"), mjpg(b"two")
    thumb = b"\xff\xd8\xff\xd9"                              # an EXIF thumbnail's markers
    exif = (b"\xff\xd8" + b"\xff\xe1" + (2 + len(thumb)).to_bytes(2, "big") + thumb
            + b"\xff\xda\x00\x02pic\xff\xd9")
    stream = (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + a + b"\r\n--frame\r\n\r\n" + exif
              + b"\r\n--frame\r\n\r\n" + b)
    sp = cd._JpegSplitter()
    got = []
    for i in range(0, len(stream), 7):                     # pieces cut anywhere
        got += sp.feed(stream[i:i + 7])
    check("AB4 C19: JPEGs are cut out of the stream across reads",
          got[0] == a and got[2] == b and len(got) == 3, str([len(x) for x in got]))
    check("AB4 ... an end marker inside a segment does not cut a picture short", got[1] == exif)

    # C19: the WebSocket relay, against a camera that serves MJPEG
    opened, auth_seen = [], []

    async def camera_mjpeg(request):
        auth_seen.append(request.headers.get("Authorization", ""))
        if not request.headers.get("Authorization", "").startswith("Basic "):
            return web.Response(status=401, headers={"WWW-Authenticate": 'Basic realm="cam"'})
        opened.append(1)
        resp = web.StreamResponse(headers={"Content-Type": "multipart/x-mixed-replace; boundary=frame"})
        await resp.prepare(request)
        try:
            for n in range(200):
                await resp.write(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
                                 + mjpg(b"f%03d" % n) + b"\r\n")
                await asyncio.sleep(0.02)
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        return resp

    async def camera_still(request):
        return web.Response(body=mjpg(b"x"), content_type="image/jpeg")
    cam_app = web.Application()
    cam_app.router.add_get("/video", camera_mjpeg)
    cam_app.router.add_get("/still", camera_still)
    cam_srv = TestServer(cam_app); await cam_srv.start_server()
    app = web.Application(); app.router.add_get("/api/mjpeg/{camera_id}/ws", cd.handle_mjpeg_ws)
    client = TestClient(TestServer(app)); await client.start_server()
    real_idle = cd.MJPEG_IDLE_S
    cd.MJPEG_IDLE_S = 0.2
    try:
        cd.CAMERAS.clear(); cd._HUBS.clear()
        cd.CAMERAS["mj"] = camera(id="mj", ip="127.0.0.1", protocol="MJPEG", stream_profiles=[],
                                  stream_url=f"http://127.0.0.1:{cam_srv.port}/video")
        ws1 = await client.ws_connect("/api/mjpeg/mj/ws")
        ws2 = await client.ws_connect("/api/mjpeg/mj/ws")
        m1a = await asyncio.wait_for(ws1.receive(), 5)
        m1b = await asyncio.wait_for(ws1.receive(), 5)
        m2a = await asyncio.wait_for(ws2.receive(), 5)
        check("AB5 C19: each card gets the camera's JPEGs, unchanged, one per message",
              m1a.type == aiohttp.WSMsgType.BINARY and m1a.data.startswith(b"\xff\xd8")
              and m1a.data.endswith(b"\xff\xd9") and m1a.data != m1b.data
              and m2a.type == aiohttp.WSMsgType.BINARY)
        check("AB5 ... two cards share one camera connection, with the saved password",
              len(opened) == 1 and auth_seen[-1].startswith("Basic "), f"{opened} {auth_seen}")
        await ws1.close(); await ws2.close()
        for _ in range(100):
            if "mj" not in cd._HUBS:
                break
            await asyncio.sleep(0.05)
        check("AB5 ... the camera connection closes after the last card", "mj" not in cd._HUBS)

        cd.CAMERAS["st"] = camera(id="st", ip="127.0.0.1", protocol="MJPEG", stream_profiles=[],
                                  stream_url=f"http://127.0.0.1:{cam_srv.port}/still")
        ws3 = await client.ws_connect("/api/mjpeg/st/ws")
        m3 = await asyncio.wait_for(ws3.receive(), 5)
        check("AB6 C19: a URL that sends one picture, not a stream: the card is told, in words",
              m3.type == aiohttp.WSMsgType.TEXT and m3.data.startswith("error:")
              and "single pictures" in m3.data, str(m3.data))
        await ws3.close()
        r404 = await client.get("/api/mjpeg/cam1/ws")
        check("AB6 ... a camera with no MJPEG stream: 404", r404.status == 404)
    finally:
        cd.MJPEG_IDLE_S = real_idle
        await client.close(); await cam_srv.close()
        cd.CAMERAS.clear()

    # B25: the saved password, the same password step, at most every 6 hours
    calls = []

    async def fake_set(request):
        calls.append(await request.json())
        return web.json_response({"status": "ok"})
    with _Swap(api_set_credentials=fake_set):
        cd._STREAM_REFRESH_AT.clear(); cd.CAMERAS.clear()
        cd.CAMERAS["cam1"] = camera()
        cd.CAMERAS["ch3"] = camera(id="ch3", _dvr_parent_id="dvr")
        cd.CAMERAS["nopw"] = camera(id="nopw", credentials=None)
        ok1 = await cd._streams_refresh("cam1", "test")
        ok2 = await cd._streams_refresh("cam1", "test")
        ok3 = await cd._streams_refresh("ch3", "test")
        ok4 = await cd._streams_refresh("nopw", "test")
        cd._STREAM_REFRESH_AT["cam1"] -= cd.STREAM_REFRESH_MIN_S + 1
        ok5 = await cd._streams_refresh("cam1", "test")
    check("AB7 B25: the streams are read again with the saved password",
          ok1 and calls and calls[0] == {"camera_id": "cam1", "username": "admin",
                                         "password": TRICKY_PASS}, str(calls[:1]))
    check("AB7 ... not again within 6 hours; then again",
          ok2 is False and ok5 is True and len(calls) == 2)
    check("AB7 ... not for a DVR channel card, or a camera with no saved password",
          ok3 is False and ok4 is False)

    async def fail_set(request):
        return web.json_response({"error": "Could not connect"}, status=401)
    with _Swap(api_set_credentials=fail_set):
        cd._STREAM_REFRESH_AT.clear()
        saved = list(cd.CAMERAS["cam1"]["stream_profiles"])
        ok6 = await cd._streams_refresh("cam1", "test")
    check("AB7 ... a failed try keeps the saved streams",
          ok6 is False and cd.CAMERAS["cam1"]["stream_profiles"] == saved)
    cd._STREAM_REFRESH_AT.clear(); cd.CAMERAS.clear()

    # D3: one card order for every viewer
    order_app = web.Application()
    order_app.router.add_route("*", "/api/card_order", cd.api_card_order)
    order_app.router.add_get("/api/cameras", cd.api_cameras)
    oc = TestClient(TestServer(order_app)); await oc.start_server()
    real_rt = cd.RUNTIME_FILE
    try:
        cd.RUNTIME_FILE = SCRATCH / "runtime_order.json"
        cd.RUNTIME_FILE.unlink(missing_ok=True)
        cd._CARD_ORDER = None
        cd.CAMERAS.clear()
        cd.CAMERAS["a"] = camera(id="a", ip="10.0.0.31")
        cd.CAMERAS["b"] = camera(id="b", ip="10.0.0.32")
        cd.CAMERAS["c"] = camera(id="c", ip="10.0.0.60", port=80, channel=3)
        cd.CAMERAS["d"] = camera(id="d", ip="10.0.0.34")
        check("AB8 D3: the card key matches the page's: ip:port, #chN for a DVR channel",
              cd._card_key(cd.CAMERAS["c"]) == "10.0.0.60:80#ch3"
              and cd._card_key({"id": "x"}) == "id:x")
        before = [c["id"] for c in await (await oc.get("/api/cameras")).json()]
        r = await oc.post("/api/card_order",
                          json={"order": ["10.0.0.60:80#ch3", "10.0.0.32:554", "10.0.0.60:80#ch3"]})
        saved = (await r.json())["order"]
        after = [c["id"] for c in await (await oc.get("/api/cameras")).json()]
        check("AB8 D3: no saved order: the cameras in their own order", before == ["a", "b", "c", "d"])
        check("AB8 ... a saved order (duplicates dropped) comes first; other cards follow in their order",
              saved == ["10.0.0.60:80#ch3", "10.0.0.32:554"] and after == ["c", "b", "a", "d"], str(after))
        cd._CARD_ORDER = None      # a restart reads it from runtime.json
        again = [c["id"] for c in await (await oc.get("/api/cameras")).json()]
        check("AB8 ... the order survives a restart", again == after)
        bad = [await oc.post("/api/card_order", json={"order": "x"}),
               await oc.post("/api/card_order", json={"order": [1, 2]}),
               await oc.post("/api/card_order", json={"order": ["k"] * 501}),
               await oc.post("/api/card_order", data=b"{")]
        check("AB8 ... a bad order is refused (400) and the saved one stays",
              all(x.status == 400 for x in bad)
              and (await (await oc.get("/api/card_order")).json())["order"] == saved)
    finally:
        cd.RUNTIME_FILE = real_rt
        cd._CARD_ORDER = None
        await oc.close()
        cd.CAMERAS.clear()
    check("AB9 D3: the page draws a drag handle and sends the order",
          "cardDragStart(event,this)" in cd._JS and "'/api/card_order'" in cd._JS
          and "_cardOrderApply(grid)" in cd._JS)



# ── AC. 3.2.0 ────────────────────────────────────────────────────────────────
async def test_320():
    print("\n[AC] 3.2.0")
    from urllib.parse import unquote
    wrtc = {"id": "w", "ip": "10.0.0.50", "port": 8889, "display": "webrtc", "status": "info",
            "protocol": "WebRTC", "signaling_url": "http://10.0.0.50:8889/cam/whep",
            "credentials": cd.encrypt_creds("admin", "p#ss")}
    src, _, _ = cd._go2rtc_card_source(wrtc)
    check("AC1 C6: a WebRTC camera plays through go2rtc's WHEP source, with its password",
          src == "webrtc:http://admin:p%23ss@10.0.0.50:8889/cam/whep", str(src))
    fsrc, _, _ = cd._go2rtc_profile_source(wrtc, 0)
    none1, _, why1 = cd._go2rtc_profile_source(wrtc, 1)
    check("AC1 ... Enhanced View plays it too; it has one stream",
          fsrc == src and none1 is None and "does not exist" in why1)
    ws = {"id": "s", "ip": "10.0.0.51", "port": 80, "display": "wsrtsp", "status": "info",
          "protocol": "WS-RTSP", "ws_url": "ws://10.0.0.51:80/rtspoverwebsocket",
          "manufacturer": "Hikvision", "name": "Hikvision"}
    with _Swap(_match_stream_db=lambda c: {"rtsp": ["/Streaming/Channels/101"], "port": 554}):
        wsrc, _, _ = cd._go2rtc_card_source(ws)
    with _Swap(_match_stream_db=lambda c: None):
        wsrc2, _, _ = cd._go2rtc_card_source(ws)
    check("AC2 C6: an RTSP-over-WebSocket camera: the brand's RTSP path, carried by the WebSocket",
          wsrc == "rtsp://10.0.0.51:554/Streaming/Channels/101#transport=ws://10.0.0.51:80/rtspoverwebsocket#backchannel=0",
          str(wsrc))
    check("AC2 ... an unknown brand asks for the root path",
          wsrc2 == "rtsp://10.0.0.51:554/#transport=ws://10.0.0.51:80/rtspoverwebsocket#backchannel=0", str(wsrc2))
    bad, _, why = cd._go2rtc_card_source(dict(wrtc, signaling_url="ftp://x"))
    check("AC3 C6: a bad signalling address is refused, with the reason",
          bad is None and "signalling" in why)
    info, _, _ = cd._go2rtc_card_source({"display": "appliance"})
    check("AC3 ... an information card still has no live source", info is None)
    registered = []

    async def reg(name, src_, cid):
        registered.append(src_)
        return True
    real_ready = cd.anycam_go2rtc._GO2RTC_READY
    try:
        cd.anycam_go2rtc._GO2RTC_READY = True
        with _Swap(_go2rtc_register=reg):
            cd.CAMERAS.clear(); cd.CAMERAS["w"] = wrtc
            req = make_mocked_request("GET", "/api/go2rtc/card/w", match_info={"camera_id": "w"})
            r = json.loads((await cd.api_go2rtc_card(req)).body)
    finally:
        cd.anycam_go2rtc._GO2RTC_READY = real_ready
        cd.CAMERAS.clear()
    check("AC4 C6: the card endpoint registers the WHEP source with go2rtc",
          r.get("ok") and registered and registered[0].startswith("webrtc:http://"), str(r))
    check("AC5 C6: the card draws a live player and no still-picture fallback",
          "data-nosnap" in cd._JS and "img.dataset.nosnap" in cd._JS)
    check("AC6 C5: Enhanced View asks for sound; cards stay video only",
          "el.media = (rtcOnly || jpeg) ? 'video' : 'video,audio';" in cd._JS
          and cd._JS.count("el.media = 'video';") == 1)



# ── AD. 3.3.0 ────────────────────────────────────────────────────────────────
async def test_330():
    print("\n[AD] 3.3.0")
    fake = FakeGo2rtc()
    await fake.start()
    real_ready = cd.anycam_go2rtc._GO2RTC_READY
    cid = "cam1"
    cam = camera()
    main = cd.build_authenticated_url(cam)
    try:
        cd.anycam_go2rtc._GO2RTC_READY = True
        cd._GO2RTC_STREAMS.clear(); cd._GO2RTC_STREAM_CAM.clear(); cd._RELAY_FAILS.clear()
        r1 = await cd._go2rtc_relay(cid, main)
        r2 = await cd._go2rtc_relay(cid, main)
        name = cd._go2rtc_shared_name(cid, main + "#backchannel=0")     # 3.7.1 (B31)
        check("AD1 C4: ffmpeg reads the camera through go2rtc's RTSP server on 127.0.0.1",
              r1 == f"rtsp://anycam:{cd._GO2RTC_RTSP_PASS}@127.0.0.1:28554/{name}", r1)
        check("AD1 ... two users of one stream: one go2rtc stream, so one camera connection",
              r2 == r1 and len(fake.puts) == 1 and fake.registered.get(name) == main + "#backchannel=0")
        check("AD2 C4: the stream name holds no password, and never changes its source",
              TRICKY_PASS not in name and "admin" not in name
              and cd._go2rtc_shared_name(cid, main + "#backchannel=0") == name
              and cd._go2rtc_shared_name(cid, main.replace("101", "102")) != name)
        other = await cd._go2rtc_relay("cam2", main)
        check("AD2 ... the same address on another camera card is another stream",
              other != r1)
        http = await cd._go2rtc_relay(cid, "http://10.0.0.33/snap.jpg")
        cd.anycam_go2rtc._GO2RTC_READY = False
        off = await cd._go2rtc_relay(cid, main)
        cd.anycam_go2rtc._GO2RTC_READY = True
        check("AD3 C4: not RTSP, or go2rtc not running: the camera's own address",
              http == "http://10.0.0.33/snap.jpg" and off == main)
        for _ in range(cd.RELAY_FAIL_LIMIT):
            cd._go2rtc_relay_result(cid, r1, False)
        direct = await cd._go2rtc_relay(cid, main)
        check("AD4 C4: 3 failed runs through go2rtc: ffmpeg opens the camera directly again",
              direct == main and any("opens the camera directly" in l for l in CAP.lines))
        cd._RELAY_FAILS.clear()
        cd._go2rtc_relay_result(cid, r1, False); cd._go2rtc_relay_result(cid, r1, True)
        cd._go2rtc_relay_result(cid, main, False)
        check("AD4 ... a good run clears the count; a direct run is not counted",
              cid not in cd._RELAY_FAILS)

        # the live card and the snapshot loop share the stream
        cd.CAMERAS.clear()
        card_cam = camera(id=cid, stream_profiles=[{"url": "rtsp://10.0.0.33:554/Streaming/Channels/102",
                                                    "stream_codec": "h264", "stream_width": 640}])
        cd.CAMERAS[cid] = card_cam
        req = make_mocked_request("GET", f"/api/go2rtc/card/{cid}", match_info={"camera_id": cid})
        card = json.loads((await cd.api_go2rtc_card(req)).body)
        sub = cd.build_authenticated_url(card_cam, url="rtsp://10.0.0.33:554/Streaming/Channels/102")
        relay_sub = await cd._go2rtc_relay(cid, sub)
        check("AD5 C4/B15: the live card and AnyCam's ffmpeg use one go2rtc stream",
              card.get("ok") and relay_sub.endswith("/" + card["stream"]), f"{card} {relay_sub}")

        # the motion detector reads through go2rtc
        captured = []
        real_exec, real_sleep = cd.asyncio.create_subprocess_exec, asyncio.sleep

        async def cap_exec(*a, **k):
            captured.append(a)
            raise OSError("test: stop here")

        async def stop_sleep(d, *a, **k):
            cd._motion_state(cid)["enabled"] = False
            await real_sleep(0)
        cd._MOTION.clear(); cd._motion_state(cid)["enabled"] = True
        cd.asyncio.create_subprocess_exec = cap_exec
        cd.asyncio.sleep = stop_sleep
        try:
            await asyncio.wait_for(cd._motion_detector(cid, sub), 10)
        finally:
            cd.asyncio.create_subprocess_exec = real_exec
            cd.asyncio.sleep = real_sleep
        args = list(captured[0]) if captured else []
        check("AD6 C4: motion detection's ffmpeg reads go2rtc's copy, over TCP",
              opt(args, "-i") == relay_sub and opt(args, "-rtsp_transport") == "tcp", str(args[:8]))
        check("AD6 ... and its failed start is counted", cd._RELAY_FAILS.get(cid) == 1)
    finally:
        cd.anycam_go2rtc._GO2RTC_READY = real_ready
        cd._GO2RTC_STREAMS.clear(); cd._GO2RTC_STREAM_CAM.clear(); cd._RELAY_FAILS.clear()
        cd.CAMERAS.clear(); cd._MOTION.clear()
        await fake.stop()



# ── AE. 3.4.0 ────────────────────────────────────────────────────────────────
async def test_340():
    print("\n[AE] 3.4.0")
    import random as _r
    Z = cd.anycam_zones
    sq = [[0.75, 0.0], [1.0, 0.0], [1.0, 0.25], [0.75, 0.25]]
    good = {"zones": [{"name": "Garage", "points": sq, "level": 50, "closed": True},
                      {"name": "Path", "points": [[0.1, 0.5], [0.2, 0.5]], "level": 30, "closed": False}],
            "zones_only": False}
    clean, errs = Z.validate(good)
    check("AE1 C17: a closed zone and an open one are accepted", not errs and len(clean["zones"]) == 2, str(errs))
    bad = [
        {"zones": [dict(good["zones"][0], name=f"Z{i}") for i in range(7)]},
        {"zones": [good["zones"][0], dict(good["zones"][0], name="garage")]},
        {"zones": [dict(good["zones"][0], points=[[0, 0], [1.5, 0], [0, 1]])]},
        {"zones": [dict(good["zones"][0], points=[[0, 0], [1, 1], [1, 0], [0, 1]])]},
        {"zones": [dict(good["zones"][0], level=101)]},
        {"zones": [dict(good["zones"][0], name="x" * 41)]},
        {"zones": [dict(good["zones"][0], points=[[0, 0], [1, 0]])]},
        {"zones": "no"},
    ]
    reasons = [Z.validate(b)[1] for b in bad]
    check("AE1 ... refused: 7 zones, a repeated name, a point off the picture, crossing lines, "
          "level 101, a long name, 2 points closed, not a list",
          all(reasons), str([bool(r) for r in reasons]))
    check("AE1 ... the crossing-lines message says what to do", "move a point" in reasons[3][0])
    check("AE2 C17: a quarter square in the corner covers 32 x 24 cells of 128 x 96",
          len(Z.polygon_cells(sq, Z.ZONE_GRID)) == 32 * 24)

    # judging: a 0.2% door in a zone, which the whole picture would never see
    gw, gh = Z.ZONE_GRID
    rnd = _r.Random(5)
    calm = bytes(rnd.randrange(60, 200) for _ in range(gw * gh))

    def changed(x0, y0, w, h):
        b = bytearray(calm)
        for y in range(y0, y0 + h):
            for x in range(x0, x0 + w):
                b[y * gw + x] = 255 - calm[y * gw + x]
        return cd._motion_thumb_gray(bytes(b))
    A = cd._motion_thumb_gray(calm)
    door = changed(100, 4, 16, 10)          # inside the zone: 160 cells, 21% of it, 1.3% of the picture
    door2 = changed(100, 4, 16, 11)         # the next picture: a little more of the door
    yard = changed(10, 50, 40, 30)          # outside: 1,200 cells, 10% of the picture
    cid = "cz"
    cd.CAMERAS.clear(); cd.CAMERAS[cid] = camera(id=cid)
    cd._MOTION.clear(); cd._MOTION_CFG.clear(); cd._motion_state(cid)["enabled"] = True
    Z.set_zones(cid, None)
    v0, p0 = cd._motion_judge(cid, A, door)
    Z.set_zones(cid, clean)
    v1, p1 = cd._motion_judge(cid, A, door)
    check("AE3 C17: without the zone the door is too small; with it, it is motion in the zone",
          v0 == "" and v1 == "motion" and cd._MOTION[cid]["judge_zone"] == "Garage" and p1 > 10,
          f"{v0} {v1} {p1:.1f}")
    # 3.9.0 (B70): the per-check line is DEBUG now (section AU checks it)
    check("AE3 ... the log names the zone", ("zone", "Garage") in cd._MOTION[cid].get("check_log", {}))
    v2, _ = cd._motion_judge(cid, A, yard)
    Z.set_zones(cid, dict(clean, zones_only=True))
    v3, _ = cd._motion_judge(cid, A, yard)
    check("AE4 C17: outside the zones the camera's own level applies; with zones only, nothing there",
          v2 == "motion" and v3 == "", f"{v2} {v3}")
    Z.set_zones(cid, {"zones": [dict(clean["zones"][0], level=0)], "zones_only": False})
    v4, _ = cd._motion_judge(cid, A, door)
    check("AE5 C17: an Off zone never records and masks its cells (answer 5)", v4 == "")
    check("AE5 ... its cells are not part of outside either",
          len(Z.outside_cells(cid, Z.ZONE_GRID)) == gw * gh - 32 * 24)

    # answer 9: the second picture counts in the same zone, and no one-picture rule in a zone
    Z.set_zones(cid, clean)
    ms = cd._motion_state(cid); cd._motion_reset_prev(cid)
    first = cd._motion_decide(cid, ms, A, door, 10.0, True)
    same = cd._motion_decide(cid, ms, A, A, 10.25, True)
    check("AE6 C17: one changed picture in a zone does not record at once (answer 9)",
          first is False and same is False)
    cd._motion_reset_prev(cid)
    cd._motion_decide(cid, ms, A, door, 20.0, True)
    A2 = cd._motion_thumb_gray(bytes([calm[0] ^ 1]) + calm[1:])   # the next reference: not a repeat
    second = cd._motion_decide(cid, ms, A2, door2, 20.25, True)
    check("AE6 ... a second changed picture in the same zone records", second is True)

    # answer 11: slow movement
    cd._motion_reset_prev(cid)
    looks = [cd._motion_slow_look(cid, ms, A, float(t)) for t in range(6)]
    l6 = cd._motion_slow_look(cid, ms, door, 6.0)
    l7 = cd._motion_slow_look(cid, ms, door, 7.0)
    check("AE7 C17: a zone also compares with the picture 5 s old, on two pictures in a row",
          not any(looks) and l6 is False and l7 is True and ms["judge_zone"] == "Garage",
          f"{looks} {l6} {l7}")

    # answer 8: the finer grid
    check("AE8 C17: a camera with a zone is judged on 128 x 96, without one on 64 x 48",
          cd._motion_grid(cid) == (128, 96) and cd._motion_grid("nozones") == cd.MOTION_GRID)
    from PIL import Image as _Img
    import io as _io
    buf = _io.BytesIO(); _Img.new("L", (640, 480), 90).save(buf, "JPEG")
    th = cd._motion_thumb(buf.getvalue(), cd._motion_grid(cid))
    check("AE8 ... the snapshot path decodes to that grid", th and len(th[0]) == 128 * 96)

    # answer 14: the tuning line
    ms["peak_since"] = 0.0; ms["peak_n"] = 5; ms["peak_pct"] = 0.3
    ms["zone_peaks"] = {"Garage": (3.1, 2.0), None: (0.4, 5.0)}
    CAP.lines.clear()
    cd._motion_report_peak(cid, ms, 1000.0)
    check("AE9 C17: the tuning line has one entry for each zone and one for outside",
          any("Garage: peak 3.1% (records at 2.0%)" in l and "outside: peak 0.4%" in l for l in CAP.lines),
          str(CAP.lines[-2:]))

    # the endpoint, motion.json, and the Storage tab (answers 15, 17)
    real_mf, real_media = cd.MOTION_FILE, cd.MEDIA_DIR
    try:
        cd.MOTION_FILE = SCRATCH / "motion_zones.json"
        Z.set_zones(cid, None)
        req = make_mocked_request("POST", f"/api/cameras/{cid}/motion/zones", match_info={"camera_id": cid})
        async def body(): return {"zones": [{"name": "A", "points": [[0, 0], [1, 1], [1, 0], [0, 1]],
                                             "level": 5, "closed": True}]}
        req.json = body
        r_bad = await cd.api_motion_zones(req)
        async def body2(): return good
        req.json = body2
        r_ok = await cd.api_motion_zones(req)
        saved = json.loads(cd.MOTION_FILE.read_text(encoding="utf-8"))
        payload = json.loads(r_ok.body)
        check("AE10 C17: the endpoint refuses crossing lines (400) and saves good zones in motion.json",
              r_bad.status == 400 and r_ok.status == 200 and saved["zones"][cid]["zones"][0]["name"] == "Garage")
        check("AE10 ... it answers each zone's cells, for the small-zone warning",
              payload["zones"][0]["cells"] == 32 * 24 and payload["zones"][1]["cells"] == 0)
        Z.set_zones(cid, None)
        cd._motion_load()
        check("AE10 ... the zones come back after a restart", Z.has_zones(cid))
        cd.MEDIA_DIR = SCRATCH / "media_zones"
        (cd.MEDIA_DIR / "LorexCH4").mkdir(parents=True, exist_ok=True)
        (cd.MEDIA_DIR / "LorexCH4" / "LorexCH4_20261004_101010_part02.mp4").write_bytes(b"x")
        (cd.MEDIA_DIR / "LorexCH4" / "LorexCH4_20261004_111111.mp4").write_bytes(b"x")
        Z.REC_ZONES["LorexCH4_20261004_101010"] = "Garage"
        st = json.loads((await cd.api_storage_list(make_mocked_request("GET", "/api/storage"))).body)
        zones = {f["name"]: f["zone"] for f in st["folders"][0]["files"]}
        check("AE11 C17: the Storage tab shows the zone that started a recording (answer 15)",
              zones == {"LorexCH4_20261004_101010_part02.mp4": "Garage", "LorexCH4_20261004_111111.mp4": None},
              str(zones))
    finally:
        cd.MOTION_FILE, cd.MEDIA_DIR = real_mf, real_media
        Z.set_zones(cid, None); Z.REC_ZONES.clear()
        cd.CAMERAS.clear(); cd._MOTION.clear()



# ── AF. 3.5.0 ────────────────────────────────────────────────────────────────
async def test_350():
    print("\n[AF] 3.5.0")
    from aiohttp.test_utils import TestServer
    # D1: what a Dahua or Lorex DVR answers
    check("AF2 D1: the channel count is read from either answer",
          cd._dvr_parse_count("result=8\r\n") == 8
          and cd._dvr_parse_count("table.MaxRemoteInputChannels=32\n") == 32
          and cd._dvr_parse_count("Error\r\nBad Request!") is None
          and cd._dvr_parse_count("result=0") is None and cd._dvr_parse_count("result=999") is None)
    seen = []

    async def collect(request):
        seen.append((request.path, request.headers.get("Authorization", "")[:6]))
        if not request.headers.get("Authorization", "").startswith("Digest "):
            return web.Response(status=401, headers={
                "WWW-Authenticate": 'Digest realm="Login to x", qop="auth", nonce="n1", opaque="o"'})
        return web.Response(text="result=8\r\n" if "devVideoInput" in request.path_qs
                            else "table.MaxRemoteInputChannels=0\r\n")
    app = web.Application()
    app.router.add_get("/cgi-bin/devVideoInput.cgi", collect)
    app.router.add_get("/cgi-bin/magicBox.cgi", collect)
    srv = TestServer(app); await srv.start_server()
    try:
        cam = {"ip": "127.0.0.1", "http_snap_url": f"http://127.0.0.1:{srv.port}/cgi-bin/snapshot.cgi"}
        n = await cd._dvr_channel_count(cam, "admin", "pw")
    finally:
        await srv.close()
    check("AF3 D1: the DVR is asked with Digest login, and its 8 inputs are the count",
          n == 8 and ("/cgi-bin/devVideoInput.cgi", "Digest") in seen, f"{n} {seen}")
    n2 = await cd._dvr_channel_count({"ip": "127.0.0.1", "http_snap_url": "http://127.0.0.1:9/x"}, "a", "b")
    check("AF3 ... no answer: None, so AnyCam walks 16 channels", n2 is None)

    # D2: one database, the same lookups
    import hashlib as _h
    check("AF4 D2: STREAM_DB, built from CAMERA_DB, is byte for byte the table of 3.4.0",
          _h.sha256(json.dumps(cd.STREAM_DB).encode()).hexdigest()
          == "e14a73dedbc300b8dcdc6dab9a5f290ab5ed4d2b590149455acd4f40c178a8dc")
    import camera_db as _db
    src = Path(_db.__file__).read_text(encoding="utf-8")
    check("AF4 ... the stream paths are written once, on the brands", "STREAM_DB: dict = {" not in src
          and sum(len(e.get("streams", [])) for e in _db.CAMERA_DB) == len(cd.STREAM_DB) == 40)
    ranks = [s["rank"] for e in _db.CAMERA_DB for s in e.get("streams", [])]
    check("AF4 ... every stream entry has its own rank", sorted(ranks) == list(range(40)))
    picks = {kw: cd._match_stream_db_slug({"name": kw}) for e in cd.STREAM_DB.values() for kw in e["match"]}
    check("AF5 D2: each keyword still finds its stream entry",
          picks["hikvision"] == "hikvision" and picks["lorex"] == "lorex" and picks["ezviz"] == "ezviz"
          and picks["imou"] == "imou" and picks.get("dh-ipc") == "dahua" and None not in picks.values())
    check("AF6 D2: the scan's ports come from the database too: the same 54 ports",
          len(cd.CAMERA_RELEVANT_PORTS) == 54 and cd.CAMERA_RELEVANT_PORTS[:3] == [22, 631, 9100]
          and cd.CAMERA_RELEVANT_PORTS[3:] == sorted(cd.CAMERA_RELEVANT_PORTS[3:])
          and {p for e in _db.CAMERA_DB for p in e.get("default_ports", [])} <= set(cd.CAMERA_RELEVANT_PORTS))
    real = list(_db.CAMERA_DB)
    try:
        _db.CAMERA_DB.append({"name": "Test brand", "default_ports": [12345]})
        import importlib, anycam_scan as _sc
        ports = list(_sc._PORTS_CLASSIFIER) + sorted(
            (set(_sc._PORTS_DOCUMENTED) | {p for e in _db.CAMERA_DB for p in e.get("default_ports", [])})
            - set(_sc._PORTS_CLASSIFIER))
        check("AF6 ... a brand added with a new port is scanned on it", 12345 in ports)
    finally:
        _db.CAMERA_DB[:] = real



# ── AG. 3.6.0 ────────────────────────────────────────────────────────────────
async def test_360():
    print("\n[AG] 3.6.0")
    import types
    U = cd.anycam_upload
    real_data = cd.DATA_DIR
    cd.DATA_DIR = SCRATCH / "upload_data"
    cd.DATA_DIR.mkdir(exist_ok=True)
    U._STATE.update(global_=None)
    U._STATE.pop("global_", None)
    U._STATE.update({"global": None, "cameras": {}, "host_keys": {}})
    U._QUEUE.clear()
    try:
        t, e = U.validate_target({"protocol": "SFTP", "host": "nas.example", "username": "rec",
                                  "password": "s3cret", "path": "/anycam/"}, None)
        check("AG1 C14: a destination is checked; the password is stored encrypted",
              not e and t["port"] == 22 and t["path"] == "/anycam" and "s3cret" not in json.dumps(t)
              and cd.decrypt_creds(t["credentials"]) == ("rec", "s3cret") and t["delete_local"] is True, str(e))
        bad = [U.validate_target(d, None)[1] for d in (
            {"protocol": "scp", "host": "h", "username": "u", "password": "p"},
            {"protocol": "ftp", "host": "a b", "username": "u", "password": "p"},
            {"protocol": "ftp", "host": "h", "port": 70000, "username": "u", "password": "p"},
            {"protocol": "ftp", "host": "h", "username": "u", "password": "p", "path": "/a/../b"},
            {"protocol": "ftp", "host": "h", "username": "u"})]
        check("AG1 ... refused: an unknown protocol, a bad server, port, folder, no password",
              all(bad), str([bool(b) for b in bad]))
        t2, e2 = U.validate_target({"protocol": "sftp", "host": "nas.example", "username": "rec",
                                    "password": "", "path": "/x"}, t)
        check("AG1 ... an empty password field keeps the saved password", not e2 and t2["credentials"] == t["credentials"])
        check("AG2 C14: the page never gets the password",
              "credentials" not in U.public_target(t) and U.public_target(t)["has_password"] is True)

        # where each camera's recordings go
        cd.CAMERAS.clear()
        for cid in ("a", "b", "c"):
            cd.CAMERAS[cid] = camera(id=cid)
        U._STATE["global"] = t
        own = dict(t, host="other.example")
        U._STATE["cameras"] = {"b": {"mode": "own", "target": own}, "c": {"mode": "off"}}
        check("AG3 C14: global for a camera with no entry, its own, or none",
              U.target_for("a") is t and U.target_for("b") is own and U.target_for("c") is None)

        # the queue
        rec_dir = SCRATCH / "upload_media" / "LorexCH4"
        rec_dir.mkdir(parents=True, exist_ok=True)
        f1, f2 = rec_dir / "LorexCH4_20261004_101010.mp4", rec_dir / "LorexCH4_20261004_111111.mp4"
        f1.write_bytes(b"video1"); f2.write_bytes(b"video2")
        U.enqueue("c", [f1])
        U.enqueue("a", [f1]); U.enqueue("a", [f1])
        saved_q = json.loads(U._queue_file().read_text(encoding="utf-8"))
        check("AG4 C14: a finished recording is queued once; a camera set to off is not",
              len(U._QUEUE) == 1 and U._QUEUE[0]["camera_id"] == "a" and len(saved_q) == 1)
        U._QUEUE.clear(); U.upload_load()
        check("AG4 ... the queue survives a restart", len(U._QUEUE) == 1)

        # FTP and FTPS
        calls = []

        class FakeFTP:
            def __init__(self, timeout=None):
                calls.append(("new", type(self).__name__))
            def connect(self, host, port): calls.append(("connect", host, port))
            def login(self, u, p): calls.append(("login", u, p))
            def prot_p(self): calls.append(("prot_p",))
            def mkd(self, d):
                calls.append(("mkd", d))
                if d == "/anycam":
                    raise U.ftplib.error_perm("550 exists")
            def storbinary(self, cmd, fh): calls.append(("stor", cmd, fh.read()))
            def delete(self, f): raise U.ftplib.error_perm("550 no file")
            def rename(self, a, b): calls.append(("rename", a, b))
            def quit(self): calls.append(("quit",))
            def close(self): pass

        class FakeTLS(FakeFTP):
            pass
        real_ftp, real_tls = U.ftplib.FTP, U.ftplib.FTP_TLS
        U.ftplib.FTP, U.ftplib.FTP_TLS = FakeFTP, FakeTLS
        try:
            await U.upload_one(dict(t, protocol="ftp", port=21), f1)
            ftp_calls = list(calls); calls.clear()
            await U.upload_one(dict(t, protocol="ftps", port=21), f1)
        finally:
            U.ftplib.FTP, U.ftplib.FTP_TLS = real_ftp, real_tls
        check("AG5 C14: FTP: folders made, written as .part, then renamed into <folder>/<camera>/",
              ("mkd", "/anycam/LorexCH4") in ftp_calls
              and ("stor", "STOR /anycam/LorexCH4/LorexCH4_20261004_101010.mp4.part", b"video1") in ftp_calls
              and ("rename", "/anycam/LorexCH4/LorexCH4_20261004_101010.mp4.part",
                   "/anycam/LorexCH4/LorexCH4_20261004_101010.mp4") in ftp_calls
              and ("prot_p",) not in ftp_calls, str(ftp_calls))
        check("AG5 ... FTPS encrypts the data connection too",
              ("new", "FakeTLS") in calls and ("prot_p",) in calls)

        # SFTP, with a stand-in for asyncssh
        sftp_log, key = [], {"fp": "SHA256:aaaa"}

        class Key:
            def get_fingerprint(self): return key["fp"]

        class Sftp:
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            async def makedirs(self, d, exist_ok=False): sftp_log.append(("makedirs", d))
            async def put(self, a, b): sftp_log.append(("put", Path(a).name, b))
            async def exists(self, p): return False
            async def remove(self, p): sftp_log.append(("remove", p))
            async def rename(self, a, b): sftp_log.append(("rename", a, b))

        class Conn:
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            def start_sftp_client(self): return Sftp()
        fake_ssh = types.ModuleType("asyncssh")
        fake_ssh.SSHClient, fake_ssh.SSHKey = object, Key
        fake_ssh.HostKeyNotVerifiable = type("HostKeyNotVerifiable", (Exception,), {})

        async def fake_connect(host, **kw):
            if not kw["client_factory"]().validate_host_public_key(host, "", kw["port"], Key()):
                raise fake_ssh.HostKeyNotVerifiable("host key is not trusted")
            sftp_log.append(("connect", host, kw.get("port"), kw.get("username")))
            return Conn()
        fake_ssh.connect = fake_connect
        real_mod = sys.modules.get("asyncssh")
        sys.modules["asyncssh"] = fake_ssh
        try:
            U._STATE["host_keys"].clear()
            await U.upload_one(t, f1)
            first = dict(U._STATE["host_keys"])
            key["fp"] = "SHA256:bbbb"
            try:
                await U.upload_one(t, f1)
                changed = None
            except RuntimeError as ex:
                changed = str(ex)
        finally:
            if real_mod is None:
                sys.modules.pop("asyncssh", None)
            else:
                sys.modules["asyncssh"] = real_mod
        check("AG6 C14: SFTP: login, folders, .part then rename",
              ("connect", "nas.example", 22, "rec") in sftp_log
              and ("put", "LorexCH4_20261004_101010.mp4", "/anycam/LorexCH4/LorexCH4_20261004_101010.mp4.part") in sftp_log
              and ("rename", "/anycam/LorexCH4/LorexCH4_20261004_101010.mp4.part",
                   "/anycam/LorexCH4/LorexCH4_20261004_101010.mp4") in sftp_log, str(sftp_log))
        check("AG6 ... the server's key is saved at the first upload; a changed key stops the upload",
              first == {"nas.example:22": "SHA256:aaaa"} and changed and "key changed" in changed)

        # the worker: success deletes the local copy; failure keeps it and waits
        U._QUEUE.clear()
        U._QUEUE.append({"file": str(f1), "camera_id": "a", "tries": 0, "next": 0.0})
        U._QUEUE.append({"file": str(f2), "camera_id": "a", "tries": 0, "next": 0.0})
        outcomes = {"LorexCH4_20261004_101010.mp4": None, "LorexCH4_20261004_111111.mp4": "refused"}

        async def fake_upload(target, local):
            if outcomes[local.name]:
                raise OSError(outcomes[local.name])
        CAP.lines.clear()
        with _Swap(upload_one=fake_upload):
            await U._upload_due(); await U._upload_due()
            again = await U._upload_due()
        check("AG7 C14: an uploaded file is deleted here and leaves the queue",
              not f1.exists() and all(q["file"] != str(f1) for q in U._QUEUE)
              and any("uploaded to SFTP nas.example; local copy deleted" in l for l in CAP.lines))
        q2 = next(q for q in U._QUEUE if q["file"] == str(f2))
        check("AG7 ... a failed upload keeps the file and waits 60 s, doubling to 30 min",
              f2.exists() and q2["tries"] == 1 and 55 < q2["next"] - time.time() < 65 and again is False
              and sum("failed (refused)" in l for l in CAP.lines) == 1)

        # the endpoints
        U._STATE.update({"global": None, "cameras": {}})
        mk = lambda method, query="", body=None: _req(method, "/api/upload/settings" + query, body)
        U._STATE["host_keys"]["nas.example:21"] = "SHA256:old"
        r = await U.api_upload_settings(mk("POST", "", {"protocol": "ftps", "host": "nas.example",
                                                        "username": "rec", "password": "pw", "path": "/r"}))
        d = json.loads(r.body)
        check("AG8 C14: the global destination is saved; the answer has no password",
              r.status == 200 and d["global"]["protocol"] == "ftps" and d["global"]["port"] == 21
              and "pw" not in r.body.decode() and "credentials" not in r.body.decode()
              and json.loads(U._settings_file().read_text(encoding="utf-8"))["global"]["host"] == "nas.example")
        check("AG8 ... saving a destination again accepts its server's key anew",
              "nas.example:21" not in U._STATE["host_keys"])
        r_own = await U.api_upload_settings(mk("POST", "?camera_id=b", {"mode": "own", "target": {
            "protocol": "sftp", "host": "cam-nas.example", "username": "u", "password": "p"}}))
        r_off = await U.api_upload_settings(mk("POST", "?camera_id=c", {"mode": "off"}))
        r_bad = await U.api_upload_settings(mk("POST", "?camera_id=c", {"mode": "sometimes"}))
        r_404 = await U.api_upload_settings(mk("GET", "?camera_id=nope"))
        check("AG8 ... a camera's own destination, off, a bad mode (400), an unknown camera (404)",
              r_own.status == 200 and U.target_for("b")["host"] == "cam-nas.example"
              and r_off.status == 200 and U.target_for("c") is None and r_bad.status == 400
              and r_404.status == 404)

        async def ok_upload(target, local):
            return None
        with _Swap(upload_one=ok_upload):
            tr = json.loads((await U.api_upload_test(mk("POST"))).body)
        check("AG9 C14: Test uploads a small file to the destination",
              tr["ok"] is True and tr["remote"].startswith("/r/anycam_upload_test/anycam-test-"), str(tr))

        # the recorder hands finished files over
        U._QUEUE.clear()
        f3 = rec_dir / "LorexCH4-20261004-121212-part01.mp4"
        f3.write_bytes(b"v3")
        ms = {"clip_base": "LorexCH4-20261004-121212", "clip_path": f3}
        cd._motion_finish_files("a", ms)
        check("AG10 C14: a finished recording goes to the upload queue under its final name",
              [q["file"] for q in U._QUEUE] == [str(rec_dir / "LorexCH4-20261004-121212.mp4")])
    finally:
        cd.DATA_DIR = real_data
        U._STATE.update({"global": None, "cameras": {}, "host_keys": {}})
        U._QUEUE.clear()
        cd.CAMERAS.clear()


def _req(method, path, body=None):
    req = make_mocked_request(method, path)
    async def _json():
        return body
    req.json = _json
    return req



# ── AH. 3.7.0 ────────────────────────────────────────────────────────────────
async def test_370():
    print("\n[AH] 3.7.0")
    yes = ["[hevc @ 0x55] Failed to open media device /dev/media0: Operation not permitted",
           "[hevc @ 0x55] Failed setup for format drm_prime: hwaccel initialisation returned error",
           "Device creation failed: -13. /dev/dri/renderD128: Permission denied"]
    no = ["Invalid data found when processing input", "Connection refused",
          "[rtsp @ 0x1] method DESCRIBE failed: 401 Unauthorized"]
    check("AH2 B11: ffmpeg's hardware-failure lines are recognised, other errors are not",
          all(cd._hw_fallback_line(l) for l in yes) and not any(cd._hw_fallback_line(l) for l in no))
    cd._HW_FALLBACK.clear()
    await cd._drain_stderr(FakeFfmpeg(stderr=(yes[0] + "\n").encode()), "SNAP:cam7")
    check("AH2 ... caught for the camera while ffmpeg runs",
          "/dev/media0" in cd._HW_FALLBACK.get("cam7", ""))
    cd._HW_FALLBACK.clear()

    # C9 and B11: the start-up device report
    import glob as _glob
    real = (_glob.glob, cd.os.open, cd.os.close, cd.Path.read_text)
    devs = {"/dev/video*": ["/dev/video10", "/dev/video19"], "/dev/media*": ["/dev/media0"],
            "/dev/dri/renderD*": []}
    names = {"video10": "bcm2835-codec-decode", "video19": "rpivid"}

    def fake_open(path, flags):
        if path == "/dev/media0":
            raise PermissionError(1, "Operation not permitted")
        return 5

    def fake_read(self, *a, **k):
        if self.name == "name" and "video4linux" in self.parts:
            return names.get(self.parent.name, "") + "\n"
        return real[3](self, *a, **k)
    try:
        _glob.glob = lambda pat: devs.get(pat, [])
        cd.os.open, cd.os.close = fake_open, (lambda fd: None)
        cd.Path.read_text = fake_read
        rep_ok = cd._hw_device_report()
        names["video19"] = "bcm2835-isp"
        rep_no = cd._hw_device_report()
    finally:
        _glob.glob, cd.os.open, cd.os.close, cd.Path.read_text = real
    check("AH3 C9/B11: each device with its name and whether it opens",
          [d["opens"] for d in rep_ok["devices"]] == ["yes", "yes", "Operation not permitted"]
          and rep_ok["rpivid"] and rep_ok["bcm2835_codec"] and rep_ok["blocked"] == ["/dev/media0"],
          str(rep_ok))
    check("AH3 ... a blocked device is named in a note",
          any("/dev/media0" in n and "software" in n for n in rep_ok["notes"]))
    check("AH4 C9: no rpivid decoder: the note names the overlay line",
          not rep_no["rpivid"] and any("dtoverlay=rpivid-v4l2" in n for n in rep_no["notes"]))
    CAP.lines.clear()
    cd._hw_report_log(rep_ok)
    check("AH4 ... the report is in the log",
          any("/dev/media0: cannot open — Operation not permitted" in l for l in CAP.lines)
          and any("/dev/video19 (rpivid): opens" in l for l in CAP.lines))
    cd._HW_REPORT.clear(); cd._HW_REPORT.update(rep_ok)
    cd._HW_FALLBACK["cam1"] = yes[0]
    d = json.loads((await cd.api_diagnostics_hw(make_mocked_request("GET", "/api/diagnostics/hw"))).body)
    check("AH5 the diagnostics endpoint: devices, decoder results, software fallbacks",
          d["blocked"] == ["/dev/media0"] and "hevc_drm" in d["candidates"]
          and d["software_fallback"] == {"cam1": yes[0]} and "hw_decode_setting" in d)
    cd._HW_FALLBACK.clear(); cd._HW_REPORT.clear()



# ── AI. 3.7.0-rc2.0 ──────────────────────────────────────────────────────────
async def test_370_rc2():
    print("\n[AI] 3.7.0-rc2.0")
    import re
    html = cd.build_html()
    page_text = re.sub(r"<script.*?</script>", "", html, flags=re.S)
    visible = re.sub(r"<[^>]+>", " ", page_text)
    check("AI1 C24: the page says Remote Storage, not Upload",
          "Remote Storage" in visible and not re.search(r"\bUpload\b", visible)
          and "'Remote Storage settings saved'" in cd._JS and "'Upload settings saved'" not in cd._JS)
    check("AI2 B28: a checkbox in a dialog is not a full-width field; the label is one short line",
          "label.cs-check input[type=checkbox]{width:auto" in html
          and "Delete the local copy after upload</label>" in html)
    check("AI3 C22: the zone window has a title bar to drag and a fold button",
          'id="zone-head" onpointerdown="zonePanelDragStart(event)"' in html
          and 'id="zone-fold" onclick="zoneFold()"' in html
          and "#zone-panel.zp-folded > :not(.zp-head){display:none}" in html)
    check("AI3 5.0.0-rc5: an X in the title bar; Show zones is not hidden on a phone; Done stays in view",
          'id="zone-x" onclick="zoneX()"' in html
          and "label.fz-show{display:none}" not in html
          and re.search(r"\.zp-end\{[^}]*position:sticky", html))
    check("AI3 ... the outlines follow a video that changes its shape",
          "document.addEventListener('resize', () => { if (_ze || _zoneShow) _zoneLayout(); }, true);" in cd._JS)
    check("AI4 D4: the drop place is a line between the cards, not a lit side",
          'id="card-drop-line"' in html and "drop-before" not in html and "drop-before" not in cd._JS)



# ── AJ. 3.7.1 ────────────────────────────────────────────────────────────────
async def test_371():
    print("\n[AJ] 3.7.1")
    # B31: no two-way audio requests to any camera
    src = cd._go2rtc_rtsp_src("rtsp://u:p@10.0.0.9:554/Streaming/Channels/101")
    check("AJ1 B31: every RTSP source for go2rtc asks for no two-way audio",
          src.endswith("/Streaming/Channels/101#backchannel=0")
          and cd._go2rtc_rtsp_src(src) == src
          and cd._go2rtc_rtsp_src("webrtc:http://10.0.0.9/whep") == "webrtc:http://10.0.0.9/whep")
    relay_fail = await cd._go2rtc_relay("x", "http://10.0.0.9/snap.jpg")
    check("AJ1 ... ffmpeg never gets go2rtc's option on a direct address",
          relay_fail == "http://10.0.0.9/snap.jpg")

    # B34: never a fixed network
    import subprocess as _sp
    real_run, real_own = cd.anycam_scan.subprocess.run, cd._own_ipv4
    tries = []

    def slow(cmd, **kw):
        tries.append(kw.get("timeout"))
        raise _sp.TimeoutExpired(cmd, kw.get("timeout"))
    try:
        cd.anycam_scan.subprocess.run = slow
        with _Swap(_own_ipv4=lambda: "10.0.0.37"):
            net = cd.get_local_subnet()
        with _Swap(_own_ipv4=lambda: None):
            none = cd.get_local_subnet()
    finally:
        cd.anycam_scan.subprocess.run = real_run
    check("AJ2 B34: a route check that times out is tried again with more time",
          tries[:2] == [5, 15], str(tries))
    check("AJ2 ... then the add-on's own address with a /24, never 192.168.1.0/24",
          net == "10.0.0.0/24" and none == "", f"{net} {none!r}")
    with _Swap(get_local_subnet=lambda: ""):
        await cd.run_scan()
    check("AJ2 ... an unknown network stops the scan with a message",
          "could not find its network" in cd.SCAN_STATE["message"] and not cd.SCAN_STATE["running"],
          cd.SCAN_STATE["message"])
    cd.SCAN_STATE.update(message="Idle. Click Scan to begin.")

    # B11: the HEVC decoder's newer name, and the Protection mode advice
    import glob as _glob
    real = (_glob.glob, cd.os.open, cd.os.close, cd.Path.read_text)
    devs = {"/dev/video*": ["/dev/video19"], "/dev/media*": ["/dev/media0"], "/dev/dri/renderD*": []}

    def blocked_open(path, flags):
        raise PermissionError(1, "Operation not permitted")

    def name_read(self, *a, **k):
        if self.name == "name" and "video4linux" in self.parts:
            return "rpi-hevc-dec\n"
        return real[3](self, *a, **k)
    try:
        _glob.glob = lambda pat: devs.get(pat, [])
        cd.os.open, cd.os.close = blocked_open, (lambda fd: None)
        cd.Path.read_text = name_read
        rep_ = cd._hw_device_report()
    finally:
        _glob.glob, cd.os.open, cd.os.close, cd.Path.read_text = real
    check("AJ3 B11: rpi-hevc-dec is the HEVC decoder; no false overlay warning",
          rep_["rpivid"] and not any("dtoverlay" in n for n in rep_["notes"]), str(rep_["notes"]))
    check("AJ3 ... a blocked device names the fix: Protection mode off",
          any("Protection mode" in n for n in rep_["notes"]))
    real_exists = cd.os.path.exists
    real_create = cd.asyncio.create_subprocess_exec

    class P:
        returncode = 0

        async def communicate(self):
            return b" drm\n v4l2m2m\n", b""
    async def fake_exec(*a, **k):
        return P()
    try:
        cd.os.path.exists = lambda p: p in ("/dev/video19", "/dev/media0") or real_exists(p)
        cd.asyncio.create_subprocess_exec = fake_exec
        cd._HW_UNAVAILABLE.clear(); CAP.lines.clear()
        with _Swap(_hw_device_report=lambda: rep_, CFG_HW_DECODE=True,
                   _HW_DECODER_CANDIDATES=[("hevc_drm", "hevc", ["-hwaccel", "drm"])],
                   HW_NOT_AUTOMATIC={}):
            await cd._probe_hw_decoders()
    finally:
        cd.os.path.exists = real_exists
        cd.asyncio.create_subprocess_exec = real_create
    check("AJ4 B11: hevc_drm is not called available when the add-on may not open its devices",
          "hevc_drm" in cd._HW_UNAVAILABLE
          and any("Protection mode is on" in l for l in CAP.lines), str(CAP.lines[-3:]))
    cd._HW_UNAVAILABLE.clear(); cd._HW_REPORT.clear()

    # B27: a hidden page keeps live streams for 60 s
    check("AJ5 B27: a hidden page keeps its live streams 60 s; off screen, 5 s as before",
          "const LIVE_HIDDEN_GRACE_MS = 60000;" in cd._JS
          and "this.DISCONNECT_TIMEOUT = document.hidden ? LIVE_HIDDEN_GRACE_MS : 5000;" in cd._JS)


async def test_372():
    print("\n[AK] 3.7.2")
    # B30: no grey example text in the login fields
    html = cd.build_html()
    check("AK1 B30: no grey 'admin' or dots in the user name and password fields",
          'placeholder="admin"' not in html and "placeholder=\"&#x2022;" not in html
          and 'placeholder="\u2022' not in html
          and 'id="add-user" autocomplete="username"/>' in html
          and 'id="locked-user" autocomplete="username">' in html)

    # B36: entering the classic view counts as a request for pictures
    started = []

    async def fake_snap_loop(camera_id, url, camera_, native_res=False):
        started.append(camera_id)
        await asyncio.sleep(1000)
    with _Swap(snap_loop=fake_snap_loop):
        cd.CAMERAS.clear(); cd.CAMERAS["cam1"] = camera()
        cd._SNAP.clear(); cd._MOTION.clear()
        cd._snap_last_access["cam1"] = time.monotonic() - 664
        await cd.handle_focus_set(make_mocked_request(
            "POST", "/snap/focus/cam1", match_info={"camera_id": "cam1"}))
        await asyncio.sleep(0)
        check("AK2 4.6.0 (C21): Enhanced View starts no picture loop for a camera without motion",
              started == [])
        await cd.handle_focus_clear(make_mocked_request("DELETE", "/snap/focus"))

    # B37: equal JPEG sizes in a row
    same, last, frozen = 0, -1, False
    for _ in range(cd.HW_FROZEN_FRAMES - 1):
        same, last, frozen = cd._hw_frozen_step(same, last, 48806)
    check("AK3 B37: 49 equal sizes are not yet frozen", not frozen and same == 49)
    same, last, frozen = cd._hw_frozen_step(same, last, 48806)
    check("AK3 ... the 50th is", frozen)
    check("AK3 ... a different size starts the count again",
          cd._hw_frozen_step(49, 48806, 48807) == (1, 48807, False))

    # B37: the snapshot loop drops a frozen hardware decoder for the camera
    tests = []

    async def fake_test(camera_id, url, hw_args, small_url=None):
        tests.append((camera_id, hw_args))
        return {}
    cid = "cam1"
    real_hw = (cd.CFG_HW_DECODE, list(cd._HW_DECODER_CANDIDATES))
    cd.CFG_HW_DECODE = True
    cd._HW_UNAVAILABLE.discard("hevc_drm"); cd._HW_FROZEN.clear()
    fresh = lambda: cd._snap_last_access.__setitem__(cid, time.monotonic())
    stale = lambda: cd._snap_last_access.__setitem__(cid, time.monotonic() - 100)
    green = [jpeg(b"g" * 40)] * 60
    try:
        with _Swap(_hw_picture_test=fake_test):
            cam = camera()
            cd.CAMERAS.clear(); cd.CAMERAS[cid] = cam; cd._SNAP.clear(); fresh()
            CAP.lines.clear()
            launches, _ = await run_snap(cid, cam, [
                lambda: FakeFfmpeg(green),
                lambda: (stale(), FakeFfmpeg([jpeg(b"s1"), jpeg(b"s22")]))[1]])
            await asyncio.sleep(0)
            check("AK4 B37: 50 equal pictures from hevc_drm: software at once",
                  len(launches) == 2 and opt(launches[0], "-hwaccel") == "drm"
                  and "-hwaccel" not in launches[1], str(launches))
            check("AK4 ... the camera stays on software until AnyCam restarts, and the log says why",
                  cd._HW_FROZEN.get(cid) == "hevc_drm"
                  and any("50 pictures in a row of exactly" in l for l in CAP.lines))
            check("AK4 ... the picture test runs once, with the hardware arguments",
                  tests == [(cid, ["-hwaccel", "drm", "-c:v", "hevc"])], str(tests))
            cd._SNAP.clear(); stale()
            launches, _ = await run_snap(cid, cam, [lambda: FakeFfmpeg([jpeg(b"s")])])
            check("AK4 ... the next start skips hevc_drm for this camera, no second test",
                  len(launches) == 1 and opt(launches[0], "-hwaccel") != "drm" and len(tests) == 1,
                  f"{len(launches)} {launches and launches[0]} {tests}")
            cd._HW_FROZEN.clear(); cd._SNAP.clear(); fresh()
            launches, _ = await run_snap(cid, cam, [
                lambda: (stale(), FakeFfmpeg([jpeg(b"x" * (i + 1)) for i in range(60)]))[1]])
            check("AK4 ... real pictures (sizes change) keep the hardware decoder",
                  len(launches) == 1 and not cd._HW_FROZEN)
    finally:
        cd.CFG_HW_DECODE, cd._HW_DECODER_CANDIDATES[:] = real_hw[0], real_hw[1]
        cd._HW_FROZEN.clear()

    # B37: the picture test's verdicts and runs
    px = lambda rgb: bytes(rgb) * 64
    v = cd._hw_test_verdict(px((0, 135, 0)) * 6)
    check("AK5 B37: an empty YUV picture reads as green", v["verdict"].startswith("green"))
    v = cd._hw_test_verdict(px((90, 80, 70)) * 6)
    check("AK5 ... six equal pictures read as frozen", v["verdict"].startswith("frozen") and v["frames"] == 6)
    v = cd._hw_test_verdict(px((90, 80, 70)) + px((95, 84, 70)))
    check("AK5 ... changing pictures read as ok", v["verdict"] == "picture ok" and v["mean_rgb"] == [92, 82, 70])
    check("AK5 ... nothing reads as no picture", cd._hw_test_verdict(b"")["verdict"] == "no picture")

    runs = []

    class P:
        def __init__(self, args):
            self.args, self.returncode = args, 0

        async def communicate(self):
            hw = "-hwaccel" in self.args
            out = px((0, 135, 0)) * 6 if hw else px((90, 80, 70)) + px((99, 88, 77))
            return out, (b"[hevc @ 0x1] Hwaccel V4L2 HEVC stateless V4; devices: /dev/media0\n"
                         b"rtsp://admin:hunter2@10.0.0.33/x: error\n")

    async def fake_exec(*a, **k):
        runs.append(a)
        return P(a)
    real_exec = cd.asyncio.create_subprocess_exec
    cd.asyncio.create_subprocess_exec = fake_exec
    try:
        rep = await cd._hw_picture_test("cam1", "rtsp://127.0.0.1:28554/x", ["-hwaccel", "drm", "-c:v", "hevc"])
    finally:
        cd.asyncio.create_subprocess_exec = real_exec
    ways = [r["way"] for r in rep["runs"]]
    check("AK6 B37: the picture test tries software and three hardware ways",
          ways == ["software", "hardware, as AnyCam runs it", "hardware, no pixel format filter",
                   "hardware, drm_prime frames and hwdownload"], str(ways))
    check("AK6 ... software ok, hardware green, in the report and the log",
          rep["runs"][0]["verdict"] == "picture ok" and rep["runs"][1]["verdict"].startswith("green")
          and cd._HW_TEST_RESULTS["cam1"] is rep and "cma" in rep)
    check("AK6 ... the drm_prime way downloads the frames before the scale",
          opt(runs[3], "-hwaccel_output_format") == "drm_prime"
          and opt(runs[3], "-vf").startswith("hwdownload,format=yuv420p,"))
    check("AK6 ... ffmpeg's lines are kept without the password",
          any("Hwaccel V4L2" in n for n in rep["runs"][1]["ffmpeg"])
          and not any("hunter2" in n for r in rep["runs"] for n in r["ffmpeg"]))
    check("AK6 ... the test is a route, and its result is in the decoder report",
          '"/api/diagnostics/hwtest/{camera_id}"' in (Path(__file__).resolve().parent.parent
                                                      / "camera_discovery.py").read_text(encoding="utf-8"))
    cd._HW_TEST_RESULTS.clear()

    # B40: the add-on log hears when live view gives up
    line = cd._live_fail_line("cam1", "card", "no video within 15 s")
    check("AK7 B40: a timeout names the camera settings to change",
          line.startswith("LIVE [cam1]: card uses still pictures: no video within 15 s")
          and "Smart Codec" in line and "I-frame interval" in line)
    check("AK7 ... other reasons carry no advice",
          "Smart Codec" not in cd._live_fail_line("cam1", "enhanced view", "connection closed\nx"))
    # 4.7.2 (B117): Enhanced View's tries behind the snapshots
    lines = {w: cd._live_fail_line("cam1", w, "no video within 15 s (the camera did not answer)")
             for w in ("enhanced view", "enhanced view again", "enhanced view stop", "enhanced view back")}
    check("AK7 B117: the log says snapshots, keeps trying, stays, or is back",
          "enhanced view shows snapshots" in lines["enhanced view"]
          and "1 minute" not in lines["enhanced view"]
          and "keeps trying" in lines["enhanced view again"]
          and "stays on snapshots" in lines["enhanced view stop"]
          and "is back on live video" in lines["enhanced view back"]
          and all(w in cd.LIVE_FAIL_WHERE for w in lines), str(lines))

    class Req:
        def __init__(self, body):
            self.body = body

        async def json(self):
            return self.body
    cd.CAMERAS.clear(); cd.CAMERAS["cam1"] = camera()
    CAP.lines.clear()
    r1 = await cd.api_live_fail(Req({"camera_id": "cam1", "where": "card", "reason": "no video within 15 s"}))
    r2 = await cd.api_live_fail(Req({"camera_id": "nope", "where": "card", "reason": "x"}))
    r3 = await cd.api_live_fail(Req({"camera_id": "cam1", "where": "elsewhere", "reason": "x"}))
    check("AK7 ... the endpoint logs a known camera and refuses anything else",
          r1.status == 200 and r2.status == 400 and r3.status == 400
          and sum("LIVE [cam1]" in l for l in CAP.lines) == 1)


async def test_373():
    print("\n[AL] 3.7.3")
    cid = "cam1"
    cd._FOCUSED_CAMERA = None; cd._FOCUS_ENGINE = None

    # B42: a card's request waits for a newer picture
    async def idle_loop(camera_id, url, camera_, native_res=False):
        await asyncio.sleep(1000)

    def req(q=""):
        return make_mocked_request("GET", f"/snapshot/{cid}{q}", match_info={"camera_id": cid})
    with _Swap(snap_loop=idle_loop, SNAP_HOLD_S=0.4):
        cd.CAMERAS.clear(); cd._SNAP.clear(); cd.CAMERAS[cid] = camera()
        st = cd._snap_state(cid)
        st.update(frame=jpeg(b"one"), frame_time=time.monotonic(), frame_count=7)
        t0 = time.monotonic()
        r = await cd.handle_snapshot(req())
        check("AL1 B42: without after, the picture at once, with its number",
              r.status == 200 and r.headers["X-Frame-Count"] == "7" and time.monotonic() - t0 < 0.2)

        async def new_picture():
            await asyncio.sleep(0.15)
            st.update(frame=jpeg(b"two"), frame_time=time.monotonic(), frame_count=8)
        t0 = time.monotonic()
        task = asyncio.create_task(new_picture())
        r = await cd.handle_snapshot(req("?after=7"))
        waited = time.monotonic() - t0
        await task
        check("AL1 ... after=7 waits for picture 8 and returns it",
              r.body == jpeg(b"two") and r.headers["X-Frame-Count"] == "8" and 0.1 < waited < 0.35,
              f"{waited:.2f}")
        t0 = time.monotonic()
        r = await cd.handle_snapshot(req("?after=8"))
        waited = time.monotonic() - t0
        check("AL1 ... no newer picture: the same one after the longest wait",
              r.headers["X-Frame-Count"] == "8" and 0.35 < waited < 0.7, f"{waited:.2f}")
        t0 = time.monotonic()
        r = await cd.handle_snapshot(req("?after=50"))
        check("AL1 ... a count that went down (a new loop) answers at once",
              time.monotonic() - t0 < 0.2 and r.headers["X-Frame-Count"] == "8")
        r = await cd.handle_snapshot(req("?after=-1"))
        check("AL1 ... after=-1 (a redrawn card) answers at once", r.status == 200)
        cd._FOCUSED_CAMERA = cid
        try:
            t0 = time.monotonic()
            r = await cd.handle_snapshot(req("?after=8"))
            check("AL1 ... the same for the camera in Enhanced View",
                  r.headers["X-Frame-Count"] == "8" and time.monotonic() - t0 > 0.35)
        finally:
            cd._FOCUSED_CAMERA = None
        st["task"] and st["task"].cancel()

    # B43: the version in the start-up line
    src = (Path(__file__).resolve().parent.parent / "camera_discovery.py").read_text(encoding="utf-8")
    check("AL2 B43: the start-up line names the AnyCam version",
          'log.info(f"AnyCam {CURRENT_VERSION} on :{PORT}' in src)

    # B44: each decoded picture once
    cam = camera(stream_codec="h264", stream_width=1920)
    cd.CAMERAS.clear(); cd.CAMERAS[cid] = cam; cd._SNAP.clear()
    cd._snap_last_access[cid] = time.monotonic() - 100
    launches, _ = await run_snap(cid, cam, [lambda: FakeFfmpeg([jpeg(b"a")])])
    a = launches[0]
    check("AL3 B44: ffmpeg sends each decoded picture once (-fps_mode passthrough)",
          opt(a, "-fps_mode") == "passthrough" and a.index("-fps_mode") > a.index("-i")
          and a[-1] == "pipe:1", str(a))

    # B45: the retry line
    check("AL4 B45: the retry has its own log line",
          cd._live_fail_line(cid, "enhanced view retry", "no video within 15 s over MSE")
          == "LIVE [cam1]: enhanced view tries WebRTC, video only: no video within 15 s over MSE")

    class Req:
        async def json(self):
            return {"camera_id": cid, "where": "enhanced view retry", "reason": "x"}
    check("AL4 ... and the endpoint takes it", (await cd.api_live_fail(Req())).status == 200)

    # B37: the smallest H.265 stream for the picture test
    main = "rtsp://10.0.0.33:554/Streaming/Channels/101"
    cam = camera(stream_profiles=[
        {"url": main, "stream_codec": "hevc", "stream_width": 3840},
        {"url": "rtsp://10.0.0.33:554/Streaming/Channels/103", "stream_codec": "hevc", "stream_width": 1280},
        {"url": "rtsp://10.0.0.33:554/Streaming/Channels/102", "stream_codec": "hevc", "stream_width": 704},
        {"url": "rtsp://10.0.0.33:554/Streaming/Channels/104", "stream_codec": "h264", "stream_width": 320}])
    small = cd._hw_small_stream(cam, cd.build_authenticated_url(cam))
    check("AL5 B37: the smallest other H.265 stream, with the password",
          small and small.endswith("/Streaming/Channels/102") and "admin:" in small, str(small))
    dvr_main = "rtsp://10.0.0.40:554/cam/realmonitor?channel=2&subtype=0"
    dvr = camera(stream_url=dvr_main, stream_profiles=[{"url": dvr_main, "stream_codec": "hevc"}])
    small = cd._hw_small_stream(dvr, cd.build_authenticated_url(dvr))
    check("AL5 ... a DVR channel with only its main stream: the Dahua sub-stream",
          small and small.endswith("channel=2&subtype=1"), str(small))
    check("AL5 ... no smaller stream: none",
          cd._hw_small_stream(camera(stream_profiles=[{"url": main, "stream_codec": "hevc"}]),
                              cd.build_authenticated_url(camera())) is None)

    runs = []

    class P:
        returncode = 0

        def __init__(self, args):
            self.args = args

        async def communicate(self):
            return bytes((90, 80, 70)) * 64 * 2, b""

    async def fake_exec(*a, **k):
        runs.append(a)
        return P(a)
    real_exec = cd.asyncio.create_subprocess_exec
    cd.asyncio.create_subprocess_exec = fake_exec
    try:
        rep = await cd._hw_picture_test(cid, "rtsp://127.0.0.1:28554/main",
                                        ["-hwaccel", "drm", "-c:v", "hevc"], "rtsp://127.0.0.1:28554/small")
    finally:
        cd.asyncio.create_subprocess_exec = real_exec
    check("AL5 ... the picture test runs the hardware decoder on the small stream as a fifth way",
          len(rep["runs"]) == 5 and rep["runs"][4]["way"] == "hardware, the camera's smallest stream"
          and opt(runs[4], "-i") == "rtsp://127.0.0.1:28554/small" and opt(runs[4], "-hwaccel") == "drm"
          and opt(runs[0], "-i") == "rtsp://127.0.0.1:28554/main", str([r["way"] for r in rep["runs"]]))
    cd._HW_TEST_RESULTS.clear()


async def test_374():
    print("\n[AM] 3.7.4")
    # B47: an ffmpeg copy source for the Microseven's brand only
    ms = camera(id="ms", ip="10.0.0.22", manufacturer="Hipcam/Microseven",
                stream_url="rtsp://10.0.0.22:554/11", stream_codec="h264",
                stream_profiles=[{"url": "rtsp://10.0.0.22:554/11", "stream_codec": "h264"}])
    hik = camera(manufacturer="Hikvision")
    src, codec, reason = cd._go2rtc_relay_url(ms, ms["stream_url"], "h264")
    # 3.8.1 (C26): the Microseven's brand is rate-limited, so its copy runs
    # behind the connection gate; the copy itself (video and audio) is unchanged.
    check("AM1 B47: the Microseven's go2rtc source is an ffmpeg copy, video and audio",
          src == "ffmpeg:" + cd.build_authenticated_url(ms) + "#video=copy#audio=copy"
          and reason == "ok", str(src))
    check("AM1 ... the password stays encoded, so its '#' cannot cut the source short",
          src.count("#") == 2 and "%23" in src)
    src_h, _, _ = cd._go2rtc_relay_url(hik, hik["stream_url"], "hevc")
    check("AM1 ... every other camera keeps its direct source (#backchannel=0)",
          src_h == cd.build_authenticated_url(hik) + "#backchannel=0", str(src_h))
    check("AM1 ... a camera's own live_ffmpeg_copy wins over its brand",
          cd._go2rtc_ffmpeg_copy(dict(ms, live_ffmpeg_copy=False)) is False
          and cd._go2rtc_ffmpeg_copy(dict(hik, live_ffmpeg_copy=True)) is True)
    registered = []

    async def fake_register(name, src_, camera_id):
        registered.append((name, src_))
        return True
    with _Swap(_go2rtc_register=fake_register):
        real_ready = cd._GO2RTC_READY
        cd._GO2RTC_READY = True
        try:
            cd.CAMERAS.clear(); cd.CAMERAS["ms"] = ms
            cd._RELAY_FAILS.clear()
            relay = await cd._go2rtc_relay("ms", cd.build_authenticated_url(ms))
        finally:
            cd._GO2RTC_READY = real_ready
    check("AM1 ... the classic view's relay reads the same ffmpeg copy stream",
          registered and registered[0][1] == src
          and registered[0][0] == cd._go2rtc_shared_name("ms", src)
          and relay.endswith("/" + registered[0][0]), str(registered))
    conf = json.loads(cd._go2rtc_config())
    check("AM1 ... go2rtc loads ffmpeg and exec (B49), and still no echo or expr",
          {"ffmpeg", "exec"} <= set(conf["app"]["modules"]) and conf["ffmpeg"] == {"bin": cd.GO2RTC_FFMPEG_BIN}
          and not {"echo", "expr"} & set(conf["app"]["modules"]))

    # B37 option A: hevc_drm is never picked automatically
    real_exists = cd.os.path.exists
    real_create = cd.asyncio.create_subprocess_exec

    class P:
        returncode = 0

        async def communicate(self):
            return b" drm\n v4l2m2m\n", b""

    async def fake_exec(*a, **k):
        return P()
    try:
        cd.os.path.exists = lambda p: p in ("/dev/video19", "/dev/media0") or real_exists(p)
        cd.asyncio.create_subprocess_exec = fake_exec
        cd._HW_UNAVAILABLE.clear(); CAP.lines.clear()
        with _Swap(_hw_device_report=lambda: {"devices": [], "blocked": [], "notes": []},
                   CFG_HW_DECODE=True,
                   _HW_DECODER_CANDIDATES=[("hevc_drm", "hevc", ["-hwaccel", "drm", "-c:v", "hevc"])]):
            cd._HW_REPORT.clear()
            await cd._probe_hw_decoders()
    finally:
        cd.os.path.exists = real_exists
        cd.asyncio.create_subprocess_exec = real_create
    check("AM2 B37: hevc_drm is not used, even with its devices open, and the log says why",
          "hevc_drm" in cd._HW_UNAVAILABLE
          and any("hevc_drm: not used" in l and "B37" in l for l in CAP.lines), str(CAP.lines[-3:]))
    check("AM2 ... the picture test can still run it by hand",
          any(lbl == "hevc_drm" for lbl, _c, _a in cd._HW_DECODER_CANDIDATES))
    cd._HW_UNAVAILABLE.clear(); cd._HW_REPORT.clear()

    # B6 + B32: a stuck camera
    answers = []

    async def fake_answers(camera_):
        return answers.pop(0) if answers else False
    cd.CAMERAS.clear(); cd.CAMERAS["ms"] = ms; cd.CAMERAS[hik["id"]] = hik
    cd._RTSP_STUCK.clear(); cd._RTSP_SIGNS_SEEN.clear()
    with _Swap(_rtsp_answers=fake_answers, RTSP_STUCK_RECHECK_S=0.05):
        cd._rtsp_stuck_sign("ms", "webrtc/offer: streams: read tcp 10.0.0.5:1->10.0.0.22:554: "
                                  "read: connection reset by peer")
        check("AM3 B6/B32: one dropped connection is not yet stuck", not cd._rtsp_stuck("ms"))
        cd._rtsp_stuck_sign("ms", "no video within 15 s")
        check("AM3 ... a failure without a dropped connection does not count", not cd._rtsp_stuck("ms"))
        CAP.lines.clear()
        cd._rtsp_stuck_sign("ms", "streams: read: connection reset by peer")
        check("AM3 ... the second within 2 minutes: stuck, and the log says to power-cycle it",
              cd._rtsp_stuck("ms") and any("cut the camera's power" in l for l in CAP.lines))
        real_ready = cd._GO2RTC_READY
        cd._GO2RTC_READY = True
        try:
            r = await cd.api_go2rtc_card(make_mocked_request("GET", "/api/go2rtc/card/ms",
                                                             match_info={"camera_id": "ms"}))
            card = json.loads(r.body)
            r = await cd.api_go2rtc_focus(make_mocked_request("GET", "/api/go2rtc/focus/ms",
                                                              match_info={"camera_id": "ms"}))
            focus = json.loads(r.body)
        finally:
            cd._GO2RTC_READY = real_ready
        check("AM3 ... the card gets no live stream, tries again later, and says why",
              card["ok"] is False and card["retry"] is True and "power-cycle" in card["reason"], str(card))
        check("AM3 ... Enhanced View goes to snapshots at once", focus["ok"] is False, str(focus))
        check("AM3 ... the camera list carries the flag for the card's badge",
              cd._safe_cam(ms)["rtsp_stuck"] is True and cd._safe_cam(hik)["rtsp_stuck"] is False
              and "Power-cycle camera" in cd._JS and "cam.rtsp_stuck" in cd._JS)
        http_calls = []

        async def fake_http(c, cam_):
            http_calls.append(c)
        launches = []

        async def no_exec(*a, **k):
            launches.append(a)
            raise OSError("no ffmpeg in this test")
        cd.asyncio.create_subprocess_exec, real_create = no_exec, cd.asyncio.create_subprocess_exec
        try:
            with _Swap(http_snap_loop=fake_http):
                ms_http = dict(ms, http_snap_url="http://10.0.0.22/tmpfs/snap.jpg", rtsp_probe_ok=True)
                cd.CAMERAS["ms"] = ms_http
                cd._SNAP.clear(); cd._HW_PROBED.set()
                await asyncio.wait_for(cd.snap_loop("ms", cd.build_authenticated_url(ms_http),
                                                    ms_http), timeout=5)
        finally:
            cd.asyncio.create_subprocess_exec = real_create
        check("AM3 ... the picture loop uses HTTP snapshots, with no ffmpeg",
              http_calls == ["ms"] and launches == [], str(launches))
        answers[:] = [False, True]
        for _ in range(60):
            await asyncio.sleep(0.02)
            if not cd._rtsp_stuck("ms"):
                break
        check("AM3 ... a quiet check that finds the camera answering ends the state",
              not cd._rtsp_stuck("ms") and any("answers again" in l for l in CAP.lines))
    cd._RTSP_STUCK.clear(); cd._RTSP_SIGNS_SEEN.clear()

    # B6: the quiet check is one request with the password, inside the cooldown
    seen = []

    def fake_validate(host, port, urls, user, pw, timeout, meta, label):
        seen.append((host, port, urls, user, pw))
        return {urls[0]: True}

    async def no_wait(ip, secs, label=""):
        seen.append(("wait", ip, secs))
    with _Swap(_validate_rtsp_urls_single_socket=fake_validate, _throttle_wait_if_needed=no_wait):
        ok = await cd._rtsp_answers(ms)
    check("AM3 ... the check: one connection with the password, after the brand's cooldown",
          ok is True and seen[0] == ("wait", "10.0.0.22", 5.0)
          and seen[1] == ("10.0.0.22", 554, ["rtsp://10.0.0.22:554/11"], "admin", TRICKY_PASS), str(seen))

    # B46: the WebRTC retry only after MSE had the stream
    check("AM4 B46: the retry needs the MSE mode", "g.mode !== 'MSE'" in cd._JS)

    # B47: go2rtc's API asks every caller for its password, local ones included
    conf = json.loads(cd._go2rtc_config())
    check("AM5 B47: go2rtc's API needs a password from local programs too",
          conf["api"]["local_auth"] is True and conf["api"]["username"] == "anycam"
          and len(conf["api"]["password"]) >= 24)
    seen_auth = []

    async def streams(request):
        seen_auth.append(request.headers.get("Authorization", ""))
        return web.Response(text="ok")
    app = web.Application()
    app.router.add_route("*", "/api/streams", streams)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 28984).start()
    try:
        cd._GO2RTC_STREAMS.clear()
        ok = await cd._go2rtc_register("anycam_test_auth", "rtsp://10.0.0.9/x#backchannel=0", "cam1")
    finally:
        await runner.cleanup()
        cd._GO2RTC_STREAMS.clear()
    want = aiohttp.BasicAuth("anycam", conf["api"]["password"]).encode()
    check("AM5 ... AnyCam's own requests carry it (stream registration)",
          ok and len(seen_auth) == 2 and all(h == want for h in seen_auth), str(seen_auth))
    src = (Path(__file__).resolve().parent.parent / "anycam_go2rtc.py").read_text(encoding="utf-8")
    check("AM5 ... and every go2rtc session in the code is the one with the password",
          src.count("aiohttp.ClientSession(") == 1 and src.count("_go2rtc_session(") >= 4)


async def test_375():
    print("\n[AN] 3.7.5-rc1.0")
    # B47 general: any camera switches to the ffmpeg copy on a description error
    class Req:
        def __init__(self, body):
            self.body = body

        async def json(self):
            return self.body
    cam = camera(id="gen", manufacturer="SomeNewBrand")
    cd.CAMERAS.clear(); cd.CAMERAS["gen"] = cam
    saved = []
    with _Swap(save_cameras=lambda: saved.append(1)):
        r0 = await cd.api_live_repair(Req({"camera_id": "gen", "reason": "no video within 15 s"}))
        CAP.lines.clear()
        r1 = await cd.api_live_repair(Req({"camera_id": "gen", "reason":
                                           "CHUNK_DEMUXER_ERROR_APPEND_FAILED: Unrecognized video codec profile"}))
        r2 = await cd.api_live_repair(Req({"camera_id": "gen", "reason": "Invalid video decoder config"}))
    check("AN1 B47: a stream description error switches any brand to the ffmpeg copy, saved",
          r1.status == 200 and json.loads(r1.body)["switched"] is True and cam["live_ffmpeg_copy"] is True
          and saved == [1] and any("ffmpeg copy" in l for l in CAP.lines))
    check("AN1 ... other reasons do not switch, and a second report changes nothing",
          r0.status == 400 and json.loads(r2.body)["switched"] is False)
    src, _, _ = cd._go2rtc_relay_url(cam, cam["stream_url"], "hevc")
    check("AN1 ... its go2rtc source is now the copy", src.startswith("ffmpeg:rtsp://"), src)
    check("AN1 ... the page reports the browser's reason and retries once",
          "this._emit('decode'" in cd._JS and "/api/live_repair" in cd._JS
          and "DESCRIPTION_ERROR_RE" in cd._JS)

    # B50: go2rtc's own failures never mark a camera stuck
    cd._RTSP_STUCK.clear(); cd._RTSP_SIGNS_SEEN.clear()
    cd.CAMERAS.clear(); cd.CAMERAS["gen"] = cam
    cd._RELAY_FAILS["gen"] = 3
    cd._rtsp_stuck_mark("gen", "3 consecutive 0-frame failures in enhanced view")
    check("AN2 B50: failures through go2rtc do not mark the camera stuck", not cd._rtsp_stuck("gen"))
    cd._RELAY_FAILS.clear()
    for _ in range(3):
        cd._rtsp_stuck_sign("gen", "streams: unsupported scheme: exec:ffmpeg ... connection reset by peer")
    check("AN2 ... nor do live view failures that name go2rtc's own fault", not cd._rtsp_stuck("gen"))
    cd._RTSP_STUCK.clear(); cd._RTSP_SIGNS_SEEN.clear()

    # B51: the sub-stream, found generally
    p = lambda u, w, c="h264": {"url": u, "stream_width": w, "stream_codec": c}
    a = camera(stream_url="rtsp://10.0.0.5:554/a", stream_width=3840,
               stream_profiles=[p("rtsp://10.0.0.5:554/a", 3840), p("rtsp://10.0.0.5:554/b", 1920),
                                p("rtsp://10.0.0.5:554/c", 640), p("http://10.0.0.5/m.jpg", 320, "mjpeg")])
    check("AN3 B51: the largest of the camera's own smaller streams",
          cd._derived_sub_stream(a) == "rtsp://10.0.0.5:554/b")
    dvr = camera(stream_url="rtsp://10.0.0.6:554/cam/realmonitor?channel=7&subtype=0", stream_profiles=[])
    check("AN3 ... a DVR channel: its subtype=1 stream",
          cd._derived_sub_stream(dvr) == "rtsp://10.0.0.6:554/cam/realmonitor?channel=7&subtype=1")
    rl = camera(manufacturer="Reolink", name="Reolink", stream_url="rtsp://10.0.0.7:554/h264Preview_01_main",
                stream_profiles=[])
    hik = camera(manufacturer="Hikvision", name="Hikvision", stream_profiles=[])
    check("AN3 ... otherwise the brand table's main/sub pair (Reolink, Hikvision)",
          cd._derived_sub_stream(rl) == "rtsp://10.0.0.7:554/h264Preview_01_sub"
          and cd._derived_sub_stream(hik) == "rtsp://10.0.0.33:554/Streaming/Channels/102",
          f"{cd._derived_sub_stream(rl)} {cd._derived_sub_stream(hik)}")
    gv = camera(manufacturer="GeoVision", name="GeoVision", stream_url="rtsp://10.0.0.8:554/CH001.sdp",
                stream_profiles=[])
    check("AN3 ... no switch when the table's second path is not a sub-stream (another channel)",
          cd._derived_sub_stream(gv) is None, str(cd._derived_sub_stream(gv)))
    check("AN3 4.6.0 (C21): the camera list no longer carries the Quality Switch flag",
          "quality_switch" not in cd._safe_cam(a))

    check("AN4 4.6.0 (C21): the classic view's Quality Switch is gone",
          not hasattr(cd, "_classic_lagging") and not hasattr(cd, "api_quality_switch")
          and "quality_switch" not in repo_source() and "X-Quality-Switch" not in cd._JS
          and "setQualitySwitch" not in cd._JS and "_startFocusPoll" not in cd._JS)
    cd._SNAP.clear(); cd.CAMERAS.clear()


async def test_375_rc2():
    print("\n[AO] 3.7.5-rc2.0")
    # ONVIF never goes to an RTSP port
    check("AO1 B53: with no saved ONVIF address, ONVIF goes to port 80, never the RTSP port",
          cd._onvif_media_url("10.0.0.22", 554, "") == "http://10.0.0.22:80/onvif/media"
          and cd._onvif_media_url("10.0.0.22", 8080, "") == "http://10.0.0.22:8080/onvif/media"
          and cd._onvif_media_url("10.0.0.22", 554, "http://10.0.0.22:8080/onvif/device_service")
          == "http://10.0.0.22:8080/onvif/media")

    # known cameras are not probed; a removed one comes back from its kept details
    saved_ok = camera(id="ok", ip="10.0.0.50", user_saved=True, status="ready")
    saved_nocreds = camera(id="nc", ip="10.0.0.51", user_saved=True, credentials=None, status="needs_credentials")
    saved = {"ok": saved_ok, "nc": saved_nocreds}
    check("AO2 B53: a saved camera with a working stream is known; one still needing a password is not",
          cd._scan_known_camera("10.0.0.50", saved) is saved_ok
          and cd._scan_known_camera("10.0.0.51", saved) is None
          and cd._scan_known_camera("10.0.0.99", saved) is None)

    cd.CAMERAS.clear(); cd.REMOVED_CAMERAS.clear()
    gone = camera(id="10.0.0.60_onvif_Main", ip="10.0.0.60", user_saved=True, status="ready",
                  name="Porch", live_ffmpeg_copy=True, classic_smooth=True,
                  stream_profiles=[{"url": "rtsp://admin:x@10.0.0.60:554/11", "stream_codec": "h264"}])
    cd.CAMERAS[gone["id"]] = gone
    with _Swap(save_cameras=lambda: None):
        r = await cd.api_delete_camera(make_mocked_request(
            "DELETE", f"/api/cameras/{gone['id']}", match_info={"camera_id": gone["id"]}))
    kept = cd.REMOVED_CAMERAS.get(gone["id"]) or {}
    check("AO3 B53: removing a card keeps its details, without the password, for the next scan",
          r.status == 200 and gone["id"] not in cd.CAMERAS and kept.get("name") == "Porch"
          and kept.get("credentials") is None and kept.get("user_saved") is False
          and kept.get("status") == "needs_credentials" and "admin:" not in json.dumps(kept)
          and "live_ffmpeg_copy" not in kept and cd.REMOVED_FILE.exists())
    published = []
    real_pub = cd.PENDING_CAMERAS
    with _Swap(_publish_scan_card=lambda c: published.append(c)):
        back = cd._scan_restore_removed("10.0.0.60", {})
    check("AO3 ... a scan that finds the address gives the card back, unprobed",
          len(back) == 1 and published and published[0]["id"] == gone["id"]
          and published[0]["status"] == "needs_credentials")
    with _Swap(_publish_scan_card=lambda c: published.append(c)):
        none = cd._scan_restore_removed("10.0.0.60", {"x": camera(id="x", ip="10.0.0.60")})
    check("AO3 ... once the camera is set up again, the kept copy is dropped",
          none == [] and gone["id"] not in cd.REMOVED_CAMERAS)
    cd.REMOVED_CAMERAS.clear()

    # the scan's host loop skips a known camera without probing it
    src = (Path(__file__).resolve().parent.parent / "anycam_scan.py").read_text(encoding="utf-8")
    check("AO4 B53: every scan pass checks for known and removed cameras before probing",
          src.count("_scan_known_camera(ip, saved)") >= 2 and src.count("_scan_restore_removed(ip, saved") >= 3
          and src.count("_scan_restore_removed(ip, saved, _open_port_set(host))") == 2)
    check("AO4 ... the start-up check waits out the brand cooldown before its RTSP request",
          'f"verify {cam.get(\'name\', ip)}")' in src)

    # B53 through the real scan: a known camera and a removed one are not probed
    probed = []

    def nmap(ips):
        return [{"ip": ip, "hostname": ip, "mac_addr": "", "mac_vendor": "",
                 "open_ports": [{"port": port, "service": svc, "product": ""}]}
                for ip, port, svc in (("10.0.0.22", 554, "rtsp"), ("10.0.0.33", 554, "rtsp"),
                                      ("10.0.0.50", 80, "http"))]

    async def probe(ip, port, hostname, initial, prev, verdict, reason, loop, host_meta=None):
        probed.append((ip, port))
        return None
    world = _Swap(
        get_local_subnet=lambda: "10.0.0.0/26", get_default_gateway=lambda: "10.0.0.1",
        discover_live_hosts=lambda subnet: {"10.0.0.22", "10.0.0.33", "10.0.0.50"},
        onvif_discover=lambda timeout: [{"ip": "10.0.0.33", "name": "IPCAM", "onvif_scopes": "",
                                         "xaddrs": "http://10.0.0.33:8080/onvif/device_service"}],
        ssdp_discover=lambda timeout: [], mdns_discover=lambda timeout: [],
        broad_nmap_scan=lambda ips: [], focused_nmap_scan=nmap, _probe_host_port=probe,
        find_rtsp_path=lambda *a, **k: probed.append(("find", a[0])),
        probe_http_identity=lambda *a, **k: {}, _rtsp_options_fingerprint=lambda *a, **k: {},
        save_cameras=lambda: None, save_removed=lambda: None)
    keep = (dict(cd.CAMERAS), set(cd.BLACKLIST), cd.SCAN_OPTIONS.get("broad_sweep"))
    cd.CAMERAS.clear(); cd.BLACKLIST.clear(); cd.REMOVED_CAMERAS.clear()
    cd.CAMERAS["ms"] = camera(id="ms", ip="10.0.0.22", user_saved=True, status="ready",
                              stream_url="rtsp://10.0.0.22:554/11")
    cd.REMOVED_CAMERAS["10.0.0.33_onvif_Main"] = dict(
        camera(id="10.0.0.33_onvif_Main", ip="10.0.0.33", name="Back yard"),
        credentials=None, user_saved=False, status="needs_credentials", remembered=True)
    cd.SCAN_OPTIONS["broad_sweep"] = False
    try:
        with world:
            await cd.run_scan()
        check("AO6 B53, real scan: the known camera and the removed one are not probed; others are",
              probed == [("10.0.0.50", 80)], str(probed))
        check("AO6 ... the saved card stays and the removed card comes back from its kept details",
              "ms" in cd.CAMERAS and cd.CAMERAS.get("10.0.0.33_onvif_Main", {}).get("name") == "Back yard"
              and cd.CAMERAS["10.0.0.33_onvif_Main"]["status"] == "needs_credentials", str(sorted(cd.CAMERAS)))
    finally:
        cd.CAMERAS.clear(); cd.CAMERAS.update(keep[0])
        cd.BLACKLIST.clear(); cd.BLACKLIST.update(keep[1])
        cd.SCAN_OPTIONS["broad_sweep"] = keep[2]
        cd.REMOVED_CAMERAS.clear()


# ── F. supervisor with a real subprocess ─────────────────────────────────────
FAKE_BIN =Path(__file__).resolve().parent / "fake_go2rtc.py"
FAKE_BIN.write_text(textwrap.dedent('''
    import json, os, sys, threading, time
    from http.server import BaseHTTPRequestHandler, HTTPServer
    assert sys.argv[1] == "-config", sys.argv
    conf = json.loads(sys.argv[2])
    with open(os.environ["FAKE_RECORD"], "a") as f:
        f.write(sys.argv[2] + "\\n")
    host, port = conf["api"]["listen"].rsplit(":", 1)
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
        def log_message(self, *a):
            pass
    srv = HTTPServer((host, int(port)), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("\\x1b[33mWRN\\x1b[0m [rtsp] dial rtsp://admin:hunter2@10.0.0.33:554/ch1 refused", flush=True)
    time.sleep(float(os.environ.get("FAKE_LIFETIME", "1.5")))
    srv.shutdown()
    sys.exit(3)
'''))


# ── AP. 3.8.0-rc1.0 (B54) the RTSP walk ───────────────────────────────────────
import socket as _socket
import threading as _threading


class _FakeRTSP:
    """A tiny RTSP server over a real socket, driven by a rule per path.

    rules[path] is one of:
      "ok"        OPTIONS 200, DESCRIBE 200 with an SDP video track, SETUP 200.
      "401"       a 401 with a Digest challenge; "200" after a correct login.
      "401wrong"  a 401, and a 401 again after any login (wrong password).
      "401nochal" a 401 with no WWW-Authenticate header.
      "404"       a 404.
    "close" after a rule name makes the server send Connection: close with it.
    realm and the accepted password are server-wide.
    """

    def __init__(self, rules, password="good", realm="AnyCamTest"):
        self.rules = rules
        self.password = password
        self.realm = realm
        self.srv = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        self.srv.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        self.describe_paths = []          # paths that reached DESCRIBE
        self._stop = False
        self.t = _threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def _rule(self, path):
        r = self.rules.get(path, self.rules.get(path.split("?")[0], "404"))
        close = r.endswith(" close")
        return (r[:-6] if close else r), close

    def _run(self):
        while not self._stop:
            try:
                self.srv.settimeout(0.5)
                conn, _ = self.srv.accept()
            except (OSError, _socket.timeout):
                continue
            _threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        conn.settimeout(2.0)
        buf = b""
        rst_armed = False
        while not self._stop:
            try:
                chunk = conn.recv(4096)
            except (OSError, _socket.timeout):
                break
            if not chunk:
                break
            buf += chunk
            while b"\r\n\r\n" in buf:
                head, buf = buf.split(b"\r\n\r\n", 1)
                text = head.decode("utf-8", errors="replace")
                line0 = text.split("\r\n")[0]
                parts = line0.split()
                if len(parts) < 2:
                    return
                method, uri = parts[0], parts[1]
                # "ok_die": after the first SETUP, reset the connection on the
                # NEXT request the client sends (deterministic — the client has
                # already received the SETUP 200, so the stream is "found").
                if rst_armed:
                    try:
                        conn.setsockopt(_socket.SOL_SOCKET, _socket.SO_LINGER,
                                        __import__("struct").pack("ii", 1, 0))
                    except OSError:
                        pass
                    conn.close()
                    return
                path = uri.split("://", 1)[-1]
                path = path[path.find("/"):] if "/" in path else "/"
                cseq = "1"
                for ln in text.split("\r\n"):
                    if ln.lower().startswith("cseq:"):
                        cseq = ln.split(":", 1)[1].strip()
                has_auth = any(ln.lower().startswith("authorization:")
                               and self.password in ("",) or
                               (ln.lower().startswith("authorization:") and self._auth_ok(ln))
                               for ln in text.split("\r\n"))
                rule, close = self._rule(path)
                if rule == "ok_die" and method == "SETUP":
                    rst_armed = True
                resp = self._reply(method, path, cseq, rule, has_auth, close, uri)
                try:
                    conn.sendall(resp)
                except OSError:
                    return
                if close:
                    conn.close()
                    return

    def _auth_ok(self, header):
        # The test's passwords are distinctive, so a substring check suffices.
        return ('response="' in header) and (self.password != "__never__")

    def _reply(self, method, path, cseq, rule, has_auth, close, uri):
        hdr = f"CSeq: {cseq}\r\n"
        if close:
            hdr += "Connection: close\r\n"
        if method == "DESCRIBE":
            self.describe_paths.append(path)
        if method == "OPTIONS":
            return (f"RTSP/1.0 200 OK\r\n{hdr}Public: OPTIONS, DESCRIBE, SETUP, "
                    f"TEARDOWN\r\n\r\n").encode()
        if rule == "401authnochal":
            # a challenge on the first 401, none once a login is sent (final)
            if has_auth:
                return f"RTSP/1.0 401 Unauthorized\r\n{hdr}\r\n".encode()
            chal = f'Digest realm="{self.realm}", nonce="{os.urandom(8).hex()}"'
            return (f"RTSP/1.0 401 Unauthorized\r\n{hdr}"
                    f"WWW-Authenticate: {chal}\r\n\r\n").encode()
        if rule in ("401", "401wrong", "401nochal") and not (has_auth and rule == "401"):
            if rule == "401nochal":
                return f"RTSP/1.0 401 Unauthorized\r\n{hdr}\r\n".encode()
            chal = (f'Digest realm="{self.realm}", '
                    f'nonce="{os.urandom(8).hex()}"')
            return (f"RTSP/1.0 401 Unauthorized\r\n{hdr}"
                    f"WWW-Authenticate: {chal}\r\n\r\n").encode()
        if rule == "404":
            return f"RTSP/1.0 404 Not Found\r\n{hdr}\r\n".encode()
        # "ok", or "401" with a correct login
        if method == "DESCRIBE":
            sdp = ("v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=t\r\n"
                   "m=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\n"
                   f"a=control:{uri}\r\n")
            return (f"RTSP/1.0 200 OK\r\n{hdr}Content-Type: application/sdp\r\n"
                    f"Content-Length: {len(sdp)}\r\n\r\n{sdp}").encode()
        if method == "SETUP":
            return (f"RTSP/1.0 200 OK\r\n{hdr}Session: 12345678\r\n"
                    f"Transport: RTP/AVP/TCP;interleaved=0-1\r\n\r\n").encode()
        return f"RTSP/1.0 200 OK\r\n{hdr}\r\n".encode()

    def stop(self):
        self._stop = True
        try:
            self.srv.close()
        except OSError:
            pass


async def test_b54_walk():
    print("\n[AP] 3.8.0-rc1.0 (B54) the RTSP walk")
    loop = asyncio.get_running_loop()

    def walk(srv, **kw):
        meta = kw.pop("host_meta", {})
        return cd.find_rtsp_path("127.0.0.1", srv.port, kw.pop("user", ""),
                                 kw.pop("pw", ""), meta, **kw), meta

    # AP1 scan: the first 401 stops the walk; the password-needed flag is set
    srv = _FakeRTSP({"/stream": "404", "/stream1": "401"})
    try:
        res = await loop.run_in_executor(None, lambda: walk(srv, scan=True)); url, meta = res
    finally:
        srv.stop()
    check("AP1 scan: the first 401 stops the walk; a password is needed",
          url is None and meta.get("rtsp_needs_password") is True
          and srv.describe_paths == ["/stream", "/stream1"], str(srv.describe_paths))

    # AP2 scan: a no-login stream is found; the walk does not stop at a later 401
    srv = _FakeRTSP({"/stream": "ok"})
    try:
        res = await loop.run_in_executor(None, lambda: walk(srv, scan=True)); url, meta = res
    finally:
        srv.stop()
    check("AP2 scan: a stream that plays without a login gives a ready URL",
          url == f"rtsp://127.0.0.1:{srv.port}/stream", str(url))

    # AP3 login: the right password; want_streams=2 keeps walking to the second
    srv = _FakeRTSP({"/stream1": "401", "/stream2": "401"}, password="good")
    try:
        res = await loop.run_in_executor(
            None, lambda: walk(srv, user="admin", pw="good", want_streams=2)); url, meta = res
    finally:
        srv.stop()
    check("AP3 login: two streams asked for, two found; the first is primary, both recorded",
          url == f"rtsp://127.0.0.1:{srv.port}/stream1"
          and meta.get("walk_found") == [f"rtsp://127.0.0.1:{srv.port}/stream1",
                                           f"rtsp://127.0.0.1:{srv.port}/stream2"], str(meta.get("walk_found")))

    # AP4 login: a rejected login stops the walk at once (login_rejected)
    srv = _FakeRTSP({"/stream": "401wrong", "/stream1": "401wrong"})
    try:
        res = await loop.run_in_executor(
            None, lambda: walk(srv, user="admin", pw="wrong", want_streams=2)); url, meta = res
    finally:
        srv.stop()
    check("AP4 login: a rejected login stops the walk (never reaches the next path)",
          url is None and meta.get("login_rejected") is True
          and "/stream1" not in srv.describe_paths, str(srv.describe_paths))

    # AP5 login: an authed 401 with no challenge is final (the walk stops)
    srv = _FakeRTSP({"/stream": "401authnochal", "/stream1": "ok"})
    try:
        res = await loop.run_in_executor(
            None, lambda: walk(srv, user="admin", pw="good")); url, meta = res
    finally:
        srv.stop()
    check("AP5 login: a 401 with no challenge after the login is final; the walk stops",
          url is None and meta.get("login_rejected") is True
          and "/stream1" not in srv.describe_paths, str(srv.describe_paths))

    # AP6 Connection: close — the walk reopens one connection and goes on
    srv = _FakeRTSP({"/stream": "404 close", "/stream1": "ok"})
    try:
        res = await loop.run_in_executor(None, lambda: walk(srv, scan=True)); url, meta = res
    finally:
        srv.stop()
    check("AP6 the camera closes the connection: the walk reopens and finds the next stream",
          url == f"rtsp://127.0.0.1:{srv.port}/stream1", str(url))

    # AP7 the walker's request builder: User-Agent, Connection: close, stop_at_401
    src = (Path(__file__).resolve().parent.parent / "anycam_probe.py").read_text(encoding="utf-8")
    check("AP7 every request carries a User-Agent; Connection: close and the scan 401-stop are coded",
          'User-Agent: " + user_agent' in src and 'connection:\s*close' in src
          and 'stop_at_401' in src)

    # AP8 REGRESSION (3.8.0-rc1.1): the first stream works, then the camera drops
    # the connection while want_streams=2 is still looking for a second. The walk
    # must return the stream it already found, not None. This broke every login
    # on cameras that reset after the first stream (Hikvision, Lorex, Microseven).
    srv = _FakeRTSP({"/stream": "ok_die", "/stream1": "ok"})
    try:
        res = await loop.run_in_executor(
            None, lambda: walk(srv, user="admin", pw="good", want_streams=2)); url, meta = res
    finally:
        srv.stop()
    check("AP8 a camera that drops the connection after the first stream still logs in "
          "(the found stream is kept, not discarded)",
          url == f"rtsp://127.0.0.1:{srv.port}/stream", str(url))



async def test_supervisor():
    print("\n[F] supervisor (real subprocess)")
    record = SCRATCH / "fake_go2rtc_record.txt"
    record.write_text("")
    os.environ["FAKE_RECORD"] = str(record)
    os.environ["FAKE_LIFETIME"] = "1.5"
    real_exec = asyncio.create_subprocess_exec
    launches = []

    async def fake_exec(program, *args, **kw):
        if program == str(cd.GO2RTC_BIN):
            launches.append(args)
            return await real_exec(sys.executable, str(FAKE_BIN), *args, **kw)
        return await real_exec(program, *args, **kw)

    cd.GO2RTC_BIN = FAKE_BIN
    cd._GO2RTC_READY = False   # test D left it True
    asyncio.create_subprocess_exec = fake_exec
    CAP.lines.clear()
    cd._GO2RTC_STREAMS["stale"] = "x"
    task = asyncio.create_task(cd._go2rtc_supervisor())
    try:
        t0 = time.monotonic()
        while not cd._GO2RTC_READY and time.monotonic() - t0 < 10:
            await asyncio.sleep(0.05)
        check("go2rtc reported ready", cd._GO2RTC_READY)
        check("stale streams cleared on (re)start", "stale" not in cd._GO2RTC_STREAMS)
        check("launched with inline config (-config {json})",
              launches and launches[0][0] == "-config" and launches[0][1].startswith("{"))
        while cd._GO2RTC_READY and time.monotonic() - t0 < 10:
            await asyncio.sleep(0.05)
        check("exit detected -> not ready", not cd._GO2RTC_READY)
        while len(launches) < 2 and time.monotonic() - t0 < 12:
            await asyncio.sleep(0.05)
        check("restarted after exit (backoff)", len(launches) >= 2, f"launches={len(launches)}")
        logged = "\n".join(CAP.lines)
        check("go2rtc output forwarded to the addon log", "[rtsp] dial rtsp://" in logged)
        check("camera password stripped from forwarded log", "hunter2" not in logged)
        check("ANSI colour codes stripped", "\x1b" not in logged)
        check("exit logged with return code", "rc=3" in logged)
        while not cd._GO2RTC_READY and time.monotonic() - t0 < 14:
            await asyncio.sleep(0.05)
        proc = cd._GO2RTC_PROC
    finally:
        os.environ["FAKE_LIFETIME"] = "1.5"
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        asyncio.create_subprocess_exec = real_exec
    check("cancel stops the supervisor", task.done())
    check("cancel terminates the running go2rtc", proc is None or proc.returncode is not None,
          f"rc={getattr(proc, 'returncode', None)}")
    check("state cleared after stop", not cd._GO2RTC_READY and cd._GO2RTC_PROC is None)


def _go_quote_split(s):
    """go2rtc 1.9.14 pkg/shell QuoteSplit, as exec sources are split into arguments."""
    out = []
    while s:
        c = s[0]
        if c in "\t\n\r ":
            s = s[1:]
        elif c in "\"'":
            i = s[1:].find(c)
            if i > 0:
                out.append(s[1:i + 1]); s = s[i + 2:]
            else:
                return None
        else:
            idx = [s.find(w) for w in "\t\n\r " if s.find(w) > 0]
            if idx:
                out.append(s[:min(idx)]); s = s[min(idx):]
            else:
                out.append(s); s = ""
    return out


class FakeGo2rtcPreload(FakeGo2rtc):
    """FakeGo2rtc plus /api/preload and the all-streams list, as go2rtc 1.9.14 answers them."""

    def __init__(self):
        super().__init__()
        self.preload_calls = []          # (method, stream name)
        self.stream_bytes = {}           # stream name -> bytes_recv of its producer

    async def preload(self, request):
        name = parse_qs(request.rel_url.raw_query_string).get("src", [""])[0]
        self.preload_calls.append((request.method, name))
        # internal/streams/api.go: the preload is applied, then saving it fails.
        return web.Response(status=500, text="config file disabled")

    async def streams(self, request):
        if request.method == "GET" and "src" not in request.rel_url.query:
            return web.json_response({n: {"producers": [{"bytes_recv": b}], "consumers": []}
                                      for n, b in self.stream_bytes.items()})
        return await super().streams(request)

    async def start(self):
        app = web.Application()
        app.router.add_get("/api", self.api)
        app.router.add_route("*", "/api/streams", self.streams)
        app.router.add_route("*", "/api/preload", self.preload)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", 28984).start()


async def test_381():
    print("\n[AQ] 3.8.1 pre-warm (C26) and the card after Enhanced View (B61)")
    import inspect
    gate = sys.modules["anycam_gate"]
    check("AQ0 the gate's records are in the test's scratch folder", gate.GATE_DIR == SCRATCH / "gate")

    # AQ1: the record hands out turns one cooldown apart, and honours an escalation
    w1, w2, w3 = (gate.reserve("10.0.0.90", 5.0) for _ in range(3))
    check("AQ1 first open at once, then one cooldown apart, from one record",
          w1 == 0.0 and 4.9 < w2 <= 5.0 and 9.9 < w3 <= 10.0, f"{w1} {w2} {w3}")
    gate.escalate("10.0.0.91", 30.0, 300.0)
    e1, e2 = gate.reserve("10.0.0.91", 5.0), gate.reserve("10.0.0.91", 5.0)
    check("AQ1 an escalation (ACD) makes every opener wait 30 s, not 5",
          e1 == 0.0 and 29.9 < e2 <= 30.0, f"{e1} {e2}")
    q1, q2 = gate.reserve("10.0.0.91", 30.0, 25.0), gate.reserve("10.0.0.91", 30.0, 25.0)
    check("AQ1 a turn further away than go2rtc waits (25 s) is not taken, not squeezed in",
          gate.MAX_WAIT_S <= 25 and q1 is None and q2 is None
          and 59.8 < gate.reserve("10.0.0.91", 30.0) <= 60.0, f"{q1} {q2}")
    # 3.8.2 (B65): the gate runs as go2rtc's ffmpeg program
    execs, sleeps = [], []
    real_exec, real_sleep, real_cd_of = gate.os.execvp, gate.time.sleep, gate.cooldown_of
    gate.os.execvp = lambda f, a: execs.append((f, list(a)))
    gate.time.sleep = lambda s: sleeps.append(s)
    args92 = ["-hide_banner", "-v", "error", "-i", "rtsp://u:p%40@10.0.0.92:554/11", "-c:v", "copy",
              "-c:a", "copy", "-f", "rtsp", "rtsp://127.0.0.1:28554/abc"]
    try:
        gate.set_cooldown("10.0.0.92", 5.0)
        gate.gate_main(args92)
        gate.gate_main(args92)
        gate.gate_main(["-i", "rtsp://10.0.0.93:554/11", "-f", "null", "-"])   # no cooldown on record
        gate.gate_main(["-version"])                                            # go2rtc's version check

        def broken(ip):
            raise OSError("record unreadable")
        gate.cooldown_of = broken
        gate.gate_main(args92)
    finally:
        gate.os.execvp, gate.time.sleep, gate.cooldown_of = real_exec, real_sleep, real_cd_of
    ff = gate.real_ffmpeg()
    check("AQ1 B65 as go2rtc's ffmpeg: a recorded camera waits its turn, then ffmpeg runs with the same arguments",
          execs[:2] == [(ff, [ff] + args92)] * 2 and len(sleeps) == 1 and 4.9 < sleeps[0] <= 5.0,
          f"{execs[:2]} {sleeps}")
    check("AQ1 ... a camera with no cooldown on record, and ffmpeg -version, pass straight through",
          execs[2] == (ff, [ff, "-i", "rtsp://10.0.0.93:554/11", "-f", "null", "-"])
          and execs[3] == (ff, [ff, "-version"]) and len(sleeps) == 1)
    check("AQ1 ... the gate never stops ffmpeg from running, even when its record cannot be read",
          len(execs) == 5 and execs[4] == (ff, [ff] + args92))
    check("AQ1 ... it finds the camera's host after -i, and only for an RTSP address",
          gate.ffmpeg_input_host(args92) == "10.0.0.92"
          and gate.ffmpeg_input_host(["-i", "/dev/video0"]) == "" and gate.ffmpeg_input_host(["-i"]) == "")

    # AQ2: which cameras go through the gate, and the source go2rtc gets
    ms = camera(id="ms", ip="10.0.0.22", manufacturer="Hipcam/Microseven",
                stream_url="rtsp://10.0.0.22:554/11", stream_codec="h264",
                stream_profiles=[{"url": "rtsp://10.0.0.22:554/11", "stream_codec": "h264", "stream_width": 3840},
                                 {"url": "rtsp://10.0.0.22:554/12", "stream_codec": "h264", "stream_width": 1280}])
    vs = camera(id="vs", ip="10.0.0.23", manufacturer="Vstarcam", stream_url="rtsp://10.0.0.23:554/11",
                stream_codec="h264", stream_profiles=[{"url": "rtsp://10.0.0.23:554/11", "stream_codec": "h264"}])
    hik = camera(id="h1", ip="10.0.0.61", manufacturer="Hikvision",
                 stream_url="rtsp://10.0.0.61:554/Streaming/Channels/101",
                 stream_profiles=[{"url": "rtsp://10.0.0.61:554/Streaming/Channels/101",
                                   "stream_codec": "hevc", "stream_width": 2560},
                                  {"url": "rtsp://10.0.0.61:554/Streaming/Channels/102",
                                   "stream_codec": "h264", "stream_width": 704}])
    check("AQ2 the gate covers the brand table's rate-limited brands only",
          cd._go2rtc_gated(ms) and cd._go2rtc_gated(vs) and not cd._go2rtc_gated(hik)
          and cd._brand_throttle_seconds(vs) > 0)
    cd._GATE_COOLDOWNS.clear()
    auth = cd.build_authenticated_url(ms)
    src = cd._go2rtc_camera_src(ms, auth)
    check("AQ2 B65 a gated camera gets go2rtc's own ffmpeg copy source (no exec:, no space)",
          src == "ffmpeg:" + auth + "#video=copy#audio=copy" and " " not in src, src)
    check("AQ2 ... and its cooldown is recorded where the gate, go2rtc's ffmpeg, reads it",
          gate.cooldown_of("10.0.0.22") == 5.0)
    conf = json.loads(cd._go2rtc_config())
    bin_ = conf["ffmpeg"]["bin"]
    redirect = f"exec:{bin_} -hide_banner -v error -i {auth} -c:v copy -c:a copy -f rtsp {{output}}"
    check("AQ2 ... go2rtc's ffmpeg program is the gate, a path go2rtc's command splitter keeps whole",
          bin_ == str(Path(gate.__file__)) and (_go_quote_split(redirect[len("exec:"):]) or [""])[0] == bin_, bin_)
    check("AQ2 the other rate-limited brands get the gate too (and so the copy)",
          cd._go2rtc_camera_src(vs, cd.build_authenticated_url(vs)).startswith("ffmpeg:")
          and gate.cooldown_of("10.0.0.23") > 0)
    check("AQ2 every other camera keeps its direct source; a camera-set copy stays go2rtc's own",
          cd._go2rtc_camera_src(hik, cd.build_authenticated_url(hik)).endswith("#backchannel=0")
          and cd._go2rtc_camera_src(dict(hik, live_ffmpeg_copy=True),
                                    cd.build_authenticated_url(hik)).startswith("ffmpeg:"))
    check("AQ2 the stream name hashes the source without the password",
          "p%40ss" in src and "p%40ss" not in cd._strip_creds(src) and "admin" not in cd._strip_creds(src)
          and cd._go2rtc_shared_name("ms", src) == cd._go2rtc_shared_name("ms", src))

    # AQ3: AnyCam's own wait and go2rtc's gate share one record
    gate.reserve("10.0.0.93", 0.3)                       # go2rtc's gate took a turn
    t0 = time.monotonic()
    await cd._throttle_wait_if_needed("10.0.0.93", 0.3)
    took = time.monotonic() - t0
    check("AQ3 AnyCam waits for a turn go2rtc's gate took", 0.25 <= took < 1.5, f"{took:.2f}s")
    await cd._throttle_wait_if_needed("10.0.0.94", 0.3)  # AnyCam opened first
    anycam_turn = gate._update("10.0.0.94", lambda rec: None)["next"]
    gate.reserve("10.0.0.94", 0.3)                        # then go2rtc's gate
    gate_turn = gate._update("10.0.0.94", lambda rec: None)["next"]
    check("AQ3 go2rtc's gate waits for a turn AnyCam took (its turn is one cooldown after AnyCam's)",
          abs(gate_turn - anycam_turn - 0.3) < 1e-6, f"{gate_turn - anycam_turn:.4f}")
    cd._RST_OBSERVED.pop("10.0.0.95", None)
    cd._record_rst_observation("10.0.0.95"); cd._record_rst_observation("10.0.0.95")
    g1, g2 = gate.reserve("10.0.0.95", 5.0), gate.reserve("10.0.0.95", 5.0)
    check("AQ3 an ACD escalation reaches go2rtc's gated sources (30 s)", g1 == 0.0 and 29.9 < g2 <= 30.0,
          f"{g1} {g2}")
    cd._ACD_ESCALATED.pop("10.0.0.95", None); cd._RST_OBSERVED.pop("10.0.0.95", None)
    check("AQ3 the live view proxy no longer waits before connecting (the gate does)",
          "_throttle_wait_if_needed" not in inspect.getsource(cd.handle_go2rtc_ws))
    check("AQ3 the release gate's contract still holds (record, sleep, monotonic)",
          all(k in inspect.getsource(cd._throttle_wait_if_needed)
              for k in ("_THROTTLE_TRACK", "asyncio.sleep", "monotonic", "anycam_gate.reserve")))

    # AQ4: which streams are kept connected
    cd._PREWARM_PAUSED.clear(); cd._RTSP_STUCK.pop("h1", None)
    names = cd._prewarm_sources("h1", hik)
    main_name = cd._go2rtc_shared_name("h1", cd._go2rtc_relay_url(
        hik, hik["stream_profiles"][0]["url"], "hevc")[0])
    check("AQ4 a camera's main stream and its card stream are kept connected",
          len(names) == 2 and main_name in names, str(list(names)))
    check("AQ4 not a camera that needs a password, an information card, or a non-RTSP camera",
          not cd._prewarm_sources("h1", dict(hik, status="needs_credentials"))
          and not cd._prewarm_sources("h1", dict(hik, display="info"))
          and not cd._prewarm_sources("h1", dict(hik, stream_url="http://10.0.0.61/video.mjpg")))
    cd._RTSP_STUCK["h1"] = {"since": time.monotonic(), "why": "test"}
    stuck = cd._prewarm_sources("h1", hik)
    cd._RTSP_STUCK.pop("h1", None)
    cd._PREWARM_PAUSED["h1"] = time.monotonic() + 60
    paused = cd._prewarm_sources("h1", hik)
    cd._PREWARM_PAUSED.clear()
    cd._ACD_ESCALATED["10.0.0.61"] = cd._ACD_ESCALATED["10.0.0.22"] = time.monotonic() + 300
    acd_hik, acd_ms = cd._prewarm_sources("h1", hik), cd._prewarm_sources("ms", ms)
    cd._ACD_ESCALATED.pop("10.0.0.61", None); cd._ACD_ESCALATED.pop("10.0.0.22", None)
    check("AQ4 not a stuck camera, a paused one, or one resetting connections without the gate",
          not stuck and not paused and not acd_hik)
    check("AQ4 a gated camera stays connected while it resets: the gate paces go2rtc",
          len(acd_ms) == 2 and all(s.startswith("ffmpeg:") for s in acd_ms.values()))
    with _Swap(CFG_PREWARM=False):
        off = cd._prewarm_sources("h1", hik)
    check("AQ4 the prewarm setting turns it off", off == {})

    # AQ5: passes against go2rtc: add, stall, pause, remove
    fake = FakeGo2rtcPreload()
    await fake.start()
    real_ready = cd._GO2RTC_READY
    cd._GO2RTC_READY = True
    cd._GO2RTC_STREAMS.clear(); cd._GO2RTC_STREAM_CAM.clear()
    cd._PRELOADS.clear(); cd._PRELOAD_SEEN.clear(); cd._PREWARM_PAUSED.clear()
    cd.CAMERAS.clear(); cd.CAMERAS["h1"] = hik
    CAP.lines.clear()
    try:
        with _Swap(PREWARM_STAGGER_S=0.0):
            await cd._prewarm_pass()
            puts = {n for m, n in fake.preload_calls if m == "PUT"}
            check("AQ5 a pass registers and preloads both streams ('config file disabled' = applied)",
                  puts == set(names) and set(cd._PRELOADS) == set(names)
                  and all(n in cd._GO2RTC_STREAMS for n in names), str(fake.preload_calls))
            n_calls = len(fake.preload_calls)
            fake.stream_bytes = {n: 1000 for n in names}
            for i in range(3):                         # video keeps arriving
                fake.stream_bytes = {n: 1000 * (i + 2) for n in names}
                await cd._prewarm_pass()
            check("AQ5 streams that receive video stay preloaded, with no new calls",
                  set(cd._PRELOADS) == set(names) and len(fake.preload_calls) == n_calls
                  and "h1" not in cd._PREWARM_PAUSED)
            for _ in range(3):                         # the camera stops sending
                await cd._prewarm_pass()
            deletes = {n for m, n in fake.preload_calls[n_calls:] if m == "DELETE"}
            check("AQ5 no new video for 2 passes: the camera is paused and its preloads deleted",
                  "h1" in cd._PREWARM_PAUSED and deletes == set(names) and not cd._PRELOADS
                  and any("pre-warm paused for h1" in l for l in CAP.lines), str(fake.preload_calls[n_calls:]))
            check("AQ5 ... tried again after 10 minutes",
                  590 < cd._PREWARM_PAUSED["h1"] - time.monotonic() <= 600)
            cd._PREWARM_PAUSED.clear(); fake.stream_bytes = {}
            await cd._prewarm_pass()
            back = set(cd._PRELOADS) == set(names)
            cd.CAMERAS.clear()
            n_calls = len(fake.preload_calls)
            await cd._prewarm_pass()
            gone = {n for m, n in fake.preload_calls[n_calls:] if m == "DELETE"}
            check("AQ5 after the pause it comes back; a removed camera's preloads are deleted",
                  back and gone == set(names) and not cd._PRELOADS, str(fake.preload_calls[n_calls:]))
    finally:
        cd._GO2RTC_READY = real_ready
        cd._PRELOADS.clear(); cd._PRELOAD_SEEN.clear(); cd._PREWARM_PAUSED.clear()
        cd._GO2RTC_STREAMS.clear(); cd._GO2RTC_STREAM_CAM.clear()
        await fake.stop()
    sup = inspect.getsource(cd._go2rtc_supervisor)
    check("AQ5 the supervisor runs the passes while go2rtc runs, and forgets the preloads when it exits",
          "_prewarm_loop()" in sup and "if CFG_PREWARM" in sup and "_PRELOADS.clear()" in sup)

    # AQ6 (B61): a gated camera's card restarts through go2rtc without the 5 s waits
    check("AQ6 _go2rtc_will_relay: RTSP, go2rtc ready, relay not given up",
          (cd._go2rtc_will_relay("x", "rtsp://a") is cd._GO2RTC_READY)
          and cd._go2rtc_will_relay("x", "http://a") is False and cd._go2rtc_will_relay("x", None) is False)
    cid, ip = "b61", "10.9.9.61"
    cam = {"id": cid, "ip": ip, "name": "Hipcam/Microseven", "brand": "Hipcam/Microseven",
           "stream_url": f"rtsp://{ip}:554/11", "stream_codec": "h264"}
    starts, waits = [], []

    class Proc:
        def __init__(self):
            self.returncode = None; self.pid = 4243
            self.stdout = asyncio.StreamReader(); self.stdout.feed_eof()
            self.stderr = asyncio.StreamReader(); self.stderr.feed_eof()
        def kill(self): self.returncode = -9
        def terminate(self): self.returncode = -15
        def send_signal(self, s): self.returncode = -15
        async def wait(self):
            self.returncode = 1 if self.returncode is None else self.returncode
            return self.returncode

    async def fake_exec(*a, **k):
        starts.append((time.monotonic(), a))
        return Proc()

    async def fake_wait(ip_, secs, label=""):
        waits.append((ip_, secs, label))

    async def fake_relay(camera_id, url):
        return f"rtsp://anycam:pw@127.0.0.1:28554/anycam_{camera_id}"

    real = (cd.asyncio.create_subprocess_exec, cd._FOCUSED_CAMERA, cd._GO2RTC_READY)
    cd.asyncio.create_subprocess_exec = fake_exec
    cd._GO2RTC_READY = True
    cd._RELAY_FAILS.pop(cid, None)
    cd.CAMERAS.clear(); cd.CAMERAS[cid] = cam
    cd._FOCUSED_CAMERA = None
    cd._snap_last_access[cid] = time.monotonic()
    cd._HW_PROBED.set()
    t0 = time.monotonic()
    try:
        with _Swap(_throttle_wait_if_needed=fake_wait, _go2rtc_relay=fake_relay):
            # 4.6.0 (C21): the card's loop; watch it until its second start
            task = asyncio.create_task(cd.snap_loop(cid, cam["stream_url"], cam))
            while len(starts) < 2 and time.monotonic() - t0 < 8:
                await asyncio.sleep(0.05)
            task.cancel()
            await asyncio.sleep(0)
        check("AQ6 B61: through go2rtc, a gated camera's ffmpeg start does not wait the brand cooldown",
              len(starts) >= 1 and waits == [], f"starts={len(starts)} waits={waits}")
        took = (starts[1][0] - starts[0][0]) if len(starts) >= 2 else 99
        check("AQ6 ... and a failed run restarts after the normal back-off, not the 5 s floor",
              took < 4.5, f"{took:.1f}s")
    except asyncio.TimeoutError:
        check("AQ6 B61 snapshot loop finished", False, f"timed out; starts={len(starts)}")
    finally:
        cd.asyncio.create_subprocess_exec, cd._FOCUSED_CAMERA, cd._GO2RTC_READY = real
        cd.CAMERAS.clear()

    # AQ7: the setting, in every file the release gate compares
    conf = (REPO / "config.yaml").read_text(encoding="utf-8")
    check("AQ7 the prewarm setting: on by default, a bool, passed to the add-on, described",
          "  prewarm: true" in conf and "  prewarm: bool" in conf
          and "export PREWARM=$(bashio::config 'live_video.prewarm')" in (REPO / "run.sh").read_text(encoding="utf-8")
          and "  prewarm:" in (REPO / "translations" / "en.yaml").read_text(encoding="utf-8")
          and cd.CFG_PREWARM is True)


async def test_382():
    print("\n[AR] 3.8.2 the gate through go2rtc's ffmpeg (B65), quiet pre-warm log, B64, B62, B66, B67")
    import inspect
    gate = sys.modules["anycam_gate"]
    fake = FakeGo2rtcPreload()
    await fake.start()
    real_ready = cd._GO2RTC_READY
    cd._GO2RTC_READY = True
    cd._GO2RTC_STREAMS.clear(); cd._GO2RTC_STREAM_CAM.clear()
    cd._PRELOADS.clear(); cd._PRELOAD_SEEN.clear(); cd._PREWARM_PAUSED.clear()
    cd._PREWARM_FAILING.clear(); cd._GO2RTC_REFUSED.clear(); cd._GATE_COOLDOWNS.clear()
    ms = camera(id="ms", ip="10.0.0.22", manufacturer="Hipcam/Microseven",
                stream_url="rtsp://10.0.0.22:554/11", stream_codec="h264",
                stream_profiles=[{"url": "rtsp://10.0.0.22:554/11", "stream_codec": "h264", "stream_width": 3840},
                                 {"url": "rtsp://10.0.0.22:554/12", "stream_codec": "h264", "stream_width": 1280}])
    warn = LogCapture()
    warn.setLevel(logging.WARNING)
    cd.log.addHandler(warn)
    try:
        # AR1: go2rtc's API check, now in the fake
        old_381 = "exec:/usr/bin/python3 /anycam_gate.py 10.0.0.22 5 ffmpeg -i rtsp://x {output}"
        refused = await cd._go2rtc_register("ar1a", old_381, "ms", quiet=True)
        spaced = await cd._go2rtc_register("ar1b", "rtsp://10.0.0.22/11 x", "ms", quiet=True)
        src = cd._go2rtc_camera_src(ms, cd.build_authenticated_url(ms))
        accepted = await cd._go2rtc_register("ar1c", src, "ms")
        check("AR1 B65 go2rtc's API refuses 3.8.1's exec: gate source and any source with a space",
              refused is False and spaced is False
              and "insecure producer" in cd._GO2RTC_REFUSED.get("ar1a", ""))
        check("AR1 ... and accepts 3.8.2's gated source, go2rtc's own ffmpeg copy", accepted is True, src)

        # AR2: a stream go2rtc keeps refusing is logged once, not every pass
        cd._GO2RTC_STREAMS.clear(); cd._GO2RTC_STREAM_CAM.clear()
        cd.CAMERAS.clear(); cd.CAMERAS["ms"] = ms
        fake.put_status, fake.put_body = 400, "streams: source from insecure producer"
        warn.lines.clear(); CAP.lines.clear()
        with _Swap(PREWARM_STAGGER_S=0.0):
            for _ in range(3):
                await cd._prewarm_pass()
            once = [l for l in warn.lines if "pre-warm cannot start" in l]
            check("AR2 three refused passes give one warning per stream, not one per pass (596 in a 3.8.1 log)",
                  len(once) == 2 and len(warn.lines) == 2 and "insecure producer" in once[0], str(warn.lines))
            fake.put_status, fake.put_body = 400, "config file disabled"
            await cd._prewarm_pass()
            check("AR2 ... when go2rtc accepts it, pre-warm starts and says it had failed before",
                  len(cd._PRELOADS) == 2 and not cd._PREWARM_FAILING
                  and any("it had failed before" in l and "through the connection gate" in l for l in CAP.lines))
    finally:
        cd.log.removeHandler(warn)
        cd._GO2RTC_READY = real_ready
        cd._PRELOADS.clear(); cd._PRELOAD_SEEN.clear(); cd._PREWARM_FAILING.clear()
        cd._GO2RTC_STREAMS.clear(); cd._GO2RTC_STREAM_CAM.clear()
        fake.put_status, fake.put_body = 400, "config file disabled"
        await fake.stop()
    check("AR2 the card's own registration still warns at once (not quiet)",
          "quiet=True" not in inspect.getsource(cd.api_go2rtc_card))

    # AR3: B64, first step
    removed = ["00:15:6D", "00:27:22", "04:18:D6", "18:E8:29", "24:A4:3C", "44:D9:E7", "68:72:51",
               "80:2A:A8", "B4:FB:E4", "DC:9F:DB", "F0:9F:C2", "0C:80:63"]
    check("AR3 B64 the 12 Ubiquiti and TP-Link prefixes are off the non-camera list",
          not set(removed) & cd._NON_CAMERA_OUI_VENDORS)
    check("AR3 ... so the scan no longer skips such a host as 'not a camera'",
          all(cd.oui_is_camera(p + ":12:34:56") is not False for p in removed))
    check("AR3 ... and a router maker still counts as no camera (Cisco)", cd.oui_is_camera("00:00:0C:12:34:56") is False)

    # AR4: B62, the WebRTC report from the page
    class Req:
        def __init__(self, body):
            self._b = body
        async def json(self):
            if isinstance(self._b, Exception):
                raise self._b
            return self._b
    cd.CAMERAS.clear(); cd.CAMERAS["h1"] = camera(id="h1")
    diag = {"outcome": "not connected after 10 s (checking)", "ms": 10012,
            "local": ["host/udp 192.168.50.20:50000 wifi", "srflx/udp 203.0.113.9:4000"],
            "remote": ["host/udp 10.0.0.24:28555", "host/tcp 10.0.0.24:28555"],
            "pairs": {"in-progress": 2, "failed": 3}, "selected": ""}
    CAP.lines.clear()
    r = await cd.api_live_diag(Req({"camera_id": "h1", "where": "enhanced view", "diag": diag}))
    line = next((l for l in CAP.lines if l.startswith("LIVE-DIAG [h1]")), "")
    check("AR4 B62 the page's WebRTC report becomes one log line: outcome, both sides' routes, checks",
          r.status == 200 and "WebRTC not connected after 10 s (checking) after 10.0 s" in line
          and "this device offered: host/udp 192.168.50.20:50000 wifi, srflx/udp 203.0.113.9:4000" in line
          and "go2rtc offered: host/udp 10.0.0.24:28555" in line and "failed 3" in line
          and "route used: none" in line, line)
    bad = [await cd.api_live_diag(Req(b)) for b in (
        {"camera_id": "nope", "where": "card", "diag": diag},
        {"camera_id": "h1", "where": "kitchen", "diag": diag},
        {"camera_id": "h1", "where": "card", "diag": "text"},
        ValueError("not JSON"))]
    check("AR4 ... an unknown camera, place or report shape is refused", all(b.status == 400 for b in bad))
    huge = dict(diag, local=["x" * 500] * 50, outcome="y" * 500)
    CAP.lines.clear()
    await cd.api_live_diag(Req({"camera_id": "h1", "where": "card", "diag": huge}))
    line = next((l for l in CAP.lines if l.startswith("LIVE-DIAG")), "")
    check("AR4 ... every field is cut to size (12 routes of 100 characters, outcome 80)",
          0 < len(line) < 2600 and line.count("x" * 100) == 12 and "y" * 81 not in line, str(len(line)))
    cd.CAMERAS.clear()

    # AR5: B66, B62 and B67 in the page
    check("AR5 B66 the log link navigates inside HA (history plus location-changed), with a page load as fallback",
          "function _haNavigate(" in cd._JS and "'location-changed'" in cd._JS
          and "window.top.location.href = window.top.location.origin + path" in cd._JS)
    check("AR5 B62 both live views pass the WebRTC report to the add-on",
          cd._JS.count("kind === 'webrtc-diag'") == 2 and "/api/live_diag" in cd._JS
          and "onwebrtc()" in cd._JS)
    page = (REPO / "anycam_page.py").read_text(encoding="utf-8")
    check("AR5 B67 dialogs fit the screen's height and scroll; their buttons stay in view",
          "max-height:calc(100dvh - 32px);overflow-y:auto" in page and "position:sticky;bottom:-20px" in page)
    check("AR5 B67 the Enhanced View bar grows to a second row and clears a phone's home bar",
          "min-height:52px" in page and "flex-wrap:wrap" in page and "env(safe-area-inset-bottom)" in page
          and "#focus-bar{{position:absolute;bottom:0;left:0;right:0;height:52px" not in page)

    # AR6: the zone at the front of a recording's name (CrystalHeeler, 2026-10-20)
    import re as _re
    check("AR6 a zone name is cut to letters, digits and hyphens, 24 at most",
          cd._zone_file_tag("Zone-Left") == "Zone-Left"
          and cd._zone_file_tag("Back door / gate #2") == "Back-door-gate-2"
          and cd._zone_file_tag("x" * 40) == "x" * 24 and cd._zone_file_tag("***") == "Zone"
          and cd._zone_file_tag("") == "Zone")
    started, names = [], {}
    rec_dir = SCRATCH / "media_ar6" / "LorexCH7"
    rec_dir.mkdir(parents=True, exist_ok=True)

    async def fake_exec(*a, **k):
        started.append(a)
        raise OSError("no ffmpeg in the test")

    async def fake_relay(cid, url):
        return url

    async def fake_dir(camera, base=None):
        return rec_dir
    cam7 = {"id": "ch7", "name": "Lorex / Dahua DVR-NVR Family ch7", "channel": 7, "ip": "10.0.0.217",
            "stream_codec": "h264"}
    cd._MOTION.clear(); cd._MOTION_CFG.clear()
    zmod = sys.modules["anycam_zones"]
    real_exec = cd.asyncio.create_subprocess_exec
    with _Swap(_go2rtc_relay=fake_relay, _ensure_cam_dir=fake_dir):
        cd.asyncio.create_subprocess_exec = fake_exec
        try:
            for zone in ("Zone-Left", None):
                ms = cd._motion_state("ch7")
                ms.update(recording=False, judge_zone=zone, tsbuf=None)
                await cd._start_recording("ch7", cam7, "rtsp://10.0.0.217/x")
                names[zone] = ms["clip_base"]
        finally:
            cd.asyncio.create_subprocess_exec = real_exec
    zb, nb = names.get("Zone-Left", ""), names.get(None, "")
    check("AR6 a recording a zone started: <camera>-<zone>-<date>-<time>, dashes only (4.1.1)",
          _re.fullmatch(r"LorexCH7-Zone-Left-\d{8}-\d{6}", zb) is not None, zb)
    check("AR6 ... one no zone started is <camera>-<date>-<time>",
          _re.fullmatch(r"LorexCH7-\d{8}-\d{6}", nb) is not None, nb)
    check("AR6 ... ffmpeg writes the files under that name",
          any(str(a[-1]).endswith(zb + "-part%02d.mp4") for a in started), str([a[-1] for a in started]))
    check("AR6 ... and the Storage tab still finds the zone from the file name",
          zmod.rec_zone_for(zb + "-part02.mp4") == "Zone-Left" and zmod.rec_zone_for(zb + ".mp4") == "Zone-Left")
    check("AR6 ... no underscore in any recording name (CrystalHeeler, 2026-10-26)",
          "_" not in zb and "_" not in nb, f"{zb} {nb}")
    cd._MOTION.clear(); cd._MOTION_CFG.clear(); zmod.REC_ZONES.clear()

    # AR7: the motion calibration log (CrystalHeeler, 2026-10-20)
    check("AR7 the calibration log is off unless the setting turns it on",
          cd.CFG_MOTION_CALIBRATION is False and cd._cal_on() is False)
    when = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}"
    ms = {"recording": False}
    CAP.lines.clear()
    cd._cal_track("ch7", ms, [("Patio", 1.5, 4.6), ("Walkway", 0.2, 4.6)], True, False, now_m=100.0)
    cd._cal_track("ch7", ms, [("Patio", 2.1, 4.6), ("Walkway", 0.1, 4.6)], True, False, now_m=100.25)
    cd._cal_track("ch7", ms, [("Patio", 0.4, 4.6), ("Walkway", 0.0, 4.6)], True, False, now_m=100.5)
    open_before = list(ms.get("cal", {}))
    cd._cal_track("ch7", ms, [("Patio", 0.0, 4.6), ("Walkway", 0.0, 4.6)], True, False, now_m=101.3)
    line = next((l for l in CAP.lines if "Patio" in l), "")
    check("AR7 a near miss (a cat below the threshold) gives one line when it ends: date and time, length, "
          "peak, threshold, outcome",
          open_before == ["Patio"] and _re.search(
              when + r' zone "Patio": movement 0\.2 s, peak 2\.1% \(records at 4\.6%\) — not recorded: below the threshold$',
              line) is not None and not any("Walkway" in l for l in CAP.lines), line)
    check("AR7 ... a change under a quarter of the threshold is not a movement (Walkway at 0.2% of 4.6%)",
          "Walkway" not in ms.get("cal", {}))
    CAP.lines.clear()
    ms = {"recording": False}
    cd._cal_track("ch7", ms, [("Zone-Left", 6.3, 4.6)], True, False, now_m=200.0)
    cd._cal_track("ch7", ms, [("Zone-Left", 8.0, 4.6), ("Patio", 1.4, 4.6)], True, False, now_m=200.25)
    cd._cal_recorded(ms, "Zone-Left", "Zone-Left_LorexCH7_20261020_211405")
    cd._cal_flush("ch7", ms, 205.0)
    rec = next((l for l in CAP.lines if "Zone-Left\": movement" in l), "")
    other = next((l for l in CAP.lines if "zone \"Patio\"" in l), "")
    check("AR7 a movement that started a recording names the file",
          rec.endswith("peak 8.0% (records at 4.6%) — recorded → Zone-Left_LorexCH7_20261020_211405"), rec)
    check("AR7 ... another zone moving at the same time is marked as during that recording",
          other.endswith("— during a recording"), other)
    CAP.lines.clear()
    ms = {"recording": False}
    cd._cal_track("ch7", ms, [("Patio", 5.0, 4.6)], True, False, now_m=300.0)
    cd._cal_reason(ms, "one picture only (often an insect near the lens)")
    cd._cal_track("ch8", ms, [(None, 30.0, 12.0)], False, True, now_m=300.25)
    cd._cal_flush("ch7", ms, 302.0)
    passed = next((l for l in CAP.lines if "Patio" in l), "")
    light = next((l for l in CAP.lines if "the picture:" in l), "")
    check("AR7 a check that passed but did not record says why (a bird: one picture only)",
          passed.endswith("— not recorded: one picture only (often an insect near the lens)"), passed)
    check("AR7 ... a camera with no zones reports the whole picture, and a light change as the reason",
          light.endswith("— not recorded: light change") and "peak 30.0% (records at 12.0%)" in light, light)
    CAP.lines.clear()
    ms = {"recording": True}
    cd._cal_track("ch7", ms, [("Patio", 9.0, 4.6)], True, False, now_m=400.0)
    cd._cal_flush("ch7", ms, 0.0, force=True)
    check("AR7 a movement while a recording runs is marked as during a recording",
          any(l.endswith("— during a recording") for l in CAP.lines), str(CAP.lines[-1:]))
    CAP.lines.clear()
    minute = int(time.time() // 60)
    ms = {"recording": False, "cal_minute": minute, "cal_lines": cd.CAL_MAX_PER_MIN, "cal_dropped": 0}
    cd._cal_track("ch7", ms, [("Patio", 3.0, 4.6)], True, False, now_m=500.0)
    cd._cal_flush("ch7", ms, 0.0, force=True)
    dropped_quietly = not any("Patio" in l for l in CAP.lines) and ms["cal_dropped"] == 1
    ms["cal_minute"] = minute - 1
    cd._cal_track("ch7", ms, [("Patio", 3.0, 4.6)], True, False, now_m=600.0)
    cd._cal_flush("ch7", ms, 0.0, force=True)
    check("AR7 at most 20 lines per camera a minute; the rest are counted in one line",
          dropped_quietly and any("1 more movement(s) in the last minute not logged (limit 20)" in l
                                  for l in CAP.lines), str(CAP.lines))
    cd._MOTION.clear(); cd._MOTION_CFG.clear()
    jm = cd._motion_state("calcam")
    jm["enabled"] = True
    CAP.lines.clear()
    with _Swap(CFG_MOTION_CALIBRATION=True):
        verdict, jpct = cd._motion_judge("calcam", cd._motion_thumb(SCENE), cd._motion_thumb(SCENE_PERSON))
        opened = dict(jm.get("cal", {}))
        cd._cal_flush("calcam", jm, 0.0, force=True)
    jline = next((l for l in CAP.lines if "the picture: movement" in l), "")
    check("AR7 through the real motion check: a person-sized change opens a movement and logs it",
          None in opened and abs(opened[None]["peak"] - jpct) < 1e-9
          and f"peak {jpct:.1f}%" in jline, f"{verdict} {jpct:.2f} {jline}")
    cd._MOTION.clear(); cd._MOTION_CFG.clear()
    msrc = (REPO / "anycam_motion.py").read_text(encoding="utf-8")
    check("AR7 the log is fed by every check, the reasons, the recording start, and the keeper",
          "_cal_track(camera_id, ms," in msrc and msrc.count("_cal_reason(") >= 6
          and "_cal_recorded(ms, zone, base)" in msrc and "_cal_flush(camera_id, ms, now_m)   # 3.8.2" in msrc)
    conf = (REPO / "config.yaml").read_text(encoding="utf-8")
    check("AR7 the setting: off by default, a bool, passed to the add-on, described",
          "  motion_calibration_log: false" in conf and "  motion_calibration_log: bool" in conf
          and "export MOTION_CALIBRATION_LOG=$(bashio::config 'log_config.motion_calibration_log')"
          in (REPO / "run.sh").read_text(encoding="utf-8")
          and "  motion_calibration_log:" in (REPO / "translations" / "en.yaml").read_text(encoding="utf-8"))


# ── AS. 3.8.3 ────────────────────────────────────────────────────────────────
async def test_383():
    print("\n[AS] 3.8.3 save and restore motion and zone settings (C27), channel cards (D5), camera MAC list (B64)")
    import datetime as _dt
    B = sys.modules["anycam_backup"]
    Z = sys.modules["anycam_zones"]
    real = (cd.MOTION_FILE, cd.SETTINGS_COPY_DIR, dict(cd.CAMERAS), cd.MEDIA_DIR)
    copy_dir = SCRATCH / "as_settings"
    cd.MOTION_FILE = SCRATCH / "as_motion.json"
    cd.SETTINGS_COPY_DIR = copy_dir
    zone = {"zones": [{"name": "Yard", "points": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]],
                       "level": 40, "closed": True}], "zones_only": True}
    zclean, zerr = Z.validate(zone)
    calls = []

    async def _anoop(cid):
        calls.append(("stop", cid))
    stubs = _Swap(_motion_ensure_pipelines=lambda cid: calls.append(("pipes", cid)),
                  _motion_ensure_loop=lambda cid: calls.append(("loop", cid)),
                  _stop_recording=_anoop, _motion_stop_pipelines=_anoop)
    try:
        cd.CAMERAS.clear(); cd._MOTION.clear(); cd._MOTION_CFG.clear(); Z.ZONES.clear()
        cd.CAMERAS["c1"] = camera(id="c1", ip="10.0.0.51", port=554, name="Yard cam",
                                  mac_addr="aa-bb-cc-00-00-51", manufacturer="Hikvision",
                                  stream_width=2560, stream_height=1440)
        cd.CAMERAS["c2"] = camera(id="c2", ip="10.0.0.52", port=554, name="Plain cam")
        cd.CAMERAS["d3"] = camera(id="d3", ip="10.0.0.60", port=554, channel="3", name="DVR ch3",
                                  mac_addr="AA:BB:CC:00:00:60", stream_width=704, stream_height=480)

        # AS1: a copy holds each camera with something to keep, and only those
        cd._motion_save()
        check("AS1 C27 no copy while no camera has settings, zones or arming",
              not copy_dir.exists() or not list(copy_dir.iterdir()))
        cd._MOTION_CFG["c1"] = {"level": 80, "cooldown": 9}
        Z.set_zones("c1", zclean)
        cd._motion_state("c1")["enabled"] = True
        cd._MOTION_CFG["d3"] = {"tail": 7}
        cd._motion_save()
        files = sorted(copy_dir.glob("anycam-motion-*.json"))
        copy = json.loads(files[0].read_text(encoding="utf-8")) if files else {}
        c1 = next((c for c in copy.get("cameras", []) if c["id"] == "c1"), {})
        check("AS1 ... every save writes anycam-motion-<date>-<time>.json with each camera's settings, "
              "zones, armed state, card key, MAC, channel, name, brand and picture size",
              len(files) == 1 and {c["id"] for c in copy["cameras"]} == {"c1", "d3"}
              and c1.get("key") == "10.0.0.51:554" and c1.get("mac") == "aa:bb:cc:00:00:51"
              and c1.get("settings") == {"level": 80, "cooldown": 9} and c1.get("armed") is True
              and c1.get("zones", {}).get("zones_only") is True and c1.get("name") == "Yard cam"
              and c1.get("brand") == "Hikvision" and (c1.get("width"), c1.get("height")) == (2560, 1440),
              str(copy)[:300])
        cd._motion_save()
        check("AS1 ... an unchanged save writes no second copy", len(list(copy_dir.glob("anycam-motion-*.json"))) == 1)
        base = _dt.datetime(2026, 10, 1, 8, 0, 0)
        many = SCRATCH / "as_many"
        for i in range(25):
            cd._MOTION_CFG["c2"] = {"level": 10 + i}
            B.write_copy(many, cd._settings_entries(), "t", base + _dt.timedelta(minutes=i))
        kept = sorted(f.name for f in many.glob("anycam-motion-*.json"))
        check("AS2 C27 the newest 20 copies are kept",
              len(kept) == 20 and kept[-1] == "anycam-motion-20261001-082400.json"
              and kept[0] == "anycam-motion-20261001-080500.json", str(kept[:2]))
        cd._MOTION_CFG.pop("c2", None)

        # AS3: the download
        r = await cd.api_motion_copy(make_mocked_request("GET", "/api/motion/copy"))
        dl = B.parse_copy(r.text, "dl")
        check("AS3 C27 Save downloads a copy, named like the automatic ones",
              r.status == 200 and 'filename="anycam-motion-' in r.headers.get("Content-Disposition", "")
              and dl is not None and {c["id"] for c in dl["cameras"]} == {"c1", "d3"})

        # AS4: matching (answer 5): card key, else MAC and channel; the newest copy wins
        old = {"name": "old", "saved": _dt.datetime(2026, 9, 1),
               "cameras": [{"key": "10.0.0.51:554", "settings": {"level": 11}},
                           {"key": "10.0.0.99:554#ch3", "mac": "aa:bb:cc:00:00:60", "channel": "3",
                            "settings": {"level": 33}, "width": 1920, "height": 1080}]}
        new = {"name": "new", "saved": _dt.datetime(2026, 10, 1),
               "cameras": [{"key": "10.0.0.51:554", "settings": {"level": 22}},
                           {"key": "10.0.0.98:554#ch4", "mac": "aa:bb:cc:00:00:60", "channel": "4",
                            "settings": {"level": 44}}]}
        cams = cd._restore_cameras()
        m = B.match(cams, [old, new])
        check("AS4 C27 a camera is found by its card key, in the newest copy that holds it",
              m["c1"]["entry"]["settings"] == {"level": 22} and m["c1"]["by"] == "key")
        check("AS4 ... a channel whose address changed is found by MAC address and channel, not another channel",
              m["d3"]["entry"]["settings"] == {"level": 33} and m["d3"]["by"] == "mac" and "c2" not in m)
        d3 = next(c for c in cams if c["id"] == "d3")
        check("AS5 C27 a changed picture shape is flagged (zones are kept in fractions of the picture)",
              B.aspect_changed(m["d3"]["entry"], d3["width"], d3["height"])
              and not B.aspect_changed({"width": 1280, "height": 720}, 2560, 1440)
              and not B.aspect_changed({}, 2560, 1440))

        # AS6: the restore dialog's look-up, from the three sources
        def req(body):
            return _req("POST", "/api/motion/restore", body)
        r_def = json.loads((await cd.api_motion_restore(req({"source": "default"}))).body)
        rows = {c["id"]: c for c in r_def["cameras"]}
        check("AS6 C27 Restore lists every camera, with the date found or no saved settings",
              r_def["copies"] == 1 and rows["c1"]["found"] and rows["c1"]["saved"]
              and rows["c1"]["zones"] == 1 and rows["c1"]["armed"] and not rows["c2"]["found"],
              str(r_def)[:300])
        r_out = await cd.api_motion_restore(req({"source": "pi", "folder": str(SCRATCH)}))
        real_roots = B.RESTORE_ROOTS
        B.RESTORE_ROOTS = (str(SCRATCH),)
        try:
            r_pi = json.loads((await cd.api_motion_restore(req({"source": "pi", "folder": str(copy_dir)}))).body)
        finally:
            B.RESTORE_ROOTS = real_roots
        check("AS6 ... a folder on the Pi must be under /media or /share",
              r_out.status == 400 and "/media" in json.loads(r_out.body)["error"] and r_pi["copies"] == 1)
        sent = [{"name": "anycam-motion-x.json", "text": json.dumps(B.build_copy(
                    [{"key": "10.0.0.52:554", "settings": {"level": 5}, "armed": False}], "t",
                    _dt.datetime(2026, 10, 2)))},
                {"name": "notes.json", "text": "{}"}, {"name": "big.json", "text": "x" * (B.COPY_BYTES_MAX + 1)}]
        r_dev = json.loads((await cd.api_motion_restore(req({"source": "device", "copies": sent}))).body)
        check("AS6 ... copies read by the page from a folder on the device; other files are skipped",
              r_dev["copies"] == 1 and {c["id"]: c["found"] for c in r_dev["cameras"]} == {"c1": False, "c2": True, "d3": False})

        # AS7: apply (answer 7): settings, zones and arming, then save and restart motion
        cd._MOTION_CFG.clear(); Z.ZONES.clear(); cd._MOTION.clear()
        cd._motion_state("d3")["enabled"] = True
        with stubs:
            r_ap = json.loads((await cd.api_motion_restore(req({"source": "default", "apply": ["c1", "d3", "c2", "nope"]}))).body)
        saved = json.loads(cd.MOTION_FILE.read_text(encoding="utf-8"))
        check("AS7 C27 Restore applies the chosen cameras' settings, zones and armed state, and saves them",
              r_ap["restored"] == ["c1", "d3"] and cd._MOTION_CFG.get("c1") == {"level": 80, "cooldown": 9}
              and Z.zones_only("c1") and cd._MOTION["c1"]["enabled"] and not cd._MOTION["d3"]["enabled"]
              and cd._MOTION_CFG.get("d3") == {"tail": 7} and saved["armed"] == ["c1"], str(r_ap))
        check("AS7 ... and restarts motion: the armed camera starts, the disarmed one stops",
              ("pipes", "c1") in calls and ("loop", "c1") in calls and ("stop", "d3") in calls)
        bad = {"name": "bad", "saved": _dt.datetime(2026, 10, 3),
               "cameras": [{"key": "10.0.0.52:554", "settings": {"level": 70},
                            "zones": {"zones": [{"name": "", "points": "x"}]}}]}
        copy_dir.joinpath("anycam-motion-20261003-000000.json").write_text(
            json.dumps({**B.build_copy(bad["cameras"], "t", bad["saved"])}), encoding="utf-8")
        with stubs:
            r_bad = json.loads((await cd.api_motion_restore(req({"source": "default", "apply": ["c2"]}))).body)
        check("AS7 ... a copy with bad zones restores its settings and reports the zones",
              r_bad["restored"] == ["c2"] and cd._MOTION_CFG.get("c2") == {"level": 70}
              and "zones not used" in r_bad["problems"]["c2"][0] and not Z.has_zones("c2"))
        r_x = await cd.api_motion_restore(req({"source": "default", "apply": "c1"}))
        check("AS7 ... a bad request is refused", r_x.status == 400)

        # AS8: the Storage tab does not list the copy folder
        cd.MEDIA_DIR = SCRATCH / "as_media"
        (cd.MEDIA_DIR / "settings").mkdir(parents=True, exist_ok=True)
        (cd.MEDIA_DIR / "settings" / "anycam-motion-20261001-080000.json").write_text("{}")
        (cd.MEDIA_DIR / "Yard").mkdir(exist_ok=True)
        st = json.loads((await cd.api_storage_list(make_mocked_request("GET", "/api/storage"))).body)
        check("AS8 C27 the Storage tab skips the settings folder",
              [f["folder"] for f in st["folders"]] == ["Yard"])
    finally:
        cd.MOTION_FILE, cd.SETTINGS_COPY_DIR, cd.MEDIA_DIR = real[0], real[1], real[3]
        cd.CAMERAS.clear(); cd.CAMERAS.update(real[2])
        cd._MOTION.clear(); cd._MOTION_CFG.clear(); Z.ZONES.clear()

    # AS9: D5, a recorder's new channel cards go right after its card
    keep = (dict(cd.CAMERAS), cd._CARD_ORDER, cd.RUNTIME_FILE.read_text() if cd.RUNTIME_FILE.exists() else None)
    try:
        cd.CAMERAS.clear()
        a = camera(id="a", ip="10.0.0.70", port=554)
        dvr = camera(id="dvr", ip="10.0.0.80", port=554, channel="1")
        b = camera(id="b", ip="10.0.0.90", port=554)
        for c in (a, dvr, b):
            cd.CAMERAS[c["id"]] = c
        cd._CARD_ORDER = ["10.0.0.90:554", "10.0.0.80:554", "10.0.0.70:554"]
        for ch in ("3", "2"):
            cd.CAMERAS[f"dvr{ch}"] = camera(id=f"dvr{ch}", ip="10.0.0.80", port=554, channel=ch)
        cd._card_order_after_parent(dvr, ["dvr3", "dvr2"])
        order = [cd._card_key(c) for c in cd._cards_in_order(list(cd.CAMERAS.values()))]
        check("AS9 D5 new channel cards follow the recorder's card, in channel order (its key gains #ch1)",
              order == ["10.0.0.90:554", "10.0.0.80:554#ch1", "10.0.0.80:554#ch2", "10.0.0.80:554#ch3",
                        "10.0.0.70:554"]
              and cd.load_runtime().get("card_order") == order, str(order))
        cd.CAMERAS["dvr5"] = camera(id="dvr5", ip="10.0.0.80", port=554, channel="5")
        cd._card_order_after_parent(dvr, ["dvr5"])
        check("AS9 ... a later channel goes after the recorder's other channel cards",
              cd._card_order()[1:5] == ["10.0.0.80:554#ch1", "10.0.0.80:554#ch2", "10.0.0.80:554#ch3",
                                        "10.0.0.80:554#ch5"], str(cd._card_order()))
        cd._CARD_ORDER = []
        for k in ("dvr2", "dvr3", "dvr5"):
            cd.CAMERAS.pop(k)
        cd.CAMERAS["z"] = camera(id="z", ip="10.0.0.95", port=554)
        cd.CAMERAS["dvr2"] = camera(id="dvr2", ip="10.0.0.80", port=554, channel="2")
        cd._card_order_after_parent(dvr, ["dvr2"])
        check("AS9 ... with no saved order, one starts from the current order",
              cd._card_order() == ["10.0.0.70:554", "10.0.0.80:554#ch1", "10.0.0.80:554#ch2",
                                   "10.0.0.90:554", "10.0.0.95:554"], str(cd._card_order()))
        csrc = (REPO / "anycam_credentials.py").read_text(encoding="utf-8")
        check("AS9 ... channel enumeration calls it with the new cards",
              "_card_order_after_parent(cam, new_cards)" in csrc)
    finally:
        cd.CAMERAS.clear(); cd.CAMERAS.update(keep[0])
        cd._CARD_ORDER = keep[1]
        if keep[2] is None:
            cd.RUNTIME_FILE.unlink(missing_ok=True)
        else:
            cd.RUNTIME_FILE.write_text(keep[2])

    # AS10-AS12: B64, the camera prefixes checked against the IEEE registry
    sys.path.insert(0, str(REPO / "tests"))
    import build_oui_extract as bx
    extract = {}
    for line in (REPO / "tests" / "data" / "oui_camera_extract.txt").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            field, owner = line.split("\t")
            extract[bx.block_prefix(field)] = owner
    lst = cd._CAMERA_OUI_VENDORS
    wrong = [f"{k} {lst[k]} {extract.get(k)}" for k in lst if extract.get(k) not in bx.MAKERS.get(lst[k], [])]
    check("AS10 B64 every camera prefix is registered to that brand's company (registry extract)",
          not wrong and set(lst) == set(extract) and len(lst) == 165, str(wrong[:5]))
    old_wrong = ["DC:A6:32", "98:03:D8", "80:18:44", "C4:D9:87", "2C:41:38", "70:62:B8", "3C:E8:24",
                 "70:A7:41", "34:FC:EF", "84:EB:18", "1C:C3:16", "44:A9:2C"]
    check("AS10 ... the old wrong prefixes are gone (Raspberry Pi, Apple, Dell, Intel, HP, D-Link, Huawei, "
          "Ubiquiti, LG, TI, Milesight IoT, the whole RA block)", not set(old_wrong) & set(lst))
    check("AS11 B64 a /28 block: Luxonis's 44:A9:2C:3x is a camera maker, its neighbours are not",
          cd.camera_oui_block("44:a9:2c:3f:00:01") == "Luxonis / OAK"
          and cd.camera_oui_block("44-A9-2C-0F-00-01") == "" and cd.camera_oui_block("44:A9:2C:E0:00:01") == "")
    check("AS11 ... a /36 block (Arecont's 00:50:C2:3B:6) and a 24-bit block",
          cd.camera_oui_block("00:50:C2:3B:6A:BC") == "Arecont Vision" and cd.camera_oui_block("00:50:C2:3B:7A:BC") == ""
          and cd.camera_oui_block("10:83:D2:00:00:01") == "Hipcam/Microseven" and cd.camera_oui_block("x") == "")
    saved_db = dict(cd._OUI_DB)
    cd._OUI_DB.clear()
    cd._OUI_DB.update({"44:A9:2C": "IEEE Registration Authority", "28:57:BE": "Hangzhou Hikvision Digital Technology Co.,Ltd."})
    try:
        check("AS12 B64 with the downloaded table, a camera block inside an RA prefix gets the camera label",
              cd.lookup_oui("44:A9:2C:31:00:00") == "(known camera manufacturer)"
              and cd.lookup_oui("44:A9:2C:01:00:00") == "IEEE Registration Authority"
              and cd.oui_is_camera("44:A9:2C:31:00:00") is True and cd.oui_is_camera("44:A9:2C:01:00:00") is None)
    finally:
        cd._OUI_DB.clear(); cd._OUI_DB.update(saved_db)
    bsrc = (REPO / "anycam_brand.py").read_text(encoding="utf-8")
    check("AS12 ... the brands that cannot be found by MAC are recorded",
          "Not found by MAC at all" in bsrc and "Shenzhen Bilian" in bsrc)


# ── AT. 3.8.4 ────────────────────────────────────────────────────────────────
async def test_384():
    print("\n[AT] 3.8.4 dialog parts keep their height (B68)")
    html = cd.build_html()
    check("AT1 B68 a dialog's parts never shrink, so long text cannot run over the next line; the dialog scrolls",
          ".modal>*{flex-shrink:0}" in html and "overflow-y:auto" in html)


# ── AU. 3.9.0-rc1.0 ──────────────────────────────────────────────────────────
async def test_390():
    print("\n[AU] 3.9.0-rc1.0 card order, quieter log, masked addresses, slow-check fixes, zone list, "
          "relay retry, third stream, scan pacing, playback numbers, headlight pause")
    import random as _r
    Z = sys.modules["anycam_zones"]
    G = sys.modules["anycam_go2rtc"]

    # AU1 B79: start-up keeps every runtime.json entry
    src = (REPO / "camera_discovery.py").read_text(encoding="utf-8")
    check("AU1 B79 start-up rewrites runtime.json with every entry kept (the card order survives)",
          "_runtime_data = load_runtime()" in src
          and 'if k in ("last_scan_duration", "store_defaults_set")' not in src)

    # AU2 B70: per-check lines at DEBUG, at a movement's start, then at most every 5 s
    said = []
    with _Swap():
        real_debug = cd.log.debug
        cd.log.debug = lambda msg, *a, **k: said.append(msg)
        try:
            ms = {}
            for t in (0.0, 0.25, 0.5, 0.75):
                cd._motion_check_log(ms, ("zone", "A"), f"A {t}", now_m=t)
            first = len(said)
            for t in (2.0, 2.25):                       # quiet for more than 1 s before: a new movement
                cd._motion_check_log(ms, ("zone", "A"), f"A {t}", now_m=t)
            second = len(said)
            for k in range(1, 30):                      # one long movement: 4 a second for 7 s
                cd._motion_check_log(ms, ("zone", "A"), "long", now_m=2.25 + k * 0.25)
        finally:
            cd.log.debug = real_debug
    check("AU2 B70 one per-check line per movement start, then at most one every 5 s",
          first == 1 and second == 2 and said.count("long") == 1, f"{first} {second} {said.count('long')}")
    ms = {"peak_since": 0.0, "zone_peaks": {"A": (0.9, 1.2)}, "peak_n": 0}
    said = []
    real_info = cd.log.info
    cd.log.info = lambda msg, *a, **k: said.append(msg)
    try:
        cd._motion_report_peak("au", ms, 100.0)
    finally:
        cd.log.info = real_info
    check("AU2 ... B96: the once-a-minute zone line is DEBUG; its peak goes to the 15-minute line",
          not any("zones in the last" in l for l in said) and ms["q15"]["zones"]["A"][0] == 0.9,
          str(said))

    # AU3 B72: two decimals when peak and threshold round alike; empty error text named; signalling close
    check("AU3 B72 near miss shows two decimals, others one",
          cd._cal_pcts(1.46, 1.54) == ("1.46", "1.54") and cd._cal_pcts(1.2, 1.5) == ("1.2", "1.5"))
    gsrc = (REPO / "anycam_go2rtc.py").read_text(encoding="utf-8")
    check("AU3 ... a timeout names its type; a WebRTC set-up close is not logged as a closed live view",
          "type(ex).__name__" in gsrc and 'if seen["webrtc"] and not seen["media"]:' in gsrc)

    # AU4 B71: public addresses masked, private kept
    m = cd._diag_mask("srflx/udp 8.8.4.4:4000 unknown, host/udp 192.168.50.20:5000 wifi, "
                      "prflx/udp 172.24.1.2:42263, srflx/udp 2001:4860:4860::8888:52137, host/udp ?:1")
    check("AU4 B71 LIVE-DIAG: public addresses become public:<port>; private, VPN and unknown stay",
          "8.8.4.4" not in m and "public:4000" in m and "192.168.50.20:5000" in m
          and "172.24.1.2:42263" in m and "4860" not in m and "public:52137" in m and "?:1" in m, m)

    # AU5-AU7: the slow-movement check
    W, H = cd.MOTION_GRID
    rnd = _r.Random(5)
    base = bytearray(rnd.randrange(60, 200) for _ in range(W * H))

    def pic(blocks=(), bright=None, delta=0, noise=True):
        b = bytearray(base)
        for x, y, w, h in blocks:
            for yy in range(y, y + h):
                for xx in range(x, x + w):
                    b[yy * W + xx] = 255
        for i in (bright or []):
            b[i] = min(255, b[i] + delta)
        if noise:
            b[rnd.randrange(len(b))] ^= 1
        return cd._motion_thumb_gray(bytes(b))
    cid = "au"
    cd.CAMERAS.clear(); cd.CAMERAS[cid] = camera(id=cid)
    cd._MOTION.clear(); cd._MOTION_CFG.clear()
    ms = cd._motion_state(cid); ms["enabled"] = True
    zone = {"zones": [{"name": "All", "points": [[0, 0], [1, 0], [1, 1], [0, 1]], "level": 100,
                       "closed": True}], "zones_only": True}
    clean, _err = Z.validate(zone)
    Z.set_zones(cid, clean)
    gw, gh = cd._grid_of(Z.ZONE_GRID[0] * Z.ZONE_GRID[1])
    big = bytearray(rnd.randrange(60, 200) for _ in range(gw * gh))

    def zpic(block=None):
        b = bytearray(big)
        if block:
            x, y, w, h = block
            for yy in range(y, y + h):
                for xx in range(x, x + w):
                    b[yy * gw + xx] = 255
        b[rnd.randrange(len(b))] ^= 1
        return cd._motion_thumb_gray(bytes(b))
    old_insect = zpic((10, 10, 20, 8))
    ms["slow_refs"] = collections.deque([(0.0, old_insect), (0.25, old_insect)])
    a = cd._motion_slow_look(cid, ms, zpic(), 5.0)
    b = cd._motion_slow_look(cid, ms, zpic(), 5.25)
    ms["slow_refs"] = collections.deque([(0.0, old_insect), (0.25, old_insect)]); ms["slow_runs"] = {}
    ms["slow_taint"] = collections.deque([0.1])
    c = cd._motion_slow_look(cid, ms, zpic(), 5.0)
    d = cd._motion_slow_look(cid, ms, zpic(), 5.25)
    check("AU5 B78 the slow check records against an old insect picture, and no more once the fast "
          "checks rejected that picture", (a or b) and not (c or d), f"{a} {b} {c} {d}")
    ms["slow_refs"] = collections.deque([(0.0, old_insect)]); ms["slow_runs"] = {"All": 1}
    cd._motion_slow_forget(ms)
    check("AU6 B73 a light change empties the slow check's older pictures",
          not ms["slow_refs"] and not ms["slow_runs"])
    src_m = (REPO / "anycam_motion.py").read_text(encoding="utf-8")
    check("AU6 ... and the light rule calls it", 'hits.clear()\n        _motion_slow_forget(ms)          # 3.9.0 (B73)' in src_m)
    ms["cal"] = {}
    ms["cal_slow"] = ("All", 3.4, 1.0)
    cd._cal_recorded(ms, "All", "All_Cam_20261024_101010")
    ev = ms["cal"].get("All") or {}
    check("AU7 B74 a recording the slow check started gets its calibration line with the file name",
          ev.get("outcome") == "recorded (slow movement, over 5 s) → All_Cam_20261024_101010"
          and abs(ev.get("peak", 0) - 3.4) < 1e-9, str(ev))

    # AU8 C31: every zone a recording passed through, in order, in the Storage tab and the log
    ms2 = {}
    cd._motion_note_rec_zones(ms2, ["Walkway"])
    cd._motion_note_rec_zones(ms2, [None, "Patio", "Walkway"])
    cd._motion_note_rec_zones(ms2, ["Zone-Right"])
    rec_dir = SCRATCH / "au_rec"; rec_dir.mkdir(exist_ok=True)
    base_name = "Cam-Walkway-20261024-101010"
    (rec_dir / f"{base_name}-part01.mp4").write_bytes(b"x")
    ms2.update(clip_base=base_name, clip_path=rec_dir / f"{base_name}-part01.mp4")
    CAP.lines.clear()
    real_enq = cd.anycam_upload.enqueue if hasattr(cd, "anycam_upload") else None
    sys.modules["anycam_upload"].enqueue, real_enqueue = (lambda cid_, parts: None), sys.modules["anycam_upload"].enqueue
    try:
        cd._motion_finish_files("au", ms2)
    finally:
        sys.modules["anycam_upload"].enqueue = real_enqueue
    check("AU8 C31 a recording lists every zone it passed through, in order",
          Z.REC_ZONES.get(base_name) == "Walkway, Patio, Zone-Right" and ms2.get("rec_zones_dirty")
          and any("(zones: Walkway, Patio, Zone-Right)" in l for l in CAP.lines), str(CAP.lines[-2:]))
    Z.REC_ZONES.pop(base_name, None)

    # AU9 B80: back to go2rtc's copy once it delivers again, with a growing wait
    G._RELAY_FAILS.clear(); G._RELAY_DIRECT.clear(); G._PRELOADS.clear(); G._PRELOAD_SEEN.clear()
    relayed = f"rtsp://anycam:x@{G.GO2RTC_API_HOST}:{G.GO2RTC_RTSP_PORT}/s"
    for _ in range(3):
        cd._go2rtc_relay_result("ms", relayed, False)
    d1 = dict(G._RELAY_DIRECT.get("ms", {}))
    due_early = cd._relay_retry_due("ms")
    G._RELAY_DIRECT["ms"]["next"] = 0.0
    G._PRELOADS["s"] = "ms"; G._PRELOAD_SEEN["s"] = (5000, 1)     # no new bytes in the last pass
    due_stale = cd._relay_retry_due("ms")
    G._PRELOAD_SEEN["s"] = (9000, 0)                              # new bytes
    due_live = cd._relay_retry_due("ms")
    real_ready = G._GO2RTC_READY
    G._GO2RTC_READY = True
    try:
        will = cd._go2rtc_will_relay("ms", "rtsp://10.0.0.22:554/11")
    finally:
        G._GO2RTC_READY = real_ready
    G._RELAY_FAILS["ms"] = G.RELAY_FAIL_LIMIT - 1
    cd._go2rtc_relay_result("ms", relayed, False)                 # the retry failed too
    d2 = dict(G._RELAY_DIRECT.get("ms", {}))
    cd._go2rtc_relay_result("ms", relayed, True)                  # later it works
    check("AU9 B80 after 3 failures: direct, retried only after the wait and when go2rtc has new video",
          d1.get("round") == 0 and not due_early and not due_stale and due_live and will)
    check("AU9 ... a failed retry waits longer (1 then 2 min); a success goes back for good",
          d2.get("round") == 1 and d2["next"] - time.monotonic() > 100 and "ms" not in G._RELAY_DIRECT
          and "ms" not in G._RELAY_FAILS, str(d2))
    G._PRELOADS.clear(); G._PRELOAD_SEEN.clear()

    # AU10 B58: the third stream from the brand table
    hik = ["/Streaming/Channels/101", "/Streaming/Channels/102", "/Streaming/Channels/103"]
    dah = ["/cam/realmonitor?channel=1&subtype=0", "/cam/realmonitor?channel=1&subtype=1",
           "/cam/realmonitor?channel=1&subtype=2"]
    g = cd._third_stream_guess
    check("AU10 B58 main and sub one number apart give the next, only when the brand table lists it",
          g("rtsp://10.0.0.33:554/Streaming/Channels/101", "rtsp://10.0.0.33:554/Streaming/Channels/102", hik)
          == "/Streaming/Channels/103"
          and g("rtsp://10.0.0.5:554" + dah[0], "rtsp://10.0.0.5:554" + dah[1], dah) == dah[2]
          and g("rtsp://10.0.0.5:554" + dah[0], "rtsp://10.0.0.5:554" + dah[1], dah[:2]) is None
          and g("rtsp://x/a1/b1", "rtsp://x/a2/b2", ["/a3/b3"]) is None
          and g("rtsp://x/h264Preview_01_main", "rtsp://x/h264Preview_01_sub", []) is None)
    csrc = (REPO / "anycam_credentials.py").read_text(encoding="utf-8")
    check("AU10 ... checked with one request, paced, using the password that worked",
          "_third_stream_guess(url, sub_url" in csrc and '"third-stream check"' in csrc)

    # AU11 B63: the RTSP server name names the brand; the scan paces ONVIF then RTSP
    cam = {"name": "IPCAM", "rtsp_server_header": "Hipcam RealServer/V1.0"}
    cd._identify_camera_brand(cam)
    check("AU11 B63 the RTSP server name identifies a camera whose ONVIF name says nothing",
          cam.get("manufacturer") == "Hipcam/Microseven", str(cam.get("manufacturer")))
    waits = []

    async def fake_wait(ip, s_, label=""):
        waits.append((ip, s_, label))
    with _Swap(_throttle_wait_if_needed=fake_wait, onvif_probe_no_login=lambda url: ("login", []),
               _rtsp_options_fingerprint=lambda ip, port: {"server_header": "Hipcam RealServer/V1.0"}):
        await cd._scan_onvif_first("10.0.0.22", {"xaddrs": "http://10.0.0.22:8080/onvif/device_service"},
                                   {"ip": "10.0.0.22"}, {}, asyncio.get_event_loop())
    check("AU11 ... the scan's ONVIF request and RTSP check take turns 5 s apart",
          [w[1] for w in waits] == [5.0, 5.0] and "ONVIF" in waits[0][2] and "RTSP" in waits[1][2], str(waits))

    # AU12 B62: the playback report's log line
    line = cd._live_play_line("ms", "card", {"kind": "playback", "mode": "WebRTC", "seconds": 20, "width": 1280,
                                             "height": 720, "fps": 19.5, "dropped": 10, "freezes": 3,
                                             "freeze_s": 4.25, "lost": 12, "kbps": 2010, "bogus": "x",
                                             "jitter_ms": "nan"})
    check("AU12 B62 LIVE-PLAY: numbers only, unknown fields and text dropped",
          line.startswith("LIVE-PLAY [ms]: card: WebRTC after 20 s, 1280x720, 19.5 pictures/s")
          and "freezes 3" in line and "lost 12" in line and "bogus" not in line and "jitter" not in line, line)
    cd.CAMERAS["ms"] = camera(id="ms")
    CAP.lines.clear()
    r = await cd.api_live_diag(_req("POST", "/api/live_diag", {"camera_id": "ms", "where": "enhanced view",
                                    "diag": {"kind": "playback", "mode": "MSE", "decoded": 600, "behind_s": 12.5}}))
    check("AU12 ... the endpoint logs it", r.status == 200
          and any("LIVE-PLAY [ms]: enhanced view: MSE" in l and "12.5 s behind" in l for l in CAP.lines))

    # AU13-AU16 C30: the headlight pause, through the real motion feed
    started = []

    async def fake_start(cid_, cam_, url_):
        started.append(cid_); cd._MOTION[cid_]["recording"] = True
    Z.set_zones(cid, None)
    real_start, real_url = cd._start_recording, cd.build_authenticated_url
    cd._start_recording = fake_start
    cd.build_authenticated_url = lambda c_: "rtsp://x"

    def fresh():
        cd._MOTION.clear(); cd._MOTION_CFG.clear(); started.clear()
        cd._MOTION_CFG[cid] = {"level": 100}
        m_ = cd._motion_state(cid); m_["enabled"] = True
        cd._motion_reset_prev(cid)
        return m_

    async def play(frames, t0=0):
        for k, f in enumerate(frames, start=1):
            cd._motion_feed(cid, f, 1000.0 + (t0 + k) * 0.25, stream_t=(t0 + k) / 4)
            await asyncio.sleep(0)
    rows = range(0, H // 2)
    lawn = [y * W + x for y in rows for x in range(W)]
    lit = rnd.sample(lawn, int(0.04 * W * H))                    # scattered: 4% of the picture
    lit2 = lit + rnd.sample(lawn, int(0.02 * W * H))
    quiet = lambda n: [pic() for _ in range(n)]
    beam = [pic(bright=lit, delta=45)] * 2 + [pic(bright=lit2, delta=45)] * 2
    ms = fresh(); CAP.lines.clear()
    await play(quiet(8) + beam + [pic(bright=lit2, delta=45)] * 6 + quiet(10))
    check("AU13 C30 a headlight (scattered cells brighten from a quiet picture): paused, not recorded",
          not started and any("a passing light" in l for l in CAP.lines), str([l for l in CAP.lines if "Motion" in l][-3:]))
    ms = fresh()
    walk = [pic([(5 + 4 * k, 20, 4, 10)]) for k in range(12)]
    await play(quiet(8) + walk)
    check("AU14 C30 a solid bright shape (a person in light clothes under infrared): no pause, recorded",
          started == [cid] and not ms.get("lp"))
    ms = fresh()
    dark_in = [cd._motion_thumb_gray(bytes(max(0, v - 60) if i in set(lit) else v for i, v in enumerate(base)))]
    await play(quiet(8) + dark_in * 3)
    check("AU15 C30 a darker-only change never starts a pause", not ms.get("lp") and not ms.get("lp_last"))
    ms = fresh()
    await play(quiet(4) + [pic([(30, 30, 10, 10)])] * 2 + [pic([(30, 30, 10, 10)], bright=lit, delta=45)])
    check("AU15 ... nor does a brightening right after other movement (quiet before is required)",
          not ms.get("lp"))
    ms = fresh()
    ms["chroma"] = 0.5; ms["night"] = True
    await play(quiet(8) + beam[:2])
    paused = bool(ms.get("lp"))
    ms["chroma"] = 7.0                                            # the camera turned to colour
    await play([pic(bright=lit, delta=45)], t0=20)
    check("AU16 C30 the camera turning from infrared to colour ends the pause (a light switched on)",
          paused and not ms.get("lp"))
    ms = fresh()
    await play(quiet(8) + beam + quiet(4))
    last = ms.get("lp_last")
    pre_now = cd._motion_light_preroll(ms, last["end_m"] + 0.5) if last else 0
    pre_later = cd._motion_light_preroll(ms, last["end_m"] + 5.0) if last else 0
    check("AU16 ... a recording right after a pause starts before it; later ones keep 3 s",
          last and pre_now > cd.MOTION_PREROLL_S and pre_later == cd.MOTION_PREROLL_S, f"{pre_now} {pre_later}")
    cd._start_recording, cd.build_authenticated_url = real_start, real_url
    cd._MOTION.clear(); cd._MOTION_CFG.clear(); cd.CAMERAS.clear()


# ── AV. 3.9.0-rc2.0: the light pause's end (B84), a short look before recording (B85) ──
async def test_390_rc2():
    print("\n[AV] 3.9.0-rc2.0 headlights after the pause, the 1 s look before a recording")
    import random as _r
    real_ref = cd.MOTION_REF_S
    cd.MOTION_REF_S = 1.0          # earlier sections shorten it and leave it so
    W, H = cd.MOTION_GRID
    rnd = _r.Random(7)
    base = bytearray(rnd.randrange(60, 200) for _ in range(W * H))

    def pic(blocks=(), bright=None, delta=0, noise=True):
        b = bytearray(base)
        for x, y, w, h in blocks:
            for yy in range(y, y + h):
                for xx in range(x, x + w):
                    b[yy * W + xx] = 255
        for i in (bright or []):
            b[i] = max(0, min(255, b[i] + delta))
        if noise:
            b[rnd.randrange(len(b))] ^= 1
        return cd._motion_thumb_gray(bytes(b))
    cid = "av"
    cd.CAMERAS.clear(); cd.CAMERAS[cid] = camera(id=cid)
    Z = sys.modules["anycam_zones"]
    Z.set_zones(cid, None)
    started = []

    async def fake_start(cid_, cam_, url_):
        started.append((cid_, cd._MOTION[cid_].get("judge_zone"), cd._MOTION[cid_].get("held_s")))
        cd._MOTION[cid_]["recording"] = True
    real_start, real_url = cd._start_recording, cd.build_authenticated_url
    cd._start_recording = fake_start
    cd.build_authenticated_url = lambda c_: "rtsp://x"
    clock = {"k": 0}

    def fresh():
        cd._MOTION.clear(); cd._MOTION_CFG.clear(); started.clear()
        cd._MOTION_CFG[cid] = {"level": 100}
        m_ = cd._motion_state(cid); m_["enabled"] = True
        cd._motion_reset_prev(cid)
        clock["k"] = 0
        return m_

    async def play(frames, colour=None):
        for f in frames:
            clock["k"] += 1
            k = clock["k"]
            if colour is not None:
                cd._motion_colour(cid, colour(k), 1000.0 + k * 0.25, k)
            cd._motion_feed(cid, f, 1000.0 + k * 0.25, stream_t=k / 4)
            await asyncio.sleep(0)
    quiet = lambda n: [pic() for _ in range(n)]
    walk = [pic([(5 + 3 * k, 20, 4, 10)]) for k in range(14)]

    # AV1 B85: a moving person records, MOTION_HOLD_S after the confirming picture
    ms = fresh()
    await play(quiet(8) + walk[:3])
    early = list(started)
    await play(walk[3:])
    check("AV1 B85 a person walking still records, after the short look",
          not early and len(started) == 1 and started[0][2] is not None
          and started[0][2] >= cd.MOTION_HOLD_S - 0.01, str(started))
    pre = cd._motion_light_preroll({"held_s": 1.25}, 5000.0)
    check("AV1 ... the pre-roll grows by the wait, so the file still starts 3 s before the movement",
          abs(pre - (cd.MOTION_PREROLL_S + 1.25)) < 1e-6, str(pre))

    # AV2 B85: a lamp switching on (one-sided, then still) is not recorded
    ms = fresh(); CAP.lines.clear()
    lamp = [(40, 4, 8, 12)]
    await play(quiet(8) + [pic(lamp)] * 16)
    check("AV2 B85 a light switching on (brighter only, then still): not recorded",
          not started and any("a light switched on or off" in l for l in CAP.lines),
          str([l for l in CAP.lines if "Motion" in l][-3:]))
    ms = fresh()
    await play(quiet(8) + [pic(lamp)] * 3 + [pic(lamp + [(5 + 3 * k, 30, 4, 8)]) for k in range(12)])
    check("AV2 ... the animal that switched it on, still moving, is recorded", len(started) == 1)

    # AV3 B85: the camera switching from infrared to colour during the look
    ms = fresh(); CAP.lines.clear()
    await play(quiet(8) + walk[:3], colour=lambda k: 0.5)
    await play(walk[3:8], colour=lambda k: 3.0)
    check("AV3 B85 the camera switching between infrared and colour cancels the start",
          not started and any("switched between infrared and colour" in l for l in CAP.lines))

    # AV4 B85: a light pause that begins during the look cancels the start
    ms = fresh(); CAP.lines.clear()
    await play(quiet(8) + walk[:3])
    ms["lp"] = {"t0": clock["k"] / 4, "first": clock["k"] / 4, "start_m": 0.0, "quiet": 0, "chroma0": None}
    await play([pic()])
    check("AV4 B85 a passing light that begins during the look: not recorded",
          not started and ms.get("hold") is None
          and any("a passing light followed" in l for l in CAP.lines))

    # AV5 B85: the one-picture rule ignores a lit lawn; the hit counts twice
    rows = range(0, H // 2)
    lawn = [y * W + x for y in rows for x in range(W)]
    lit = rnd.sample(lawn, int(0.05 * W * H))
    ms = fresh(); CAP.lines.clear()
    await play(quiet(8) + [pic(bright=lit, delta=45)] + [pic(bright=lit[:40], delta=45)] + quiet(10))
    check("AV5 B85 one picture of a lit lawn (headlights) does not record at once",
          not started, str([l for l in CAP.lines if "Motion" in l][-3:]))
    ms = fresh(); CAP.lines.clear()
    await play(quiet(8) + [pic([(5, 5, 12, 10)])] + quiet(12))
    check("AV5 ... a solid shape in one picture (a cat dashing past) still records",
          len(started) == 1)
    check("AV5 ... and the log no longer calls that picture \"one picture only\"",
          not any("in one picture only" in l for l in CAP.lines), str(CAP.lines[-3:]))

    # AV6 B84: the slow check keeps no lit picture as its reference
    ms = fresh()
    ms["slow_refs"].append((0.0, pic()))
    ms["light_until"] = 10.0
    moved = cd._motion_slow_look(cid, ms, pic(), 5.0)
    check("AV6 B84 during a pause the slow check keeps no picture", not moved and not ms["slow_refs"])

    # AV7 B84: the light still moving after a pause continues it, with no quiet picture before
    def after_pause(last):
        m_ = {"lp_last": last, "cmp": (4.0, 1.0, 45.0, 0.1),        # scattered, brighter
              "lp_hist": collections.deque([(10.5, 3.0, 0.5, 0.9), (10.75, 3.0, 0.5, 0.9)])}
        return cd._motion_light_pause(cid, m_, 11.0), m_
    CAP.lines.clear()
    went_on, m_on = after_pause({"end": 10.0, "first": 8.0, "start_m": 0.0, "end_m": 0.0})
    fresh_start, _m = after_pause(None)
    check("AV7 B84 the light still moving right after a pause continues it (no quiet picture needed)",
          went_on and m_on.get("lp") is not None and any("still moving" in l for l in CAP.lines)
          and not fresh_start, str(CAP.lines[-2:]))

    # AV8 B84: a new detector run clears the pause state (its clock starts at 0)
    ms["lp_last"] = {"end": 300.0, "first": 290.0, "start_m": 0.0, "end_m": 0.0}
    ms["hold"] = {"t": 1.0}
    cd._motion_reset_prev(cid)
    check("AV8 B84 a detector restart clears the pause and a waiting start",
          ms.get("lp") is None and ms.get("lp_last") is None and ms.get("hold") is None)

    src = (REPO / "anycam_motion.py").read_text(encoding="utf-8")
    check("AV9 the detector hands every picture's colour to _motion_colour",
          "_motion_colour(camera_id, _motion_chroma(px[luma:]), now_m, frames)" in src)
    check("AV9 the buffer keeps the wait too",
          "MOTION_BUF_KEEP_S = MOTION_PREROLL_S + LIGHT_PAUSE_TOTAL_S + 1.0 + MOTION_HOLD_S" in src)
    cd._start_recording, cd.build_authenticated_url = real_start, real_url
    cd._MOTION.clear(); cd._MOTION_CFG.clear(); cd.CAMERAS.clear()
    cd.MOTION_REF_S = real_ref


# ── AW. 4.0.0 (C32): the object engine ───────────────────────────────────────
async def test_400():
    print("\n[AW] 4.0.0 the object engine: objects, tracking, zones, insects, settings")
    import random as _r
    O = sys.modules["anycam_objects"]
    Z = sys.modules["anycam_zones"]
    real_ref = cd.MOTION_REF_S
    cd.MOTION_REF_S = 1.0
    W, H = cd.MOTION_GRID
    rnd = _r.Random(9)
    base = bytearray(rnd.randrange(60, 200) for _ in range(W * H))

    def pic(blocks=(), value=255, noise=True):
        b = bytearray(base)
        for x, y, w, h in blocks:
            for yy in range(y, y + h):
                for xx in range(x, x + w):
                    b[yy * W + xx] = value
        if noise:
            b[rnd.randrange(len(b))] ^= 1
        return cd._motion_thumb_gray(bytes(b))

    # AW1 grouping: a gap of one cell joins, a wide gap separates
    flags = bytearray(W * H)
    for x in (2, 3, 5, 6, 30, 31):          # 2-3 and 5-6 one cell apart; 30-31 far
        flags[10 * W + x] = 1
    objs = O.find_objects(bytes(flags), bytes(W * H), bytes([9]) * (W * H), (W, H))
    check("AW1 changed cells near each other are one object, far ones another",
          sorted(o["n"] for o in objs) == [2, 4], str([o["n"] for o in objs]))
    check("AW1 ... an object's feet are the bottom middle of its box",
          max(objs, key=lambda o: o["n"])["foot"] == (4, 10))

    # AW2 tracking: moving is confirmed after 3 pictures; standing still never
    def blob(x, y, n=6, bright=1.0, fill=0.8):
        return {"n": n, "box": (x, y, x + 2, y + 2), "cx": x + 1.0, "cy": y + 1.0, "foot": (x + 1, y + 2),
                "bright": bright, "delta": 40.0, "fill": fill, "cells": []}
    st = {}
    seen = []
    for k in range(3):
        seen = O.track(st, [blob(10 + 3 * k, 20)], k * 0.25, (W, H))
    check("AW2 an object moving over 3 pictures is confirmed", seen and seen[0]["confirmed"])
    st = {}
    for k in range(6):
        seen = O.track(st, [blob(10, 20)], k * 0.25, (W, H))
    check("AW2 ... one that does not move (a lamp switching on) is not", seen and not seen[0]["confirmed"])
    st = {}
    O.track(st, [blob(10, 20)], 0.0, (W, H), counts=lambda o: False)
    check("AW2 ... an object that does not count where it is starts no track", not st["tracks"])
    check("AW2 ... a confirmed object is kept 3 s unseen, an unconfirmed one 1 s",
          O.OBJ_FOLLOW_S == 3.0 and O.OBJ_DROP_S == 1.0)
    check("AW2 the sensitivity sets the smallest object: 10% at 1, 0.05% at 100, smaller when higher",
          abs(O.obj_min_pct(1) - 10.0) < 1e-9 and abs(O.obj_min_pct(100) - 0.05) < 1e-6
          and O.obj_min_pct(63) > O.obj_min_pct(90) > O.obj_min_pct(115) >= 0.02)

    # AW3 through the real motion feed
    cid = "aw"
    cd.CAMERAS.clear(); cd.CAMERAS[cid] = camera(id=cid)
    Z.set_zones(cid, None)
    started = []

    async def fake_start(cid_, cam_, url_):
        started.append(cd._MOTION[cid_].get("judge_zone"))
        cd._MOTION[cid_]["recording"] = True
    real_start, real_url = cd._start_recording, cd.build_authenticated_url
    cd._start_recording = fake_start
    cd.build_authenticated_url = lambda c_: "rtsp://x"
    clock = {"k": 0}

    def fresh(level=63, night=False):
        cd._MOTION.clear(); cd._MOTION_CFG.clear(); started.clear()
        cd._MOTION_CFG[cid] = {"level": level, "engine": "objects"}
        m_ = cd._motion_state(cid); m_["enabled"] = True
        cd._motion_reset_prev(cid)
        m_["night"] = night
        clock["k"] = 0
        return m_

    async def play(frames):
        for f in frames:
            clock["k"] += 1
            cd._motion_feed(cid, f, 1000.0 + clock["k"] * 0.25, stream_t=clock["k"] / 4)
            await asyncio.sleep(0)
    quiet = lambda n: [pic() for _ in range(n)]
    walk = [pic([(4 + 2 * k, 18, 5, 12)], value=20) for k in range(16)]     # dark, 60 cells, 2%
    ms = fresh()
    await play(quiet(8) + walk)
    check("AW3 a person walking records on the object engine", len(started) == 1 and ms["engine"] == "objects",
          str(started))
    ms = fresh()
    await play(quiet(8) + [pic([(40, 4, 8, 12)])] * 16)
    check("AW3 ... a lamp switching on does not", not started)
    ms = fresh(level=63)
    small = [pic([(4 + 2 * k, 18, 1, 1)], value=20) for k in range(16)]       # 1 cell: 0.03%
    await play(quiet(8) + small)
    check("AW3 ... an object under the size the sensitivity sets does not", not started)
    insect = [pic([(5 + 5 * k, 10, 3, 3)]) for k in range(10)]                 # bright, solid, quick, 0.3%
    ms = fresh(level=100, night=True)
    await play(quiet(8) + insect + quiet(8))
    at_night = list(started)
    ms = fresh(level=100, night=False)
    await play(quiet(8) + insect + quiet(8))
    check("AW3 ... at night a small, solid, brighter-only object is an insect: not recorded (by day it is)",
          not at_night and len(started) == 1, f"{at_night} {started}")

    # AW4 B75: while recording, a confirmed object is followed below any size
    ms = fresh()
    await play(quiet(8) + walk[:12])
    rec_before = ms["recording"]
    last = ms["last_motion"]
    shrink = [pic([(28 + 2 * k, 26, 2, 2)], value=20) for k in range(4)]      # 4 cells, under the size
    await play(shrink)
    check("AW4 B75 a confirmed object is followed while it records, below the size",
          rec_before and ms["last_motion"] > last)

    # AW5 the zone at the object's feet starts the recording
    zone = {"zones": [{"name": "Lawn", "points": [[0, 0.5], [1, 0.5], [1, 1], [0, 1]], "level": 63,
                       "closed": True},
                      {"name": "Sky", "points": [[0, 0], [1, 0], [1, 0.5], [0, 0.5]], "level": 63,
                       "closed": True}], "zones_only": True}
    Z.set_zones(cid, zone)
    W2, H2 = cd._motion_grid(cid)
    base2 = bytearray(rnd.randrange(60, 200) for _ in range(W2 * H2))

    def pic2(x, y, w, h):
        b = bytearray(base2)
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                b[yy * W2 + xx] = 20
        b[rnd.randrange(len(b))] ^= 1
        return cd._motion_thumb_gray(bytes(b))
    ms = fresh()
    await play([pic2(0, 0, 1, 1) for _ in range(8)] + [pic2(10 + 3 * k, 30, 8, 24) for k in range(14)])
    check("AW5 an object belongs to the zone at its feet (a person standing on the lawn, head in the sky zone)",
          started == ["Lawn"], str(started))
    Z.set_zones(cid, None)

    # AW6 settings
    clean, errors = cd._motion_validate({**cd.MOTION_DEFAULTS, "engine": "objects"})
    bad, errors_bad = cd._motion_validate({**cd.MOTION_DEFAULTS, "engine": "magic"})
    check("AW6 the engine is a setting: objects accepted, anything else refused",
          not errors and clean["engine"] == "objects" and errors_bad)
    cd._MOTION_CFG.clear(); cd._MOTION_CFG[cid] = {"engine": "objects"}
    real_global = cd.CFG_MOTION_GLOBAL
    with _Swap():
        cd.CFG_MOTION_GLOBAL = True
        g_engine = cd._motion_cfg(cid)["engine"]
        cd.CFG_MOTION_GLOBAL = real_global
    check("AW6 ... and stays each camera's own choice with the global settings on", g_engine == "objects")
    check("AW6 ... the classic engine is the default", cd.MOTION_DEFAULTS["engine"] == "classic"
          and cd._motion_engine("other") == "classic")

    # AW7 answer 14: still pictures only
    ms = fresh()
    ms["detector_live"] = False; ms["snap_cmp_t"] = 5.0
    kind_snap = cd._motion_detector_kind(cid)
    ms["detector_live"] = True
    check("AW7 a camera judged from still pictures is reported as reduced; the live stream as live",
          kind_snap == "snapshots" and cd._motion_detector_kind(cid) == "live")
    check("AW7 ... the light hold is 1 s longer on the object engine (the picture settling)",
          cd._motion_light_hold_s({"engine": "objects"}) == cd.MOTION_LIGHT_HOLD_S + 1.0
          and cd._motion_light_hold_s({"engine": "classic"}) == cd.MOTION_LIGHT_HOLD_S)
    src = (REPO / "Dockerfile").read_text(encoding="utf-8")
    check("AW8 the new file is in the image and the module list",
          "anycam_objects.py" in src and "anycam_objects.py" in sys.modules["anycam_modules"].MODULES)
    cd._start_recording, cd.build_authenticated_url = real_start, real_url
    cd._MOTION.clear(); cd._MOTION_CFG.clear(); cd.CAMERAS.clear()
    cd.MOTION_REF_S = real_ref


# ── AX. 4.1.0: one Scans menu (D6), Back to Cameras in the status bar (D7) ───
async def test_410():
    print("\n[AX] 4.1.0 the Scans menu, Deeper Scan on chosen hosts, Back to Cameras")
    S = sys.modules["anycam_scan"]
    from aiohttp import web as _web
    from aiohttp.test_utils import TestClient, TestServer
    check("AX1 Deeper Scan scans ports 1-10,000, Scan All Ports every port",
          S.PSCAN_PORTS["deeper"][0] == "-p1-10000" and S.PSCAN_PORTS["all"][0] == "-p-")

    # AX2 the API: a mode, a queue for a Deeper Scan, Cancel stops the queue
    ran, cards = [], []

    async def fake_port_scan(ip, mode="all"):
        ran.append((ip, mode))
        cd.PSCAN["results"] = [{"port": 8000, "proto": "tcp", "service": "http", "product": "cam"}]
        if ip == "10.0.0.51":
            cd.PSCAN["cancelled"] = True      # Cancel pressed during the first host

    async def fake_cards(by_ip):
        cards.append(dict(by_ip))
        return ["10.0.0.50_8000"]
    real_cards = S.deeper_scan_cards
    S.deeper_scan_cards = fake_cards
    app = _web.Application()
    app.router.add_post("/api/pscan/start", cd.api_pscan_start)
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        with _Swap(run_port_scan=fake_port_scan):
            cd.PSCAN["running"] = False
            r = await client.post("/api/pscan/start", json={"ip": "10.0.0.50", "mode": "magic"})
            check("AX2 an unknown scan mode is refused", r.status == 400)
            r = await client.post("/api/pscan/start", json={"ip": "10.0.0.50", "mode": "deeper"})
            for _ in range(50):
                await asyncio.sleep(0.01)
                if not cd.PSCAN["running"] and ran:
                    break
            check("AX2 a Deeper Scan of one host runs as a queue, ports 1-10,000, then looks for cameras",
                  r.status == 200 and ran == [("10.0.0.50", "deeper")] and cards
                  and list(cards[0]) == ["10.0.0.50"] and "1 new camera card" in cd.PSCAN["message"],
                  f"{ran} {cards} {cd.PSCAN['message']}")
            ran.clear(); cards.clear()
            cd.PSCAN["running"] = False
            r = await client.post("/api/pscan/start", json={"ips": ["10.0.0.51", "10.0.0.52"], "mode": "deeper"})
            for _ in range(50):
                await asyncio.sleep(0.01)
                if not cd.PSCAN["running"] and ran:
                    break
            check("AX2 ... Cancel stops the rest of the queue, and no cameras are looked for",
                  ran == [("10.0.0.51", "deeper")] and not cards and cd.PSCAN["message"] == "Cancelled.",
                  f"{ran} {cards}")
    finally:
        await client.close()
        S.deeper_scan_cards = real_cards
        cd.PSCAN["running"] = False
        cd.PSCAN["cancelled"] = False

    # AX3 the open ports become cards through the scan's own probes
    probed, saved = [], []

    async def fake_probe(ip, port, hostname, initial, prev, verdict, reason, loop, host_meta=None):
        probed.append((ip, port))
        return {"id": f"{ip}_{port}", "ip": ip, "port": port, "protocol": "RTSP", "status": "ready",
                "name": "cam", "stream_url": "rtsp://x"}
    with _Swap(_probe_host_port=fake_probe, save_cameras=lambda: saved.append(1)):
        cd.CAMERAS.clear()
        real_pending = S.PENDING_CAMERAS
        S.PENDING_CAMERAS = None
        try:
            new = await S.deeper_scan_cards({"10.0.0.60": [{"port": 8554, "service": "rtsp", "product": ""}],
                                             "10.0.0.61": []})
        finally:
            S.PENDING_CAMERAS = real_pending
    check("AX3 Deeper Scan on chosen hosts: a camera on an open port gets its card, saved at once",
          new == ["10.0.0.60_8554"] and probed == [("10.0.0.60", 8554)] and "10.0.0.60_8554" in cd.CAMERAS
          and saved, f"{new} {probed}")
    cd.CAMERAS.clear()

    # AX4 a scan counts its new cameras, so the Scans menu can show the cameras at the first one
    real_pending = S.PENDING_CAMERAS
    S.PENDING_CAMERAS = {}
    cd.CAMERAS["old_554"] = {"id": "old_554"}
    try:
        cd._publish_scan_card({"id": "old_554"})
        first = cd.SCAN_STATE.get("new_cameras")
        cd._publish_scan_card({"id": "new_554"})
        check("AX4 the scan status counts the new cameras it found (a known one is not new)",
              first == 0 and cd.SCAN_STATE.get("new_cameras") == 1)
    finally:
        S.PENDING_CAMERAS = real_pending
        cd.CAMERAS.clear()

    # AX5 the page
    html = cd.build_html()
    head = html[html.index("<header"):html.index("</header>")]
    check("AX5 D6 the header has Scans, and no Deeper Scan box or Scan Network button",
          "&#x1F50E; Scans</button>" in head and "broad-sweep" not in head and 'id="scan-btn"' not in head)
    pv = html[html.index('id="pscan-view"'):html.index('id="add-view"')]
    check("AX5 ... the Scans menu: Deeper Scan and Scan All Ports start grey; Rescan Entire System with its box",
          'id="ps-deeper" onclick="startPortScan(\'deeper\')" disabled' in pv
          and 'id="ps-start" onclick="startPortScan(\'all\')" disabled' in pv
          and 'id="broad-sweep"' in pv and 'onclick="startScan(true)"' in pv and "Rescan Entire System" in pv)
    check("AX5 D7 Back to Cameras is in the status bar, once, and in no menu",
          html.count("Back to Cameras</button>") == 1 and 'id="status-back"' in html
          and html.index('id="status-back"') > html.index('id="status-bar"')
          and html.index('id="status-back"') < html.index('id="status-msg"'))
    check("AX5 ... the status bar wraps on a narrow screen (rule 10)",
          "min-height:30px;\n             flex-wrap:wrap" in html)


# ── AY. 4.1.1: shaking shadows (B87), headlights through the slow check (B88) ──
async def test_411():
    print("\n[AY] 4.1.1 net travel for objects, the light test in the slow check, dash names")
    import random as _r
    O = sys.modules["anycam_objects"]
    W, H = cd.MOTION_GRID

    def blob(x, y):
        return {"n": 6, "box": (x, y, x + 2, y + 2), "cx": x + 1.0, "cy": y + 1.0, "foot": (x + 1, y + 2),
                "bright": 0.5, "delta": 30.0, "fill": 0.6, "cells": []}
    st, seen = {}, []
    for k, x in enumerate((25, 32, 25, 32, 25)):          # out and back, as the shadow at 07:26:59
        seen = O.track(st, [blob(x, 20)], k * 0.25, (W, H))
    check("AY1 B87 an object that moves out and back (a shaking shadow) is not confirmed",
          seen and not seen[0]["confirmed"], str(seen and seen[0]["travel"]))
    st = {}
    for k, x in enumerate((10, 13, 16)):
        seen = O.track(st, [blob(x, 20)], k * 0.25, (W, H))
    check("AY1 ... one that keeps going is", seen and seen[0]["confirmed"])

    src = (REPO / "anycam_motion.py").read_text(encoding="utf-8")
    check("AY4 recording names: dashes only, the time joined by a dash",
          'time.strftime("%Y%m%d-%H%M%S")' in src and '-part%02d.mp4' in src and '_part%02d' not in src)
    Z = sys.modules["anycam_zones"]
    Z.REC_ZONES["Cam-Lawn-20261026-101010"] = "Lawn"
    Z.REC_ZONES["Lawn_Cam_20261020_101010"] = "Lawn"
    check("AY4 ... the Storage tab finds zones for new and old names",
          Z.rec_zone_for("Cam-Lawn-20261026-101010-part02.mp4") == "Lawn"
          and Z.rec_zone_for("Lawn_Cam_20261020_101010_part02.mp4") == "Lawn")
    Z.REC_ZONES.pop("Cam-Lawn-20261026-101010", None); Z.REC_ZONES.pop("Lawn_Cam_20261020_101010", None)
    html = cd.build_html()
    check("AY5 4.1.2 (C34) the recording border has its style, and stays still for reduced motion",
          ".camera-card.card-rec{border-color:var(--red);animation:recpulse" in html
          and "prefers-reduced-motion:reduce" in html)
    check("AY5 ... 4.5.0 (C37) Enhanced View's bar has the Quality menu, and no Live menu (C36)",
          'id="focus-quality" onchange="qualitySet(this.value)"' in html
          and 'id="focus-quality-box"' in html and 'focus-live-mode' not in html)
    G = sys.modules["anycam_go2rtc"]
    lv = G._go2rtc_quality_levels({"stream_url": "rtsp://u:p@10.0.0.9/main", "stream_codec": "HEVC",
                                   "stream_width": 2560, "stream_height": 1440,
                                   "sub_stream_url": "rtsp://u:p@10.0.0.9/sub", "sub_stream_codec": "h264",
                                   "sub_stream_width": 704, "sub_stream_height": 480})
    check("AY6 4.5.0 (C37) a camera's streams as quality levels: best first, size and codec, no address",
          lv == [{"profile": 0, "width": 2560, "height": 1440, "codec": "hevc"},
                 {"profile": 1, "width": 704, "height": 480, "codec": "h264"}]
          and "rtsp" not in json.dumps(lv), json.dumps(lv))
    check("AY6 ... a WebRTC camera has one level",
          G._go2rtc_quality_levels({"display": "webrtc"}) == [{"profile": 0, "width": None, "height": None, "codec": ""}])
    line = G._live_quality_line("cam1", "enhanced view", {"kind": "quality", "from": "High · 2560x1440",
                                "to": "Low · 704x480", "auto": True, "why": "10 of the last 15 s were poor (no new picture 10 s)"})
    check("AY6 ... the log line for a quality change",
          line == "LIVE-QUALITY [cam1]: enhanced view: High · 2560x1440 -> Low · 704x480 "
                  "(automatic: 10 of the last 15 s were poor (no new picture 10 s))", line)
    focus_src = (REPO / "anycam_focus.py").read_text(encoding="utf-8")
    check("AY6 ... Enhanced View's stream answer carries the levels",
          '"levels": anycam_go2rtc._go2rtc_quality_levels(camera)' in focus_src)


async def test_420():
    print("\n[AZ] 4.2.0 no outside servers (B92), the add-on's own addresses (B93), B82, B83")
    N = sys.modules["anycam_net"]
    G = sys.modules["anycam_go2rtc"]
    S = sys.modules["anycam_scan"]
    sample = json.dumps([
        {"ifname": "lo", "addr_info": [{"family": "inet", "local": "127.0.0.1"}]},
        {"ifname": "eth0", "addr_info": [{"family": "inet", "local": "192.168.50.10"},
                                         {"family": "inet6", "local": "fe80::1"},
                                         {"family": "inet6", "local": "2a01:4f8::5"}]},
        {"ifname": "docker0", "addr_info": [{"family": "inet", "local": "172.30.232.1"}]},
        {"ifname": "hassio", "addr_info": [{"family": "inet", "local": "172.30.32.1"}]},
        {"ifname": "veth12ab", "addr_info": [{"family": "inet", "local": "172.17.0.2"}]},
        {"ifname": "ztabc123", "addr_info": [{"family": "inet", "local": "172.20.5.6"},
                                             {"family": "inet6", "local": "fd00:1::6"}]},
        {"ifname": "wg0", "addr_info": [{"family": "inet", "local": "100.64.1.2"}]},
        {"ifname": "wan", "addr_info": [{"family": "inet", "local": "1.2.3.4"}]},
        {"ifname": "odd", "addr_info": [{"family": "inet", "local": "172.30.33.9"}]},
    ])
    pairs = N.parse_ip_addr_json(sample)
    got = N.private_addresses(pairs)
    check("AZ1 B93 the add-on offers its private addresses, 172.16/12 ones too (a VPN), and CGNAT",
          got == ["192.168.50.10", "172.20.5.6", "fd00:1::6", "100.64.1.2"], str(got))
    check("AZ1 ... never loopback, link-local, public, Docker or Home Assistant's internal networks",
          not {"127.0.0.1", "fe80::1", "2a01:4f8::5", "1.2.3.4", "172.30.232.1", "172.30.32.1",
               "172.17.0.2", "172.30.33.9"} & set(got))
    check("AZ1 ... bad or empty ip output gives no addresses",
          N.parse_ip_addr_json("not json") == [] and N.parse_ip_addr_json("") == [])
    real_ia = N.interface_addresses
    N.interface_addresses = lambda max_age=0: pairs
    try:
        own = N.own_private_addresses()
        first = N.first_private_ipv4()
    finally:
        N.interface_addresses = real_ia
    check("AZ1 ... IPv4 first", own == ["192.168.50.10", "172.20.5.6", "100.64.1.2", "fd00:1::6"]
          and first == "192.168.50.10", f"{own} {first}")

    conf = json.loads(cd._go2rtc_config(["192.168.50.10", "172.20.5.6"]))
    check("AZ2 B92 go2rtc asks no STUN server; B93 it offers only the add-on's addresses",
          conf["webrtc"]["ice_servers"] == [] and conf["webrtc"]["filters"] == {"ips": ["192.168.50.10", "172.20.5.6"]}
          and conf["webrtc"]["listen"] == ":28555", str(conf["webrtc"]))
    # 4.7.3 (B95): go2rtc keeps 172.16.0.0/12 from the viewer unless it is named
    check("AZ2 B95 an address go2rtc hides as Docker (a VPN's) is named as a candidate, the others are not",
          conf["webrtc"].get("candidates") == ["172.20.5.6:28555"], str(conf["webrtc"]))
    conf = json.loads(cd._go2rtc_config(["192.168.50.10", "172.32.0.5", "100.64.1.2", "fd00:1::6"]))
    check("AZ2 ... no such address: no candidates entry", "candidates" not in conf["webrtc"], str(conf["webrtc"]))
    conf = json.loads(cd._go2rtc_config())
    check("AZ2 ... with no address found: no STUN server, go2rtc picks the addresses",
          conf["webrtc"] == {"listen": ":28555", "ice_servers": []}, str(conf["webrtc"]))

    real_own, real_first = S._own_ipv4, N.first_private_ipv4
    S._own_ipv4, N.first_private_ipv4 = (lambda: None), (lambda: "192.168.50.10")
    try:
        ip = S.get_local_ip()
    finally:
        S._own_ipv4, N.first_private_ipv4 = real_own, real_first
    check("AZ3 B92 no default route: the local address comes from the interfaces", ip == "192.168.50.10", str(ip))
    src = (REPO / "anycam_scan.py").read_text(encoding="utf-8")
    check("AZ3 ... no public DNS address in the scan", "8.8.8.8" not in src)

    html = cd.build_html()
    check("AZ4 B92 the page loads nothing from the internet", "jsdelivr" not in html and "https://" not in html.split("<style>")[0])
    from aiohttp.test_utils import make_mocked_request
    real_files = dict(cd.STATIC_FILES)
    cd.STATIC_FILES["hls.min.js"] = REPO / "www" / "hls.min.js"
    try:
        r1 = await cd.handle_static(make_mocked_request("GET", "/static/hls.min.js", match_info={"name": "hls.min.js"}))
        r2 = await cd.handle_static(make_mocked_request("GET", "/static/x.js", match_info={"name": "x.js"}))
    finally:
        cd.STATIC_FILES.clear(); cd.STATIC_FILES.update(real_files); cd._STATIC_BYTES.clear()
    check("AZ4 ... hls.js comes from the add-on, as JavaScript; other names are refused",
          r1.status == 200 and r1.content_type == "text/javascript" and len(r1.body) > 400000 and r2.status == 404,
          f"{r1.status} {r1.content_type} {r2.status}")

    class _P:
        returncode = None
    seq = iter([["a"], ["a", "b"], ["a", "b"], ["a", "b"]])
    stopped = []
    real = (G.GO2RTC_ADDR_CHECK_S, N.own_private_addresses, G._go2rtc_terminate)
    async def _term(proc):
        stopped.append(1); proc.returncode = 0
    G.GO2RTC_ADDR_CHECK_S = 0.001
    N.own_private_addresses = lambda max_age=0: next(seq, ["a", "b"])
    G._go2rtc_terminate = _term
    try:
        await asyncio.wait_for(G._go2rtc_addr_watch(_P(), ["a"]), 2)
        blip = iter([["a", "c"], ["a"], [], ["a", "d"]])
        N.own_private_addresses = lambda max_age=0: next(blip, ["a"])
        p2 = _P()
        t = asyncio.create_task(G._go2rtc_addr_watch(p2, ["a"]))
        await asyncio.sleep(0.2)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
    finally:
        G.GO2RTC_ADDR_CHECK_S, N.own_private_addresses, G._go2rtc_terminate = real
    check("AZ5 B93 a new address seen at two checks in a row restarts go2rtc once", stopped == [1], str(stopped))

    line = cd._live_fail_line("cam1", "card", "no video within 15 s (video arrived, no picture)")
    check("AZ6 B83 video arrived but no picture: the codec advice", "Smart Codec" in line and "network" not in line, line)
    line = cd._live_fail_line("cam1", "card", "no video within 15 s (27% of packets lost)")
    check("AZ6 ... heavy loss: the network advice", "network" in line and "Smart Codec" not in line, line)
    line = cd._live_fail_line("cam1", "card", "no video within 15 s (no video arrived)")
    check("AZ6 ... nothing arrived: both", "network" in line and "Smart Codec" in line, line)

    src = (REPO / "anycam_snap.py").read_text(encoding="utf-8")
    check("AZ7 B82 the low-latency probe only for a direct camera read, not go2rtc's copy",
          'if not _go2rtc_relayed(ffmpeg_url):\n                lowlat_args += ["-probesize", "32", "-analyzeduration", "0"]' in src)


# ── BA. B96 the log; C37 storage warning, Overwrite or Stop ────────────────
async def test_b96_c37():
    print("\n[BA] B96 the log (repeats, the 7-day file, Diagnostics); C37 storage limits")
    from aiohttp.test_utils import TestServer, TestClient
    D = sys.modules["anycam_disk"]
    F = cd._repeat_filter

    # BA1 the repeat limit: same message, other numbers: once, then once in 30 min with a count
    def rec(msg, t, level=logging.WARNING):
        r = logging.LogRecord("anycam", level, __file__, 1, msg, None, None)
        r.created = t
        return r
    F.reset()
    a = rec("go2rtc: PUT preload anycam_10_0_0_9_554_ch2_ab12 failed — HTTP 500: dial tcp 10.0.0.9:554: no route", 0.0)
    b = rec("Stream BUF:10.0.0.9_554_ch2 ffmpeg stderr: [tcp @ 0x55c9392ec0] failed after 8000000 us", 1.0)
    shown = [F.filter(a), F.filter(b),
             F.filter(rec("Stream BUF:10.0.0.9_554_ch2 ffmpeg stderr: [tcp @ 0x7f00aa] failed after 9000000 us", 60.0)),
             F.filter(rec("Stream BUF:10.0.0.9_554_ch4 ffmpeg stderr: [tcp @ 0x7f00ab] failed after 9000000 us", 61.0)),
             F.filter(rec("Stream BUF:10.0.0.9_554_ch2 ffmpeg stderr: [tcp @ 0x7f00ac] failed after 1 us", 120.0)),
             F.filter(rec("Motion [cam1]: largest change 3.0% of the picture", 121.0, logging.INFO)),
             F.filter(rec("Motion [cam1]: largest change 3.0% of the picture", 122.0, logging.INFO))]
    check("BA1 B96 a repeated warning shows once; another camera and INFO lines always show",
          shown == [True, True, False, True, False, True, True], str(shown))
    again = rec("Stream BUF:10.0.0.9_554_ch2 ffmpeg stderr: [tcp @ 0x7f00ad] failed after 2 us", 1802.0)
    ok = F.filter(again)
    check("BA1 ... after 30 min it shows again, with the count of the lines it held back",
          ok and "(also 2 time(s) in the last 30 min)" in again.getMessage(), again.getMessage())
    F.reset()

    # BA2 the 7-day log file and the Download Log button
    real_dir, real_listener = cd.LOG_DIR, cd._LOG_LISTENER
    cd.LOG_DIR = SCRATCH / "logs"
    cd._LOG_LISTENER = None
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        started = cd._start_file_log()
        cd.log.info("BA2 a line for the file, rtsp://admin:secret@10.0.0.9/live")
        cd._LOG_LISTENER.stop()
        today = (cd.LOG_DIR / cd.LOG_FILE_NAME).read_text(encoding="utf-8")
        check("BA2 B96 the log file is written, with the date, and without the password",
              started and "BA2 a line for the file" in today and "secret" not in today
              and re.search(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d \[INFO\]", today, re.M) is not None,
              today[-300:])
        (cd.LOG_DIR / (cd.LOG_FILE_NAME + ".2026-12-01")).write_bytes(b"OLDER DAY\n")
        app = web.Application()
        app.router.add_get("/api/logfile", cd.api_logfile)
        client = TestClient(TestServer(app)); await client.start_server()
        try:
            r = await client.get("/api/logfile")
            body = await r.text()
            disp = r.headers.get("Content-Disposition", "")
        finally:
            await client.close()
        check("BA2 ... Download Log sends every day in one file, oldest first, named with dashes",
              r.status == 200 and body.startswith("OLDER DAY\n") and "BA2 a line for the file" in body
              and re.search(r'filename="anycam-log-\d{8}-\d{6}\.log"', disp) is not None, f"{r.status} {disp}")
        cd.LOG_DIR = SCRATCH / "no-logs-here"
        r = await cd.api_logfile(make_mocked_request("GET", "/api/logfile"))
        check("BA2 ... with no log file: a clear 404, not a crash", r.status == 404 and b"No log file" in r.body)
        check("BA2 ... config.yaml maps the add-on's config folder, where the file is",
              "type: addon_config" in (REPO / "config.yaml").read_text(encoding="utf-8"))
    finally:
        if cd._LOG_LISTENER is not None:
            for h in cd._LOG_LISTENER.handlers:
                h.close()
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
        cd.LOG_DIR, cd._LOG_LISTENER = real_dir, real_listener

    # BA3 the Diagnostics switch: DEBUG for 24 h, kept across a restart, off on request
    real_until = cd._level_filter.debug_until
    cd._level_filter.debug_until = 0.0
    try:
        dbg = rec("a debug line", time.time(), logging.DEBUG)
        off_before = not cd._level_filter.filter(dbg)
        r = await cd.api_diagnostics(make_mocked_request("POST", "/api/diagnostics"))
        check("BA3 B96 a bad request is refused", r.status == 400)
        class _Req:
            method = "POST"
            def __init__(self, body): self.body = body
            async def json(self): return self.body
        r = await cd.api_diagnostics(_Req({"on": True}))
        st = json.loads(r.body)
        on_now = cd._level_filter.filter(rec("a debug line", time.time(), logging.DEBUG))
        check("BA3 ... on: DEBUG lines pass for 24 hours, and the page is told until when",
              off_before and on_now and abs(st["until"] - (time.time() + 24 * 3600)) < 60
              and st["config_on"] is False, str(st))
        cd._level_filter.debug_until = 0.0
        cd._diag_load()
        check("BA3 ... a restart keeps it on until its time ends", cd._level_filter.debug_until > time.time())
        r = await cd.api_diagnostics(_Req({"on": False}))
        check("BA3 ... off: DEBUG lines stop", json.loads(r.body)["until"] == 0
              and not cd._level_filter.filter(rec("a debug line", time.time(), logging.DEBUG)))
        cd._level_filter.debug_until = time.time() - 1
        check("BA3 ... after 24 h it is off by itself",
              not cd._level_filter.filter(rec("a debug line", time.time(), logging.DEBUG))
              and cd._diag_state()["until"] == 0)
        html = cd.build_html()
        check("BA3 ... the Storage tab has Download Log and the Diagnostics switch",
              'onclick="downloadLog()"' in html and 'id="diag-btn"' in html and "function toggleDiag" in html)
        cfg = (REPO / "config.yaml").read_text(encoding="utf-8")
        check("BA3 ... Log Debug is off by default", "  log_debug: false\n" in cfg)
    finally:
        cd._level_filter.debug_until = real_until

    # BA4-BA8 C37: a fake disk. used = other + every file under the recordings folder.
    media = SCRATCH / "ba_media"
    disk = {"total": 1000, "other": 0}

    def fake_usage(path):
        used = disk["other"] + sum(f.stat().st_size for f in media.rglob("*") if f.is_file())
        return {"dev": 7, "pct": used / disk["total"] * 100.0, "total": disk["total"],
                "free": disk["total"] - used, "path": Path(path)}

    notes, gone = [], []

    async def fake_notify(title, message, note_id):
        notes.append((note_id, title, message))

    async def fake_api(method, path, payload=None):
        if path.endswith("persistent_notification/dismiss"):
            gone.append(payload["notification_id"])
        return {}

    def make(rel, size, age_s):
        f = media / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x" * size)
        t = time.time() - age_s
        os.utime(f, (t, t))
        return f

    U = sys.modules["anycam_upload"]
    real_queue = list(U._QUEUE)
    D._STATE.clear(); D._LIMIT_SAID["said"] = False
    cd._MOTION.clear()
    with _Swap(MEDIA_DIR=media, _usage=fake_usage, _ha_notify=fake_notify, _ha_api=fake_api,
               CFG_STORAGE_WARN=50, CFG_STORAGE_FULL=75, CFG_STORAGE_ACTION="overwrite",
               disk_recording_allowed=REAL_DISK_ALLOWED):
        try:
            media.mkdir(parents=True, exist_ok=True)
            # BA4 the warning: one notification, gone when the use falls 5 points below
            disk["other"] = 550
            await D.disk_check(); await D.disk_check()
            warn_notes = [n for n in notes if n[0] == "anycam_storage_warning_7"]
            check("BA4 C37 at the warning limit: one Home Assistant notification, not one a minute",
                  len(warn_notes) == 1 and "55% full" in warn_notes[0][1]
                  and "At 75% AnyCam deletes the oldest recordings" in warn_notes[0][2], str(notes))
            disk["other"] = 470
            await D.disk_check()
            check("BA4 ... 47% is not 5 points below: it stays", gone == [])
            disk["other"] = 440
            await D.disk_check()
            check("BA4 ... 44%: the notification goes away", gone == ["anycam_storage_warning_7"], str(gone))

            # BA5 Overwrite: the oldest recordings go, never the protected files
            notes.clear(); gone.clear()
            disk["other"] = 300
            queued = make("lorex-ch2/LorexCH2-20261101-080000-part01.mp4", 60, 90000)
            own = make("lorex-ch2/holiday.mp4", 60, 80000)
            copy = make("settings/anycam-motion-20261101-080000.json", 60, 70000)
            old_ul = make("lorex-ch2/LorexCH2_20261101_090000_part01.mp4", 60, 60000)    # an older name form
            old1 = make("lorex-ch4/LorexCH4-Driveway-20261101-100000-part01.mp4", 60, 50000)
            mid = make("lorex-ch4/LorexCH4-Driveway-20261101-110000-part02.mp4", 60, 40000)
            new = make("lorex-ch4/LorexCH4-20261102-120000.mp4", 60, 30000)
            fresh = make("lorex-ch4/LorexCH4-20261205-120000-part01.mp4", 60, 10)
            U._QUEUE[:] = [{"file": str(queued), "camera_id": "c", "tries": 0, "next": 0.0}]
            # 300 + 8 x 60 = 780 → 78%; Overwrite deletes down to 70%
            CAP.lines.clear()
            allowed = await D.disk_check()
            left = sorted(p.name for p in media.rglob("*") if p.is_file())
            check("BA5 C37 Overwrite deletes the oldest recordings until 5 points below the limit",
                  not old_ul.exists() and not old1.exists() and mid.exists() and new.exists()
                  and allowed == {7: True}, str(left))
            check("BA5 ... never a file that waits for Remote Storage, one AnyCam did not name, "
                  "a settings copy or a file still being written",
                  queued.exists() and own.exists() and copy.exists() and fresh.exists(), str(left))
            line = next((l for l in CAP.lines if "deleted the 2 oldest recording file(s)" in l), "")
            check("BA5 ... one log line says what went, and one notification says Overwrite started",
                  "was 78% full (limit 75%)" in line and "now 66%" in line
                  and [n[1] for n in notes if n[0] == "anycam_storage_full_7"] == ["AnyCam: deleting the oldest recordings"],
                  f"{line} {notes}")

            # BA6 nothing left to delete: other files fill the disk, so recording stops
            notes.clear(); gone.clear()
            disk["other"] = 900
            ok = await D.disk_recording_allowed(media / "lorex-ch4")
            stop_notes = [n for n in notes if n[1] == "AnyCam: recording stopped"]
            check("BA6 C37 Overwrite with nothing left to delete: no recording, and the reason is told",
                  ok is False and stop_notes and "no old recordings left to delete" in stop_notes[0][2]
                  and D.disk_status()["recording_stopped"] is True, str(notes))
            check("BA6 ... the protected files are still there", queued.exists() and own.exists() and fresh.exists())
            disk["other"] = 100
            ok = await D.disk_recording_allowed(media / "lorex-ch4")
            check("BA6 ... below the limit again: recording goes on, the notification goes",
                  ok is True and "anycam_storage_full_7" in gone and D.disk_status()["recording_stopped"] is False,
                  str(gone))

            # BA7 Stop: nothing is deleted, no new recording
            notes.clear(); gone.clear(); D._STATE.clear()
            cd.CFG_STORAGE_ACTION = "stop"
            disk["other"] = 700
            before_files = sorted(p.name for p in media.rglob("*") if p.is_file())
            ok = await D.disk_recording_allowed(media)
            after_files = sorted(p.name for p in media.rglob("*") if p.is_file())
            stop_notes = [n for n in notes if n[1] == "AnyCam: recording stopped"]
            check("BA7 C37 Stop: no new recording, nothing deleted, one notification",
                  ok is False and before_files == after_files and len(stop_notes) == 1
                  and "the full-limit choice is Stop" in stop_notes[0][2], str(notes))
            st = await cd.api_storage_list(make_mocked_request("GET", "/api/storage"))
            dk = json.loads(st.body)["disk"]
            check("BA7 ... the Storage tab gets the limits and the stop",
                  dk["warn_pct"] == 50 and dk["full_pct"] == 75 and dk["full_action"] == "stop"
                  and dk["recording_stopped"] is True, str(dk))

            # BA8 a recording start asks first; a refused start is counted, not logged at INFO
            async def refuse(path):
                return False
            cd.disk_recording_allowed = refuse
            ms = cd._motion_state("cam1"); ms["recording"] = False; ms.pop("q15", None)
            await cd._start_recording("cam1", camera(), "rtsp://10.0.0.33/x")
            check("BA8 C37 at the full limit the recorder does not start, and the 15-minute line counts it",
                  ms["recording"] is False and ms["q15"].get("diskfull") == 1 and "proc" in ms
                  and ms["proc"] is None, str(ms.get("q15")))

            # BA9 a warning limit at or above the full limit is moved below it, with one warning
            cd.CFG_STORAGE_WARN, cd.CFG_STORAGE_FULL = 80, 75
            CAP.lines.clear()
            w1 = D.limits(); w2 = D.limits()
            check("BA9 C37 a warning limit not below the full limit comes 5 points under it, said once",
                  w1[0] == 70 and w2[0] == 70
                  and sum("is not below the full limit" in l for l in CAP.lines) == 1, str(CAP.lines[-2:]))
        finally:
            U._QUEUE[:] = real_queue
            D._STATE.clear(); D._LIMIT_SAID["said"] = False
            cd._MOTION.clear()
    run = (REPO / "run.sh").read_text(encoding="utf-8")
    check("BA10 C37 run.sh passes the three storage settings to the add-on",
          all(f"export {k}=" in run for k in ("STORAGE_WARNING_PCT", "STORAGE_FULL_PCT", "STORAGE_FULL_ACTION")))



async def test_441():
    print("\n[EE] 4.4.1 the Restart error, Home Assistant pictures, the icon's hour")
    from unittest import mock
    import aiohttp as _aio
    HA = sys.modules["anycam_ha"]
    M = sys.modules["anycam_motion"]
    G = sys.modules["anycam_go2rtc"]
    SN = sys.modules["anycam_snap"]
    keep_cams = dict(cd.CAMERAS)
    try:
        # EE1 Home Assistant drops the connection as it restarts: no unhandled error
        async def drop(method, path, payload=None):
            raise _aio.ServerDisconnectedError()
        HA._HA["restart_needed"] = True
        with mock.patch.object(M, "_ha_api", drop):
            r = await HA.api_ha_restart(make_mocked_request("POST", "/api/ha-restart"))
            ok_notice = await HA._ha_call("services/persistent_notification/create", {})
        check("EE1 4.4.1 the Restart button answers OK when Home Assistant drops the connection",
              r.status == 200 and ok_notice is False)

        # EE2 pictures come from the sub-stream through the relay, one ffmpeg, kept 5 s
        cd.CAMERAS.clear()
        cam = {"id": "c1", "name": "Porch", "status": "ready", "ip": "10.0.0.5",
               "stream_url": "rtsp://u:p@10.0.0.5:554/main"}
        cd.CAMERAS["c1"] = cam
        sub = {"url": "rtsp://10.0.0.5:554/sub", "stream_width": 704}
        seen, runs = [], []
        async def relay(cid, url):
            seen.append(url)
            return f"rtsp://anycam:pw@{G.GO2RTC_API_HOST}:{G.GO2RTC_RTSP_PORT}/x"
        async def frame(url):
            runs.append(url)
            return b"\xff\xd8REAL"
        HA._MADE.clear()
        cd._SNAP.pop("c1", None)
        with mock.patch.object(G, "_card_snap_stream", lambda c: sub), \
             mock.patch.object(G, "_go2rtc_relay", relay), mock.patch.object(HA, "_one_frame", frame):
            j1 = await HA.camera_jpeg("c1")
            j2 = await HA.camera_jpeg("c1")
        check("EE2 4.4.1 a Home Assistant picture is one frame of the sub-stream through AnyCam's relay, "
              "kept 5 s", j1 == j2 == b"\xff\xd8REAL" and len(runs) == 1
              and seen and "/sub" in seen[0] and "10.0.0.5:554/main" not in seen[0], str((seen, runs)))

        # EE3 no relay: the placeholder, never the camera's own address
        HA._MADE.clear()
        async def no_relay(cid, url):
            return url
        with mock.patch.object(G, "_card_snap_stream", lambda c: None), \
             mock.patch.object(G, "_go2rtc_relay", no_relay), mock.patch.object(HA, "_one_frame", frame):
            runs.clear()
            j3 = await HA.camera_jpeg("c1")
        check("EE3 4.4.1 without AnyCam's relay the picture says so; ffmpeg never opens the camera itself",
              j3[:2] == b"\xff\xd8" and j3 != b"\xff\xd8REAL" and not runs)

        # EE4 the icon: an error older than an hour no longer turns it red
        keep_buf = list(cd._LOG_BUFFER)
        try:
            cd._LOG_BUFFER.clear()
            cd._LOG_BUFFER.append({"level": "error", "msg": "old", "t": time.time() - 7200})
            old = json.loads((await SN.api_logs(make_mocked_request("GET", "/api/logs"))).body)
            cd._LOG_BUFFER.append({"level": "warning", "msg": "new", "t": time.time()})
            new = json.loads((await SN.api_logs(make_mocked_request("GET", "/api/logs"))).body)
        finally:
            cd._LOG_BUFFER.clear()
            cd._LOG_BUFFER.extend(keep_buf)
        check("EE4 4.4.1 the icon shows the last hour: an old error is no longer red",
              old["status"] == "ok" and new["status"] == "warning", str((old["status"], new["status"])))

        # EE5 run.sh uses bashio's new name
        run = (Path(__file__).resolve().parent.parent / "run.sh").read_text(encoding="utf-8")
        check("EE5 4.4.1 run.sh reads the ingress path with bashio::app (no deprecation warning)",
              "bashio::app.ingress_entry" in run and "bashio::addon.ingress_entry" not in run)
    finally:
        cd.CAMERAS.clear()
        cd.CAMERAS.update(keep_cams)
        HA._MADE.clear()


async def test_443():
    print("\n[FF] 4.4.3 B106 the Scans menu on a phone")
    html = cd.build_html()
    css = html.split("<style>", 1)[1].split("</style>", 1)[0]
    phone = css.split("@media (max-width:600px){\n  #pscan-view", 1)
    rules = phone[1].split("\n}\n", 1)[0] if len(phone) == 2 else ""
    # FF1 the address stays whole; the host name gets the rest of the row
    check("FF1 4.4.3 a host address does not wrap; its name wraps in its own column",
          ".arp-ip{font-family:monospace;font-weight:600;color:var(--primary);white-space:nowrap;flex-shrink:0}" in css
          and ".arp-host{color:var(--text-dim);flex:1;min-width:0;overflow-wrap:anywhere}" in css)
    # FF2 the dash comes from the style, so a phone can drop it with the name on its own line
    check("FF2 4.4.3 the dash before a host name is in the style, not the text",
          '.arp-host::before{content:"\\2014\\00a0"}' in css
          and '<span class="arp-host"> — ' not in html and '<span class="arp-host">\' + esc(h.hostname)' in html)
    # FF3 on a phone: the name under the address, the buttons share the width, the rescan on its own row
    check("FF3 4.4.3 on a phone the name sits under the address and the scan buttons fit the width",
          ".arp-row{display:grid;grid-template-columns:auto 1fr" in rules
          and ".pscan-actions{flex-direction:column;align-items:stretch}" in rules
          and ".pscan-ctl .btn{flex:1 1 0;min-width:0;white-space:normal}" in rules
          and ".pscan-rescan .btn{flex:1 1 11rem;min-width:0;white-space:normal}" in rules
          and ".pscan-top input{min-width:0;max-width:none}" in rules, rules[:200])
    # FF4 the example in the box fits a phone
    check("FF4 4.4.3 the address box's example is short enough for a phone",
          'placeholder="Or type an IP, e.g. 192.168.50.100"' in html)

    # FF5-FF8 B107: a removed card comes back only when the scan saw its port open
    keep_removed = dict(cd.REMOVED_CAMERAS)
    try:
        cd.REMOVED_CAMERAS.clear()
        oak = camera(id="10.0.0.73_8765", ip="10.0.0.73", port=8765, name="oak", status="needs_credentials")
        app = camera(id="10.0.0.74_appliance", ip="10.0.0.74", port=None, name="cloud cam")
        cd.REMOVED_CAMERAS.update({oak["id"]: oak, app["id"]: app})
        pub = []
        with _Swap(_publish_scan_card=lambda c: pub.append(c["id"]), save_removed=lambda: None):
            closed = cd._scan_restore_removed("10.0.0.73", {}, {22, 8123})
            opened = cd._scan_restore_removed("10.0.0.73", {}, {22, 8765})
            onvif = cd._scan_restore_removed("10.0.0.73", {}, None)
            appl = cd._scan_restore_removed("10.0.0.74", {}, {80})
        check("FF5 4.4.3 B107 a live host with the card's port closed does not get the card back",
              closed == [] and oak["id"] in cd.REMOVED_CAMERAS)
        check("FF6 4.4.3 B107 the card comes back when its port is open",
              [c["id"] for c in opened] == [oak["id"]])
        check("FF7 4.4.3 B107 an ONVIF answer, or a card with no port, still gives the card back",
              len(onvif) == 1 and len(appl) == 1 and pub == [oak["id"], oak["id"], app["id"]], str(pub))
        check("FF8 4.4.3 B107 the open ports come from the scan's host entry",
              cd._open_port_set({"open_ports": [{"port": 554}, {"port": "8765"}, {"x": 1}]}) == {554, 8765}
              and cd._open_port_set({}) == set())
    finally:
        cd.REMOVED_CAMERAS.clear()
        cd.REMOVED_CAMERAS.update(keep_removed)


async def test_b120():
    print("\n[LB] B120 Home Assistant's own address gets a card only for a real camera")
    S = sys.modules["anycam_scan"]
    own, other, cid = "10.0.0.24", "10.0.0.22", "10.0.0.24_8765"
    keep = (dict(cd.CAMERAS), set(cd.BLACKLIST), dict(cd.REMOVED_CAMERAS), cd.SCAN_OPTIONS.get("broad_sweep"))
    real_addrs, macs = S.anycam_net.interface_addresses, dict(cd.LIVE_HOST_MACS)
    S.anycam_net.interface_addresses = lambda *a, **k: [("eth0", own), ("wlan0", "10.0.0.25")]

    async def details(url, *a, **k):
        return {}

    def swap(url=None, login=False, **more):
        """RTSP answers with a stream, a 401, or neither (an add-on with no camera)."""
        def find(i, p, username="", password="", host_meta=None, **k):
            if login and host_meta is not None:
                host_meta["rtsp_needs_password"] = True
            return url if p == 8765 else None
        return _Swap(find_rtsp_path=find, probe_stream_details=details, get_local_ip=lambda: own,
                     probe_mjpeg_http=lambda *a: None, probe_hls=lambda *a: None,
                     probe_webrtc=lambda *a: "http://x/whep", probe_ws_rtsp=lambda *a: None,
                     save_cameras=lambda: None, save_removed=lambda: None, **more)

    async def probe(ip, port, initial, **w):
        with swap(**w):
            return await cd._probe_host_port(ip, port, "homeassistant", initial, {}, "camera", "",
                                             asyncio.get_running_loop(), host_meta={"ip": ip})

    async def scan(ports, ssdp=(), **w):
        nmap = lambda ips: [{"ip": own, "hostname": "homeassistant", "mac_addr": "", "mac_vendor": "",
                             "open_ports": [{"port": p, "service": "", "product": ""} for p in ports]}]
        with swap(get_local_subnet=lambda: "10.0.0.0/26", get_default_gateway=lambda: "10.0.0.1",
                  discover_live_hosts=lambda s: {own}, onvif_discover=lambda t: [],
                  ssdp_discover=lambda t: list(ssdp), mdns_discover=lambda t: [],
                  broad_nmap_scan=lambda i: [], focused_nmap_scan=nmap, **w):
            await cd.run_scan()
        return dict(cd.CAMERAS)

    url = f"rtsp://{own}:8765/stream"
    try:
        cd.CAMERAS.clear(); cd.BLACKLIST.clear(); cd.REMOVED_CAMERAS.clear()
        cd.LIVE_HOST_MACS.clear()
        cd.SCAN_OPTIONS["broad_sweep"] = False
        check("LB1 own address, RTSP answers without a stream or a 401: no card",
              await probe(own, 8765, "RTSP") is None)
        check("LB1 ... the same on its other network address", await probe("10.0.0.25", 8765, "RTSP") is None)
        cam = await probe(other, 8765, "RTSP")
        check("LB2 the same answer from another device still gives a password card",
              cam and cam["status"] == "needs_credentials", str(cam))
        cam = await probe(own, 8765, "RTSP", url=url)
        check("LB3 own address, the stream plays: a ready card", cam and cam["status"] == "ready"
              and cam["stream_url"] == url, str(cam))
        cam = await probe(own, 8765, "RTSP", login=True)
        check("LB4 own address, a 401: a password card", cam and cam["status"] == "needs_credentials", str(cam))
        check("LB5 own address, a web port without video: no card", await probe(own, 8888, "HTTP") is None)
        cam = await probe(other, 8888, "HTTP")
        check("LB5 ... another device's web port is judged as before", cam and cam["protocol"] == "WebRTC", str(cam))

        # whole scans, as on test system B: the video server on 8765 and its web port 8888
        cams = await scan([22, 8765, 8888])
        check("LB6 scan, Oak-D not connected: no card", cams == {}, str(list(cams)))
        cams = await scan([22, 8765, 8888], url=url)
        check("LB7 scan, Oak-D connected: its card is there", cams.get(cid, {}).get("status") == "ready", str(list(cams)))
        cams = await scan([22, 8765, 8888])
        check("LB8 scan, Oak-D disconnected again: the unsaved card goes", cams == {}, str(list(cams)))
        cd.REMOVED_CAMERAS[cid] = camera(id=cid, ip=own, port=8765, name="My Oak", status="needs_credentials")
        cams = await scan([22, 8765, 8888])
        check("LB9 scan, a removed card with its port open does not come back", cams == {}, str(list(cams)))
        cams = await scan([22, 8765, 8888], url=url)
        check("LB10 ... until its video plays, then with its old name",
              cams.get(cid, {}).get("name") == "My Oak" and cams[cid]["status"] == "ready", str(cams))
        cd.CAMERAS.clear(); cd.REMOVED_CAMERAS.clear()
        cd.CAMERAS[cid] = camera(id=cid, ip=own, port=8765, name="My Oak", user_saved=True)
        cams = await scan([22, 8765, 8888])
        check("LB11 a card the user saved stays while the Oak-D is off", cid in cams, str(list(cams)))
        cd.CAMERAS.clear()
        cams = await scan([22], ssdp=[{"ip": own, "name": "x camera", "is_camera": True}])
        check("LB12 an SSDP announcement from the own address makes no card", cams == {}, str(list(cams)))

        # the real RTSP walk against a server that answers as in test system B's log:
        # a Server line, 404 to DESCRIBE, then the connection closes
        asked = []

        async def rtsp(reader, writer):
            try:
                for _ in range(2):
                    head = (await reader.readuntil(b"\r\n\r\n")).decode()
                    asked.append(head.split()[0])
                    seq = re.search(r"CSeq: *(\d+)", head, re.I)
                    status = "200 OK" if head.startswith("OPTIONS") else "404 Not Found"
                    writer.write(f"RTSP/1.0 {status}\r\nCSeq: {seq.group(1) if seq else 1}\r\n"
                                 f"Server: gortsplib\r\n\r\n".encode())
                    await writer.drain()
            except (asyncio.IncompleteReadError, ConnectionError):
                pass
            finally:
                writer.close()
        srv = await asyncio.start_server(rtsp, "127.0.0.1", 0)
        try:
            port = srv.sockets[0].getsockname()[1]
            got = []
            for mine in ("127.0.0.1", own):
                with _Swap(get_local_ip=lambda: mine):
                    got.append(await cd._probe_host_port("127.0.0.1", port, "homeassistant", "RTSP", {}, "camera",
                                                         "", asyncio.get_running_loop(),
                                                         host_meta={"ip": "127.0.0.1"}))
        finally:
            srv.close()
        check("LB13 the real walk, a server with no stream: no card on the own address, a card elsewhere",
              got[0] is None and got[1] and got[1]["status"] == "needs_credentials" and "DESCRIBE" in asked,
              f"{got} {asked}")
    finally:
        cd.LIVE_HOST_MACS.clear(); cd.LIVE_HOST_MACS.update(macs)
        S.anycam_net.interface_addresses = real_addrs
        cd.CAMERAS.clear(); cd.CAMERAS.update(keep[0])
        cd.BLACKLIST.clear(); cd.BLACKLIST.update(keep[1])
        cd.REMOVED_CAMERAS.clear(); cd.REMOVED_CAMERAS.update(keep[2])
        cd.SCAN_OPTIONS["broad_sweep"] = keep[3]
        cd.SCAN_STATE.update(running=False, progress=0, message="Idle. Click Scan to begin.")


async def test_445():
    print("\n[GG] 4.4.5 B108 the port scans skip nmap's own host check")
    from unittest import mock
    S = sys.modules["anycam_scan"]
    seen = []

    def fake_run(cmd, **kw):
        seen.append(list(cmd))
        return mock.Mock(stdout="<nmaprun></nmaprun>", returncode=0)

    with mock.patch.object(S.subprocess, "run", side_effect=fake_run), \
         mock.patch.object(S, "RECHECK_PAUSE_S", 0):
        S.focused_nmap_scan(["10.0.0.5", "10.0.0.6"])
        S.broad_nmap_scan(["10.0.0.5"])
    # 4.4.7 (B110): the focused scan may add a recheck call; pick each by its ports
    focused = next((c for c in seen if "0-10000" not in c), [])
    broad = next((c for c in seen if "0-10000" in c), [])
    # GG1 hosts found alive by the sweep are port-scanned even when they answer slowly
    check("GG1 4.4.5 B108 the focused scan does not ask again whether a host is up (-Pn)",
          focused[:2] == ["nmap", "-Pn"] and "10.0.0.6" in focused, str(focused[:6]))
    check("GG2 4.4.5 B108 the broad scan does not either",
          broad[:2] == ["nmap", "-Pn"] and "0-10000" in broad, str(broad[:6]))
    # GG3 the network sweep itself still decides which hosts are alive
    src = Path(S.__file__).read_text(encoding="utf-8")
    # 4.4.7 (B110) added a second ARP sweep: two ARP sweeps plus the ICMP fallback
    check("GG3 4.4.5 B108 the sweep keeps its host discovery (-sn)",
          src.count('["nmap", "-sn"') == 3, "")


def _xml_hosts(*hosts):
    """nmap XML: each (ip, [open ports]) as a host that is up."""
    out = ["<nmaprun>"]
    for ip, ports in hosts:
        out.append(f'<host><status state="up"/><address addr="{ip}" addrtype="ipv4"/><ports>'
                   + "".join(f'<port protocol="tcp" portid="{p}"><state state="open"/></port>'
                             for p in ports)
                   + "</ports></host>")
    return "".join(out) + "</nmaprun>"


async def test_447():
    print("\n[II] 4.4.7 B110 a camera that stays quiet in the fast scan is checked again")
    from unittest import mock
    S = sys.modules["anycam_scan"]
    seen = []

    def fake_run(cmd, **kw):
        seen.append(list(cmd))
        if "-sT" in cmd:
            return mock.Mock(stdout=_xml_hosts(("10.0.0.6", [554, 81])), returncode=0)
        return mock.Mock(stdout=_xml_hosts(("10.0.0.5", [80])), returncode=0)

    with mock.patch.object(S.subprocess, "run", side_effect=fake_run), \
         mock.patch.object(S, "RECHECK_PAUSE_S", 0):
        got = S.focused_nmap_scan(["10.0.0.5", "10.0.0.6", "10.0.0.7"])
    recheck = seen[1] if len(seen) > 1 else []
    check("II1 4.4.7 B110 hosts with no camera port get a full-connect recheck, only they",
          "-sT" in recheck and "-Pn" in recheck and "10.0.0.6" in recheck
          and "10.0.0.7" in recheck and "10.0.0.5" not in recheck, str(recheck[-4:]))
    check("II1 ... and a camera found by the recheck gets its card",
          sorted(h["ip"] for h in got) == ["10.0.0.5", "10.0.0.6"], str([h["ip"] for h in got]))

    seen.clear()
    with mock.patch.object(S.subprocess, "run",
                           side_effect=lambda cmd, **kw: seen.append(cmd) or mock.Mock(
                               stdout=_xml_hosts(("10.0.0.5", [80])), returncode=0)), \
         mock.patch.object(S, "RECHECK_PAUSE_S", 0):
        S.focused_nmap_scan(["10.0.0.5"])
    check("II2 4.4.7 B110 no recheck when every host answered", len(seen) == 1, str(len(seen)))

    keep_cams, keep_removed = dict(cd.CAMERAS), dict(cd.REMOVED_CAMERAS)
    try:
        cd.CAMERAS.clear(); cd.REMOVED_CAMERAS.clear()
        cd.CAMERAS["10.0.0.20_554"] = {"id": "10.0.0.20_554", "ip": "10.0.0.20"}
        cd.REMOVED_CAMERAS["10.0.0.21_554"] = {"id": "10.0.0.21_554", "ip": "10.0.0.21"}
        cd.REMOVED_CAMERAS["10.9.9.9_554"] = {"id": "10.9.9.9_554", "ip": "10.9.9.9"}
        known = S._known_camera_ips("10.0.0.0/24")
    finally:
        cd.CAMERAS.clear(); cd.CAMERAS.update(keep_cams)
        cd.REMOVED_CAMERAS.clear(); cd.REMOVED_CAMERAS.update(keep_removed)
    check("II3 4.4.7 B110 known and removed cameras in the subnet are always scanned",
          known == {"10.0.0.20", "10.0.0.21"}, str(sorted(known)))

    sweeps = []

    def arp_run(cmd, **kw):
        sweeps.append(list(cmd))
        ip = "10.0.0.30" if len(sweeps) == 1 else "10.0.0.31"
        return mock.Mock(stdout=_xml_hosts((ip, [])), returncode=0)

    with mock.patch.object(S.subprocess, "run", side_effect=arp_run), \
         mock.patch.object(S, "_own_ipv4", lambda: None, create=True):
        live = S.discover_live_hosts("10.0.0.0/24")
    check("II4 4.4.7 B110 two ARP sweeps, the second with longer waits, and both are kept",
          {"10.0.0.30", "10.0.0.31"} <= live and len(sweeps) >= 2
          and "--min-rtt-timeout" in sweeps[1], str(sorted(live)))


async def test_446():
    print("\n[HH] 4.4.6 B109 a removed open camera comes back open")
    keep_cams, keep_removed = dict(cd.CAMERAS), dict(cd.REMOVED_CAMERAS)
    try:
        cd.CAMERAS.clear(); cd.REMOVED_CAMERAS.clear()
        open_cam = camera(id="10.0.0.70_554", ip="10.0.0.70", status="ready", name="Hall",
                          stream_url="rtsp://10.0.0.70:554/stream", credentials=None,
                          stream_profiles=[{"url": "rtsp://10.0.0.70:554/stream"}])
        blank = camera(id="10.0.0.71_554", ip="10.0.0.71", status="ready", name="Blank",
                       stream_url="rtsp://10.0.0.71:554/stream", credentials=cd.encrypt_creds("", ""),
                       stream_profiles=[])
        locked = camera(id="10.0.0.72_554", ip="10.0.0.72", status="ready", name="Locked",
                        stream_url="rtsp://10.0.0.72:554/stream", credentials=cd.encrypt_creds("admin", "x"))
        in_url = camera(id="10.0.0.73_554", ip="10.0.0.73", status="ready", name="InUrl",
                        stream_url="rtsp://admin:x@10.0.0.73:554/stream", credentials=None,
                        stream_profiles=[])
        for c in (open_cam, blank, locked, in_url):
            cd._remember_removed(c)
        R = cd.REMOVED_CAMERAS
        check("HH1 4.4.6 B109 an open stream is kept as ready, with no password asked",
              R["10.0.0.70_554"]["status"] == "ready" and not R["10.0.0.70_554"].get("requires_credentials"),
              str(R["10.0.0.70_554"].get("status")))
        check("HH2 4.4.6 B109 a blank login (Connect with empty fields) counts as open",
              R["10.0.0.71_554"]["status"] == "ready", str(R["10.0.0.71_554"].get("status")))
        check("HH3 4.4.6 B109 a saved login or a login in the address still asks for one",
              R["10.0.0.72_554"]["status"] == "needs_credentials"
              and R["10.0.0.73_554"]["status"] == "needs_credentials"
              and all(R[i].get("credentials") is None for i in R)
              and "admin:" not in json.dumps(list(R.values())))
    finally:
        cd.CAMERAS.clear(); cd.CAMERAS.update(keep_cams)
        cd.REMOVED_CAMERAS.clear(); cd.REMOVED_CAMERAS.update(keep_removed)


async def test_440():
    print("\n[DD] 4.4.0 D10/D11 Home Assistant entities, B59")
    from unittest import mock
    from aiohttp.test_utils import TestClient, TestServer
    import shutil as _sh
    HA = sys.modules["anycam_ha"]
    M = sys.modules["anycam_motion"]
    G = sys.modules["anycam_go2rtc"]
    ROOT = Path(__file__).resolve().parent.parent
    keep_cams = dict(cd.CAMERAS)
    keep_ha = {k: (set(v) if isinstance(v, set) else v) for k, v in HA._HA.items()}
    keep_snap = dict(cd._SNAP)
    try:
        # DD1 the entity key: MAC and channel, never the name or the address alone
        a = {"id": "10.0.0.5_554", "mac_addr": "AA-BB-CC-DD-EE-01", "channel": 3, "name": "Porch"}
        b = dict(a, id="10.0.0.9_554", name="Back door")
        c = {"id": "10.0.0.7_onvif", "name": "No MAC"}
        check("DD1 D10 the entity key is the MAC and channel; it survives a new address and a rename",
              HA.ha_key(a) == "aabbccddee01-ch3" == HA.ha_key(b)
              and HA.ha_key({"mac_addr": "aa:bb:cc:dd:ee:02"}) == "aabbccddee02"
              and HA.ha_key(c) == "id-10-0-0-7-onvif", str([HA.ha_key(a), HA.ha_key(c)]))

        # DD2 the integration copy: new, current, updated; only custom_components/anycam
        src = ROOT / "ha_integration" / "anycam"
        ha_dir = SCRATCH / "ha-config"
        _sh.rmtree(ha_dir, ignore_errors=True)
        (ha_dir / "custom_components" / "other").mkdir(parents=True)
        (ha_dir / "custom_components" / "other" / "keep.txt").write_text("x")
        r1 = HA.install_integration(src, ha_dir)
        r2 = HA.install_integration(src, ha_dir)
        src2 = SCRATCH / "ha-src" / "anycam"
        _sh.rmtree(src2.parent, ignore_errors=True)
        _sh.copytree(src, src2)
        man = json.loads((src2 / "manifest.json").read_text())
        man["version"] = "9.9.9"
        (src2 / "manifest.json").write_text(json.dumps(man))
        r3 = HA.install_integration(src2, ha_dir)
        r4 = HA.install_integration(src, SCRATCH / "no-such-ha")
        check("DD2 D10 the integration is copied when new or changed, never otherwise; other folders untouched",
              (r1, r2, r3, r4) == ("new", "current", "updated", "none")
              and HA.manifest_version(ha_dir / "custom_components" / "anycam") == "9.9.9"
              and (ha_dir / "custom_components" / "other" / "keep.txt").exists()
              and not (ha_dir / "custom_components" / ".anycam-new").exists(), str((r1, r2, r3, r4)))
        man0 = json.loads((src / "manifest.json").read_text())
        const = (src / "const.py").read_text()
        check("DD2 ... the manifest's version and const.VERSION agree",
              f'VERSION = "{man0["version"]}"' in const, man0["version"])

        # DD3 the token: made once, kept
        HA.DATA_DIR = SCRATCH
        (SCRATCH / HA.TOKEN_NAME).unlink(missing_ok=True)
        t1 = HA.load_token()
        t2 = HA.load_token()
        check("DD3 D10 the integration's token is made once and kept in /data",
              len(t1) >= 32 and t1 == t2 and (SCRATCH / "ha-token").read_text() == t1)

        # the app: the HA routes behind B101's check
        HA._HA.update(token=t1, bundled=man0["version"], installed="current", loaded=None,
                      restart_needed=True, noticed=False, clients=set(), last=None, online={})
        cd.CAMERAS.clear()
        cd.CAMERAS["c1"] = {"id": "c1", "ip": "10.0.0.5", "name": "Porch", "status": "ready",
                            "mac_addr": "aa:bb:cc:dd:ee:01", "stream_url": "rtsp://u:p@10.0.0.5:554/main"}
        cd.CAMERAS["c2"] = {"id": "c2", "ip": "10.0.0.6", "name": "Garage", "status": "needs_credentials",
                            "stream_url": "rtsp://10.0.0.6:554/main"}
        # Not make_app: its shutdown hook would stop go2rtc for the later tests
        app = web.Application(middlewares=[cd._ingress_only])
        HA.add_routes(app)
        client = TestClient(TestServer(app))
        await client.start_server()
        auth = {"Authorization": f"Bearer {t1}", HA.INTEGRATION_HEADER: man0["version"]}
        try:
            # DD4 the token is needed; the state lists the cards as they are
            r0 = await client.get("/api/ha/state")
            rb = await client.get("/api/ha/state", headers={"Authorization": "Bearer wrong"})
            dismissed = []
            async def fake_api(method, path, payload=None):
                dismissed.append(path)
            with mock.patch.object(M, "_ha_api", fake_api):
                r = await client.get("/api/ha/state", headers=auth)
                body = await r.json()
                await asyncio.sleep(0)
            names = [c["name"] for c in body["cameras"]]
            c2 = next(c for c in body["cameras"] if c["id"] == "c2")
            check("DD4 D10 /api/ha needs the token; the state lists every card with its name and login",
                  r0.status == 401 and rb.status == 401 and r.status == 200
                  and sorted(names) == ["Garage", "Porch"] and c2["logged_in"] is False
                  and body["ingress_path"] == cd.INGRESS_PATH, f"{r0.status} {rb.status} {names}")
            check("DD4 ... the running integration ends the restart notice",
                  HA._HA["restart_needed"] is False and HA._HA["loaded"] == man0["version"]
                  and "services/persistent_notification/dismiss" in dismissed, str(dismissed))

            # DD5 snapshots: the login picture without a login; a fresh card picture with one
            r = await client.get("/api/ha/snapshot/c2", headers=auth)
            ph = await r.read()
            cd._SNAP["c1"] = {"frame": b"\xff\xd8JPEGDATA", "frame_time": time.monotonic()}
            r = await client.get("/api/ha/snapshot/c1", headers=auth)
            fresh = await r.read()
            check("DD5 D10 a camera with no login gives the login picture; a logged-in one its card picture",
                  ph[:2] == b"\xff\xd8" and len(ph) > 1000 and fresh == b"\xff\xd8JPEGDATA")

            # DD6 the stream: AnyCam's relay only, never the camera itself
            relayed = f"rtsp://anycam:pw@{G.GO2RTC_API_HOST}:{G.GO2RTC_RTSP_PORT}/c1"
            async def relay_ok(cid, url):
                return relayed
            async def relay_direct(cid, url):
                return url
            with mock.patch.object(G, "_go2rtc_relay", relay_ok):
                s1 = await (await client.get("/api/ha/stream/c1", headers=auth)).json()
                s2 = await (await client.get("/api/ha/stream/c2", headers=auth)).json()
            with mock.patch.object(G, "_go2rtc_relay", relay_direct):
                s3 = await (await client.get("/api/ha/stream/c1", headers=auth)).json()
            check("DD6 D10 the stream is AnyCam's go2rtc relay; no login or no relay gives none",
                  s1["url"] == relayed and s2["url"] is None and s3["url"] is None, str((s1, s2, s3)))

            # DD7 a rename in Home Assistant renames the card; the switch arms the camera
            saved = []
            with mock.patch.object(HA, "save_cameras", lambda: saved.append(1)):
                r = await client.post("/api/ha/rename/c1", json={"name": "Front porch"}, headers=auth)
            armed = []
            async def fake_arm(cid, want):
                armed.append((cid, want))
                return want
            with mock.patch.object(M, "set_armed", fake_arm):
                ra = await client.post("/api/ha/arm/c1", json={"enabled": True}, headers=auth)
            check("DD7 D10/D11 a rename in Home Assistant renames the card and saves it; the switch arms it",
                  r.status == 200 and cd.CAMERAS["c1"]["name"] == "Front porch" and saved
                  and ra.status == 200 and armed == [("c1", True)], str((r.status, armed)))

            # DD8 the WebSocket: the state first, then events with the clip's media address
            ws = await client.ws_connect("/api/ha/ws", headers=auth)
            first = await ws.receive_json(timeout=5)
            HA.ha_event("c1", "motion_started", {"zone": "Driveway"})
            ev1 = await ws.receive_json(timeout=5)
            HA.ha_event("c1", "recording_saved", {"files": [Path("/media/anycam/Porch/Porch-20261206-101500.mp4")]})
            ev2 = await ws.receive_json(timeout=5)
            await ws.close()
            check("DD8 D11 the integration gets the state, then motion_started and recording_saved",
                  first["type"] == "state" and ev1["event"] == "motion_started"
                  and ev1["data"] == {"zone": "Driveway"} and ev1["key"] == "aabbccddee01"
                  and ev2["data"]["media_content_id"]
                  == "media-source://media_source/local/anycam/Porch/Porch-20261206-101500.mp4",
                  str((first.get("type"), ev1, ev2)))

            # DD9 the page's restart bar: no restart without the user's press, and none when not needed
            HA._HA["restart_needed"] = False
            st = await (await client.get("/api/ha-status")).json()
            r409 = await client.post("/api/ha-restart")
            HA._HA["restart_needed"] = True
            calls = []
            async def fake_api2(method, path, payload=None):
                calls.append(path)
            with mock.patch.object(M, "_ha_api", fake_api2):
                rr = await client.post("/api/ha-restart")
            check("DD9 D10 the Restart button restarts Home Assistant only when a restart is needed",
                  st["restart_needed"] is False and r409.status == 409 and rr.status == 200
                  and calls == ["services/homeassistant/restart"], str(calls))
        finally:
            await client.close()

        # DD10 motion, recording, zones and online for the sensors
        now = time.monotonic()
        cd._SNAP.pop("c1", None)
        M._MOTION["c1"] = {"enabled": True, "recording": True, "last_motion": now,
                           "rec_zone_list": ["Driveway"], "detector_live": True}
        v = HA.camera_view(cd.CAMERAS["c1"], now)
        M._MOTION["c1"] = {"enabled": True, "recording": False, "last_motion": now - 60}
        v2 = HA.camera_view(cd.CAMERAS["c1"], now)
        M._MOTION.pop("c1", None)
        v3 = HA.camera_view(cd.CAMERAS["c1"], now)
        check("DD10 D11 motion, recording and the active zone; online true, false or unknown",
              v["motion"] and v["recording"] and v["zones_active"] == ["Driveway"] and v["online"] is True
              and not v2["motion"] and v2["online"] is False and v3["online"] is None and not v3["armed"],
              str((v, v2, v3)))

        # DD11 camera_offline fires once when a camera drops
        sent = []
        with mock.patch.object(HA, "ha_event", lambda cid, kind, data=None: sent.append((cid, kind))):
            HA._HA["online"] = {}
            HA._offline_events({"cameras": [{"id": "c1", "online": True}]})
            HA._offline_events({"cameras": [{"id": "c1", "online": False}]})
            HA._offline_events({"cameras": [{"id": "c1", "online": False}]})
        check("DD11 D11 camera_offline fires once when the camera drops", sent == [("c1", "camera_offline")],
              str(sent))

        # DD12 the motion code sends the events (NEEDS) and the page button shares set_armed
        msrc = Path(M.__file__).read_text(encoding="utf-8")
        check("DD12 D11 recordings send motion_started and recording_saved; one arming path",
              "'ha_event'," in msrc and 'ha_event(camera_id, "motion_started"' in msrc
              and "ai_recording_saved(camera_id, parts)" in msrc                # 5.0.0 (C48): it sends the event
              and "enabled = await set_armed(camera_id" in msrc)

        # DD13 the add-on's config: Home Assistant's folder, discovery; the package carries the integration
        cfg = (ROOT / "config.yaml").read_text(encoding="utf-8")
        dock = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        pkg = (ROOT / "package_release.py").read_text(encoding="utf-8")
        check("DD13 D10 config.yaml maps Home Assistant's folder and lists the anycam discovery; "
              "the image and the package carry the integration",
              "type: homeassistant_config" in cfg and "discovery:\n  - anycam" in cfg
              and "COPY ha_integration/anycam /ha_integration/anycam" in dock
              and '"ha_integration" / "anycam"' in pkg)

        # DD14 B59: the long timeout is on the Reolink Home Hub / NVR entry
        hub = next(b for b in cd.CAMERA_DB if b["name"] == "Reolink NVR / Home Hub")
        check("DD14 B59 Reolink battery cameras behind a Home Hub or NVR get the long RTSP timeout",
              hub.get("throttle_type") == "session_time_cap")
    finally:
        cd.CAMERAS.clear()
        cd.CAMERAS.update(keep_cams)
        HA._HA.update(keep_ha)
        cd._SNAP.clear()
        cd._SNAP.update(keep_snap)


async def test_432():
    print("\n[CC] 4.3.2 B101 ingress only, B91 recording stream retry")
    from unittest import mock
    N = sys.modules["anycam_net"]
    M = sys.modules["anycam_motion"]

    # CC1 B101: only Home Assistant's ingress proxy and the Pi itself may call AnyCam
    good = ["172.30.32.2", "127.0.0.1", "::1", "::ffff:172.30.32.2", "::ffff:127.0.0.1"]
    bad = ["172.30.32.1", "10.0.0.5", "192.168.50.20", "fe80::1%eth0", "", None, "not-an-ip"]
    check("CC1 B101 ingress and loopback are let in; other addresses are not",
          all(N.is_allowed_client(a) for a in good) and not any(N.is_allowed_client(a) for a in bad),
          str([a for a in good if not N.is_allowed_client(a)] + [a for a in bad if N.is_allowed_client(a)]))

    # CC2 B101: the server refuses a network caller with 403 and serves ingress
    def req(remote):
        tr = mock.Mock()
        tr.get_extra_info.side_effect = lambda k, d=None: (remote, 40000) if k == "peername" else d
        return make_mocked_request("GET", "/api/cameras", transport=tr)
    async def handler(_r):
        return web.Response(text="served")
    cd._REFUSED_LOGGED.clear()
    r_net = await cd._ingress_only(req("10.0.0.9"), handler)
    r_ing = await cd._ingress_only(req("172.30.32.2"), handler)
    r_lo = await cd._ingress_only(req("127.0.0.1"), handler)
    check("CC2 B101 a device on the network gets 403; ingress and the Pi are served",
          r_net.status == 403 and r_ing.text == "served" and r_lo.text == "served",
          f"{r_net.status} {r_ing.status} {r_lo.status}")

    # CC3 B101: one log line an hour for each refused address, not one per request
    with mock.patch.object(cd.log, "warning") as warn:
        cd._REFUSED_LOGGED.clear()
        for _ in range(5):
            await cd._ingress_only(req("10.0.0.9"), handler)
        await cd._ingress_only(req("10.0.0.10"), handler)
    check("CC3 B101 refused requests are logged once an hour for each address",
          warn.call_count == 2, str(warn.call_count))

    # CC4 B101: the check is on the app
    app = cd.make_app()
    check("CC4 B101 the web server runs every request through the check",
          cd._ingress_only in app.middlewares)

    # CC5 B91: the recording stream waits at most 1 min ...
    src = Path(M.__file__).read_text(encoding="utf-8")
    check("CC5 B91 the recording stream's retry wait is capped at 1 min",
          M.MOTION_BUF_RETRY_MAX_S == 60.0
          and "delay = min(delay * 2, MOTION_BUF_RETRY_MAX_S)" in src
          and "await _buffer_retry_wait(ms, delay)" in src)

    # CC6 B91: ... and tries again early once live detection is back
    keep = M.MOTION_PIPE_RETRY_S
    try:
        M.MOTION_PIPE_RETRY_S = 0.05
        t0 = time.monotonic()
        await M._buffer_retry_wait({"detector_live": True}, 60.0)
        early = time.monotonic() - t0
        t0 = time.monotonic()
        await M._buffer_retry_wait({"detector_live": False}, 0.3)
        full = time.monotonic() - t0
    finally:
        M.MOTION_PIPE_RETRY_S = keep
    check("CC6 B91 with detection back the wait ends early; without it, the full wait",
          early < 2.5 and 0.25 <= full < 1.5, f"early {early:.2f} s, full {full:.2f} s")


async def test_431():
    print("\n[BB] 4.3.1 B97 login check, B98 card pictures, B99 mDNS, B100 frame rate and RTSP walk")
    loop = asyncio.get_running_loop()
    G = sys.modules["anycam_go2rtc"]
    keep = dict(cd.CAMERAS)
    ready = cd._GO2RTC_READY
    try:
        # BB1 B97: while AnyCam checks a camera after its login, the card is told to wait
        cd.CAMERAS.clear()
        cd.CAMERAS["ms"] = {"id": "ms", "ip": "10.0.0.22", "stream_url": "rtsp://10.0.0.22:554/11"}
        cd._GO2RTC_READY = True
        G.LOGIN_CHECKS.add("ms")
        r = await cd.api_go2rtc_card(make_mocked_request(
            "GET", "/api/go2rtc/card/ms", match_info={"camera_id": "ms"}))
        body = json.loads(r.body)
        check("BB1 B97 during the login check the card is told to wait 3 s, not to fail",
              body == {"ok": False, "reason": G.LOGIN_CHECK_REASON, "wait_ms": 3000}, str(body))

        # BB2 B97: the mark ends with the check, also when the check fails
        async def boom():
            raise RuntimeError("ffprobe failed")
        A = sys.modules["anycam_credentials"]
        await A._login_check("ms", asyncio.sleep(0))
        gone_ok = "ms" not in G.LOGIN_CHECKS
        G.LOGIN_CHECKS.add("ms")
        try:
            await A._login_check("ms", boom())
        except RuntimeError:
            pass
        check("BB2 B97 the login check mark ends with the check, also after an error",
              gone_ok and "ms" not in G.LOGIN_CHECKS)
        src = Path(A.__file__).read_text(encoding="utf-8")
        check("BB2 ... the codec check after an ONVIF login runs under the mark",
              "LOGIN_CHECKS.add(cid)" in src and "_login_check(cid, _fix_codec())" in src)

        # BB3 B97: the log names the camera, not the network, when go2rtc gave no answer
        line = cd._live_fail_line("ms", "card", "no video within 15 s (the camera did not answer)")
        check("BB3 B97 no answer from the camera: the log says so and when the card tries again",
              "did not answer go2rtc" in line and "1 minute" in line and "losing data" not in line, line)

        # BB4 B98: a card's pictures come from the smallest measured RTSP stream
        ms = {"stream_url": "rtsp://10.0.0.22:554/11", "stream_width": 3840, "stream_codec": "h264",
              "stream_profiles": [
                  {"url": "rtsp://10.0.0.22:554/11", "stream_width": 3840, "stream_codec": "h264"},
                  {"url": "rtsp://10.0.0.22:554/12", "stream_width": 1280, "stream_height": 720,
                   "stream_codec": "h264"},
                  {"url": "rtsp://10.0.0.22:554/13", "stream_width": 640, "stream_codec": "mjpeg"},
                  {"url": "http://10.0.0.22/snap.jpg", "stream_width": 320}]}
        pick = cd._card_snap_stream(ms)
        only_main = dict(ms, stream_profiles=ms["stream_profiles"][:1])
        unknown = dict(ms, stream_profiles=[ms["stream_profiles"][0], {"url": "rtsp://10.0.0.22:554/12"}])
        check("BB4 B98 the card reads the 1280-wide RTSP sub-stream; never MJPEG, HTTP or a stream of unknown size",
              pick and pick["url"].endswith("/12") and cd._card_snap_stream(only_main) is None
              and cd._card_snap_stream(unknown) is None and cd._card_snap_stream({"stream_url": ""}) is None,
              str(pick))

        # BB5 B98: the choice per ffmpeg run, and the main stream after a sub-stream with no picture
        cd.CAMERAS["ms"] = ms
        st = {}
        S = sys.modules["anycam_snap"]
        sw = S._card_snap_choice("ms", ms, st, "sw")
        hevc_sub = dict(ms, stream_profiles=[ms["stream_profiles"][0],
                                             dict(ms["stream_profiles"][1], stream_codec="hevc")])
        cd.CAMERAS["ms"] = hevc_sub
        hw = S._card_snap_choice("ms", hevc_sub, {}, "hw:h264_v4l2m2m")
        cd.CAMERAS["ms"] = ms
        check("BB5 B98 software decode takes the sub-stream; a hardware decoder for another codec does not",
              sw and st.get("card_sub_run") is True and hw is None)
        S._card_sub_gave_nothing("ms", st, 12)
        after_frames = st.get("card_sub_failed")
        S._card_sub_gave_nothing("ms", st, 0)
        check("BB5 ... a sub-stream run with no picture: the main stream from then on (not after pictures)",
              not after_frames and st.get("card_sub_failed") is True
              and S._card_snap_choice("ms", ms, st, "sw") is None and st["card_sub_run"] is False)
        snap_src = Path(S.__file__).read_text(encoding="utf-8")
        check("BB5 ... the card's ffmpeg run uses the choice, before the 4K keyframe rule",
              snap_src.index("if card_sub := _card_snap_choice(") < snap_src.index("elif is_hevc and stream_w >= 3840:"))
    finally:
        G.LOGIN_CHECKS.discard("ms")
        cd._GO2RTC_READY = ready
        cd.CAMERAS.clear(); cd.CAMERAS.update(keep)

    # BB6 B99: only answers count, and never from the add-on's own addresses
    import struct as _st
    question = _st.pack(">HHHHHH", 0, 0, 1, 0, 0, 0) + b"\x07_camera\x04_tcp\x05local\x00"
    answer = _st.pack(">HHHHHH", 0, 0x8400, 0, 1, 0, 0) + b"\x07_camera\x04_tcp\x05local\x00"
    scan_src = Path(sys.modules["anycam_scan"].__file__).read_text(encoding="utf-8")
    check("BB6 B99 an mDNS question is not an answer; an answer is; too short is neither",
          not cd.mdns_is_answer(question) and cd.mdns_is_answer(answer) and not cd.mdns_is_answer(b"\x00\x00\x84"))
    check("BB6 ... the scan skips questions and the add-on's own addresses",
          "if not mdns_is_answer(data) or ip in own:" in scan_src
          and "own = {a for _, a in anycam_net.interface_addresses()}" in scan_src)

    # BB7 B100: the frame rate; a short probe's average of 0.2 is no rate
    check("BB7 B100 frame rate: 25 kept; 1/5 average -> the stated 15; nothing sensible -> 0 (unknown)",
          cd._probe_fps({"avg_frame_rate": "25/1"}) == 25
          and cd._probe_fps({"avg_frame_rate": "1/5", "r_frame_rate": "15/1"}) == 15
          and cd._probe_fps({"avg_frame_rate": "1/5", "r_frame_rate": "90000/1"}) == 0
          and cd._probe_fps({"avg_frame_rate": "0/0"}) == 0 and cd._probe_fps({}) == 0)

    # BB8 B100: a camera that closes the connection after TEARDOWN: a new connection, no reset counted
    rst = []
    real_rst = cd._record_rst_observation
    cd._record_rst_observation = lambda host: rst.append(host)
    srv = _FakeRTSP({"/11": "ok_die", "/12": "ok"})
    try:
        urls = [f"rtsp://127.0.0.1:{srv.port}/11", f"rtsp://127.0.0.1:{srv.port}/12"]
        t0 = time.monotonic()
        res = await loop.run_in_executor(None, lambda: cd._validate_rtsp_urls_single_socket(
            "127.0.0.1", srv.port, urls, "admin", "good", 3.0, None, "", 0.2))
        took = time.monotonic() - t0
    finally:
        srv.stop()
        cd._record_rst_observation = real_rst
    check("BB8 B100 closed after TEARDOWN: the next address is checked on a new connection",
          res == {urls[0]: True, urls[1]: True}, str(res))
    check("BB8 ... the close is not counted as a reset, and the wait stays short", rst == [] and took < 6, f"{rst} {took:.1f}s")
    srv = _FakeRTSP({"/11": "ok_die", "/12": "ok"})
    cd._record_rst_observation = lambda host: rst.append(host)
    try:
        res2 = await loop.run_in_executor(None, lambda: cd._validate_rtsp_urls_single_socket(
            "127.0.0.1", srv.port, [f"rtsp://127.0.0.1:{srv.port}/12", f"rtsp://127.0.0.1:{srv.port}/11"],
            "admin", "good", 3.0, None, ""))
    finally:
        srv.stop()
        cd._record_rst_observation = real_rst
    check("BB8 ... without a close, one connection as before",
          all(res2.values()) and rst == [], str(res2))


async def test_462():
    print("\n[JJ] 4.7.0 the official go2rtc v1.11.0 (4.6.2 B113 shipped a patched 1.9.14)")
    dock = (REPO / "Dockerfile").read_text(encoding="utf-8")
    ver = re.search(r"^ARG GO2RTC_VERSION=(\S+)", dock, re.M)
    check("JJ1 4.7.0 the Dockerfile downloads go2rtc v1.11.0 from go2rtc's own release",
          bool(ver) and ver.group(1) == "v1.11.0"
          and "github.com/AlexxIT/go2rtc/releases/download/${GO2RTC_VERSION}/" in dock
          and re.findall(r"crystalheeler/anycam/releases/download/(\S+?)/", dock) == [], ver.group(1) if ver else "no GO2RTC_VERSION")
    pins = {a: (re.search(rf"^ARG GO2RTC_SHA256_{a.upper()}=(\S+)", dock, re.M) or [None, None])[1]
            for a in ("arm64", "amd64")}
    check("JJ2 4.7.0 the pinned digests are the ones GitHub lists for go2rtc v1.11.0",
          pins == {"arm64": "876cb62cd9140e8bb21db02b4539d44aed5b565bc24996cb94f8b9e87ea035f0",
                   "amd64": "1929e3f41bbb9dae76e0180a25271f019c66e291aef316e225fd044fbb51686c"}, str(pins))
    check("JJ3 4.7.0 AnyCam's own go2rtc build is gone with it", not (REPO / "go2rtc").exists())
    player = (REPO / "www" / "video-rtc.js").read_text(encoding="utf-8")
    check("JJ4 4.7.0 the browser player is go2rtc v1.11.0's, as the binary",
          "blob/v1.11.0/www/video-rtc.js" in player.split("*/")[0]
          and "if (this.ws === ws) this.onopen();" in player)
    check("JJ5 the MIT license of go2rtc travels with the player", "MIT License" in player.split("*/")[0])


# ── KA. 4.7.0 C39 feed light, C40 feed-lost alert, C41 keyframe interval ──────
def _moved_settings(runsh: str, saved: dict) -> dict | None:
    """run.sh's own jq program over saved settings; None where jq is not installed."""
    import shutil
    import subprocess
    jq = shutil.which("jq")
    if not jq:
        return None
    prog = runsh.split("MOVE_SETTINGS='", 1)[1].split("'", 1)[0]
    r = subprocess.run([jq, "-c", prog], input=json.dumps(saved), capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


async def test_470():
    print("\n[KA] 4.7.0 C39 feed light, C40 feed-lost alert, C41 keyframe interval")
    F = sys.modules["anycam_feed"]
    G = sys.modules["anycam_go2rtc"]
    saved = (dict(cd.CAMERAS), dict(G._PRELOADS), dict(G._PREWARM_PAUSED), F.CFG_FEED_ALERT,
             F.CFG_FEED_PUSH, F.ha_event, cd._ha_api, cd._ha_notify)
    try:
        cd.CAMERAS.clear()
        cd.CAMERAS["camA"] = {"id": "camA", "name": "Porch", "status": "ready"}
        cd.CAMERAS["camB"] = {"id": "camB", "name": "Yard", "status": "ready"}
        G._PRELOADS.clear()
        G._PRELOADS.update({"sA_main": "camA", "sA_card": "camA"})
        G._PREWARM_PAUSED.clear()
        F._FEED.clear()

        def streams(a_main, a_card, ida="p1"):
            return {"sA_main": {"producers": [{"id": ida, "bytes_recv": a_main}]},
                    "sA_card": {"producers": [{"id": "p2", "bytes_recv": a_card}]}}
        t2 = 1620.0
        F.feed_step(streams(500, 9300, ida="p9"), t2)
        F.feed_step(streams(900, 9400, ida="p9"), t2 + 1)
        for i in range(2, 8):
            F.feed_step(streams(900, 9400, ida="p9"), t2 + i)
        st = F._FEED["camA"]
        check("KA4 no new video on any stream for 5 s or more: down since the last video",
              st["down_since"] == t2 + 1, str(st["down_since"]))

        # C40 alerts
        sent, events = [], []

        async def fake_api(method, path, payload=None):
            if (method, path) == ("GET", "services"):
                return [{"domain": "light", "services": {"mobile_app_not_me": {}}},
                        {"domain": "notify", "services": {"notify": {}, "send_message": {}, "mobile_app_tab": {},
                                                          "persistent_notification": {}, "mobile_app_phone": {}}}]
            sent.append((path, payload))
            return {}

        async def fake_notify(title, message, nid):
            sent.append(("persistent:" + nid, {"title": title, "message": message}))
        cd._ha_api = fake_api
        cd._ha_notify = fake_notify
        F.ha_event = lambda cid, kind, data=None: events.append((cid, kind, dict(data or {})))
        F.CFG_FEED_ALERT = "10s"
        F.CFG_FEED_PUSH = False
        check("KA5 4.7.1 push off: no phone is asked for", await F.push_services() == [])
        F.CFG_FEED_PUSH = True
        got = await F.push_services()
        check("KA5 4.7.1 push on: every phone and tablet with the Home Assistant app, nothing else",
              got == ["mobile_app_phone", "mobile_app_tab"], str(got))
        F._ALERTS.clear(); F._ALERTS_LOADED["done"] = True
        check("KA5 ... a camera with no choice of its own uses the Configuration tab's",
              F.alert_choice("camA") == "global" and F.alert_after_s("camA") == 10)
        await F.feed_alerts(t2 + 7)
        check("KA6 C40 down 6 s with a 10 s alert: nothing sent yet", sent == [] and events == [], str(sent))
        F.feed_step(streams(900, 9400, ida="p9"), t2 + 12)
        await F.feed_alerts(t2 + 12)
        paths = [p for p, _ in sent]
        check("KA6 ... at 11 s: the Home Assistant notification, both phones and the feed_lost event",
              paths == ["persistent:anycam_feed_camA", "services/notify/mobile_app_phone",
                        "services/notify/mobile_app_tab"]
              and "Porch" in sent[0][1]["title"] and events == [("camA", "feed_lost", {"seconds": 11})],
              f"{paths} {events}")
        sent.clear(); events.clear()
        F.feed_step(streams(900, 9400, ida="p9"), t2 + 20)
        await F.feed_alerts(t2 + 20)
        check("KA6 ... once per drop", sent == [] and events == [])
        F.feed_step(streams(5000, 9400, ida="p9"), t2 + 21)
        await F.feed_alerts(t2 + 21)
        check("KA7 C40 video back: the same notification says so, with how long, and feed_restored",
              [p for p, _ in sent][:1] == ["persistent:anycam_feed_camA"] and "back" in sent[0][1]["title"]
              and "20 s" in sent[0][1]["message"] and events == [("camA", "feed_restored", {"seconds": 20})],
              f"{sent[:1]} {events}")
        check("KA7 ... and it is no longer down", F._FEED["camA"]["down_since"] is None)

        # the cog menu's choice, saved and read back
        F._ALERTS.clear(); F._ALERTS_LOADED["done"] = False
        req = make_mocked_request("POST", "/api/cameras/camA/feed", match_info={"camera_id": "camA"})
        async def body_off():
            return {"alert": "off"}
        req.json = body_off
        r = await F.api_feed_settings(req)
        d = json.loads(r.body)
        check("KA8 C40 a camera set to Off sends no alert, whatever the Configuration tab says",
              r.status == 200 and d["alert"] == "off" and F.alert_after_s("camA") is None, str(d))
        saved_file = json.loads((Path(cd.DATA_DIR) / F.ALERT_FILE).read_text(encoding="utf-8"))
        check("KA8 ... kept in the add-on's data folder", saved_file == {"camA": "off", F.ALERT_TAB_KEY: "10s"}, str(saved_file))

        # 5.0.0-rc9 (C49): a changed Configuration tab value replaces the cameras' own
        def restart(tab: str) -> dict:
            F.CFG_FEED_ALERT = tab
            F._ALERTS.clear(); F._ALERTS_LOADED["done"] = False
            F._alerts_load()
            return json.loads((Path(cd.DATA_DIR) / F.ALERT_FILE).read_text(encoding="utf-8"))
        restart("10s")
        check("C49 a restart with the same Configuration tab value keeps the camera's own choice",
              F.alert_choice("camA") == "off")
        F._ALERTS["camB"] = "1h"; F._alerts_save()
        kept = restart("5min")
        check("C49 ... a changed one replaces the cameras' times, once, but one that is Off stays Off",
              F.alert_choice("camB") == "global" and F.alert_after_s("camB") == 300
              and F.alert_choice("camA") == "off" and F.alert_after_s("camA") is None
              and kept == {F.ALERT_TAB_KEY: "5min", "camA": "off"}, str(kept))
        F._ALERTS["camA"] = "30s"; F._alerts_save()
        restart("5min")
        check("C49 ... a choice made after that counts again", F.alert_after_s("camA") == 30)
        (Path(cd.DATA_DIR) / F.ALERT_FILE).write_text('{"camA": "1h"}', encoding="utf-8")
        kept = restart("5min")
        check("C49 the first start after the update keeps every camera's choice",
              F.alert_choice("camA") == "1h" and kept == {"camA": "1h", F.ALERT_TAB_KEY: "5min"}, str(kept))
        check("C49 the choice that follows the tab says where its value comes from",
              F._choices()[0] == {"value": "global", "label": "5min (See App Settings Config Tab)"})
        F.CFG_FEED_ALERT = "10s"
        req = make_mocked_request("POST", "/api/cameras/camA/feed", match_info={"camera_id": "camA"})
        async def body_bad():
            return {"alert": "3s"}
        req.json = body_bad
        r = await F.api_feed_settings(req)
        check("KA8 ... a time that is not offered is refused", r.status == 400)
        req = make_mocked_request("POST", "/api/cameras/camA/feed", match_info={"camera_id": "camA"})
        async def body_24():
            return {"alert": "24h"}
        req.json = body_24
        r = await F.api_feed_settings(req)
        check("KA8 ... 24h is the longest choice and 5s the shortest",
              F.alert_after_s("camA") == 86400 and min(F.ALERT_CHOICES.values()) == 5
              and max(F.ALERT_CHOICES.values()) == 86400)
        F.CFG_FEED_ALERT = "bogus"
        check("KA8 ... an unknown Configuration tab value means off", F.global_alert() == "off")

        # C41 the keyframe interval
        check("KA9 C41 ffprobe lines: time and keyframe flag",
              F.kf_parse("1.040000,K__\n") == (1.04, True) and F.kf_parse("1.08,__\n") == (1.08, False)
              and F.kf_parse("N/A,K_\n") == (None, True) and F.kf_parse("\n") is None)
        res = F.kf_result([0.0, 2.0, 4.0, 6.0], [50, 50, 50])
        check("KA9 ... a steady 2 s interval reads \"Every 2 seconds\"", F.kf_text(res) == "Every 2 seconds"
              and res["frames"] == 50, str(res))
        check("KA9 ... 1 s: \"Every 1 second\"; MJPEG at 5 pictures a second: \"Every 0.2 seconds\"",
              F.kf_text(F.kf_result([0, 1, 2], [])) == "Every 1 second"
              and F.kf_text(F.kf_result([0, 0.2, 0.4], [])) == "Every 0.2 seconds")
        check("KA9 ... Smart Codec, gaps that vary: the range",
              F.kf_text(F.kf_result([0, 1, 9, 11], [])) == "Every 1\u20138 seconds")
        check("KA9 ... one keyframe: no answer", F.kf_result([3.0], []) is None and F.kf_text(None) == "")
        r = await F.api_keyframes(make_mocked_request("GET", "/api/keyframes?src=not_a_stream"))
        check("KA10 C41 only a stream AnyCam registered can be measured", r.status == 404)

        # the page and the files
        page = (REPO / "page_script.py").read_text(encoding="utf-8")
        html = (REPO / "anycam_page.py").read_text(encoding="utf-8")
        check("KA11 5.0.0-rc16: the card's dot is the light, its picture has the strip, and Enhanced View has its own",
              "feedHTML(cam) + feedStripHTML(cam)" in page and "+ statusDotHTML(cam)" in page
              and '>Connection stability</span>\n  <span id="focus-feed-light" data-conn' in html and 'id="focus-feed-light"' in html
              and "setInterval(syncFeed, FEED_POLL_MS)" in page)
        check("KA11 ... C41 Enhanced View's text is \"Detected Keyframe Interval: \"",
              "'Detected Keyframe Interval: ' + text" in page and 'id="focus-kf"' in html)
        check("KA11 ... C40 the cog menu has the camera's alert",
              'id="cs-feed"' in html and "_csFeedLoad(camId)" in page)
        cfg = (REPO / "config.yaml").read_text(encoding="utf-8")
        check("KA12 C40 the Configuration tab offers the same times as the cog menu",
              'feed_alert_after: "list(off|' + "|".join(F.ALERT_CHOICES) + ')"' in cfg)
        order = re.findall(r"^  ([a-z_]+):$", cfg.split("\nschema:\n")[1].split("\nmap:")[0], re.M)
        check("KA20 4.7.1 the Configuration tab's sections, in CrystalHeeler's order",
              order == ["storage", "feed_lost_alert", "live_video", "log_config", "global_recording"], str(order))
        runsh = (REPO / "run.sh").read_text(encoding="utf-8")
        check("KA20 ... the earlier version's settings are moved over before the first one is read",
              0 < runsh.index("MOVE_SETTINGS=") < runsh.index("$(bashio::config "))
        moved = _moved_settings(runsh, {
            "storage": {"storage_full_pct": 75, "unrestricted_storage_browser": False},
            "feed_lost_alert": {"feed_alert_after": "1min", "feed_alert_push": False},
            "storage_full_pct": 90, "unrestricted_storage_browser": True, "feed_alert_after": "off",
            "feed_alert_notify": "mobile_app_x", "adaptive_quality": True})
        check("KA20 ... with their values; a phone in the old box turns push on; unknown settings go",
              moved in (None, {"storage": {"storage_full_pct": 90, "unrestricted_storage_browser": True},
                               "feed_lost_alert": {"feed_alert_after": "off", "feed_alert_push": True}}),
              "not run: jq is not installed" if moved is None else str(moved))
        const = (REPO / "ha_integration" / "anycam" / "const.py").read_text(encoding="utf-8")
        check("KA12 ... the integration knows the feed_lost and feed_restored events",
              '"feed_lost", "feed_restored"' in const)

        # KA13 (4.7.0-rc2): an RTSP MJPEG camera (an ESP32 board) is kept connected too,
        # so its light and alert work; its card still plays the board's own MJPEG
        board = {"id": "bd", "ip": "10.0.0.77", "port": 554, "protocol": "RTSP", "status": "ready",
                 "stream_url": "rtsp://10.0.0.77:554/stream", "stream_codec": "mjpeg",
                 "stream_profiles": [{"url": "rtsp://10.0.0.77:554/stream", "stream_codec": "mjpeg",
                                      "stream_width": 800}]}
        pre_b = G._prewarm_sources("bd", board)
        check("KA13 rc2 an RTSP MJPEG board is pre-warmed (one go2rtc stream)",
              len(pre_b) == 1 and all("10.0.0.77" in v for v in pre_b.values()), str(pre_b))
        src_card, _, why = G._go2rtc_card_source(board, h265=True, wide=False)
        check("KA13 ... its card still does not play it through go2rtc",
              src_card is None, why)
        mp4 = dict(board, stream_codec="mpeg4",
                   stream_profiles=[dict(board["stream_profiles"][0], stream_codec="mpeg4")])
        check("KA13 ... MPEG-4 Part 2 is still not relayed", not G._prewarm_sources("bd", mp4))

        # KA14 (4.7.0-rc3, B114): a rescan keeps a known camera go2rtc is receiving now,
        # and silence (no 401) is not a login
        S = sys.modules["anycam_scan"]
        import time as _t
        now = _t.time()
        F._FEED["live1"] = {"streams": {"s": {"ids": "p", "bytes": 500, "last": now - 1, "gap_from": None}},
                            "gaps": collections.deque(), "reconnects": collections.deque(),
                            "down_since": None, "alerted": False, "watched": True, "paused": ""}
        F._FEED["stale1"] = {"streams": {"s": {"ids": "p", "bytes": 500, "last": now - 60, "gap_from": None}},
                             "gaps": collections.deque(), "reconnects": collections.deque(),
                             "down_since": now - 55, "alerted": False, "watched": True, "paused": ""}
        check("KA14 rc3 receiving(): video in the last 5 s is live; a down feed is not",
              F.receiving("live1", now) and not F.receiving("stale1", now) and not F.receiving("nobody", now))
        ready = {"id": "live1", "status": "ready", "stream_url": "rtsp://10.0.0.77:554/stream"}
        check("KA14 ... a known, ready camera that is live is kept without a probe",
              S._known_and_live("live1", ready)
              and not S._known_and_live("live1", dict(ready, status="needs_credentials"))
              and not S._known_and_live("live1", {}) and not S._known_and_live("stale1", ready))
        check("KA14 ... only a 401, a challenge or a rejected login counts as asking for one",
              not S._asked_for_login({}) and not S._asked_for_login(None)
              and S._asked_for_login({"rtsp_needs_password": True})
              and S._asked_for_login({"rtsp_auth_realm": "Login"})
              and S._asked_for_login({"login_rejected": True}))
        import inspect
        src = inspect.getsource(S._probe_host_port)
        check("KA14 ... the RTSP branch checks both before it reports a login",
              src.index("_known_and_live(cid, prev)") < src.index("find_rtsp_path(ip, port")
              and src.index("_asked_for_login(host_meta)") < src.index('base("RTSP", "", "needs_credentials")'))
        # KA16 (4.7.0-rc4): live keyframe reading, rolling over the last 3 intervals
        class _Out:
            def __init__(self, lines): self.lines = list(lines)
            async def readline(self):
                await asyncio.sleep(0)
                return self.lines.pop(0).encode() if self.lines else b""
        class _Proc:
            def __init__(self, lines): self.stdout, self.returncode = _Out(lines), None
            def kill(self): self.returncode = -9
            async def wait(self): return self.returncode
        seen = []
        lines = []
        for t in (0, 2, 4, 6, 8, 16):
            lines.append(f"{t}.000000,K__\n")
            lines += [f"{t}.{i}00000,__\n" for i in range(1, 4)]
        async def fake_exec(*a, **k): return _Proc(lines)
        async def no_intra(*a, **k): return None
        saved_exec, saved_intra = asyncio.create_subprocess_exec, F._kf_intra_log
        asyncio.create_subprocess_exec, F._kf_intra_log = fake_exec, no_intra
        orig_update = dict.update
        try:
            F._KF.clear()
            nowm = _t.monotonic()
            F._KF["kfs"] = {"state": "measuring", "at": nowm, "result": None, "running": True, "asked": nowm}
            class _E(dict):
                def update(self, *a, **k):
                    orig_update(self, *a, **k)
                    if self.get("result"): seen.append(F.kf_text(self["result"]))
            F._KF["kfs"] = _E(F._KF["kfs"])
            await F._kf_measure("kfs", "camK")
        finally:
            asyncio.create_subprocess_exec, F._kf_intra_log = saved_exec, saved_intra
        check("KA16 rc4 the reading updates at every keyframe, over the last 3 intervals",
              seen[:1] == ["Every 2 seconds"] and seen[-1] == "Every 2\u20138 seconds"
              and F._KF["kfs"]["running"] is False, str(seen))
        F._KF["kfs2"] = {"state": "failed", "at": nowm, "result": None, "running": False, "asked": nowm}
        started = []
        async def stub(name, cid): started.append(name)
        saved_m = F._kf_measure
        F._kf_measure = stub
        try:
            st = F.kf_status("kfs2")
            await asyncio.sleep(0)
            st2 = F.kf_status("kfs2")
            await asyncio.sleep(0)
        finally:
            F._kf_measure = saved_m
        check("KA16 ... a stopped measurement restarts on the next ask, once, keeping 'not found'",
              started == ["kfs2"] and st["text"].startswith("not found") and st2["state"] == "failed",
              f"{started} {st} {st2}")
        check("KA16 ... no saved result is reused for minutes any more",
              not hasattr(F, "KF_KEEP_S") and F.KF_IDLE_S <= 15)
        import inspect as _insp, anycam_snap as _SN
        _sl = _insp.getsource(_SN)
        _saved_ready, _saved_fails = G._GO2RTC_READY, dict(G._RELAY_FAILS)
        try:
            G._GO2RTC_READY = True; G._RELAY_FAILS.pop("b115", None)
            _will = G._go2rtc_will_relay("b115", "rtsp://10.0.0.245:554/mjpeg/1")
            G._GO2RTC_READY = False
            _wont = G._go2rtc_will_relay("b115", "rtsp://10.0.0.245:554/mjpeg/1")
        finally:
            G._GO2RTC_READY = _saved_ready
            G._RELAY_FAILS.clear(); G._RELAY_FAILS.update(_saved_fails)
        check("KA17 rc5 a snapshot reader that started before go2rtc was ready moves to go2rtc's copy once",
              _will and not _wont and 'not state.get("relay_ready_tried")' in _sl
              and 'state["relay_ready_tried"] = True' in _sl)
        import anycam_probe as _PR
        _x1 = ('<trt:GetVideoEncoderConfigurationsResponse><trt:Configurations token="V_ENC_000">'
               '<tt:Name>V_ENC_000</tt:Name><tt:Encoding>H264</tt:Encoding><tt:Resolution><tt:Width>3840</tt:Width>'
               '<tt:Height>2160</tt:Height></tt:Resolution><tt:RateControl><tt:FrameRateLimit>25</tt:FrameRateLimit>'
               '<tt:EncodingInterval>1</tt:EncodingInterval><tt:BitrateLimit>6144</tt:BitrateLimit></tt:RateControl>'
               '<tt:H264><tt:GovLength>80</tt:GovLength><tt:H264Profile>High</tt:H264Profile></tt:H264>'
               '</trt:Configurations></trt:GetVideoEncoderConfigurationsResponse>')
        _x2 = ('<tr2:Configurations token="e1" GovLength="50" Profile="Main"><tt:Name>sub</tt:Name>'
               '<tt:Encoding>H265</tt:Encoding><tt:Resolution><tt:Width>1280</tt:Width><tt:Height>720</tt:Height>'
               '</tt:Resolution><tt:RateControl><tt:FrameRateLimit>20.0</tt:FrameRateLimit>'
               '<tt:BitrateLimit>1024</tt:BitrateLimit></tt:RateControl></tr2:Configurations>')
        _e1, _e2 = _PR._onvif_parse_encoders(_x1), _PR._onvif_parse_encoders(_x2)
        _saved_soap = _PR._onvif_soap
        try:
            _PR._onvif_soap = lambda *a, **k: ('<s:Fault><s:Reason><s:Text xml:lang="en">Sender not Authorized'
                                               '</s:Text></s:Reason></s:Fault>')
            _ef = _PR.onvif_get_encoders("http://x/onvif", "", "")
            _PR._onvif_soap = lambda *a, **k: None
            _en = _PR.onvif_get_encoders("http://x/onvif", "", "")
        finally:
            _PR._onvif_soap = _saved_soap
        check("KA18 rc6 ONVIF encoder settings are read (Media1 and Media2) and explained",
              _e1 == [{"name": "V_ENC_000", "token": "V_ENC_000", "encoding": "H264", "width": 3840,
                       "height": 2160, "fps": 25, "interval": 1, "bitrate": 6144, "gov": 80,
                       "profile": "High"}]
              and _e2[0]["gov"] == 50 and _e2[0]["fps"] == 20 and _e2[0]["profile"] == "Main"
              and _e2[0]["interval"] is None
              and "I-frame every 80 pictures (= 3.2 s at 25 fps)" in _PR.onvif_encoder_text(_e1[0])
              and _ef == ([], "Sender not Authorized") and _en == ([], "the camera did not answer")
              and "decrypt_creds" in F.NEEDS
              and "GetVideoEncoderConfigurations" in _insp.getsource(_PR.onvif_get_encoders)
              and "Set" not in _insp.getsource(F.api_encoder).replace("Settings", ""),
              f"{_e1} {_e2} {_ef} {_en}")
        import anycam_motion as _MO
        _saved_c = dict(cd.CAMERAS)
        try:
            cd.CAMERAS["b116a"] = {"name": "IPCAM", "manufacturer": "Microseven", "ip": "10.0.0.22"}
            cd.CAMERAS["b116b"] = {"name": "FrontPorch", "manufacturer": "Microseven", "ip": "10.0.0.22"}
            cd.CAMERAS["b116c"] = {"name": "", "hostname": "", "ip": "10.0.0.40"}
            cd.CAMERAS["b116d"] = {"name": "AB12CD34-EF56", "manufacturer": "Hikvision"}
            _n = [F._name("b116a"), F._name("b116b"), F._name("b116c"), F._name("b116d"), F._name("nope")]
        finally:
            cd.CAMERAS.clear(); cd.CAMERAS.update(_saved_c)
        check("KA19 rc7 alerts name the camera as its card does (B116)",
              _n == ["Microseven", "FrontPorch", "10.0.0.40", "Hikvision", "nope"]
              and _MO.is_generic_name("IP Camera") and _MO.is_generic_name("10.0.0.5")
              and _MO.is_generic_name("tplink.my.house") and not _MO.is_generic_name("Garage"), f"{_n}")
        check("KA15 rc3 the I-frame log reads ffprobe's intra pictures",
              F.kf_intra_parse("1,0.000000,I,\n") == (0.0, True) and F.kf_intra_parse("0,2.5,I") == (2.5, False)
              and F.kf_intra_parse("x") is None
              and F.kf_intra_text([(0, True), (1, False), (2, False), (3, True)])
                  == "I-frames every 1 second (2 of 4 are keyframes)"
              and F.kf_intra_text([(0, True)]) == "")
    finally:
        (cams, pre, paused, F.CFG_FEED_ALERT, F.CFG_FEED_PUSH, F.ha_event, cd._ha_api, cd._ha_notify) = saved
        cd.CAMERAS.clear(); cd.CAMERAS.update(cams)
        G._PRELOADS.clear(); G._PRELOADS.update(pre)
        G._PREWARM_PAUSED.clear(); G._PREWARM_PAUSED.update(paused)
        F._FEED.clear(); F._ALERTS.clear(); F._ALERTS_LOADED["done"] = False


# ── LA. 5.0.0 (C48): motion wakes the AI, and the AI decides ─────────────────
FAKE_AI_WORKER = """
import json, sys
print(json.dumps({"ready": True}), flush=True)
while line := sys.stdin.buffer.readline():
    job = json.loads(line)
    frame = sys.stdin.buffer.read(job["w"] * job["h"] * 3 // 2)
    if frame[0] == 1:
        sys.exit(3)
    print(json.dumps({"found": [["person", 0.9, 0.4, 0.4, 0.6, 0.8]] if frame[0] == 9 else []}), flush=True)
"""


async def test_500():
    print("\n[LA] 5.0.0 C48 motion wakes the AI, and the AI decides")
    L, S, T, Z, D = (sys.modules[m] for m in ("anycam_ai", "anycam_ai_setup", "anycam_tracker", "anycam_zones",
                                              "anycam_disk"))
    M, U, HA = (sys.modules[m] for m in ("anycam_motion", "anycam_upload", "anycam_ha"))

    # LA1 everything that reads a recording's name
    base = "Porch-Front-Door-20261228-101500"
    Z.REC_ZONES[base] = "Front-Door"
    check("LA1 a named file keeps its zone, and Overwrite still knows it as a recording",
          all(Z.rec_zone_for(base + x) == "Front-Door" for x in
              (".mp4", "-person.mp4", "-part02.mp4", "-part02-animal,person.mp4", "-carried,sports.mp4"))
          and all(D.REC_NAME.search(base + x) for x in ("-animal,person.mp4", "-part02-vehicle.mp4", ".mp4",
                                                        "-electronics.mp4"))
          and not D.REC_NAME.search(base + "-party.mp4") and not D.REC_NAME.search("holiday-person.mp4"))
    Z.REC_ZONES.pop(base)

    # LA2 following (5.0.0-rc12): what moved, and which find is the same object
    from PIL import Image, ImageChops, ImageDraw

    def grey(*things):
        im = Image.new("L", T.SCENE, 90)
        for x1, y1, x2, y2 in things:
            ImageDraw.Draw(im).rectangle([x1 * 320, y1 * 160, x2 * 320 - 1, y2 * 160 - 1], fill=200)
        return im

    def follow(*pics, gap=0.25, start=None):
        """pics: (finds, what the picture shows). The tracker after them."""
        k, scene = T.Tracker(start or {"person": .45, "vehicle": .35}), T.Scene()
        for n, (finds, things) in enumerate(pics):
            scene.add(n * gap, grey(*things))
            k.update(n * gap, [list(f) for f in finds], scene)
        return k.tracks
    box = lambda x, w=.2, y=.1, h=.2: (x, y, x + w, y + h)
    car = lambda x, score=.8: ("vehicle", score, *box(x))
    parked = follow(*[([car(.1)], [box(.1)])] * 8)
    crept = follow(*[([car(.1 + n * .012)], [box(.1 + n * .012)]) for n in range(8)])
    check("LA2 a parked vehicle never moved, one that creeps did, however little",
          [k.moved_at for k in parked] == [None] and len(crept) == 1 and crept[0].moved_at is not None)
    once = follow(([], []), ([car(.5)], [box(.5)]))
    # LA25 5.0.0-rc13: the camera adjusts its brightness, dark and light places by different amounts
    def yard(gain=0, *things):
        im = Image.linear_gradient("L").resize(T.SCENE)
        d = ImageDraw.Draw(im)
        for n in range(8):
            d.rectangle([80 + n * 12, 40, 85 + n * 12, 90], fill=30 + 25 * n)      # something parked, dark and light
        for x1, y1, x2, y2 in things:
            d.rectangle([x1 * 320, y1 * 160, x2 * 320 - 1, y2 * 160 - 1], fill=128)
        return im.point([min(255, round(v + gain * (255 - v) / 255 * 60)) for v in range(256)])
    still, new = [.25, .25, .55, .57], [.6, .3, .75, .6]

    def seen(*pics):
        scene = T.Scene()
        for n, im in enumerate(pics):
            scene.add(float(n), im)
        return scene
    check("LA25 something parked does not move when only the camera's brightness changes",
          not any(seen(yard(), *[yard(g / 4)] * 2).changed(still) for g in (1, 2, 3, 4)))
    check("LA25 ... nor when it shakes by one cell at the same time",
          not any(seen(yard(), ImageChops.offset(yard(g / 4), 1, 0)).changed(still) for g in (2, 3, 4)))
    shirt = lambda by: [((96 + 4 * n + by) / 320, .3, (98 + 4 * n + by) / 320, .8) for n in range(12)]
    check("LA25 ... while in the same light moving a little is enough, as before: someone who sits there",
          seen(yard(0, *shirt(0)), yard(0, *shirt(1))).changed([.3, .3, .45, .8]))
    # a van drives past a parked truck; the AI misses the truck for a while and then the van
    truck, van = (.2, .3, .5, .6), [(.8 - .025 * n, .35, .92 - .025 * n, .55) for n in range(12)]
    jump = follow(*[([("vehicle", .6, *truck)], [truck])] * 4, *[([("vehicle", .6, *w)], [truck, w]) for w in van],
                  *[([("vehicle", .6, *truck)], [truck])] * 8)
    check("LA25 what moves never jumps onto something still beside it",
          [k.moved_at is not None for k in jump if T.iou(k.box, truck) > .8] == [False]
          and sum(k.moved_at is not None for k in jump) == 1, str([(k.box, k.moved_at) for k in jump]))
    curve = T.tone_curve(bytes([40] * 50 + [200] * 50), bytes([90] * 50 + [205] * 50))
    check("LA25 dark places may change more than light ones", abs(curve[44] - 90) <= 1 and abs(curve[204] - 205) <= 1
          and curve == sorted(curve) and T.tone_curve(b"", b"") == list(range(256)), str(curve[::20]))
    check("LA2 ... one sure find of what was not there before is enough, a faint one is nothing",
          once[0].moved_at is not None and follow(([], []), ([car(.5, .3)], [box(.5)])) == [])
    # the patio, 2026-12-30: a person seen at 76%, then only faint finds at a pillar beside them
    person = lambda score, *b: ("person", score, *b)
    her, post = (.86, .33, .99, .74), (.87, .12, .93, .42)
    door = follow(([], [post]), *[([person(.76, *her)], [post, her])] * 3,
                  *[([person(.27, *post)], [post, her])] * 20)
    check("LA2 ... faint finds never take the box to something else",
          len(door) == 1 and door[0].box == list(her) and len(door[0].log) == 0 and door[0].seen == .75)
    back = follow(([], []), *[([person(.76, *her)], [her])] * 3, *[([person(.3, *her)], [her])] * 40,
                  *[([], [her])] * 40, ([person(.5, *her)], [her]))
    check("LA2 ... who stands there is remembered, faint or not found for a while, and drawn only when sure",
          len(back) == 1 and back[0].moved_at == .75 and back[0].seen == back[0].shown == 21.0,
          str([(k.moved_at, k.seen, k.shown) for k in back]))
    late = follow(([], []), *[([person(.76, *her)], [her])] * 3, *[([person(.3, *her)], [her])] * 20)[0]
    check("LA2 ... a faint find draws for 2 seconds after the last sure one", late.shown == 2.75 and late.seen == 5.75)
    # the back yard: a person walks past chairs that never move
    chairs, way = (.6, .5, .8, .9), [(.3 + .04 * n, .3, .42 + .04 * n, .9) for n in range(14)]
    past = follow(*[([("vehicle", .4, *chairs), person(.8, *w)], [chairs, w]) for w in way])
    check("LA2 ... someone passing in front does not make a still thing move, nor take it along",
          sorted((k.kind, k.moved_at is not None) for k in past) == [("person", True), ("vehicle", False)], str(
              [(k.kind, k.moved_at, k.hits) for k in past]))

    # LA3 a find counts by its feet or a quarter of it inside the zones that are on
    square = lambda name, x1, y1, x2, y2, level=63: {
        "name": name, "level": level, "closed": True, "points": [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]}
    yard = [square("Yard", .1, .4, .5, .9), square("Street", .6, 0, 1, .3, 0)]
    feet, street, far = [.3, .1, .36, .5], [.7, .1, .8, .2], [.6, .5, .7, .9]
    try:
        whole = L.watched_cells("z1")
        Z.set_zones("z1", {"zones": yard, "zones_only": True})
        inzone = L.watched_cells("z1")
        Z.set_zones("z1", {"zones": yard, "zones_only": False})
        outside = L.watched_cells("z1")
        check("LA3 zones: by the feet or a quarter of it, in the zones that are on",
              L.counts_here(feet, inzone) and L.counts_here([.45, .5, .6, .95], inzone)
              and not L.counts_here(far, inzone) and not L.counts_here(street, inzone))
        check("LA3 ... outside the zones too: everywhere but a zone that is off; no zones: everywhere",
              whole is None and L.counts_here(street, None) and L.counts_here(far, outside)
              and not L.counts_here(street, outside))
    finally:
        Z.set_zones("z1", None)

    # LA4 the settings and the download's yes
    box = SCRATCH / "ai"
    box.mkdir()
    keep_dir, keep_set, keep_get, keep_down = S.DATA_DIR, dict(S.SETTINGS), dict(S.LIBS), dict(S.DOWNLOAD)
    keep = (L.WORKER, L.ha_event, U.enqueue, L.THERMAL, dict(M._MOTION), M._motion_begin, L.DATA_DIR,
            M._motion_cfg, list(L._SCANNERS), L._WAKEUP)
    keep_models = {k: dict(v) for k, v in S.MODELS.items()}
    ups, events, begun = [], [], []

    def ask(body):
        req = make_mocked_request("POST", "/api/ai")

        async def read_json():
            return body
        req.json = read_json
        return req

    def packed(files):
        import io
        import zipfile
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as z:
            for name, text in files.items():
                z.writestr(name, text)
        return raw.getvalue()
    lib = packed({"ncnn/__init__.py": "x", "numpy/tests/big.py": "x"})
    net = packed({"a/m.param": "7767517", "a/m.bin": "x", "LICENSE": "x"})
    served = {"/lib.whl": lib, "/net.zip": net, "/bad.zip": net + b"!"}
    hits = []

    async def give(request):
        hits.append(request.path)
        return web.Response(body=served[request.path])
    app = web.Application()
    app.router.add_get("/{name}", give)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    root = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    sha = lambda b: hashlib.sha256(b).hexdigest()

    async def settled():
        for _ in range(300):
            if S._TASK["task"] is None or S._TASK["task"].done():
                return
            await asyncio.sleep(0.02)
    try:
        S.DATA_DIR = L.DATA_DIR = box
        S.LIBS.clear()
        S.LIBS[__import__("platform").machine()] = [(root + "/lib.whl", sha(lib), 1_600_000)]
        S.OWN_DIR = box / "own"                  # 5.0.0-rc18: the user's own models
        for m in S.MODELS.values():
            m["get"] = m["get"] and (root + "/net.zip", sha(net), 2_400_000)
        S.MODELS["yolox-tiny"]["get"] = (root + "/bad.zip", sha(net), 9_000_000)
        S.load()
        first = dict(S.SETTINGS)
        no = await L.api_ai(ask({"enabled": True}))
        check("LA4 the AI is off at first, and turning it on asks before a download",
              first == {"enabled": False, "model": "nanodet-320", "objects": ["animal", "person", "vehicle"],
                        "save_raw": True, "boxes": False, "small_motion": True, "alerts": [], "alert_push": True,
                        "confidence": S.CONFIDENCE, "confidences": first["confidences"]}
              and no.status == 409 and json.loads(no.body)["need_download"] is True
              and json.loads(no.body)["mb"] == 4 and not hits and S.SETTINGS["enabled"] is False, str(no.body))
        yes = json.loads((await L.api_ai(ask({"enabled": True, "download": True}))).body)
        await settled()
        S.SETTINGS["enabled"] = False
        S.load()
        check("LA4 ... after the yes it is downloaded, checked, unpacked and on, also after a restart",
              yes["download"]["state"] == "downloading" and S.on() and S.DOWNLOAD["state"] == ""
              and (S.lib_dir() / "ncnn" / "__init__.py").exists() and not (S.lib_dir() / "numpy").exists(), str(hits))
        off = await L.api_ai(ask({"enabled": False}))
        again = await L.api_ai(ask({"enabled": True}))
        same = await L.api_ai(ask({"model": "nanodet-416"}))
        check("LA4 ... off and on again, or the same files at another size, asks nothing",
              [r.status for r in (off, again, same)] == [200] * 3 and len(hits) == 2 and S.on())
        other = await L.api_ai(ask({"model": "yolox-tiny"}))
        await L.api_ai(ask({"model": "yolox-tiny", "enabled": True, "download": True}))
        await settled()
        check("LA4 ... another model asks again; a file that is not the expected one is not used",
              other.status == 409 and S.DOWNLOAD["state"] == "error" and not S.installed("yolox-tiny")
              and S.SETTINGS["model"] == "nanodet-416" and S.on(), str(S.DOWNLOAD))
        junk = await L.api_ai(ask({"model": "x", "objects": ["person", "train", 3], "boxes": "yes"}))
        check("LA4 ... unknown values change nothing", junk.status == 200 and S.SETTINGS["objects"] == ["person"]
              and S.SETTINGS["model"] == "nanodet-416" and S.SETTINGS["boxes"] is False)
        S.save({"model": "nanodet-320", "objects": ["animal", "person", "vehicle"]})

        # LA27 5.0.0-rc18: the user's own models, and each model's own confidences
        listed = lambda: [m["id"] for m in L.ai_state()["models"]]
        before, refused = listed(), await L.api_ai(ask({"model": "nanodet-trained-custom", "download": True}))
        check("LA27 a model the user trained is not in the menu and cannot be chosen without its files",
              before == ["nanodet-320", "nanodet-trained-public", "libreyolo26n", "nanodet-416", "yolox-tiny"]
              and refused.status == 400
              and S.SETTINGS["model"] == "nanodet-320" and S.DOWNLOAD["state"] != "downloading", str(before))
        S.OWN_DIR.mkdir()
        own = ("nanodet-trained-custom", "nanodet-trained-custom-2", "libreyolo-trained-custom",
               "libreyolo-trained-custom-2")
        for name in own:
            (S.OWN_DIR / f"{name}.param").write_text("x")
        half = listed()
        for name in own[::2]:                    # the first versions alone, as since 5.0.0-rc18
            (S.OWN_DIR / f"{name}.bin").write_text("x")
        first = listed()
        for name in own[1::2]:
            (S.OWN_DIR / f"{name}.bin").write_text("x")
        check("LA27 ... with both files it is, in order, and needs no download", half == before and listed() == [
              "nanodet-320", "nanodet-trained-public", *own[:2], "libreyolo26n", *own[2:], "nanodet-416", "yolox-tiny"]
              and first == [m for m in listed() if not m.endswith("-2")]
              and S.installed("nanodet-trained-custom") and S.download_mb("libreyolo-trained-custom") == 0, str(listed()))
        check("LA27 ... no address, name or digest of a trained model is in AnyCam",
              all(keep_models[m]["get"] is None for m in own))
        kept_file = S._file().read_text(encoding="utf-8")
        mine = {"animal": 30, "carried": 31, "electronics": 32, "person": 41, "sports": 21, "vehicle": 42}
        S._file().write_text(json.dumps({"enabled": True, "model": "nanodet-320", "objects": ["person"], "save_raw": False,
                                         "boxes": True, "small_motion": False, "confidence": mine, "alerts": ["person"],
                                         "alert_push": False}), encoding="utf-8")
        S.load()
        check("LA27 the first start after 5.0.0-rc17 changes nothing, and every model starts from those confidences",
              {k: v for k, v in S.SETTINGS.items() if k != "confidences"} == {
                  "enabled": True, "model": "nanodet-320", "objects": ["person"], "save_raw": False, "boxes": True,
                  "small_motion": False, "confidence": mine, "alerts": ["person"], "alert_push": False}
              and S.SETTINGS["confidences"] == {**dict.fromkeys(S.MODELS, mine),
                  **{m: {**mine, **S.CONFIDENCE_START[m]} for m in ("nanodet-trained-public", *own)}}
              and [S.CONFIDENCE_START[m]["person"] for m in own] == [50, 50, 65, 65], str(S.SETTINGS))
        S._file().write_text(json.dumps({**S.SETTINGS, "confidences": {"nanodet-320": mine, "nanodet-trained-custom":
                                         {**mine, "person": 40, "vehicle": 40}}}), encoding="utf-8")
        S.load()
        check("LA27 5.0.0-rc19: the models new since 5.0.0-rc18 get their start, and no set that was there changes",
              S.SETTINGS["confidences"]["nanodet-trained-custom"] == {**mine, "person": 40, "vehicle": 40}
              and S.SETTINGS["confidences"]["nanodet-trained-custom-2"] == {**mine, "person": 50, "vehicle": 50}
              and S.SETTINGS["confidences"]["nanodet-320"] == S.SETTINGS["confidence"] == mine, str(S.SETTINGS))
        S.save({"model": "nanodet-trained-custom", "confidence": {"person": 50, "vehicle": 50}})
        S.save({"model": "nanodet-320"})
        seen = []
        for body in ({"model": "nanodet-trained-custom"}, {"confidence": {"vehicle": 55}}, {"model": "libreyolo-trained-custom"},
                     {"confidence": {"person": 70, "animal": 19}}, {"model": "nanodet-trained-custom"}, {"model": "nanodet-320"}):
            seen.append(json.loads((await L.api_ai(ask(body))).body)["confidence"])
            S.load()                             # as after a restart
        check("LA27 a model brings its own confidences back, and a slider changes only the model in use, over restarts",
              seen == [{**mine, "person": 50, "vehicle": 50}, {**mine, "person": 50, "vehicle": 55},
                       {**mine, "person": 65, "vehicle": 65}, {**mine, "person": 70, "vehicle": 65},
                       {**mine, "person": 50, "vehicle": 55}, mine], str(seen))
        S.save({"model": "libreyolo-trained-custom", "confidence": {"person": 41}})
        check("LA27 ... the AI works with the confidences of the model in use; given both, they are the new model's",
              S.start_scores()["person"] == .41 and S.start_scores()["vehicle"] == .65
              and S.SETTINGS["confidences"]["nanodet-320"] == mine)
        (S.OWN_DIR / "libreyolo-trained-custom.bin").unlink()
        state = L.ai_state()
        check("LA27 ... its files gone: it stays chosen and AnyCam says so, nothing else takes its place",
              state["own_missing"] and state["missing"] and not S.on() and state["model"] == "libreyolo-trained-custom"
              and "libreyolo-trained-custom" in listed())
        __import__("shutil").rmtree(S.OWN_DIR)
        S._file().write_text(kept_file, encoding="utf-8")
        S.load()

        # LA5 a camera whose motion wakes it
        worker = SCRATCH / "fake_ai_worker.py"
        worker.write_text(FAKE_AI_WORKER, encoding="utf-8")
        L.WORKER, L.THERMAL, L._WAKEUP = worker, SCRATCH / "no-thermal", asyncio.Event()
        L.ha_event = lambda cid, kind, data: events.append((cid, kind, data))
        U.enqueue = lambda cid, files: ups.append((cid, [f.name for f in files]))
        M._MOTION.clear()
        M._motion_cfg = lambda cid: {"cooldown": 5, "tail": 3, "level": 63, "path": str(box)}

        def begin(cid, by_ai=False):
            begun.append((cid, by_ai, M._MOTION[cid].get("ai_pending")))
            M._MOTION[cid]["recording"] = True
        M._motion_begin = begin
        frame = lambda first=0: bytes([first]) + bytes(L.FRAME_BYTES - 1)

        def camera(cid, first=0):
            M._MOTION[cid] = {**M._motion_state(cid), "enabled": True, "recording": False}
            L._CAMS.pop(cid, None)
            ring, now = L._cam(cid)["ring"], time.monotonic()
            for n in range(12):
                ring.append((now - 1.2 + n * .1, frame(first), n))
            return M._MOTION[cid]
        ms = camera("c1", 9)
        check("LA5 without a running AI the motion engine decides",
              not L.ai_ready() and L.ai_motion("c1", ms, time.monotonic()) is False and not begun)
        scanner = L._SCANNERS[0]
        started = await scanner.start("nanodet-320")
        woke = L.ai_motion("c1", ms, time.monotonic())
        check("LA5 motion wakes it; the recording runs from there, and Home Assistant is not told yet",
              started and woke and L.ai_awake("c1") and begun == [("c1", True, True)] and not events, str(begun))
        a = L._cam("c1")["awake"]
        found = await scanner.look(a["first"][1], L.FRAME, L.WHOLE)
        check("LA5 ... the first look is at a frame from before the movement",
              0.7 <= a["t"] - a["first"][0] <= 1.3 and found[0][0] == "person", str(found))
        now = time.monotonic()
        for n in range(6):
            L.judged("c1", a, now + n * .15, [["person", .9, .4 + n * .02, .4, .5 + n * .02, .8]], L.WHOLE)
        check("LA5 ... a person who moves makes it a recording, once told",
              [e[1] for e in events] == ["motion_started", "object_detected"] and ms["labels"] == ["person"]
              and not ms.get("ai_pending"), str(events))

        # LA26 the close-up goes to what moves now, and is as large as that is
        def street(n, wide=.12):
            """A parked car on the left, and one driving to the right."""
            from PIL import Image as I, ImageDraw as D
            w, h = L.FRAME
            im = I.new("L", L.FRAME, 90)
            D.Draw(im).rectangle([.05 * w, .4 * h, .2 * w, .6 * h], fill=200)
            D.Draw(im).rectangle([(.3 + n * .04) * w, .3 * h, (.3 + n * .04 + wide) * w, .4 * h], fill=30)
            return im.tobytes() + bytes([128]) * (L.FRAME_BYTES - w * h)
        ring, t0 = L._cam("street")["ring"], time.monotonic()
        for n in range(12):
            ring.append((t0 + n * .15, street(n), n))
        a26 = {"sent": 1, "misses": 0, "box": [.05, .4, .2, .6],
               "tracker": L.Tracker(L.setup.start_scores())}
        spots = []
        for n in (4, 11):
            mv = L._moving_now("street", ring[n])
            v = L.view_for(a26, ring[n][0], mv)
            spots.append((len(mv), v, v[0] <= .3 + n * .04 and .42 + n * .04 <= v[2]))
        check("LA26 the close-up drives along with the car that moves, not with the parked one",
              all(k == 1 and inside for k, _v, inside in spots) and spots[1][1][0] > spots[0][1][0], str(spots))
        big = L._cam("large")["ring"]
        for n in range(6):
            big.append((t0 + n * .15, street(n, .4), n))
        v = L.view_for(a26, t0 + .75, L._moving_now("large", big[5]))
        check("LA26 ... a larger one gets a larger close-up", v[2] - v[0] > .5, str(v))
        def plain(cid, *things, ground=(90, 90)):
            """What moves on a road that is two shades of grey: (left, top, right, bottom, grey, a step)."""
            from PIL import Image as I, ImageDraw as D
            (w, h), ring = L.FRAME, L._cam(cid)["ring"]
            for n in range(6):
                im = I.new("L", L.FRAME, ground[0])
                d = D.Draw(im)
                d.rectangle([w // 2, 0, w, h], fill=ground[1])
                for x, y, right, low, grey, step in things:
                    d.rectangle([(x + n * step) * w, y * h, (right + n * step) * w, low * h], fill=grey)
                ring.append((t0 + n * .15, im.tobytes() + bytes([128]) * (L.FRAME_BYTES - w * h), n))
            return L._moving_now(cid, ring[5])
        vans = {(wide, grey, ground, step): plain(f"van{wide}{grey}{ground}{step}", (.2, .3, .2 + wide, .6, grey, step), ground=ground)
                for wide in (.25, .4, .6) for grey, ground in ((235, (90, 90)), (20, (90, 90)), (120, (70, 170)))
                for step in (.02, .04)}
        check("LA26 ... a vehicle with a plain side is one thing, whatever its width, shade and speed",
              all(len(b) == 1 and b[0][0] <= .2 + 5 * k[3] and b[0][2] >= .2 + 5 * k[3] + k[0] - .02
                  for k, b in vans.items()), str({k: b for k, b in vans.items() if len(b) != 1}))
        two = plain("two", (.1, .3, .16, .4, 20, .03), (.7, .3, .76, .4, 20, -.03))
        check("LA26 ... two cars far apart at the same height stay two", len(two) == 2, str(two))
        apart = plain("apart", (.1, .1, .4, .2, 235, .03), (.5, .7, .8, .8, 235, .03))
        check("LA26 ... two such vans, one above the other: each its own box",
              len(apart) == 2 and all(b[3] - b[1] < .15 for b in apart), str(apart))
        first = L.view_for({**a26, "sent": 0}, ring[4][0], L._moving_now("street", ring[4]))
        later = L.view_for(a26, ring[4][0], L._moving_now("street", ring[4]))
        check("LA26 ... the first look leaves more room", first[2] - first[0] > later[2] - later[0], str((first, later)))
        still = L._cam("still")["ring"]
        for n in range(6):
            still.append((t0 + n * .15, street(3), n))
        check("LA26 ... nothing moves: it widens around the last place",
              L._moving_now("still", still[5]) == [] and
              (lambda n, m: m[2] - m[0] > n[2] - n[0])(L.view_for({**a26, "misses": 1}, t0, []),
                                                       L.view_for({**a26, "misses": 4}, t0, [])))

        # LA6 the files
        folder = box / "porch"
        folder.mkdir()

        def files(cid, stem, *ago):
            out = []
            for n, s in enumerate(ago, 1):
                out.append(folder / f"{stem}-part{n:02d}.mp4")
                out[-1].write_bytes(b"x")
                os.utime(out[-1], (time.time() + s,) * 2)
            L.ai_recording_saved(cid, out)
            return sorted(p.relative_to(folder).as_posix() for p in folder.rglob(f"{stem}*") if p.suffix == ".mp4")
        got = files("c1", "A-20261228-100000", 20, 60)
        both = ["A-20261228-100000-part01-person.mp4", "A-20261228-100000-part02.mp4"]
        check("LA6 the file with the person gets the name, and the event's other file stays with it",
              got == both and ups == [("c1", both)]
              and events[-1][1] == "recording_saved" and events[-1][2]["labels"] == ["person"], str((got, ups)))
        L._sleep("c1", "test")

        def empty(cid, raw=True):
            S.SETTINGS["save_raw"] = raw
            one = camera(cid)
            began = len(begun)
            L.ai_motion(cid, one, time.monotonic())
            w = L._cam(cid)["awake"]
            w["t"] -= 5
            for _ in range(4):
                L.judged(cid, w, time.monotonic(), [], L.WHOLE)
            return len(begun) - began, L.ai_awake(cid)
        told = len(events)
        kept, one = empty("c2"), files("c2", "B-20261228-100000", 1)
        check("LA6 nothing there: it sleeps again, the file goes to the raw folder, nobody is told",
              kept == (1, False) and one == ["Raw detections/B-20261228-100000-part01.mp4"]
              and len(events) == told and len(ups) == 1, str((kept, one)))
        check("LA6 ... with Save Raw Detections off nothing is recorded until something is recognized",
              empty("c3", raw=False) == (0, False))
        S.SETTINGS["save_raw"] = True

        # LA7 what was not chosen, and what is parked
        S.SETTINGS["objects"] = ["animal"]
        one = camera("c4")
        L.ai_motion("c4", one, time.monotonic())
        w, now = L._cam("c4")["awake"], time.monotonic()
        for n in range(6):
            L.judged("c4", w, now + n * .15, [["person", .9, .4 + n * .02, .4, .5 + n * .02, .8]], L.WHOLE)
        not_chosen = files("c4", "C-20261228-100000", 1)
        S.SETTINGS["objects"] = ["animal", "person", "vehicle"]
        one = camera("c5")
        L.ai_motion("c5", one, time.monotonic())
        w, now = L._cam("c5")["awake"], time.monotonic()
        for n in range(8):
            L.judged("c5", w, now + n * .15, [["vehicle", .9, .1, .1, .3, .3]], L.WHOLE, frame())
        parked = files("c5", "D-20261228-100000", 1)
        check("LA7 a kind that was not chosen, and a parked car, are raw detections",
              not_chosen == ["Raw detections/C-20261228-100000-part01.mp4"]
              and parked == ["Raw detections/D-20261228-100000-part01.mp4"], str((not_chosen, parked)))

        # LA8 it could not say: the recording is kept, and the AI looks at the file later
        L._FILES.clear()
        one = camera("c6")
        L.ai_motion("c6", one, time.monotonic())
        L._unjudged("c6", L._cam("c6")["awake"], "too busy")
        busy = files("c6", "E-20261228-100000", 1)
        waiting = [Path(p).name for f in L._FILES for p in f["files"]]
        broke = await scanner.look(frame(1), L.FRAME, L.WHOLE)
        check("LA8 too busy to judge: kept, for the AI to look at later",
              busy == waiting == ["E-20261228-100000-part01.mp4"], str((busy, waiting)))
        check("LA8 ... a process that dies says so, and the motion engine takes over",
              broke is None and scanner.problem and not L.ai_ready()
              and L.ai_motion("c1", camera("c1"), time.monotonic()) is False, str(scanner.problem))
        for other in L._SCANNERS:
            other.problem = other.problem or "test"
        await L.file_step()
        for other in L._SCANNERS[1:]:
            other.problem = None
        check("LA8 ... a file the AI cannot look at stays a normal recording",
              (folder / "E-20261228-100000-part01.mp4").exists() and ups[-1][1] == ["E-20261228-100000-part01.mp4"]
              and not L._FILES, str(ups))
        S.SETTINGS["enabled"] = False
        one = camera("c7")
        plain = files("c7", "F-20261228-100000", 1)
        check("LA8 ... with the AI off a recording is what it always was",
              plain == ["F-20261228-100000-part01.mp4"] and events[-1][1] == "recording_saved"
              and events[-1][2]["labels"] == [] and not L._FILES)

        # LA9 a file from a 4K-only camera
        car, man = ["vehicle", .9, .1, .1, .3, .3], ["person", .55, .5, .5, .6, .8]
        faint, sure = ["person", .3, .5, .5, .6, .8], S.start_scores()

        def filed(wanted, *pics, sure=sure):
            scene = T.Scene(keep=float("inf"))
            for n, finds in enumerate(pics):
                scene.add(float(n), grey(*[f[2:6] for f in finds]))
            return L.recognized([list(p) for p in pics], None, wanted, sure, scene)
        check("LA9 File AI: one sure find of what moved counts; a parked car and what was not chosen do not",
              filed(["person", "vehicle"], [car], [car], [car, man], [car]) == ["person"]
              and filed(["person", "vehicle"], [car], [car], [car]) == []
              and filed(["animal"], [car], [car, man]) == [])
        check("LA9 ... never below the kind's confidence",
              filed(["person"], [], [faint], [faint]) == []
              and filed(["person"], [], [man], sure={**sure, "person": .56}) == []
              and filed(["person"], [], [man], sure={**sure, "person": .55}) == ["person"])

        # 5.0.0-rc9: the files of one recording stay together
        long = [folder / f"G-20261228-100000-part0{n}.mp4" for n in (1, 2)]
        none = [folder / f"H-20261228-100000-part0{n}.mp4" for n in (1, 2)]
        for p in (*long, *none):
            p.write_bytes(b"x")
        scan, ready = L._scan_file, L.ai_ready

        async def scanned(_cid, path, _job):
            return ["person"] if path == long[1] else []
        try:
            L._scan_file, L.ai_ready = scanned, lambda: True
            L._file_later("c8", long)
            L._file_later("c8", none)
            await L.file_step()
            await L.file_step()
        finally:
            L._scan_file, L.ai_ready = scan, ready
        left = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("[GH]-*"))
        check("LA9 ... a find in one file keeps the whole event; without one all of it is a raw detection",
              left == ["G-20261228-100000-part01.mp4", "G-20261228-100000-part02-person.mp4",
                       "Raw detections/H-20261228-100000-part01.mp4", "Raw detections/H-20261228-100000-part02.mp4"]
              and not L._FILES, str(left))
        for p in folder.rglob("[GH]-*"):
            p.unlink()

        # LA10 small movement: something that keeps going wakes, a flash does not

        def pictures(cid, spots):
            L._CAMS.pop(cid, None)
            base_t, woke_at = 1000.0, None
            for n, spot in enumerate(spots):
                im = Image.new("L", L.FRAME, 90)
                if spot:
                    ImageDraw.Draw(im).rectangle([spot[0], spot[1], spot[0] + 20, spot[1] + 40], fill=200)
                hit = L.small_motion(cid, base_t + n * .25, im.tobytes() + bytes([128]) * (L.FRAME_BYTES - 960 * 480))
                woke_at = n if hit and woke_at is None else woke_at
            return woke_at
        M._MOTION["s1"] = {**M._motion_state("s1"), "enabled": True}
        walk = pictures("s1", [None] * 6 + [(300 + 12 * n, 200) for n in range(12)])
        flash = pictures("s1", [None] * 6 + [(300, 200)] + [None] * 12)
        check("LA10 a small thing that keeps moving wakes the AI within 2 seconds, one flash does not",
              walk is not None and walk - 6 <= 8 and flash is None, str((walk, flash)))

        # 5.0.0-rc9: zones use their own sensitivity, and an ignored place does not grow
        walk_at = [None] * 6 + [(300 + 12 * n, 200) for n in range(12)]
        square = [{"name": "Z", "level": 1, "closed": True, "points": [[0, 0], [1, 0], [1, 1], [0, 1]]}]
        overall, M._motion_area_now = M._motion_area_now, lambda cid: 1.0
        try:
            Z.set_zones("s1", {"zones": square, "zones_only": True})
            low = pictures("s1", walk_at)
            square[0]["level"] = 100
            Z.set_zones("s1", {"zones": square, "zones_only": True})
            M._motion_area_now = lambda cid: 74.0
            high = pictures("s1", walk_at)
        finally:
            M._motion_area_now = overall
            Z.set_zones("s1", None)
        check("LA10 ... inside a zone the zone's sensitivity counts, not the camera's",
              low is None and high is not None, str((low, high)))
        place = L._cam("s2")
        L._mute(place, [.4, .4, .5, .5], 0.0)
        first = dict(place["muted"][0])
        L._mute(place, [.42, .42, .54, .54], 30.0)
        check("LA10 ... an ignored place is ignored longer, but does not grow",
              len(place["muted"]) == 1 and place["muted"][0]["box"] == first["box"]
              and (first["rest"], place["muted"][0]["rest"]) == (20.0, 40.0), str(place["muted"]))

        # LA20 5.0.0-rc9: the once-a-second looks
        def looks(cid, *pics, gap=1.0, shows=None):
            """The looks (their number) after which the AI was awake. shows: what the pictures show, if not the finds."""
            camera(cid)
            M._MOTION[cid]["detector_live"] = True
            L._CAMS[cid]["round"] = r = {"tracker": T.Tracker(S.start_scores()), "at": 0.0, "busy": False,
                                         "number": 0, "seen": None, "scene": T.Scene()}
            for n, finds in enumerate(pics, 1):
                y = grey(*(shows or [f[2:6] for f in finds])).resize(L.FRAME, Image.Resampling.NEAREST)
                L.round_judged(cid, r, 1000.0 + n * gap, [list(f) for f in finds], y.tobytes() + bytes(
                    L.FRAME_BYTES - L.FRAME[0] * L.FRAME[1]))
                if L.ai_awake(cid):
                    by = L._cam(cid)["awake"]["by"]
                    L._sleep(cid, "test")
                    return n, by
            return None
        man_at = lambda x, score=.5: ("person", score, x, .4, x + .05, .6)      # its size: 0.1
        car_at = lambda x: ("vehicle", .8, x, .1, x + .2, .3)
        real_ready, L.ai_ready = L.ai_ready, lambda: True
        try:
            check("LA20 a once-a-second look: any movement wakes the AI, also one that appears",
                  looks("r1", [man_at(.3)], [man_at(.31)]) == (2, "once-a-second look")
                  and looks("r1", [], [man_at(.3)]) == (2, "once-a-second look")
                  and looks("r1", [car_at(.1)], [car_at(.6)]) == (2, "once-a-second look"))
            truck = lambda x, score: ("vehicle", score, x, .1, x + .2, .3)
            check("LA20 ... what is parked does not, also when its box wobbles",
                  looks("r1", *[[car_at(.1)]] * 9) is None
                  and looks("r1", *[[truck(.1, .5)], [truck(.17, .29)], [truck(.1, .34)], [truck(.05, .5)]] * 3,
                            shows=[(.1, .1, .3, .3)]) is None)
            check("LA20 ... only kinds that are recorded, as sure as their confidence says",
                  looks("r1", [man_at(.3, .3)], [man_at(.4, .3)]) is None
                  and looks("r1", *[[("sports", .9, .3 + n * .1, .4, .4 + n * .1, .5)] for n in range(4)]) is None)
            two = [camera("r2"), camera("r3")]
            for m in two:
                m["detector_live"] = True
            for cid in list(L._CAMS):
                if cid not in ("r2", "r3"):
                    L._CAMS.pop(cid)
            for cid in list(M._MOTION):
                if cid not in ("r2", "r3"):
                    M._MOTION.pop(cid)
            t0 = time.monotonic()
            order = []
            for _ in range(3):
                job = L._next_round(t0)
                order.append(job and job[0])
                if job:
                    job[1].update(at=t0, number=job[2][2])
            for cid in ("r2", "r3"):
                L._CAMS[cid]["ring"].append((t0 + 1, frame(), 99))
            again = L._next_round(t0 + 1.0)
            L.ai_motion("r3", two[1], t0 + 1)
            stopped = L._next_round(t0 + 1.0), L._CAMS["r2"]["round"]
            L._sleep("r3", "test")
            check("LA20 ... each camera once a second; they stop everywhere while the AI is awake anywhere",
                  sorted(order[:2]) == ["r2", "r3"] and order[2] is None and again is not None
                  and stopped == (None, None) and L._next_round(t0 + 1.0) is not None, str(order))

            four = M._MOTION.setdefault("r5", M._motion_state("r5"))
            four.update(enabled=True, recording=True, detector_live=False)
            held = L._next_round(t0 + 1.0)
            four["recording"] = False
            check("LA20 ... motion on a 4K-only camera stops them too, until its recording ends",
                  held is None and L._next_round(t0 + 1.0) is not None)
            M._MOTION.pop("r5")

            # a camera without a small stream: its snapshots
            from io import BytesIO
            four = camera("r4")
            four["detector_live"] = False
            pic = BytesIO()
            Image.new("RGB", (640, 360), (200, 30, 30)).save(pic, "JPEG")
            L._CAMS["r4"]["ring"].clear()
            L.ai_snapshot("r4", pic.getvalue())
            L.ai_snapshot("r4", pic.getvalue())
            ring = list(L._CAMS["r4"]["ring"])
            whole = L._whole_frame(ring[0][1])
            r = {"tracker": T.Tracker(S.start_scores()), "at": 0.0, "busy": False, "number": 0, "seen": None, "scene": T.Scene()}
            n = len(begun)
            for i in range(3):
                y = grey(man_at(.3 + .05 * i)[2:]).resize(L.FRAME, Image.Resampling.NEAREST)
                L.round_judged("r4", r, 1000.0 + 4 * i, [list(man_at(.3 + .05 * i))],
                               y.tobytes() + bytes(L.FRAME_BYTES - L.FRAME[0] * L.FRAME[1]))
            check("LA20 ... a 4K-only camera: each new snapshot, and a find starts a recording for File AI",
                  len(ring) == 1 and len(whole) == L.FRAME_BYTES and not L.ai_awake("r4")
                  and begun[n:] == [("r4", False, None)], str((len(ring), begun[n:])))
        finally:
            L.ai_ready = real_ready

        # LA21 5.0.0-rc9: small movement has a switch, and what it finds nothing in is a raw detection
        real_ready, L.ai_ready, real_small = L.ai_ready, lambda: True, L.small_motion
        L.small_motion = lambda *_a: ([.4, .4, .5, .5], [(.45, .45)])
        try:
            camera("t1")
            S.SETTINGS["small_motion"] = False
            L.ai_frame("t1", frame())
            off = L.ai_awake("t1")
            S.SETTINGS["small_motion"] = True
            n = len(begun)
            L.ai_frame("t1", frame())
            by = (L._cam("t1")["awake"] or {}).get("by")
            check("LA21 the small-movement switch; what it starts is recorded, so a miss is a raw detection",
                  off is False and by == "small movement" and begun[n:] == [("t1", True, True)], str((off, by, begun[n:])))
            L._unjudged("t1", L._cam("t1")["awake"], "too busy")
            check("LA21 ... too busy to judge it: File AI looks at the recording",
                  bool(M._MOTION["t1"]["ai_event"]["unjudged"]))
            S.SETTINGS["save_raw"] = False
            n = len(begun)
            camera("t2")
            L.ai_frame("t2", frame())
            L._unjudged("t2", L._cam("t2")["awake"], "too busy")
            check("LA21 ... with Save Raw Detections off it records nothing by itself", len(begun) == n)
        finally:
            L.ai_ready, L.small_motion = real_ready, real_small
            S.SETTINGS["save_raw"] = True

        # LA22 5.0.0-rc9: the confidence of each kind
        def person_at(percent, score):
            S.SETTINGS["confidence"] = {**S.CONFIDENCE, "person": percent}
            m = camera("u1")
            M._MOTION["u1"]["ai_event"] = None
            L.ai_ready, was = lambda: True, L.ai_ready
            try:
                L.ai_motion("u1", m, time.monotonic())
            finally:
                L.ai_ready = was
            w, t1 = L._cam("u1")["awake"], time.monotonic()
            for i in range(8):
                L.judged("u1", w, t1 + i * .15, [["person", score, .4 + i * .02, .4, .5 + i * .02, .8]], L.WHOLE)
            L._sleep("u1", "test")
            return w["seen"]
        check("LA22 a find counts from the confidence its kind has",
              S.CONFIDENCE == {"animal": 20, "carried": 50, "electronics": 50, "person": 35, "sports": 20, "vehicle": 35}
              and person_at(35, .36) and not person_at(35, .34) and person_at(20, .21) and not person_at(70, .65))
        await L.api_ai(ask({"confidence": {"person": 41, "animal": 19, "vehicle": 91, "sports": True, "x": 50}}))
        S.load()
        check("LA22 ... each is stored on its own, only from 20 to 90 percent, also after a restart",
              S.SETTINGS["confidence"] == {**S.CONFIDENCE, "person": 41}, str(S.SETTINGS["confidence"]))
        S.save({"confidence": S.CONFIDENCE})
        old = S._file().read_text(encoding="utf-8")
        S._file().write_text(json.dumps({"enabled": True, "model": "nanodet-416", "objects": list(S.KINDS),
                                         "save_raw": True, "boxes": True}), encoding="utf-8")
        S.load()
        check("LA22 ... settings of 5.0.0-rc8 stay, the new ones get their first values",
              S.SETTINGS == {**S.DEFAULTS, "enabled": True, "model": "nanodet-416", "objects": list(S.KINDS), "boxes": True,
                             "confidences": S.SETTINGS["confidences"]}
              and S.SETTINGS["alerts"] == [] and S.SETTINGS["small_motion"] and S.SETTINGS["alert_push"])
        S._file().write_text(old, encoding="utf-8")
        S.load()

        # LA24 5.0.0-rc10: an object moves only when the picture changed where it is
        from PIL import Image, ImageFilter

        def picture(things=(), light=0):
            y = Image.effect_noise(L.FRAME, 12).point([max(16, min(235, v - 28 + light)) for v in range(256)])
            y = y.filter(ImageFilter.BoxBlur(4))
            for x1, y1, x2, y2 in things:
                y.paste(170 + light, [round(v * n) for v, n in zip((x1, y1, x2, y2), L.FRAME * 2)])
            return y.tobytes() + bytes([128]) * (L.FRAME_BYTES - L.FRAME[0] * L.FRAME[1])

        def watch(cid, kind, boxes, things, by="motion", places=None, light=lambda i: 0):
            """What the AI makes of these finds and pictures: does it count?"""
            still, m = picture(things(0)), camera(cid)
            ring = L._cam(cid)["ring"]
            for n, (at, _frame, number) in enumerate(ring):
                ring[n] = (at, still, number)
            L.ai_motion(cid, m, time.monotonic(), None if by == "motion" else
                        (boxes[0], places or [L._mid(boxes[0])]), by)
            w, t1 = L._cam(cid)["awake"], time.monotonic()
            if places:
                w["places"] = places
            for i, b in enumerate(boxes):
                shown = still if things(i) == things(0) and not light(i) else picture(things(i), light(i))
                L.judged(cid, w, t1 + i * .25, [[kind, .9, *b]] if b else [], L.WHOLE, shown)
            return w["seen"]
        sign = (.1, .1, .16, .3)
        wobble = [[sign[0] + (.04 if i % 4 > 1 else 0), sign[1], sign[2] + (.04 if i % 4 > 1 else 0), sign[3]]
                  for i in range(16)]
        walk = [[.3 + .02 * i, .4, .36 + .02 * i, .7] for i in range(16)]
        real_ready, L.ai_ready = L.ai_ready, lambda: True
        try:
            check("LA24 a box that wobbles around something still is not movement",
                  not watch("w1", "person", wobble, lambda i: [sign], places=[(.9, .9)])
                  and not watch("w2", "vehicle", wobble, lambda i: [sign], places=[(.9, .9)]))
            check("LA24 ... also where the movement was, and after a once-a-second look",
                  not watch("w3", "person", wobble, lambda i: [sign], places=[(.13, .2)])
                  and not watch("w4", "person", wobble, lambda i: [sign], by="once-a-second look"))
            check("LA24 ... nor when the whole picture gets brighter",
                  not watch("w5", "person", wobble, lambda i: [sign], places=[(.13, .2)], light=lambda i: 3 * i))
            check("LA24 someone who walks counts, however the AI was started",
                  watch("w6", "person", walk, lambda i: [walk[i]], places=[(.9, .9)])
                  and watch("w7", "person", walk, lambda i: [walk[i]], by="once-a-second look"))
            here = [.5, .4, .56, .7]
            check("LA24 someone who appears and then stands counts, however the AI was started",
                  watch("w8", "person", [None] * 2 + [here] * 6, lambda i: [here] if i > 1 else [], places=[(.53, .5)])
                  and watch("w9", "person", [None] * 2 + [here] * 6, lambda i: [here] if i > 1 else [],
                                by="once-a-second look", places=[(.53, .5)]))

            def rounds(cid, boxes, things):
                camera(cid)
                M._MOTION[cid]["detector_live"] = True
                L._CAMS[cid]["round"] = r = {"tracker": T.Tracker(S.start_scores()), "at": 0.0, "busy": False,
                                             "number": 0, "seen": None, "scene": T.Scene()}
                still = picture(things(0))
                for i, b in enumerate(boxes):
                    if L._CAMS[cid]["round"] is r:
                        L.round_judged(cid, r, 1000.0 + i, [["vehicle", .9, *b]],
                                       still if things(i) == things(0) else picture(things(i)))
                return L.ai_awake(cid)
            check("LA24 a once-a-second look starts the AI for what really went elsewhere, not for a wobble",
                  not rounds("w10", wobble, lambda i: [sign]) and rounds("w11", walk[::3], lambda i: [walk[3 * i]]))

            scene, man, same = T.Scene(keep=float("inf")), [], []
            for i in range(8):
                scene.add(float(i), Image.frombytes("L", L.FRAME, picture([walk[i], sign])[:L.FRAME[0] * L.FRAME[1]]))
                man.append([["person", .7, *walk[i]]])
                same.append([["person", .7, *sign]])
            seen = []
            check("LA24 File AI: the same rule",
                  L.recognized(man, None, ["person"], S.start_scores(), scene, seen) == ["person"]
                  and L.recognized(same, None, ["person"], S.start_scores(), scene) == []
                  and len(seen) == 1 and all(f[3] for f in seen[0][1]), str(seen))

            # LA25 the box file beside each recording
            BX = sys.modules["anycam_boxes"]
            watch("w12", "person", [*walk], lambda i: [walk[i], sign], places=[(.9, .9)])
            M._MOTION["w12"]["rec_from"] = time.time() - 3
            real_len, BX.video_seconds = BX.video_seconds, lambda p: 6.0
            files("w12", "W-20261230-100000", 1)
            BX.video_seconds = real_len
            made = folder / "W-20261230-100000-part01-person.boxes.json"
            seen = json.loads(made.read_text())["objects"] if made.exists() else []
            check("LA25 the box file has the video's name, and the finds at their time in it",
                  len(seen) == 1 and seen[0]["kind"] == "person" and 0.8 < seen[0]["finds"][0][0] < 3
                  and len(seen[0]["finds"]) >= 10 and seen[0]["finds"][5][6] == 1
                  and seen[0]["finds"][5][2:6] == [round(v, 4) for v in walk[5]], str(seen))
            raw_box = folder / "Raw detections" / "B-20261228-100000-part01.boxes.json"
            check("LA25 ... a raw detection has one too", raw_box.exists() and json.loads(raw_box.read_text())["objects"] == [])
            moved = made.with_name("X.mp4")
            BX.follow(made.with_name("W-20261230-100000-part01-person.mp4"), moved)
            made.with_name("Y.boxes.json").write_text(BX.MARK + '1,"objects":[]}')
            made.with_name("Z.boxes.json").write_text('{"mine": 1}')
            made.with_name("K.boxes.json").write_text(BX.MARK + '1,"objects":[]}')
            made.with_name("K.mp4").write_bytes(b"x")
            for n in "XYZK":
                os.utime(made.with_name(n + ".boxes.json"), (time.time() - 600,) * 2)
            check("LA25 a box file without its video goes, one with it and somebody else's file stay",
                  not made.exists() and BX.sweep([folder]) == 2 and made.with_name("Z.boxes.json").exists()
                  and made.with_name("K.boxes.json").exists() and not made.with_name("X.boxes.json").exists())
            BX.remove(made.with_name("K.mp4"))
            check("LA25 ... and it goes with a deleted video", not made.with_name("K.boxes.json").exists())
            for n in ("K.mp4", "Z.boxes.json"):
                made.with_name(n).unlink()
        finally:
            L.ai_ready = real_ready

        # LA23 5.0.0-rc9: alerts by object type
        AL, F = sys.modules["anycam_ai_alerts"], sys.modules["anycam_feed"]
        notes, pushes = [], []
        kept_al, kept_dir = (AL.self_slug, M._ha_api, M._ha_notify, F.phones), AL.MEDIA_DIR
        AL.MEDIA_DIR = box

        async def slug():
            return "abc_camera_discovery"

        async def to_ha(_method, path, body=None):
            pushes.append((path, body))

        async def note(title, message, nid):
            notes.append((title, message, nid))

        async def phones():
            return ["mobile_app_x", "mobile_app_y"]
        AL.self_slug, M._ha_api, M._ha_notify, F.phones = slug, to_ha, note, phones
        real_ready, L.ai_ready = L.ai_ready, lambda: True
        M.CAMERAS["v1"] = {"name": "Porch"}
        try:
            S.save({"alerts": ["person", "animal", "sports"]})
            m = camera("v1")
            M._MOTION["v1"].update(ai_event=None, clip_base="Porch-20261230-101500",
                                   clip_path=box / "v1" / "Porch-20261230-101500-part01.mp4")
            L.ai_motion("v1", m, time.monotonic())
            w, t1 = L._cam("v1")["awake"], time.monotonic()
            for i in range(14):
                finds = [["vehicle", .9, .1 + i * .03, .1, .3 + i * .03, .3]]
                if i > 1:
                    finds.append(["animal", .9, .4 + i * .02, .4, .5 + i * .02, .6])
                if i > 6:
                    finds.append(["person", .9, .9 - i * .03, .6, .95 - i * .03, .95])
                L.judged("v1", w, t1 + i * .15, finds, L.WHOLE)
            while AL._TASKS:
                await asyncio.sleep(0)
            L._sleep("v1", "test")
            first, second = pushes[0][1], pushes[2][1]
            check("LA23 alerts: once per event, on every phone, for the kinds that alert",
                  [n[0] for n in notes] == ["AnyCam: Animal on Porch", "AnyCam: Animal and person on Porch"]
                  and [p[0] for p in pushes] == ["services/notify/mobile_app_x", "services/notify/mobile_app_y"] * 2
                  and first["message"] == "AnyCam is recording." and "alert_once" not in first["data"], str(notes))
            check("LA23 ... a second kind changes the same notification without a sound",
                  second["data"]["alert_once"] and second["data"]["tag"] == first["data"]["tag"]
                  and second["data"]["push"] == {"interruption-level": "passive"} and notes[0][2] == notes[1][2])
            check("LA23 ... a tap opens Home Assistant's notifications, the button the camera",
                  first["data"]["clickAction"] == "/app/abc_camera_discovery/notifications"
                  and first["data"]["actions"][0]["uri"] == "/app/abc_camera_discovery/camera/v1"
                  and "[Open camera](/app/abc_camera_discovery/camera/v1)" in notes[0][1])
            check("LA26 ... and Watch recording that recording, in the notification and on the phones",
                  first["data"]["actions"][1] == {"action": "URI", "title": "Watch recording",
                                                  "uri": "/app/abc_camera_discovery/recording/Porch-20261230-101500"}
                  and "[Watch recording](/app/abc_camera_discovery/recording/Porch-20261230-101500)" in notes[0][1])
            check("LA23 ... a kind that is not recorded cannot alert; File AI's names the time",
                  S.alert_kinds() == ["animal", "person"]
                  and AL.text("v1", ["person"], "Porch-20261228-180900-part01.mp4")
                      == ("AnyCam: Person on Porch", "Found in the recording from 6:09 PM."))
            S.save({"alert_push": False})
            pushes.clear()
            AL.alert("v1", ["person"], recorded="Porch-20261228-000500.mp4")
            while AL._TASKS:
                await asyncio.sleep(0)
            check("LA26 ... for a recording File AI looked at, without its part and labels",
                  "/recording/Porch-20261228-000500)" in notes[-1][1], notes[-1][1])
            check("LA23 ... with the phones off only Home Assistant's notification",
                  not pushes and notes[-1][1].startswith("Found in the recording from 12:05 AM."), str(notes[-1]))
        finally:
            AL.self_slug, M._ha_api, M._ha_notify, F.phones = kept_al
            AL.MEDIA_DIR = kept_dir
            L.ai_ready = real_ready
            M.CAMERAS.pop("v1", None)
            S.save({"alerts": [], "alert_push": True})

        # LA11 under load the AI slows down, and says so only then
        load = dict(L._LOAD)
        try:
            L._LOAD.update(allowed=3, full=0, easy=0)
            for _ in range(L.CPU_FOR_S + 1):
                L.load_step(.99, 3)
            fewer = L._LOAD["allowed"]
            for _ in range(3 * L.CPU_FOR_S + 3):
                L.load_step(.3, 3)
            check("LA11 a full processor: fewer AI processes, never none; an easy one: all again",
                  1 <= fewer < 3 and L._LOAD["allowed"] == 3, str((fewer, L._LOAD)))
        finally:
            L._LOAD.clear()
            L._LOAD.update(load)

        # LA19 5.0.0-rc9: files that are gone are not downloaded again without a yes
        was_on, param = S.SETTINGS["enabled"], S.model_path("nanodet-320").with_suffix(".param")
        saved, start = param.read_bytes(), S.start_install
        asked = []
        try:
            S.start_install = lambda change: asked.append(change)
            S.SETTINGS.update(enabled=True, model="nanodet-320")
            whole = L.ai_state()["missing"]
            param.unlink()
            loop = asyncio.create_task(L.ai_loop())
            await asyncio.sleep(.3)
            loop.cancel()
            await asyncio.gather(loop, return_exceptions=True)
            state, other = L.ai_state(), await L.api_ai(ask({"boxes": False}))
            check("LA19 missing AI files: the page is told, and nothing is downloaded by itself",
                  whole is False and state["missing"] and state["missing_mb"] > 0 and not asked and not S.on(), str(state))
            check("LA19 ... other settings can still be changed", other.status == 200)
            await L.api_ai(ask({"enabled": True, "model": "nanodet-320", "download": True}))
            check("LA19 ... the button downloads them", asked == [{"enabled": True, "model": "nanodet-320"}], str(asked))
        finally:
            S.start_install = start
            param.write_bytes(saved)
            S.SETTINGS["enabled"] = was_on
            L._WAKEUP = asyncio.Event()

        # LA12 the Storage tab and Overwrite know the raw folder
        old_media, cd.MEDIA_DIR = cd.MEDIA_DIR, box
        ST = sys.modules["anycam_storage"]
        st_media, ST.MEDIA_DIR = ST.MEDIA_DIR, box
        try:
            listing = json.loads((await cd.api_storage_list(None)).body)
        finally:
            cd.MEDIA_DIR, ST.MEDIA_DIR = old_media, st_media
        raw = next((f for f in listing["folders"] if f.get("parent") == "porch"), {})
        old = [c[2].relative_to(box).as_posix() for c in D._candidates([box], time.time() + 9999)]
        check("LA12 the raw folder is listed inside its camera's folder, and Overwrite can empty it",
              raw.get("folder") == "porch/Raw detections" and raw["count"] == 3
              and "porch/Raw detections/B-20261228-100000-part01.mp4" in old
              and raw["files"][0]["path"].startswith("porch/Raw detections/"), str((raw, old))[:600])

        # LA13 the Storage list while a file gets its name
        storage, real_iter = SCRATCH / "labels-storage", Path.iterdir
        (storage / "porch").mkdir(parents=True)
        (storage / "porch" / "L-20261228-100000-person.mp4").write_bytes(b"x")
        ghost = storage / "porch" / "M-20261228-100000.mp4"
        old_media, cd.MEDIA_DIR = cd.MEDIA_DIR, storage
        Path.iterdir = lambda self: [*real_iter(self), ghost] if self.name == "porch" else real_iter(self)
        try:
            listing = json.loads((await cd.api_storage_list(None)).body)
        finally:
            Path.iterdir, cd.MEDIA_DIR = real_iter, old_media
        check("LA13 the Storage list leaves out a file renamed while it is made",
              [f["name"] for f in listing["folders"][0]["files"]] == ["L-20261228-100000-person.mp4"], str(listing))

        # LA14 what ONNX Runtime left behind
        left = box / ".cache" / "Microsoft" / "DeveloperTools" / ".onnxruntime"
        left.mkdir(parents=True)
        (left / "id").write_text("x", encoding="utf-8")
        S.cleanup_old()
        check("LA14 the files of ONNX Runtime are deleted, with their empty folders",
              not left.exists() and not (box / ".cache" / "Microsoft").exists())

        data = HA.recording_event_data([Path("/media/anycam/Porch/x-person.mp4")], ["person"])
        const = (REPO / "ha_integration" / "anycam" / "const.py").read_text(encoding="utf-8")
        check("LA15 Home Assistant's events carry the labels, and its integration knows object_detected",
              data["labels"] == ["person"] and data["media_content_id"].endswith("Porch/x-person.mp4")
              and '"object_detected"' in const, str(data))
    finally:
        await runner.cleanup()
        await L._SCANNERS[0].stop()
        L._SCANNERS[0].problem, L._SCANNERS[0].retry_at = None, 0.0
        L._CAMS.clear()
        L._FILES.clear()
        (L.WORKER, L.ha_event, U.enqueue, L.THERMAL, mot, M._motion_begin, L.DATA_DIR, M._motion_cfg,
         _scanners, L._WAKEUP) = keep
        S.DATA_DIR = keep_dir
        for store, was in ((S.SETTINGS, keep_set), (S.LIBS, keep_get), (S.DOWNLOAD, keep_down),
                           (S.MODELS, keep_models)):
            store.clear()
            store.update(was)
        M._MOTION.clear()
        M._MOTION.update(mot)

    # LA16 the recognition process itself (NumPy is not on every test machine)
    try:
        import numpy as np
    except ImportError:
        print("  SKIP  LA16 NumPy is not installed here")
        return
    sys.path.insert(0, str(REPO))
    import anycam_ai_worker as W
    names = ("person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat")
    check("LA16 the classes: airplane and boat are vehicles, a train and furniture are nothing",
          [W.CLASSES.get(n) for n in range(len(names))] == ["person"] + ["vehicle"] * 5 + [None] + ["vehicle"] * 2
          and W.CLASSES.get(56) is None and W.CLASSES.get(73) == "carried" and W.CLASSES.get(36) is None)
    luma = np.zeros((480, 960), np.uint8)
    luma[240:, 480:] = 235
    pic = luma.tobytes() + bytes([128]) * (960 * 480 // 2)
    close = W.cut_out(pic, 960, 480, [.5, .5, .75, .75], (320, 192))
    full = W.cut_out(pic, 960, 480, [0, 0, 1, 1], (320, 192))
    check("LA16 ... a view is cut from the frame and resized, grey stays grey",
          full.shape == (192, 320, 3) and full[0, 0].max() == 0 and full[150, 250].min() >= 254
          and close.min() >= 254)
    boxes = np.array([[0, 0, 160, 192], [4, 0, 160, 192], [0, 0, 160, 192], [10, 9, 20, 11]], np.float32)
    scores = np.zeros((4, 80), np.float32)
    scores[0, 0], scores[1, 0], scores[2, 15], scores[3, 56] = .9, .8, .5, .9     # person twice, cat, chair
    got = W.pick(lambda ok: boxes[ok], scores, (320, 192), 0)
    check("LA16 ... overlapping boxes count once, a cat is an animal, a chair is nothing",
          sorted(g[:2] for g in got) == [["animal", .5], ["person", .9]] and got[0][2:] == [0, 0, .5, 1], str(got))


async def test_500_ptz():
    """5.0.0-rc16: a camera that turns."""
    print("\n[PT] 5.0.0-rc16 cameras that turn")
    import random
    from PIL import Image, ImageFilter
    from aiohttp import web as w
    from aiohttp.test_utils import TestClient, TestServer
    P, I, L, M, S, Z = (sys.modules[m] for m in ("anycam_ptz", "anycam_ignore", "anycam_ai", "anycam_motion",
                                                 "anycam_ai_setup", "anycam_zones"))
    box = SCRATCH / "ptz"
    box.mkdir()
    keep = {k: getattr(cd, k) for k in ("DATA_DIR", "MOTION_FILE", "MEDIA_DIR", "CAMS_FILE")}
    cams, mot, begun, events = dict(cd.CAMERAS), dict(M._MOTION), [], []
    was = L.ha_event, M._motion_begin, dict(S.SETTINGS), dict(I.IGNORED), dict(Z.ZONES), L.ai_ready, P._throttle_wait_if_needed
    for k, v in (("DATA_DIR", box), ("MOTION_FILE", box / "motion.json"), ("MEDIA_DIR", box / "media"),
                 ("CAMS_FILE", box / "cameras.json")):
        setattr(cd, k, v)
        if hasattr(M, k):
            keep[f"M.{k}"] = getattr(M, k)
            setattr(M, k, v)
    rnd = random.Random(7)
    wide = Image.frombytes("L", (90, 30), bytes(rnd.randrange(30, 220) for _ in range(2700))).resize(
        (2880, 480), Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(3))
    view = lambda x: wide.crop((int(x), 0, int(x) + 960, 480))
    clients = []
    try:
        cd.CAMERAS.clear()
        for cid in ("p1", "p2"):
            cd.CAMERAS[cid] = {"id": cid, "ip": "127.0.0.1", "port": 80, "name": cid, "status": "ready",
                               "credentials": None, "stream_url": "rtsp://127.0.0.1:1/x"}
        # the picture
        P.set_on("p1", True)

        def film(cid, spots, gap=.15, t=1000.0):
            out = []
            for x in spots:
                P.picture(cid, t, view(x))
                out.append(P.turning(cid, t))
                t += gap
            return out
        check("PT1 a camera that holds still does not turn", not any(film("p1", [500] * 20)))
        walker = view(500).copy()
        P._STATE.pop("p1", None)
        for n in range(20):
            now = walker.copy()
            now.paste(250, (100 + n * 25, 200, 160 + n * 25, 400))
            P.picture("p1", 1000 + n * .15, now)
        check("PT1 ... nor when somebody walks through its picture", not P.turning("p1", 1003.0) and P.turns("p1") == 0)
        P._STATE.pop("p1", None)
        got = film("p1", [500] * 8 + [500 + 40 * n for n in range(1, 11)] + [900] * 14)
        check("PT2 a turn is seen in the picture at once, and ends about a second after it",
              not any(got[:8]) and all(got[9:18]) and not got[-1] and P.turns("p1") == 1
              and 0.9 <= .15 * (sum(got) - 10) <= 1.8, str(got))
        P._STATE.pop("p1", None)
        got = film("p1", [500] * 8 + [500 + 4 * n for n in range(1, 21)])
        check("PT2 ... a slow one too", any(got[8:]) and not any(got[:8]), str(got))

        # what the camera reports
        P._STATE.pop("p1", None)
        P.said("p1", 10.0, (.5, .1, 0.0), None, "ONVIF")
        P.said("p1", 10.3, (.5004, .1, 0.0), None, "ONVIF")
        check("PT3 the same position, but for its rounding: no turn", not P.turning("p1", 10.3))
        P.said("p1", 10.6, (.52, .1, 0.0), "IDLE", "ONVIF")
        check("PT3 another position is a turn, whatever the camera says about it",
              P.turning("p1", 10.6) and P.turning("p1", 11.5) and not P.turning("p1", 11.7))
        for n in range(30):
            P.said("p1", 20 + n / 3, (.52, .1, 0.0), "MOVING", "ONVIF")
        check("PT4 a camera that says it moves and never stops saying so is not believed for long",
              P._state("p1")["doubt"] and not P.turning("p1", 31.0))
        got = P.read_onvif_status('<a xmlns:t="u"><t:PTZStatus><t:Position><t:PanTilt x="0.25" y="-1"/><t:Zoom x="0"/>'
                                  '</t:Position><t:MoveStatus><t:PanTilt>MOVING</t:PanTilt><t:Zoom>IDLE</t:Zoom>'
                                  '</t:MoveStatus></t:PTZStatus></a>')
        check("PT5 ONVIF's answer is read", got == ((.25, -1.0, 0.0), "MOVING"), str(got))
        got = P.read_isapi_status('<PTZStatus xmlns="u"><AbsoluteHigh><elevation>-20</elevation><azimuth>1810</azimuth>'
                                  '<absoluteZoom>10</absoluteZoom></AbsoluteHigh></PTZStatus>')
        check("PT5 ... and ISAPI's", got == ((1810.0, -20.0, 10.0), None), str(got))

        # a made-up camera: a login by HTTP digest, and over ISAPI only for the second one
        SOAP = '<s:Envelope xmlns:s="e"><s:Body>%s</s:Body></s:Envelope>'
        seen, refuse = [], [False]

        async def device(request):
            body = await request.text()
            if "GetServices" in body:
                return w.Response(text=SOAP % ('<Service xmlns="d"><Namespace>http://www.onvif.org/ver20/ptz/wsdl</Namespace>'
                                  '<XAddr>http://somewhere.else/onvif/turn</XAddr><Capabilities><c:Capabilities xmlns:c="p" '
                                  'MoveStatus="true" StatusPosition="true"/></Capabilities></Service>'))
            auth = request.headers.get("Authorization", "")
            seen.append((request.path, auth.split(" ")[0]))
            if refuse[0] or not auth.startswith("Digest "):
                return w.Response(status=401, headers={"WWW-Authenticate": 'Digest qop="auth", realm="cam", nonce="abc"'})
            if "GetProfiles" in body:
                return w.Response(text=SOAP % '<m:Profiles xmlns:m="m" token="one"/><m:Profiles xmlns:m="m" token="two">'
                                  '<m:PTZConfiguration/></m:Profiles>')
            return w.Response(text=SOAP % ('<PTZStatus><Position><PanTilt x="0.1" y="0.2"/></Position></PTZStatus>'
                                           if ">two<" in body else ""))

        moved = [False]

        async def isapi(request):
            if moved[0] and request.host.startswith("127."):
                return w.Response(status=302, headers={"Location": "elsewhere"})
            if not request.headers.get("Authorization", "").startswith("Digest "):
                return w.Response(status=401, headers={"WWW-Authenticate": 'Digest qop="auth", realm="cam", nonce="abc"'})
            return w.Response(text="<PTZStatus><azimuth>10</azimuth><elevation>5</elevation></PTZStatus>")
        fake = w.Application()
        fake.router.add_post("/onvif/{x}", device)
        fake.router.add_get("/ISAPI/PTZCtrl/channels/1/status", isapi)
        server = TestServer(fake)
        await server.start_server()
        clients.append(server)
        camera = {"ip": f"127.0.0.1:{server.port}", "port": 80, "manufacturer": "",
                  "xaddrs": f"http://127.0.0.1:{server.port}/onvif/device_service"}

        async def ask(cam, login=("user", "made-up")):
            asker = P.Camera(cam, login)
            try:
                return await asker.connect(), await asker.where(), asker.path
            except P.Refused as ex:
                return "refused", str(ex), asker.path
            finally:
                await asker.close()
        got = await ask(camera)
        check("PT6 the camera is asked over ONVIF, with a login by challenge, at its own address only",
              got == ("ONVIF", ((.1, .2), None), "/onvif/turn"), str(got))
        refuse[0] = True
        seen.clear()
        got = await ask(camera)
        check("PT7 a refused login is not repeated",
              got[0] == "refused" and sum(a == "Digest" for _p, a in seen) <= 2, f"{got} {seen}")
        got = await ask({**camera, "manufacturer": "Hikvision"})
        check("PT7 ... a Hikvision is then asked over ISAPI", got[:2] == ("ISAPI", ((10.0, 5.0), None)), str(got))
        # 5.0.0-rc17: "localhost" stands in for https: another address to the login, as on the real camera
        moved[0], encrypted = True, P.Camera._encrypted
        P.Camera._encrypted = staticmethod(lambda url: url.replace("127.0.0.1", "localhost"))
        got = await ask({**camera, "manufacturer": "Hikvision"})
        P.Camera._encrypted = staticmethod(encrypted)
        moved[0] = False
        check("PT7 ... also when it sends AnyCam on to its encrypted address",
              got[:2] == ("ISAPI", ((10.0, 5.0), None)), str(got))
        cd.CAMERAS["p2"].update(camera, onvif_scopes="onvif://www.onvif.org/type/ptz")

        async def no_wait(*_a):
            return None
        P._throttle_wait_if_needed = no_wait
        P._LEARN_AT.clear()
        await P.ptz_step()
        check("PT8 what a camera can report is asked without a login, and kept with the camera",
              cd.CAMERAS["p2"].get("ptz") == {"move": True, "position": True} and "p2" not in P._ASKING
              and "ptz" not in cd.CAMERAS["p1"], str(cd.CAMERAS["p2"].get("ptz")))

        # the switch
        app = cd.make_app()
        app.on_startup.clear()
        app.on_shutdown.clear()
        client = TestClient(TestServer(app))
        await client.start_server()
        clients.append(client)
        gate = {"name": "Gate", "points": [[0, 0], [.5, 0], [.5, .5], [0, .5]], "level": 60, "closed": True}
        Z.set_zones("p2", {"zones": [gate], "zones_only": True})
        flag = [.1, .1, .2, .4]
        I.set_items("p2", [{"kind": "person", "box": flag}])
        before = L.watched_cells("p2") is not None and I.left("p2", [["person", .9, *flag]]) == []
        r = await (await client.get("/api/cameras/p2/ptz")).json()
        check("PT9 the switch is off at first", r["on"] is False and r["can"]["position"] and "can report" in r["note"], str(r))
        r = await client.post("/api/cameras/p2/ptz", json={"on": "yes"})
        check("PT9 ... nonsense is refused", r.status == 400 and not P.is_on("p2"))
        r = await (await client.post("/api/cameras/p2/ptz", json={"on": True})).json()
        saved = json.loads((box / "motion.json").read_text(encoding="utf-8"))
        check("PT10 on: zones and Ignore are not used, and are kept", before and r["on"] and L.watched_cells("p2") is None
              and I.left("p2", [["person", .9, *flag]]) and saved["turns"] == ["p1", "p2"] and saved["zones"]["p2"]["zones"]
              and saved["ignored"]["p2"], str(saved))
        entry = M._settings_entry("p2", cd.CAMERAS["p2"])
        P.set_on("p2", False)
        check("PT10 ... off: they count again", L.watched_cells("p2") is not None and not I.left("p2", [["person", .9, *flag]]))
        M._motion_load()
        check("PT11 a restart keeps it", P.is_on("p2"))
        P.set_on("p2", False)
        await M._restore_apply("p2", {**entry, "armed": False})
        check("PT11 ... and so does a copy of the settings", P.is_on("p2"))
        P.set_on("p2", False)

        # the AI and the motion engine
        L.ha_event = lambda cid, kind, data: events.append(kind)
        M._motion_begin = lambda cid, by_ai=False: begun.append(cid) or M._MOTION[cid].update(recording=True)
        L.ai_ready = lambda: True
        S.SETTINGS.update(enabled=True, objects=["person"], save_raw=True, small_motion=False)
        real, clock, there_is = time.monotonic, [5000.0], S.on
        S.on = lambda: True
        L.time.monotonic = lambda: clock[0]
        body = lambda x: view(x).tobytes() + bytes([128]) * (L.FRAME_BYTES - 960 * 480)

        def frames(cid, spots):
            for x in spots:
                clock[0] += .1
                L.ai_frame(cid, body(x))

        def fresh(cid):
            begun.clear(), events.clear()
            L._CAMS.pop(cid, None), P._STATE.pop(cid, None)
            M._MOTION[cid] = {**M._motion_state(cid), "enabled": True, "recording": False, "ai_event": None, "ai_begun": 0.0}
            return M._MOTION[cid]
        try:
            ms = fresh("p1")
            frames("p1", [500] * 15)
            L.ai_motion("p1", ms, clock[0])
            check("PT12 movement does not begin a recording at once: it may be a turn", L.ai_awake("p1") and not begun)
            frames("p1", [540, 580, 620, 660, 700])
            check("PT12 ... it was one: nothing is recorded, and all from before is forgotten",
                  not begun and not L.ai_awake("p1") and not L._cam("p1")["ring"] and P.turning("p1", clock[0]))
            thumb = lambda v: (bytes([v]) * 3072, float(v), 1.0)
            for n in range(6):
                M._motion_feed("p1", thumb(40 * n), clock[0], stream_t=n / 4)
            check("PT13 the motion engine rests during a turn", not begun and not ms["refs"])
            frames("p1", [700] * 25)
            check("PT13 ... afterward the AI has pictures again, only of the new view",
                  not P.turning("p1", clock[0]) and L._cam("p1")["ring"] and clock[0] - L._cam("p1")["ring"][0][0] < 2)
            ms = fresh("p1")
            frames("p1", [500] * 15)
            L.ai_motion("p1", ms, clock[0])
            a, there = L._cam("p1")["awake"], [["person", .9, .4, .3, .5, .8]]
            a["scene"].changed = lambda *_a: True
            L.judged("p1", a, clock[0], there, L.WHOLE)
            early = list(events)
            frames("p1", [500] * 6)
            L.judged("p1", a, clock[0], [], L.WHOLE)
            check("PT14 what is recognized counts half a second later, also when it is gone by then",
                  early == [] and "object_detected" in events and begun, f"{early} {events}")
            ms["ai_event"]["seen"] = ms["ai_event"]["seen"] or [(0, "person")]
            frames("p1", [550, 600, 650, 700])
            ms["last_motion"] = 0
            ticks, M._motion_tick = M._motion_tick, lambda *_a: None
            M._motion_feed("p1", thumb(9), clock[0], stream_t=9.0)
            goes, clock[0] = ms["last_motion"], clock[0] + .1
            P._STATE["p1"]["turn"]["from"] -= P.KEEP_S
            ms["last_motion"] = 0
            M._motion_feed("p1", thumb(9), clock[0], stream_t=9.25)
            M._motion_tick = ticks
            check("PT15 its recording goes on through the turn, but not without end", goes and not ms["last_motion"])
            ms = fresh("p2")
            frames("p2", [500] * 15)
            L.ai_motion("p2", ms, clock[0])
            check("PT16 a camera without the switch: as before", bool(begun) and P.turns("p2") == 0)
        finally:
            L.time.monotonic, S.on = real, there_is
        # 5.0.0-rc17: on-screen text
        from PIL import ImageDraw, ImageFont
        letters = Image.new("L", (120, 14))
        # Pillow before 10.1 has the same letters under the older name
        font = getattr(ImageFont, "load_default_imagefont", ImageFont.load_default)()
        ImageDraw.Draw(letters).text((2, 1), "Front - Porch", fill=255, font=font)
        letters = letters.resize((240, 28), Image.Resampling.NEAREST)
        edge = letters.filter(ImageFilter.MaxFilter(3))
        dim = view(500).point([v // 2 for v in range(256)])

        def scene(text=False, man=None, lamp=False):
            pic = dim.copy()
            if man is not None:
                pic.paste(150, (man, 380, man + 40, 470))
            if lamp:
                pic.paste(255, (600, 415, 625, 440))
            if text:
                pic.paste(0, (560, 412), edge)
                pic.paste(255, (560, 412), letters)
            return pic

        def small(pics):
            """Does the check for small movement start on these frames, twelve a second?"""
            L._CAMS.pop("p1", None), P._STATE.pop("p1", None)
            hits = []
            for n, pic in enumerate(pics):
                P.picture("p1", 100 + n * .08, pic)
                hits.append(bool(L.small_motion("p1", 100 + n * .08, pic.tobytes())))
                only.append(P.only_text("p1"))
            return any(hits)
        only = []
        area, M._motion_area_now = M._motion_area_now, lambda _cid: 0.5        # a high sensitivity
        gone = [scene(True)] * 18 + [scene()] * 18
        P.set_on("p1", False)
        check("PT18 a name in the picture that goes away starts the check on any other camera, as before", small(gone))
        P.set_on("p1", True)
        only.clear()
        check("PT18 ... not on one that turns", not small(gone) and any(only) and not P.turns("p1"))
        check("PT18 ... nor when it comes", not small(gone[::-1]))
        check("PT19 a lamp that goes on still does", small([scene()] * 18 + [scene(lamp=True)] * 18))
        only.clear()
        check("PT19 ... and somebody who walks behind the text while it goes away",
              small([scene(n < 18, 500 + 7 * n) for n in range(36)]) and not any(only))
        check("PT19 ... or behind text that stays", small([scene(True, 500 + 8 * n) for n in range(30)]))
        M._motion_area_now = area
        check("PT17 a turn in a file is seen", P.jumped(view(500), view(900)) and not P.jumped(view(500), view(500)))
    finally:
        for c in reversed(clients):
            await c.close()
        for cid in ("p1", "p2"):
            P.set_on(cid, False)
            L._CAMS.pop(cid, None)
        L.ha_event, M._motion_begin, L.ai_ready, P._throttle_wait_if_needed = was[0], was[1], was[5], was[6]
        for store, old in ((S.SETTINGS, was[2]), (I.IGNORED, was[3]), (Z.ZONES, was[4]), (cd.CAMERAS, cams), (M._MOTION, mot)):
            store.clear()
            store.update(old)
        for k, v in keep.items():
            setattr(M if k.startswith("M.") else cd, k.removeprefix("M."), v)


async def test_500_ignore():
    """5.0.0 (C52): what the user chose to ignore."""
    print("\n[IG] 5.0.0 Ignore")
    from aiohttp.test_utils import TestClient, TestServer
    I, L, M, S, T = (sys.modules[m] for m in ("anycam_ignore", "anycam_ai", "anycam_motion", "anycam_ai_setup",
                                              "anycam_tracker"))
    box = SCRATCH / "ignore"
    box.mkdir()
    keep = {k: getattr(cd, k) for k in ("DATA_DIR", "MOTION_FILE", "MEDIA_DIR")}
    cams, mot, events, begun = dict(cd.CAMERAS), dict(M._MOTION), [], []
    was = L.ha_event, M._motion_begin, dict(S.SETTINGS), dict(I.IGNORED)
    for k, v in (("DATA_DIR", box), ("MOTION_FILE", box / "motion.json"), ("MEDIA_DIR", box / "media")):
        setattr(cd, k, v)
        if hasattr(M, k):
            keep[f"M.{k}"] = getattr(M, k)
            setattr(M, k, v)
    flag, near, far = [0.0, .03, .03, .575], [0.0, .06, .034, .56], [.5, .3, .6, .8]
    client = None
    try:
        cd.CAMERAS.clear()
        for cid, name in (("i1", "Porch"), ("i2", "Yard"), ("i3", "Twin"), ("i4", "Twin")):
            cd.CAMERAS[cid] = {"id": cid, "ip": "10.0.0.5", "port": 554, "name": name, "status": "ready",
                               "credentials": None, "stream_url": "rtsp://127.0.0.1:1/x"}
        I.IGNORED.clear()
        app = cd.make_app()
        app.on_startup.clear()          # only the page's requests: no scans, no pipelines,
        app.on_shutdown.clear()         # and the later tests still need the thread pool
        client = TestClient(TestServer(app))
        await client.start_server()
        folder = M._cam_folder_name(cd.CAMERAS["i1"])
        buf = __import__("io").BytesIO()
        __import__("PIL.Image").Image.new("RGB", (96, 96), "red").save(buf, "JPEG")
        pic = "data:image/jpeg;base64," + __import__("base64").b64encode(buf.getvalue()).decode()

        async def call(method, body=None, **query):
            r = await client.request(method, "/api/ignored", params=query, json=body)
            return r.status, await r.json()
        got = await call("GET", path=f"{folder}/Porch-20261231-101500-person.mp4")
        check("IG10 the camera is found by its recording; nothing is ignored at first",
              got[0] == 200 and got[1]["camera"] == "i1" and got[1]["items"] == [] and got[1]["share"] == I.SHARE, str(got))
        twin = M._cam_folder_name(cd.CAMERAS["i3"])
        if twin == M._cam_folder_name(cd.CAMERAS["i4"]):
            got = await call("GET", path=f"{twin}/x.mp4")
            check("IG10 ... two cameras with one folder: it does not guess", got[1]["camera"] is None, str(got))
        got = await call("POST", {"path": f"{folder}/Porch-20261231-101500-person.mp4", "kind": "person",
                                  "box": flag, "pic": pic})
        added = got[1].get("added")
        one = I.IGNORED.get("i1", [{}])[0]
        saved = json.loads((box / "motion.json").read_text(encoding="utf-8"))["ignored"]
        check("IG11 Ignore is kept, with its picture and recording, and written at once",
              got[0] == 200 and one.get("id") == added and one["pic"] == pic and one["rec"] == "Porch-20261231-101500"
              and saved["i1"][0]["box"] == flag, str(got)[:300])
        bad = [await call("POST", b) for b in (
            {"camera": "i1", "kind": "ghost", "box": flag}, {"camera": "i1", "kind": "person", "box": [0, 0, 0, 1]},
            {"camera": "i1", "kind": "person", "box": "all"}, {"camera": "nope", "kind": "person", "box": flag}, [1])]
        check("IG12 nonsense is refused", [b[0] for b in bad] == [400, 400, 400, 404, 400] and len(I.IGNORED["i1"]) == 1, str(bad))
        check("IG12 ... and a picture that is none is left out",
              I.clean_ignored({"kind": "person", "box": flag, "pic": "data:image/jpeg;base64,PHNjcmlwdD4="})["pic"] is None)

        find = lambda kind, b: [kind, .9, *b]
        kept = I.left("i1", [find("person", near), find("person", far), find("vehicle", flag)])
        check("IG13 only that type, at about that size, in that spot, on that camera",
              kept == [find("person", far), find("vehicle", flag)] and I.left("i2", [find("person", flag)])
              and I.left("i1", [find("person", [0.0, .03, .3, .575])]))

        # the AI's three ways in
        L.ha_event = lambda cid, kind, data: events.append((cid, kind))
        M._motion_begin = lambda cid, by_ai=False: begun.append(cid) or M._MOTION[cid].update(recording=True)
        S.SETTINGS.update(objects=["person", "animal", "vehicle"])
        wave = lambda n, b: [b[0], b[1] + n % 2 * .03, b[2], b[3] - n % 2 * .02]

        def live(cid, b):
            M._MOTION[cid] = {**M._motion_state(cid), "enabled": True, "recording": False}
            L._CAMS.pop(cid, None)
            now, before = time.monotonic(), len(events)
            for n in range(12):
                L._cam(cid)["ring"].append((now - 1.2 + n * .1, bytes(L.FRAME_BYTES), n))
            ready, L.ai_ready = L.ai_ready, lambda: True
            try:
                L.ai_motion(cid, M._MOTION[cid], now)
            finally:
                L.ai_ready = ready
            a = L._cam(cid)["awake"]
            for n in range(8):
                L.judged(cid, a, now + n * .15, [["person", .9, *wave(n, b)]], L.WHOLE)
            told = [e for e in events[before:] if e[1] == "object_detected"]
            L._sleep(cid, "test")
            return len(told)
        check("IG14 live: the flag makes no detection on that camera, and does on another",
              live("i1", flag) == 0 and live("i2", flag) == 1, str(events))
        walk = [.4, .3, .5, .8]
        check("IG14 ... a person elsewhere on that camera still counts", live("i1", walk) == 1, str(events))
        # 5.0.0-rc19: what Enhanced View is told
        was_boxes = S.SETTINGS["boxes"], S.SETTINGS["enabled"]
        S.SETTINGS.update(boxes=True, enabled=True)
        on_was, S.on = S.on, lambda: True

        async def boxes(cid, items):
            """The live boxes of a person at the flag and one walking, with these things ignored since."""
            kept_items = I.IGNORED.pop(cid, None)
            ready, L.ai_ready = L.ai_ready, lambda: True
            M._MOTION[cid] = {**M._motion_state(cid), "enabled": True, "recording": False}
            L._CAMS.pop(cid, None)
            now = time.monotonic() - 1.2
            for n in range(12):
                L._cam(cid)["ring"].append((now - 1.2 + n * .1, bytes(L.FRAME_BYTES), n))
            try:
                L.ai_motion(cid, M._MOTION[cid], now)
            finally:
                L.ai_ready = ready
            for n in range(8):
                L.judged(cid, L._cam(cid)["awake"], now + n * .15,
                         [["person", .9, *wave(n, flag)], ["person", .9, *wave(n, walk)]], L.WHOLE)
            if items:
                I.IGNORED[cid] = items
            try:
                return await (await client.get(f"/api/cameras/{cid}/ai")).json()
            finally:
                L._sleep(cid, "test")
                I.IGNORED.pop(cid, None)
                if kept_items:
                    I.IGNORED[cid] = kept_items
        every, some = await boxes("i1", None), await boxes("i1", [I.clean_ignored({"kind": "person", "box": flag})])
        check("IG21 Enhanced View: a box goes at once when it is ignored, the other stays",
              len(every["boxes"]) == 2 and every["ignore"] is True and [b["box"][0] for b in some["boxes"]] == [.4], str((every, some)))
        rest = sys.modules["anycam_zones"].RESTING
        rest.add("i1")
        try:
            check("IG21 ... a camera that turns says Ignore is not used", (await boxes("i1", None))["ignore"] is False)
        finally:
            rest.discard("i1")
            S.on = on_was
            S.SETTINGS.update(boxes=was_boxes[0], enabled=was_boxes[1])
        live_one = await call("POST", {"camera": "i2", "kind": "person", "box": far, "pic": pic})
        check("IG22 ignored from the live view: by the camera, without a recording", live_one[0] == 200
              and live_one[1]["items"][0]["rec"] == "" and live_one[1]["items"][0]["pic"] == pic
              and live_one[1]["items"][0]["at"] > 0, str(live_one)[:200])
        await call("DELETE", camera="i2", id=live_one[1]["added"])
        pictures = [I.left("i1", [find("person", wave(n, flag))]) for n in range(6)]
        plain = [[find("person", wave(n, flag))] for n in range(6)]
        check("IG15 a recording looked through later: no name from it",
              L.recognized(pictures, None, ["person"], S.start_scores()) == []
              and L.recognized(plain, None, ["person"], S.start_scores()) == ["person"])
        src = Path(L.__file__).read_text(encoding="utf-8")
        check("IG15 ... every place that feeds the tracker leaves out what is ignored",
              src.count("anycam_ignore.left(") == 4)       # the fourth: the live boxes

        # a restart, a copy of the settings, and back
        I.IGNORED.clear()
        M._motion_load()
        check("IG16 it is still ignored after a restart", I.IGNORED.get("i1", [{}])[0].get("id") == added
              and I.IGNORED["i1"][0]["pic"] == pic)
        entry = M._settings_entry("i1", cd.CAMERAS["i1"])
        check("IG17 the copy of the settings has it, without the picture",
              entry["ignored"][0]["box"] == flag and "pic" not in entry["ignored"][0]
              and "ignored" not in (M._settings_entry("i2", cd.CAMERAS["i2"]) or {}))
        gone = await call("DELETE", camera="i1", id=added)
        check("IG18 Remove works at once", gone[1]["items"] == [] and I.left("i1", [find("person", flag)]))
        back = await call("POST", {"camera": "i1", "back": added})
        check("IG18 ... and Undo brings the same one back", back[0] == 200 and back[1]["items"][0]["id"] == added
              and back[1]["items"][0]["pic"] == pic, str(back)[:200])
        I.IGNORED.clear()
        await M._restore_apply("i1", entry)
        kept = [i["id"] for i in I.IGNORED["i1"]]
        await M._restore_apply("i1", {k: v for k, v in entry.items() if k != "ignored"})
        check("IG19 restoring a copy brings it back; a copy from before changes nothing",
              kept == [added] and [i["id"] for i in I.IGNORED["i1"]] == [added])
        I.IGNORED["i1"] = [I.clean_ignored({"kind": "person", "box": flag}) for _ in range(I.MOST)]
        full = await call("POST", {"camera": "i1", "kind": "person", "box": far})
        check("IG20 a full list says so", full[0] == 409 and len(I.IGNORED["i1"]) == I.MOST, str(full)[:200])
    finally:
        await cd._stop_removed("i1")                # IG19 armed it: its ffmpeg would be counted by the next tests
        if client:
            await client.close()
        L.ha_event, M._motion_begin = was[:2]
        S.SETTINGS.clear(); S.SETTINGS.update(was[2])
        I.IGNORED.clear(); I.IGNORED.update(was[3])
        for k, v in keep.items():
            setattr(M if k.startswith("M.") else cd, k.removeprefix("M."), v)
        cd.CAMERAS.clear(); cd.CAMERAS.update(cams)
        M._MOTION.clear(); M._MOTION.update(mot)


async def test_500_rc2():
    """5.0.0-rc2: the deep scan's findings (DS), each by the number it has in that report."""
    print("\n[DS] 5.0.0-rc2 the deep scan's fixes")
    H, M, F, U = (sys.modules[m] for m in ("anycam_host", "anycam_motion", "anycam_focus", "anycam_upload"))
    SC, SN, N, P = (sys.modules[m] for m in ("anycam_scan", "anycam_snap", "anycam_net", "anycam_probe"))
    box = SCRATCH / "ds"
    box.mkdir()
    media = box / "media"
    media.mkdir()
    keep = {k: getattr(cd, k) for k in ("DATA_DIR", "CAMS_FILE", "KEY_FILE", "MOTION_FILE", "BLACKLIST_FILE",
                                       "FEEDBACK_FILE", "REMOVED_FILE", "MEDIA_DIR", "_FERNET")}
    cams, mot, black = dict(cd.CAMERAS), dict(M._MOTION), set(cd.BLACKLIST)
    exec_real = asyncio.create_subprocess_exec
    for k, v in (("DATA_DIR", box), ("CAMS_FILE", box / "cameras.json"), ("KEY_FILE", box / "secret.key"),
                 ("MOTION_FILE", box / "motion.json"), ("BLACKLIST_FILE", box / "blacklist.json"),
                 ("FEEDBACK_FILE", box / "feedback.json"), ("REMOVED_FILE", box / "removed.json"),
                 ("MEDIA_DIR", media)):
        setattr(cd, k, v)

    def cam(cid, **more):
        return {"id": cid, "ip": "10.0.0.5", "port": 554, "name": cid, "status": "ready", "credentials": None,
                "stream_url": "rtsp://127.0.0.1:1/x", **more}

    def request(method, path, body=None, **match):
        req = make_mocked_request(method, path, match_info=match)
        async def read_json():
            return body
        req.json = read_json
        return req

    sleeper = [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"]
    procs = []

    async def fake_exec(*cmd, **kw):
        kw["stdin"] = asyncio.subprocess.PIPE           # it ends when its input does, or on kill
        procs.append(await exec_real(*sleeper, **kw))
        return procs[-1]
    try:
        # DS1 files that survive a power cut
        cd.CAMERAS.clear()
        cd.CAMERAS["a"] = cam("a")
        cd.save_cameras()
        cd.CAMERAS["b"] = cam("b")
        cd.save_cameras()
        whole = cd.CAMS_FILE.read_text(encoding="utf-8")
        cd.CAMS_FILE.write_text(whole[:len(whole) // 2], encoding="utf-8")
        cd.CAMERAS.clear()
        cd.load_cameras()
        check("DS1 half a cameras.json: the version before it loads, and the damaged file is kept",
              sorted(cd.CAMERAS) == ["a"] and (box / "cameras.json.damaged").exists()
              and [c["id"] for c in json.loads(cd.CAMS_FILE.read_text(encoding="utf-8"))] == ["a"], str(sorted(cd.CAMERAS)))
        real_replace = os.replace
        def cut(*a):
            raise OSError("power cut")
        os.replace = cut
        try:
            H.write_store(cd.CAMS_FILE, "[]")
        except OSError:
            pass
        finally:
            os.replace = real_replace
        check("DS1 ... a save that is cut off leaves the old file whole",
              [c["id"] for c in json.loads(cd.CAMS_FILE.read_text(encoding="utf-8"))] == ["a"])
        cd._FERNET = None
        token = cd.encrypt_creds("u", "p")
        cd.KEY_FILE.write_bytes(b"")
        cd._FERNET = None
        check("DS1 ... an empty key file is replaced from its copy: the saved logins still open",
              cd.decrypt_creds(token) == ("u", "p"))
        for f in box.glob("secret.key*"):
            f.write_bytes(b"")
        cd._FERNET = None
        fresh = cd.encrypt_creds("n", "w")
        check("DS1 ... with no usable copy a new key is made, so new logins can be saved",
              cd.decrypt_creds(fresh) == ("n", "w"))

        # DS2 a removed card
        asyncio.create_subprocess_exec = fake_exec
        cd.CAMERAS.clear()
        cd.CAMERAS["a"] = cam("a")
        await M.set_armed("a", True)
        ms = M._MOTION["a"]
        tasks = [ms["det_task"], ms["buf_task"]]
        for _ in range(100):
            await asyncio.sleep(.02)
            if len(procs) >= 2:
                break
        await cd.api_delete_camera(request("DELETE", "/api/cameras/a", camera_id="a"))
        check("DS2 removing an armed card ends its detector and buffer, and their programs",
              all(t.done() for t in tasks) and len(procs) >= 2 and all(p.returncode is not None for p in procs)
              and not M._motion_armed("a"), str([p.returncode for p in procs]))
        cd.CAMERAS["a"] = cam("a")
        ms["card_removed"] = False
        check("DS2 ... it is armed again when the card comes back", M._motion_armed("a"))
        await cd.api_not_camera(request("POST", "/x", {"reason_type": "other"}, camera_id="a"))
        check("DS2 ... \"not a camera\" disarms it", not ms["enabled"] and "a" not in cd.CAMERAS)
        cd.BLACKLIST.clear()

        # DS3, DS8 the scan
        old = {k: getattr(SC, k) for k in ("get_local_subnet", "get_default_gateway", "discover_live_hosts", "onvif_discover",
                                           "ssdp_discover", "mdns_discover", "focused_nmap_scan", "_known_camera_ips")}
        try:
            SC.get_local_subnet, SC.get_default_gateway = lambda: "172.20.0.0/24", lambda: "172.20.0.1"
            SC.onvif_discover = SC.ssdp_discover = SC.mdns_discover = lambda t: []
            SC._known_camera_ips = lambda s: set()
            live = {"172.20.0.5", "172.20.0.6", "172.30.32.1"}
            SC.discover_live_hosts = lambda s: set(live)
            asked = []
            def cancel_now(hosts):
                asked.extend(hosts)
                SC.SCAN_CANCELLED = True
                return []
            SC.focused_nmap_scan = cancel_now
            cd.CAMERAS.clear()
            cd.CAMERAS.update(open=cam("open", ip="172.20.0.5"), mine=cam("mine", ip="172.20.0.7", user_saved=True))
            await SC.run_scan()
            check("DS3 Cancel during a scan keeps the cards that were never saved, on disk too",
                  sorted(cd.CAMERAS) == ["mine", "open"]
                  and sorted(c["id"] for c in json.loads(cd.CAMS_FILE.read_text(encoding="utf-8"))) == ["mine", "open"])
            check("DS8 a home network in 172.16 to 172.31 is scanned, Home Assistant's own is not",
                  asked == ["172.20.0.5", "172.20.0.6"], str(asked))
            SC.focused_nmap_scan = lambda hosts: [{"ip": "172.20.0.9", "open_ports": []}]
            real_classify = SC.classify_device
            def fails(host):
                raise RuntimeError("test: this scan breaks")
            SC.classify_device = fails
            await SC.run_scan()
            SC.classify_device = real_classify
            check("DS3 ... a scan that ends in an error keeps them too", "open" in cd.CAMERAS)
            SC.focused_nmap_scan = lambda hosts: []
            await SC.run_scan()
            check("DS3 ... a finished scan still drops a card it did not find again", sorted(cd.CAMERAS) == ["mine"])
        finally:
            for k, v in old.items():
                setattr(SC, k, v)
        check("DS8 ... only Home Assistant's two networks count as internal",
              N.is_internal("172.30.33.4") and not N.is_internal("172.30.40.1") and not N.is_internal("nonsense"))

        # DS4, DS5 the Storage tab
        for d in ("one", "two"):
            (media / d).mkdir()
            (media / d / "x.mp4").write_text(d, encoding="utf-8")
        outside = box / "outside.mp4"
        outside.write_text("o", encoding="utf-8")
        async def move(src, dst):
            return (await cd.api_storage_move(request("POST", "/m", {"src_path": src, "dst_folder": dst}))).status
        async def rename(src, name):
            return (await cd.api_storage_rename(request("POST", "/r", {"old_path": src, "new_name": name}))).status
        taken = await move("one/x.mp4", "two")
        check("DS4 a move never overwrites a recording of the same name",
              taken == 409 and (media / "two" / "x.mp4").read_text(encoding="utf-8") == "two" and (media / "one" / "x.mp4").exists())
        bad = [await move("../outside.mp4", "one"), await move("one/x.mp4", "../.."),
               await rename("../outside.mp4", "z.mp4"), await rename(".", "z")]
        check("DS4 ... a path outside the recordings folder is refused, and so is that folder itself",
              bad == [403] * 4 and outside.exists() and media.exists(), str(bad))
        check("DS4 ... a normal move and rename still work",
              (await rename("one/x.mp4", "y.mp4"), await move("one/y.mp4", "two")) == (200, 200)
              and (media / "two" / "y.mp4").exists())
        # LA27 5.0.0-rc10: the box file goes along, and an alert's link finds the recording
        BX = sys.modules["anycam_boxes"]
        name = "Porch-20261230-101500"
        (media / "one" / f"{name}-part01.mp4").write_text("1", encoding="utf-8")
        (media / "one" / f"{name}-part02-person.mp4").write_text("2", encoding="utf-8")
        BX.write(media / "one" / f"{name}-part02-person.mp4", [])

        async def get(handler, **query):
            class Ask:
                rel_url = type("U", (), {"query": query})()
            r = await handler(Ask())
            return r.status, json.loads(r.body)
        find = lambda n: get(cd.api_storage_find, rec=n)
        got = await find(name)
        M_ = sys.modules["anycam_motion"]
        M_._MOTION["la27"] = {"recording": True, "clip_base": "Porch-20261230-111500"}
        try:
            states = [(await find(n))[1].get("state") for n in ("Porch-20261230-111500", "Porch-20261230-121500")]
        finally:
            M_._MOTION.pop("la27")
        check("LA27 an alert's link: the part with the label, still recording, or gone",
              got == (200, {"state": "ready", "path": f"one/{name}-part02-person.mp4"})
              and states == ["recording", "gone"] and (await find("../x"))[0] == 400, str((got, states)))
        old = f"one/{name}-part02-person.mp4"
        has = await get(cd.api_storage_boxes, path=old)
        ok = (await rename(old, "k.mp4"), await move("one/k.mp4", "two"))
        there = (media / "two" / "k.boxes.json").exists() and not list((media / "one").glob("*.boxes.json"))
        gone = (await cd.api_storage_delete(request("DELETE", "/d", {"path": "two/k.mp4"}))).status
        check("LA27 rename, move and delete take the box file along",
              has == (200, {"anycam_boxes": 1, "objects": []}) and ok == (200, 200) and there and gone == 200
              and not (media / "two" / "k.boxes.json").exists())
        check("LA27 ... no box file, and a path outside the recordings",
              (await get(cd.api_storage_boxes, path="two/y.mp4"))[0] == 404
              and (await get(cd.api_storage_boxes, path="../outside.mp4"))[0] == 403)
        (media / "one" / f"{name}-part01.mp4").unlink()
        import threading
        ran_in, real_json = [], cd._storage_json
        cd._storage_json = lambda status: (ran_in.append(threading.current_thread()), real_json(status))[1]
        try:
            listing = json.loads((await cd.api_storage_list(None)).body)
        finally:
            cd._storage_json = real_json
        check("DS5 the Storage list is made beside the main loop",
              ran_in[0] is not threading.main_thread() and listing["folders"][1]["count"] == 2 and "disk" in listing)

        # DS7 the DVR channel in the address
        sent, real_probe = [], P.probe_rtsp_socket
        P.probe_rtsp_socket = lambda h, port, path, *a, **k: sent.append(path) or True
        P.probe_rtsp("rtsp://u:p@10.0.0.5:554/cam/realmonitor?channel=3&subtype=1")
        P.probe_rtsp("rtsp://10.0.0.5/live")
        P.probe_rtsp_socket = real_probe
        check("DS7 the stream check asks for the DVR's channel",
              sent == ["/cam/realmonitor?channel=3&subtype=1", "/live"], str(sent))

        # DS9 ffmpeg's messages
        class Err:
            def __init__(self, n):
                self.n = n
            async def readline(self):
                self.n -= 1
                return b"some warning of a stream that runs for days\n" if self.n >= 0 else b""
        class Proc:
            stderr = Err(50000)
        cap = LogCapture()
        logging.getLogger("anycam").addHandler(cap)
        import tracemalloc
        tracemalloc.start()
        await SN._drain_stderr(Proc(), "DET:x")
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        logging.getLogger("anycam").removeHandler(cap)
        check("DS9 50,000 messages of one ffmpeg stay out of memory, and the log line counts them",
              peak < 200_000 and any("ffmpeg stderr" in x and "more)" in x for x in cap.lines), f"{peak} {cap.lines[-1:]}")

        # DS11 Enhanced View's lock
        cd.CAMERAS.clear()
        cd.CAMERAS.update(a=cam("a"), b=cam("b"))
        async def focus(cid, q=""):
            await cd.handle_focus_set(make_mocked_request("POST", f"/snap/focus/{cid}{q}", match_info={"camera_id": cid}))
        await focus("a")
        F._FOCUS_SEEN["t"] -= 15
        await focus("a", "?keep=1")
        F._FOCUS_SEEN["t"] -= 15
        held = F.focused_camera()
        await focus("b", "?keep=1")
        other = F.focused_camera()
        F._FOCUS_SEEN["t"] -= 10
        check("DS11 Enhanced View lasts while its page says so; a closed browser lets go after 20 s",
              held == "a" and other == "a" and F.focused_camera() is None and F._FOCUS_ENGINE is None, f"{held} {other}")

        # DS12 disarmed while a recording starts
        procs.clear()
        gate = asyncio.Event()
        async def slow_exec(*cmd, **kw):
            await gate.wait()
            return await fake_exec(*cmd, **kw)
        asyncio.create_subprocess_exec = slow_exec
        for with_buffer in (True, False):
            gate.clear()
            M._MOTION.clear()
            ms = M._motion_state("a")
            ms["enabled"] = True
            if with_buffer:
                ms["tsbuf"], ms["buffer_live"] = M._TsBuffer(), True
            starting = asyncio.create_task(M._start_recording("a", cd.CAMERAS["a"], "rtsp://127.0.0.1:1/x"))
            await asyncio.sleep(.2)
            await M.set_armed("a", False)
            gate.set()
            await starting
        check("DS12 disarming while a recording starts leaves no ffmpeg behind",
              len(procs) == 2 and all(p.returncode is not None for p in procs)
              and not ms["recording"] and not ms.get("rec") and not ms.get("proc"), str([p.returncode for p in procs]))
        asyncio.create_subprocess_exec = exec_real

        # DS10, DS13 still pictures over HTTP
        from aiohttp.test_utils import TestServer
        hits = []
        async def picture(req):
            hits.append(req.headers.get("Authorization", ""))
            return web.Response(body=b"\xff\xd8" + b"0" * 5000, content_type="image/jpeg")
        async def nothing(req):
            return web.Response(status=500)
        app = web.Application()
        app.router.add_get("/s.jpg", picture)
        app.router.add_get("/dead.jpg", nothing)
        server = TestServer(app)
        await server.start_server()
        try:
            c = cam("a", http_snap_url=f"http://127.0.0.1:{server.port}/s.jpg", credentials=cd.encrypt_creds("u", "p"))
            cd._SNAP.pop("a", None)
            cd._snap_last_access["a"] = time.monotonic()
            t = asyncio.create_task(SN.http_snap_loop("a", c))
            await asyncio.sleep(2.5)
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
            shown = cd._SNAP["a"]["frame_count"]
            check("DS13 a camera with a login is asked once for each picture (and once at the start)",
                  shown >= 2 and len(hits) == shown + 1, f"{shown} pictures, {len(hits)} requests")
            c = cam("b", http_snap_url=f"http://127.0.0.1:{server.port}/dead.jpg")
            cd._SNAP.pop("b", None)
            cd._snap_last_access["b"] = time.monotonic() - 3600
            await asyncio.wait_for(SN.http_snap_loop("b", c), 5)
            check("DS10 a camera that never gave a picture is left alone when nobody watches", True)
        except asyncio.TimeoutError:
            check("DS10 a camera that never gave a picture is left alone when nobody watches", False)
        finally:
            await server.close()

        # DS14 the SFTP server's key before the password
        try:
            import asyncssh
        except ImportError:
            print("  SKIP  DS14 asyncssh is not installed here")
        else:
            told = []
            class Server(asyncssh.SSHServer):
                def begin_auth(self, user):
                    return True
                def password_auth_supported(self):
                    return True
                def validate_password(self, user, password):
                    told.append(password)
                    return True
            ssh = await asyncssh.create_server(Server, "127.0.0.1", 0, sftp_factory=True,
                                               server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")])
            port = ssh.sockets[0].getsockname()[1]
            target = {"host": "127.0.0.1", "port": port}
            clip = media / "two" / "y.mp4"
            hosts = U._STATE["host_keys"]
            try:
                remote = (box / "up" / "y.mp4").as_posix()
                await U._sftp_put(target, "u", "pw", clip, remote)
                first = (told[:], hosts.get(f"127.0.0.1:{port}", ""), (box / "up" / "y.mp4").exists())
                await U._sftp_put(target, "u", "pw", clip, remote)
                told.clear()
                hosts[f"127.0.0.1:{port}"] = "SHA256:another"
                try:
                    await U._sftp_put(target, "u", "pw", clip, remote)
                    why = "uploaded"
                except RuntimeError as ex:
                    why = str(ex)
                check("DS14 the first upload saves the server's key and works",
                      first[0] == ["pw"] and first[1].startswith("SHA256:") and first[2], str(first))
                check("DS14 ... a server with another key is refused before it gets the password",
                      told == [] and "key changed" in why, f"{told} {why}")
            finally:
                hosts.pop(f"127.0.0.1:{port}", None)
                ssh.close()
    finally:
        asyncio.create_subprocess_exec = exec_real
        for p in procs:
            if p.returncode is None:
                p.kill()
        for k, v in keep.items():
            setattr(cd, k, v)
        cd._FOCUSED_CAMERA = cd._FOCUS_ENGINE = None
        for store, was in ((cd.CAMERAS, cams), (M._MOTION, mot)):
            store.clear()
            store.update(was)
        cd.BLACKLIST.clear()
        cd.BLACKLIST.update(black)


# ── 5.0.0-rc14: recordings are not lost to a slow or failing recorder ───────
REC_CHILD = r"""
import re, sys, time
mode, out, args = sys.argv[1], sys.argv[2], sys.argv[3:]
n = int(args[args.index("-segment_start_number") + 1])
if mode == "silent" and "0:v:0" not in args:
    sys.stdin.buffer.read(1000)
    sys.exit("[mpegts @ 0x1] Could not find codec parameters for stream 1 (Audio: aac, 0 channels)")
if mode == "dies":
    sys.exit("no space")
if mode.startswith("wait"):
    time.sleep(float(mode[4:]))
data = sys.stdin.buffer.read()
box = lambda kind, body: (len(body) + 8).to_bytes(4, "big") + kind + body
open(args[-1].replace("%02d", f"{n:02d}"), "wb").write(box(b"ftyp", b"isom") + box(b"moov", b"") + box(b"mdat", data))
"""


async def test_rec_feed():
    print("\n[RL] 5.0.0-rc14 a slow or failing recorder does not cost the recording")
    import tempfile
    M = sys.modules["anycam_motion"]
    box = Path(tempfile.mkdtemp(prefix="anycam-rec-"))
    child = box / "recorder.py"
    child.write_text(REC_CHILD, encoding="utf-8")
    names = ("REC_WAIT_MAX", "REC_FINISH_S", "REC_END_S", "REC_STUCK_S", "REC_RETRY_S", "REC_FAILED_S", "MOTION_KEEPER_S",
             "disk_recording_allowed", "_ensure_cam_dir", "ai_recording_saved")
    old = {k: getattr(M, k) for k in names}
    exec_real, modes, procs, saved, folder = asyncio.create_subprocess_exec, [], [], [], [box]
    cam = {"id": "rl", "name": "Porch", "ip": "10.0.0.9", "stream_codec": "h264"}

    async def fake_exec(*cmd, **kw):
        mode = modes.pop(0) if len(modes) > 1 else modes[0]
        p = await exec_real(sys.executable, str(child), mode, "-", *cmd[1:], **kw)
        procs.append((p, cmd))
        return p

    async def allowed(path):
        return True

    async def cam_dir(camera, base=None):
        return folder[0]

    class Feeder:
        """A stream: 100 packets every 20 ms, a keyframe every 0.2 s, each packet with its number."""
        def __init__(self, ms):
            self.ms, self.n, self.late, self.most = ms, 0, 0.0, 0
            self.buf = ms["tsbuf"] = M._TsBuffer()
            ms["buffer_live"] = True
            self.task = None

        def step(self, now):
            data = b""
            for k in range(100):
                key = self.n % 1000 == 0
                data += (ts_pkt(0) + ts_pkt(M.TS_PMT_PID) if key else b"") + ts_pkt(M.TS_VIDEO_PID, key=key, tag=self.n)
                self.n += 1
            pkts = self.buf.feed(data, now)
            if self.ms.get("rec") is not None:
                M._motion_write("rl", self.ms, self.ms["rec"], pkts)
                self.most = max(self.most, self.ms["rec"].size + self.ms["rec"].after_size)

        async def run(self):
            while True:
                t = time.monotonic()
                self.step(t)
                await asyncio.sleep(0.02)
                self.late = max(self.late, time.monotonic() - t - 0.02)

    def tags(path):
        body = path.read_bytes()[28:]
        pk = [body[i:i + 188] for i in range(0, len(body), 188)]
        return [ts_tag(p) for p in pk if ((p[1] & 0x1F) << 8 | p[2]) == M.TS_VIDEO_PID], pk

    def whole(numbers):
        return bool(numbers) and numbers == list(range(numbers[0], numbers[0] + len(numbers)))

    async def begin(name, *how):
        folder[0] = box / name
        folder[0].mkdir()
        modes[:] = how
        procs.clear(); saved.clear(); CAP.lines.clear()
        M._MOTION.clear()
        ms = M._motion_state("rl")
        ms["enabled"], ms["last_motion"] = True, time.monotonic()
        feed = Feeder(ms)
        now = time.monotonic()
        for k in range(20):                     # 0.4 s already in the buffer
            feed.step(now - 0.4 + k * 0.02)
        feed.task = asyncio.create_task(feed.run())
        await M._start_recording("rl", cam, "rtsp://10.0.0.9/x")
        return ms, feed

    async def until(what, seconds=8.0):
        end = time.monotonic() + seconds
        while not what() and time.monotonic() < end:
            await asyncio.sleep(0.02)
        return what()

    async def stop(ms, feed):
        ms["last_motion"] = 0.0
        await M._stop_recording("rl")
        feed.task.cancel()
        return sorted(p for p in folder[0].iterdir())

    try:
        cd.CAMERAS["rl"] = cam
        M.disk_recording_allowed, M._ensure_cam_dir = allowed, cam_dir
        M.ai_recording_saved = lambda cid, parts: saved.append([p.name for p in parts])
        M.REC_RETRY_S = (0, 0)
        asyncio.create_subprocess_exec = fake_exec

        # RL1 two finishers
        for count in (1, 2):
            folder[0] = box / f"two{count}"
            folder[0].mkdir()
            M._MOTION.clear(); saved.clear(); CAP.lines.clear()
            ms = M._motion_state("rl")
            class Done:
                returncode = 0
            for n in range(1, count + 1):
                (folder[0] / f"Porch-1-part0{n}.mp4").write_bytes(b"\0\0\0\x08moov")
            ms.update(recording=True, stopping=True, proc=Done(), clip_base="Porch-1",
                      clip_path=folder[0] / "Porch-1-part01.mp4")
            M.MOTION_KEEPER_S = 0.02
            keeper = asyncio.create_task(M._motion_keeper())
            await asyncio.sleep(0.2)
            during = list(saved)
            ms["stopping"] = False
            await until(lambda: not ms["recording"])
            await asyncio.sleep(0.1)
            keeper.cancel()
            check(f"RL1 a recording that is being stopped is finished once ({count} file(s)), without a false warning",
                  during == [] and len(saved) == 1 and len(saved[0]) == count
                  and not any("no file was written" in l for l in CAP.lines), f"{during} {saved}")

        # RL2 slow, but it comes back: everything arrives, nothing else waits for it
        ms, feed = await begin("slow", "wait1.5")
        await asyncio.sleep(1.0)
        waited = ms["rec"].size
        sent = feed.n                   # not a fixed number: Windows' clock makes the stream slower
        files = await stop(ms, feed)
        got = tags(files[0])[0] if files else []
        check("RL2 a recorder that takes nothing at first gets it all later, in order",
              len(files) == 1 and "-part" not in files[0].name and whole(got) and got[0] == 0
              and len(got) >= sent > 4000 and waited > 500_000, f"{files} {len(got)} {sent} {waited}")
        check("RL2 ... the stream goes on being read meanwhile", feed.late < 0.4, f"{feed.late:.2f} s")

        # RL3 a sound track without sound
        ms, feed = await begin("silent", "silent")
        await until(lambda: len(procs) == 2)
        await asyncio.sleep(0.3)
        rec = ms["recording"]
        files = await stop(ms, feed)
        got, pk = tags(files[0]) if files else ([], [])
        check("RL3 sound that cannot be read: the recording is made without it, from its beginning",
              rec and len(procs) == 2 and "0:v:0" not in procs[0][1] and "0:v:0" in procs[1][1]
              and len(files) == 1 and "-part" not in files[0].name and got[:1] == [0] and whole(got)
              and any("goes on without sound" in l for l in CAP.lines), f"{len(procs)} {files} {got[:2]}")

        # RL4 no recorder works: said each time, with the name, and the card stops saying REC
        lost = []
        for name in ("dies1", "dies2"):
            ms, feed = await begin(name, "dies")
            await until(lambda: not ms["recording"])
            feed.task.cancel()
            lost += [l for l in CAP.lines if "is lost: no file was written" in l and ms["clip_base"] in l]
            check(f"RL4 three recorders fail: REC goes off, nothing is left over ({name})",
                  not ms["recording"] and ms["rec"] is None and ms["proc"] is None and len(procs) == 3
                  and saved == [[]], f"{len(procs)} {saved}")
        check("RL4 ... the log names each lost recording, a repeat too", len(lost) == 2, str(lost))
        flt = cd._RepeatFilter()
        def rec_line(**extra):
            r = logging.LogRecord("anycam", logging.WARNING, "f", 1, "the recording Porch-20261230-101010 is lost", None, None)
            vars(r).update(extra)
            return r
        check("RL4 ... which the log's repeat filter lets through",
              flt.filter(rec_line()) and not flt.filter(rec_line()) and flt.filter(rec_line(every=True)))

        # RL4b one that worked for a while is not one of the three
        M.REC_FAILED_S = 0.5
        ms, feed = await begin("worked", "wait60", "dies")
        await until(lambda: procs and ms["proc"])
        await asyncio.sleep(0.8)
        procs[0][0].kill()
        await until(lambda: not ms["recording"])
        feed.task.cancel()
        M.REC_FAILED_S = old["REC_FAILED_S"]
        check("RL4 a recorder that worked for a while and then ends is not one of the three failures",
              len(procs) == 4 and not ms["recording"], str(len(procs)))

        # RL5 stuck for good: the limit holds, another recorder goes on
        M.REC_WAIT_MAX, M.REC_STUCK_S, M.REC_FINISH_S, M.REC_END_S = 1_500_000, 0.8, 2.0, 0.5
        ms, feed = await begin("stuck", "wait60", "wait0")
        await until(lambda: len(procs) == 2)
        await asyncio.sleep(0.6)
        files = await stop(ms, feed)
        got, pk = tags(files[0]) if files else ([], [])
        check("RL5 a stuck recorder is replaced; what waited goes to the next one, gaps end at a keyframe",
              len(procs) == 2 and len(files) == 1 and "-part" not in files[0].name and len(got) > 4000
              and got[0] % 1000 == 0
              and all(b % 1000 == 0 for a, b in zip(got, got[1:]) if b != a + 1) and procs[0][0].returncode is not None, f"{len(procs)} {files} {len(got)} {[(a, b) for a, b in zip(got, got[1:]) if b != a + 1][:5]}")
        check("RL5 ... its file begins with PAT, PMT and a keyframe",
              len(pk) > 3 and (pk[0][1] & 0x1F, pk[0][2]) == (0, 0) and bool(pk[2][5] & 0x40))
        check("RL5 ... no more than the limit ever waits", 1_300_000 < feed.most <= M.REC_WAIT_MAX, str(feed.most))
        check("RL5 ... and its file number was not the first one's",
              procs[1][1][procs[1][1].index("-segment_start_number") + 1] == "3")

        # RL6 movement again while the recorder still catches up
        M.REC_WAIT_MAX, M.REC_STUCK_S, M.REC_FINISH_S, M.REC_END_S = 64 << 20, 30, 20, 5
        ms, feed = await begin("again", "wait1.5")
        await asyncio.sleep(0.3)
        ms["last_motion"] = 0.0
        ending = asyncio.create_task(M._stop_recording("rl"))
        await asyncio.sleep(0.3)
        ms["last_motion"] = time.monotonic()
        await ending
        still = ms["recording"] and not ms["stopping"]
        await asyncio.sleep(0.3)
        files = await stop(ms, feed)
        got = tags(files[0])[0] if files else []
        check("RL6 movement again before the recorder has everything: the same recording goes on, without a gap",
              still and len(procs) == 1 and len(files) == 1 and whole(got) and len(got) > 5000, f"{still} {files} {len(got)}")

        # RL7 too far behind at the end
        M.REC_FINISH_S, M.REC_END_S = 3.0, 2.0
        ms, feed = await begin("late", "wait60", "wait0")
        await asyncio.sleep(0.3)
        ms["last_motion"], t = 0.0, time.monotonic()
        ending = asyncio.create_task(M._stop_recording("rl"))
        await asyncio.sleep(1.9)
        ms["last_motion"] = time.monotonic()
        await ending
        took = time.monotonic() - t
        check("RL7 a recorder that never catches up is ended in time, and REC goes off",
              took < 6 and not ms["recording"] and ms["rec"] is None and procs[0][0].returncode is not None
              and any("still behind" in l for l in CAP.lines), f"{took:.1f}")
        await M._start_recording("rl", cam, "rtsp://10.0.0.9/x")
        began = ms["rec"].began
        await until(lambda: ms["proc"])
        await asyncio.sleep(0.3)
        files = await stop(ms, feed)
        got = tags(files[0])[0] if files else []
        check("RL7 ... it moved meanwhile: the next recording begins where the last one ended",
              began <= t + 0.05 and whole(got), f"{began - t:.2f}")

        # RL8 AnyCam stops
        M.REC_FINISH_S, M.REC_END_S = 20, 5
        ms, feed = await begin("off", "wait0")
        await until(lambda: procs and ms["proc"])
        await asyncio.sleep(0.4)
        M.motion_recorders_off()
        await asyncio.wait_for(procs[0][0].wait(), 8)
        await asyncio.sleep(0.3)
        feed.task.cancel()
        files = list(folder[0].iterdir())
        check("RL8 AnyCam stops: the recorder writes its file, and no other one starts",
              len(procs) == 1 and len(files) == 1 and M._mp4_complete(files[0]), f"{len(procs)} {files}")

        # RL10 disarmed while the recorder is slow: the button does not wait for it
        M.STOP_WAIT_S, save, M._motion_save = 0.3, M._motion_save, lambda: None
        try:
            ms, feed = await begin("disarm", "wait1.5")
            await asyncio.sleep(0.3)
            t = time.monotonic()
            await M.set_armed("rl", False)
            took = time.monotonic() - t
            await until(lambda: not ms["recording"])
        finally:
            M.STOP_WAIT_S, M._motion_save = 15, save
            feed.task.cancel()
        files = sorted(folder[0].iterdir())
        check("RL10 disarming answers although the recorder is slow, and the recording is kept",
              took < 1.0 and len(files) == 1 and whole(tags(files[0])[0]), f"{took:.1f} s {files}")

        # RL9 a file without its index
        half = box / "half.mp4"
        half.write_bytes(b"\0\0\0\x10ftypisom\0\0\0\0" + b"\0\0\0\0mdat" + b"x" * 50)
        empty = box / "empty.mp4"
        empty.write_bytes(b"")
        good = box / "good.mp4"
        good.write_bytes(b"\0\0\0\x01mdat" + (24).to_bytes(8, "big") + b"x" * 8 + b"\0\0\0\x08moov")
        check("RL9 a file that cannot play is told from a good one",
              not M._mp4_complete(half) and not M._mp4_complete(empty) and M._mp4_complete(good))
    finally:
        asyncio.create_subprocess_exec = exec_real
        for k, v in old.items():
            setattr(M, k, v)
        for p, _cmd in procs:
            if p.returncode is None:
                p.kill()
        cd.CAMERAS.pop("rl", None)
        M._MOTION.clear()


async def test_link():
    from aiohttp.test_utils import TestServer, TestClient
    print("\n[LK] 5.0.0-rc16 C53: the connection light and the strip")
    L, F, G, M = (sys.modules[n] for n in ("anycam_link", "anycam_feed", "anycam_go2rtc", "anycam_motion"))
    saved = dict(cd.CAMERAS), dict(G._PRELOADS), dict(M._MOTION), L._connect
    ip, t = "10.0.0.7", 5000.0

    def pings(times, start=t):
        """One ping every 2 s; each time in ms, or None for no answer."""
        L._HOSTS.clear(); L._SENT.clear()
        for i, ms in enumerate(times):
            at = start + 2 * i
            n = L.ping_sent(ip, at)
            if ms is not None:
                L.ping_answered(ip, n, at + ms / 1000)
        return L.link(ip, start + 2 * len(times) + .5)
    try:
        q = L.echo_request(77, 5)
        reply = bytes([0x45]) + bytes(19) + b"\0" + q[1:]
        check("LK1 the ping is a valid echo request, and only its answer is read",
              L._checksum(q) == 0 and L.echo_reply(reply) == (77, 5)
              and L.echo_reply(bytes([0x45]) + bytes(19) + q) is None and L.echo_reply(b"x") is None)
        got = pings([3, 3, 3, 5, 3])
        check("LK2 AnyCam to the camera: the typical time of the last 10 s, nothing lost",
              got["ms"] == 3 and got["lost"] == got["silent"] == 0, str(got))
        check("LK2 ... one slow answer does not change it", pings([3, 400, 3, 3, 3])["ms"] == 3)
        got = pings([3, 3, None, 3, 3])
        check("LK3 a lost answer is counted", got["lost"] == 1 and got["silent"] == 0, str(got))
        check("LK3 ... for 10 s", pings([3, None, 3, 3, 3, 3, 3, 3])["lost"] == 0)
        check("LK3 ... one that took over 2 s counts as lost too", pings([3, 2500, 3, 3, 3])["lost"] == 1)
        check("LK4 no answer for 5 s: silent", pings([3, 3, None, None, None])["silent"] == 8, str(pings([3, 3, None, None, None])))
        check("LK4 ... nothing measured yet: empty", L.link("10.9.9.9") == {})

        # the page's part: every number comes straight back
        app = web.Application(); L.add_link_routes(app)
        async with TestClient(TestServer(app)) as c:
            ws = await c.ws_connect("/api/link")
            await ws.send_str("17")
            back = await ws.receive_str(timeout=3)
            await ws.send_str("x" * 40)
            end = await ws.receive(timeout=3)
            check("LK11 a number comes straight back; anything longer ends it", back == "17" and end.type.name in ("CLOSE", "CLOSED"),
                  f"{back} {end}")

        # a camera that never answers a ping
        cd.CAMERAS.clear()
        cd.CAMERAS["l1"] = {"id": "l1", "name": "Porch", "ip": ip, "status": "ready", "stream_url": f"rtsp://{ip}:8554/a"}
        cd.CAMERAS["l2"] = {"id": "l2", "name": "Yard", "ip": ip, "status": "ready"}
        cd.CAMERAS["l3"] = {"id": "l3", "name": "New", "ip": "10.0.0.8", "status": "needs_credentials"}
        check("LK5 one ping for the cameras of one address, none before a camera is set up",
              list(L.addresses()) == [ip] and L._port(cd.CAMERAS["l1"]) == 8554)

        class Sock:
            sent = []
            def sendto(self, data, addr): self.sent.append(addr)
        tries = []
        async def connect(host, camera): tries.append(host); L._HOSTS[host]["tries"].append(20.0)
        L._connect = connect
        L._HOSTS.clear(); L._SENT.clear()
        for i in range(31):
            L._pass(Sock(), t + 2 * i)
            for e in L._HOSTS[ip]["pings"]: e[0] = min(e[0], t + 2 * i)
            L._HOSTS[ip]["since"] = t
            L._HOSTS[ip]["sent"] = min(L._HOSTS[ip]["sent"], t + 2 * i)
            await asyncio.sleep(0)
        got = L.link(ip, t + 61)
        check("LK5 ... no answer to pings for 10 s: a timed connection every 30 s, pings as rarely",
              len(tries) == 2 and len(Sock.sent) <= 8 and got["ms"] == 20 and not got["silent"],
              f"{tries} {len(Sock.sent)} {got}")
        L._HOSTS[ip]["tries"].append(None)
        check("LK5 ... and silent when that gets no answer", L.link(ip, t + 62)["silent"] >= 5)

        # real sound against a silent track, as ffmpeg writes them (sizes measured 2026-12-30)
        def aac(size):
            pes = b"\0\0\1\xc0\0\0\x80\x80\x05" + bytes(5)
            adts = bytes([0xFF, 0xF1, 0x6C, 0x40 | size >> 11, size >> 3 & 0xFF, (size & 7) << 5 | 0x1F, 0xFC])
            pid = M.TS_VIDEO_PID + 1
            return (bytes([0x47, 0x40 | pid >> 8, pid & 0xFF, 0x10]) + pes + adts).ljust(188, b"\xff")

        def sounds(sizes):
            buf = M._TsBuffer()
            for i, size in enumerate(sizes): buf.feed(aac(size), i)
            return buf.sounds >= M.SOUND_FRAMES
        check("LK10 a silent track is not real sound, now and then a larger frame included; quiet sound is",
              not sounds([28] + [11] * 40) and not sounds(([11] * 9 + [28]) * 5) and not sounds([400] * 3 + [11] * 9)
              and sounds([571] + [410] * 9), str(sounds([571] + [410] * 9)))

        # the recording stream, and the strip
        F._FEED.clear(); G._PRELOADS.clear(); M._MOTION.clear()
        G._PRELOADS["s1"] = "l1"
        L._HOSTS.clear()                            # the connection is not what is tested here
        ms = M._motion_state("l1"); ms.update(enabled=True, buf_task=object(), buffer_live=True)
        n = [0]
        def step(at, video=True):
            n[0] += 1000 * video
            F.feed_step({"s1": {"producers": [{"id": "p", "bytes_recv": n[0]}]}}, at)
            return (F.feed_strip("l1", at) or {}).get("text", "")
        noon = time.mktime((2026, 12, 30, 15, 21, 0, 0, 0, -1))
        check("LK6 everything runs: no strip", [step(noon + i) for i in range(5)] == [""] * 5)
        ms["buffer_live"] = False
        seen = [step(noon + 5 + i) for i in range(70)]
        check("LK6 the recording stream stops: the strip after a minute, with the time",
              seen[58] == "" and seen[61] == "Full-quality stream stuck since 3:21 PM", f"{seen[58]} {seen[61]}")
        check("LK6 ... it says what that affects",
              "seconds before the movement" in F.feed_strip("l1", noon + 74)["why"])
        ms["buffer_live"] = True
        check("LK6 ... and goes by itself", step(noon + 75) == "")
        ms["sound"] = "off"
        check("LK7 the sound is missing on a camera that never had real sound: no strip", step(noon + 76) == "")
        M.REAL_SOUND.add("l1")
        check("LK7 ... on one that had: the strip has its own text",
              step(noon + 76) == "No sound from the camera since 3:22 PM", step(noon + 76))
        ms["sound"] = None
        check("LK7 ... and goes when it is back", step(noon + 77) == "")
        seen = [step(noon + 78 + i, video=False) for i in range(65)]
        check("LK8 no video at all: the strip after a minute", seen[-1] == "No video since 3:22 PM", seen[-1])
        check("LK8 ... the feed lost alert's clock starts at the last video, as before",
              F._FEED["l1"]["down_since"] == noon + 77)

        # a camera that is off since before AnyCam started: go2rtc never gets a stream of it
        def off(seconds=70, silent=True, **camera):
            F._FEED.clear(); G._PRELOADS.clear(); L._HOSTS.clear()
            ms.update(buffer_live=False, sound=None)
            cd.CAMERAS["l1"] = {"id": "l1", "name": "Porch", "ip": ip, "status": "ready", **camera}
            for i in range(seconds):
                F.feed_step({}, noon + i)
            h = L._HOSTS.setdefault(ip, L._host())
            h["since"] = h["tried"] = noon + seconds - 20
            h["tries"].append(None if silent else 20.0)
            return F.feed_strip("l1", noon + seconds)
        check("LK12 not found after an upgrade: no strip", off(upgrade_missing=True) is None)
        check("LK12 ... nor on a camera that waits for its password", off(status="needs_credentials") is None)
        check("LK12 ... kept with Keep (may be offline), or a start without an upgrade: no video, not stuck",
              (off() or {}).get("text") == "No video since 3:21 PM", str(off()))
        check("LK12 ... nothing in the first minute", off(50) is None)
        check("LK12 the camera answers and only its stream does not start: stuck, as before",
              (off(silent=False) or {}).get("text") == "Full-quality stream stuck since 3:21 PM", str(off(silent=False)))
        off(); G._PRELOADS["s1"] = "l1"
        for i in range(3): step(noon + 70 + i)
        check("LK12 a camera that loses pings but sends its small stream: stuck, as before",
              F.feed_strip("l1", noon + 73)["text"] == "Full-quality stream stuck since 3:21 PM")
        ms["buffer_live"] = True
        check("LK12 the camera is back: no strip", step(noon + 74) == "")

        # LK13 "Not found after upgrade" goes when video arrives
        kept, cd.save_cameras, F.save_cameras = (cd.save_cameras, F.save_cameras), None, lambda: saves.append(1)
        saves = []
        try:
            off(upgrade_missing=True); G._PRELOADS["s1"] = "l1"
            n[0] = 0
            step(noon + 80); step(noon + 81, video=False)
            check("LK13 a stream that sends nothing new: still not found", cd.CAMERAS["l1"].get("upgrade_missing") is True)
            step(noon + 82)
            check("LK13 video arrives: the card is an ordinary one again, and that is saved",
                  "upgrade_missing" not in cd.CAMERAS["l1"] and saves == [1], str(saves))
            r = json.loads((await F.api_feed_all(make_mocked_request("GET", "/api/feed"))).body)
            check("LK13 ... an open page is told", r["l1"]["missing"] is False)
            F._SNAP["l1"] = {"frame_count": 9}
            off(upgrade_missing=True)
            F.feed_step({}, noon + 90); F.feed_step({}, noon + 91)
            check("LK13 pictures from before the upgrade do not count", cd.CAMERAS["l1"].get("upgrade_missing") is True)
            F._SNAP["l1"]["frame_count"] = 10
            F.feed_step({}, noon + 92)
            check("LK13 ... a new one does, for a camera go2rtc does not hold", "upgrade_missing" not in cd.CAMERAS["l1"])
        finally:
            cd.save_cameras, F.save_cameras = kept
            F._SNAP.pop("l1", None)

        # LK14 the lost-video alert of a camera that was off before AnyCam started
        sent = []
        old = F.CFG_FEED_ALERT, F._alert_send, F.ha_event, G._prewarm_sources
        async def alert(cid, title, message): sent.append((title, message))
        try:
            F.CFG_FEED_ALERT, F._alert_send, F.ha_event = "2min", alert, lambda *a: None
            F._ALERTS.clear(); F._ALERTS_LOADED["done"] = True
            G._prewarm_sources = lambda cid, camera: {"s1": "rtsp://x"} if cid == "l1" else {}
            async def run(first, last, video=False):
                for i in range(first, last):
                    if video: step(noon + i)
                    else: F.feed_step({}, noon + i)
                    await F.feed_alerts(noon + i)
            async def started(silent, failing=True, **camera):
                sent.clear(); off(0, silent, **camera)
                L._HOSTS[ip]["since"] = noon - 20
                G._PREWARM_FAILING.clear()
                if failing: G._PREWARM_FAILING.add("s1")
                await run(0, 119)
                early = len(sent)
                await run(119, 200)
                return early, len(sent)
            check("LK14 off before the start: one message, after the chosen time", await started(True) == (0, 1), str(sent))
            check("LK14 ... that says so", "not answered since AnyCam started" in sent[0][1] and "lost its video" in sent[0][0], str(sent))
            check("LK14 ... the bar names no stuck stream", F.feed_strip("l1", noon + 200)["text"] == "No video since 3:21 PM")
            G._PREWARM_FAILING.clear(); G._PRELOADS["s1"] = "l1"
            await run(200, 205, video=True)
            check("LK14 ... and one when it is back", len(sent) == 2 and "is back" in sent[1][0], str(sent))
            check("LK14 also on a card that says Not found after upgrade", await started(True, upgrade_missing=True) == (0, 1))
            check("LK14 a camera that answers: none", await started(False) == (0, 0))
            check("LK14 a camera AnyCam keeps no stream of: none, as before", await started(True, failing=False) == (0, 0))
            F.CFG_FEED_ALERT = "off"
            check("LK14 the alert is off: none", await started(True) == (0, 0))
        finally:
            F.CFG_FEED_ALERT, F._alert_send, F.ha_event, G._prewarm_sources = old
            G._PREWARM_FAILING.clear()
        r = json.loads((await F.api_feed_all(make_mocked_request("GET", "/api/feed"))).body)
        check("LK9 the page gets AnyCam's part of the connection and the strip", set(r["l1"]) == {"link", "strip", "missing"}, str(r["l1"]))
    finally:
        cd.CAMERAS.clear(); cd.CAMERAS.update(saved[0])
        G._PRELOADS.clear(); G._PRELOADS.update(saved[1])
        M._MOTION.clear(); M._MOTION.update(saved[2])
        M.REAL_SOUND.discard("l1")
        L._connect = saved[3]
        F._FEED.clear(); L._HOSTS.clear(); L._SENT.clear()


async def test_no_sound():
    print("\n[NS] a camera that announces sound but sends none")
    M = sys.modules["anycam_motion"]
    names = ("SOUND_CHECK_S", "SOUND_WAIT_S", "_go2rtc_relay", "_go2rtc_relay_result", "_buffer_retry_wait")
    old = {k: getattr(M, k) for k in names}
    exec_real, wait_real = asyncio.create_subprocess_exec, asyncio.wait_for
    copy, direct = "rtsp://127.0.0.1:28554/ns", "rtsp://10.0.0.9/x"
    sends, starts, waits = {}, [], []     # sends: what each address delivers: "all", "video" or ""
    child = ("import sys,time\nd=bytes.fromhex(sys.argv[1])\n"
             "while True:\n    sys.stdout.buffer.write(d); sys.stdout.buffer.flush(); time.sleep(0.05)")

    async def fake_exec(*cmd, **kw):
        src, look = cmd[cmd.index("-i") + 1], "s16le" in cmd
        sound = look or "0:a:0?" in cmd
        starts.append((src, "look" if look else "sound" if sound else "no sound"))
        data = b"" if not sends[src] or (sound and sends[src] != "all") else (
            ts_pkt(0) + ts_pkt(M.TS_PMT_PID) + ts_pkt(M.TS_VIDEO_PID, key=True))
        return await exec_real(sys.executable, "-c", child, data.hex(), **kw)

    async def short_wait(what, timeout=None):
        return await wait_real(what, 0.6 if timeout == 30 else timeout)

    async def relay(cid, url):
        return copy

    async def retry_wait(ms, delay):
        waits.append(delay)
        await asyncio.sleep(0.05)

    async def until(what, seconds=10.0):
        end = time.monotonic() + seconds
        while not what() and time.monotonic() < end:
            await asyncio.sleep(0.02)
        return what()

    async def run(at_copy, at_camera):
        sends.update({copy: at_copy, direct: at_camera})
        starts.clear(); waits.clear(); CAP.lines.clear()
        M._MOTION.clear()
        ms = M._motion_state("ns")
        ms["enabled"] = True
        return ms, asyncio.create_task(M._motion_buffer("ns", direct))

    async def end(task):
        # Python 3.10's wait_for can lose a cancel that comes together with data: disarm as well
        M._motion_state("ns")["enabled"] = False
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    try:
        cd.CAMERAS["ns"] = {"id": "ns", "name": "Porch", "ip": "10.0.0.9"}
        M.SOUND_CHECK_S, M.SOUND_WAIT_S = 60, 0.6
        M._go2rtc_relay, M._buffer_retry_wait = relay, retry_wait
        M._go2rtc_relay_result = lambda *a: None
        asyncio.create_subprocess_exec, asyncio.wait_for = fake_exec, short_wait

        ms, task = await run("all", "all")
        await until(lambda: ms.get("buffer_live"))
        await asyncio.sleep(1.0)
        check("NS1 a camera with sound: go2rtc's copy with sound, one start, no look for sound",
              ms.get("buffer_live") and starts == [(copy, "sound")] and not ms.get("sound"), f"{starts}")
        await end(task)

        ms, task = await run("video", "video")
        ok = await until(lambda: ms.get("buffer_live"))
        check("NS2 sound announced, none sent: the second start goes on without it, from the camera, at once",
              ok and starts == [(copy, "sound"), (direct, "no sound")] and waits == [], f"{starts} {waits}")
        check("NS2 ... and the log says so once",
              sum("going on without sound" in l for l in CAP.lines) == 1)
        await end(task)

        M.SOUND_CHECK_S = 0.5
        ms, task = await run("video", "video")
        await until(lambda: ms.get("buffer_live"))
        ms["recording"] = True
        sends[direct] = "all"
        await until(lambda: (direct, "look") in starts)
        await asyncio.sleep(1.0)
        check("NS3 the sound is back during a recording: nothing is interrupted",
              ms["sound"] == "off" and ms.get("buffer_live"), f"{starts}")
        ms["recording"] = False
        ok = await until(lambda: ms.get("sound") == "direct" and ms.get("buffer_live"))
        check("NS3 ... after it, with sound straight from the camera while go2rtc's copy has none",
              ok and (direct, "sound") in starts, f"{starts}")
        sends[copy] = "all"
        ok = await until(lambda: ms.get("sound") is None and ms.get("buffer_live"))
        check("NS4 go2rtc's copy has sound again: read as usual", ok and starts[-1] == (copy, "sound"), f"{starts}")
        await end(task)

        M.SOUND_CHECK_S = 60
        ms, task = await run("", "")
        await until(lambda: len(starts) >= 4)
        check("NS5 no video either: back to the usual start and the usual waits",
              starts[:3] == [(copy, "sound"), (direct, "no sound"), (copy, "sound")] and waits[:1] == [10.0],
              f"{starts} {waits}")
        await end(task)
    finally:
        asyncio.create_subprocess_exec, asyncio.wait_for = exec_real, wait_real
        for k, v in old.items():
            setattr(M, k, v)
        cd.CAMERAS.pop("ns", None)
        M._MOTION.clear()


async def test_known():
    """5.0.0-rc19: a camera AnyCam knows, found at a new address."""
    print("\n[KN] 5.0.0-rc19 a known camera at a new address")
    K, F = (sys.modules[n] for n in ("anycam_known", "anycam_feed"))
    Z = sys.modules["anycam_zones"]
    mac, new_mac = "AA:BB:CC:00:02:17", "AA:BB:CC:00:09:99"
    old, new = "10.0.0.17", "10.0.0.34"
    names = {"2": "Front yard", "4": "Back yard", "6": "Driveway"}
    keep = (cd.MOTION_FILE, cd.SETTINGS_COPY_DIR, dict(cd.CAMERAS), dict(cd.REMOVED_CAMERAS), set(cd.BLACKLIST),
            K.DATA_DIR, F.DATA_DIR, dict(F._ALERTS), F._ALERTS_LOADED["done"], dict(cd._SNAP))
    zone, _errors = Z.validate({"zones": [{"name": "Gate", "points": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]],
                                           "level": 40, "closed": True}], "zones_only": True})
    sent, hosts, stopped = [], [], []

    async def ha_api(method, path, payload=None):
        if path == "services":
            return [{"domain": "notify", "services": {"mobile_app_phone": {}, "notify": {}}}]
        sent.append((path, payload))

    async def quiet(cid):
        stopped.append(cid)

    async def probe(ip, port, hostname, initial, prev, verdict, reason, loop, host_meta=None):
        locked = ip in (old, new)           # the recorder asks for its password, other cameras do not
        return camera(id=f"{ip}_{port}", ip=ip, port=port, name=hostname, protocol="RTSP", user_saved=False,
                      mac_addr=(host_meta or {}).get("mac_addr", ""), manufacturer="Recorder",
                      status="needs_credentials" if locked else "ready",
                      stream_url="" if locked else f"rtsp://{ip}:{port}/s")
    world = _Swap(
        get_local_subnet=lambda: "10.0.0.0/26", get_default_gateway=lambda: "10.0.0.1",
        discover_live_hosts=lambda subnet: {h[0] for h in hosts}, onvif_discover=lambda t: [],
        ssdp_discover=lambda t: [], mdns_discover=lambda t: [], broad_nmap_scan=lambda ips: [],
        focused_nmap_scan=lambda ips: [{"ip": ip, "hostname": ip, "mac_addr": m, "mac_vendor": "",
                                        "open_ports": [{"port": 554, "service": "rtsp", "product": ""}]}
                                       for ip, m in hosts],
        _probe_host_port=probe, probe_http_identity=lambda *a, **k: {},
        _rtsp_options_fingerprint=lambda *a, **k: {}, _ha_api=ha_api, _motion_stop_pipelines=quiet,
        _stop_recording=quiet, _motion_ensure_pipelines=lambda cid: None, _motion_ensure_loop=lambda cid: None,
        save_cameras=lambda: None, save_removed=lambda: None)

    def channels(ip, named=False):
        """The recorder's cards, as the password step makes them."""
        cd.CAMERAS.pop(f"{ip}_554", None)
        for ch in names:
            cd.CAMERAS[f"{ip}_554_ch{ch}"] = camera(
                id=f"{ip}_554_ch{ch}", ip=ip, port=554, channel=ch, mac_addr=mac, manufacturer="Recorder",
                name=names[ch] if named else f"Recorder ch{ch}", status="ready", user_saved=True,
                stream_url=f"rtsp://{ip}:554/ch{ch}")

    def other(ip):
        """A camera that stays, before or after the recorder's on the page."""
        cd.CAMERAS[f"{ip}_554"] = camera(id=f"{ip}_554", ip=ip, port=554, status="ready", user_saved=True,
                                         stream_url=f"rtsp://{ip}:554/s")

    def page():
        """The cards from top to bottom: the channel, or the last number of the address."""
        return [c.get("channel") or c["ip"].split(".")[-1] for c in cd._cards_in_order(list(cd.CAMERAS.values()))]

    def begin():
        """The house before the move: ch2 and ch6 watched, ch6 with its alert off, ch4 only named."""
        for d in (cd.CAMERAS, cd.REMOVED_CAMERAS, cd._MOTION, cd._MOTION_CFG, Z.ZONES, F._ALERTS, F._FEED, cd._SNAP):
            d.clear()
        for f in SCRATCH.glob("kn_*/*"):
            f.unlink()
        cd.BLACKLIST.clear(); sent.clear(); stopped.clear()
        K._STATE.update(offers={}, answered={}, loaded=True)
        rt = cd.load_runtime(); rt.pop("card_order", None); rt.pop("card_places", None); cd.save_runtime(rt)
        cd._CARD_ORDER = None
        other("10.0.0.50")
        channels(old, named=True)
        other("10.0.0.51")
        for ch in ("2", "6"):
            cd._motion_state(f"{old}_554_ch{ch}")["enabled"] = True
        cd._MOTION_CFG[f"{old}_554_ch2"] = {"level": 80, "cooldown": 9}
        Z.set_zones(f"{old}_554_ch2", zone)
        F._ALERTS[f"{old}_554_ch6"] = "off"
        cd._motion_save()

    def gone_old():
        for cid in [c for c in cd.CAMERAS if c.startswith(old)]:
            cd.CAMERAS.pop(cid)

    async def remove_all(order=("4", "2", "6")):
        for cid in [f"{old}_554_ch{ch}" for ch in order]:
            await cd.api_delete_camera(make_mocked_request("DELETE", f"/api/cameras/{cid}",
                                                           match_info={"camera_id": cid}))

    async def scan(*found):
        hosts[:] = found
        await cd.run_scan()
        await asyncio.gather(*K._TASKS)

    async def ask(**body):
        async def read():
            return body
        req = make_mocked_request("POST" if body else "GET", "/api/known")
        req.json = read
        r = await K.api_known(req)
        return r.status, json.loads(r.text)

    def has(ip, ch):
        cid = f"{ip}_554_ch{ch}"
        return (cd.CAMERAS[cid]["name"], bool((cd._MOTION.get(cid) or {}).get("enabled")),
                cd._MOTION_CFG.get(cid), bool(Z.ZONES.get(cid)), F.alert_choice(cid))
    before = {"2": ("Front yard", True, {"level": 80, "cooldown": 9}, True, "global"),
              "4": ("Back yard", False, None, False, "global"), "6": ("Driveway", True, None, False, "off")}
    try:
        for n in ("motion", "copies", "data"):
            (SCRATCH / f"kn_{n}").mkdir(exist_ok=True)
        cd.MOTION_FILE, cd.SETTINGS_COPY_DIR = SCRATCH / "kn_motion" / "motion.json", SCRATCH / "kn_copies"
        K.DATA_DIR = F.DATA_DIR = SCRATCH / "kn_data"
        F._ALERTS_LOADED["done"] = True
        with world:
            # the day it was made for: old cards removed, the recorder comes up elsewhere
            begin()
            await remove_all()
            check("KN1 a removed card keeps its settings, and they are not in a card given back",
                  cd.REMOVED_CAMERAS[f"{old}_554_ch6"]["kept"]["alert"] == "off"
                  and "kept" not in (cd._scan_restore_removed(old, {}) or [{}])[0])
            gone_old()
            await scan((new, mac))
            _s, d = await ask()
            o = (d["offers"] or [{}])[0]
            check("KN2 the scan finds it: one message, which asks for the password first",
                  len(d["offers"]) == 1 and o["login"] and o["cameras"] == [] and o["was"] == old and o["ip"] == new
                  and sorted(o["names"]) == ["Back yard", "Driveway", "Front yard"], str(d))
            check("KN2 ... and one notification, to the phones only",
                  [p for p, _b in sent] == ["services/notify/mobile_app_phone"]
                  and sent[0][1]["title"] == "AnyCam: Front yard and 2 more found at a new address"
                  and "password" in sent[0][1]["message"], str(sent))
            await scan((new, mac))
            check("KN2 ... a second scan asks and notifies no second time", len(sent) == 1 and len((await ask())[1]["offers"]) == 1)
            channels(new)
            _s, d = await ask()
            o = d["offers"][0]
            check("KN3 after the password: all its cameras in one message, nothing changed yet",
                  not o["login"] and len(o["cameras"]) == 3 and o["watched"] and o["old_cards"] == 0
                  and has(new, "2") == ("Recorder ch2", False, None, False, "global") and len(sent) == 1, str(d))
            K._STATE.update(offers={}, answered={}, loaded=False)
            check("KN3 ... and it is still asked after a restart", (await ask())[1] == d)
            s, r = await ask(id=o["id"], action="restore", cameras=[f"{new}_554_ch6"])
            check("KN4 Restore on one card: that camera only; the message goes on for the others",
                  s == 200 and r["restored"] == [f"{new}_554_ch6"] and has(new, "6") == before["6"]
                  and has(new, "2")[0] == "Recorder ch2" and len(r["offers"][0]["cameras"]) == 2, str(r))
            check("KN4 ... and that card is back in its old place, the others wait at the end",
                  page() == ["50", "6", "51", "2", "4"], str(page()))
            s, r = await ask(id=o["id"], action="restore")
            check("KN5 every card is back in its old place, whatever the order they were removed in",
                  page() == ["50", "2", "4", "6", "51"], str(page()))
            check("KN5 Restore settings: names, motion settings, zones, detection on or off and the alert choice",
                  {ch: has(new, ch) for ch in names} == before and r["offers"] == [] and not r["problems"],
                  str({ch: has(new, ch) for ch in names}))
            saved = json.loads(cd.MOTION_FILE.read_text(encoding="utf-8"))
            check("KN5 ... saved", f"{new}_554_ch2" in saved["armed"] and f"{new}_554_ch2" in saved["zones"]
                  and json.loads((K.DATA_DIR / "feed_alerts.json").read_text())[f"{new}_554_ch6"] == "off")
            await scan((new, mac))
            check("KN5 ... and never asked again there", (await ask())[1]["offers"] == [] and len(sent) == 1)

            # removed by 5.0.0-rc18 or before: the settings are only in the copies, the places in the saved order
            begin()
            dragged = [f"{old}:554#ch6", "10.0.0.50:554", f"{old}:554#ch2", "10.0.0.51:554", f"{old}:554#ch4"]
            rt = cd.load_runtime(); rt["card_order"] = dragged; cd.save_runtime(rt)
            cd._CARD_ORDER = None
            await remove_all()
            rt = cd.load_runtime(); rt.pop("card_places"); cd.save_runtime(rt)
            for c in cd.REMOVED_CAMERAS.values():
                c.pop("kept")
            gone_old(); cd._MOTION.clear(); cd._MOTION_CFG.clear(); Z.ZONES.clear()
            await scan((new, mac)); channels(new)
            await ask(id=K.view()[0]["id"], action="restore")
            check("KN6 cards removed by an older AnyCam: restored from the copies",
                  {ch: has(new, ch) for ch in names} == before, str({ch: has(new, ch) for ch in names}))
            check("KN6 ... and back where the user had dragged them", page() == ["6", "50", "2", "51", "4"], str(page()))

            # the old cards are still there
            begin()
            F._FEED[f"{old}_554_ch4"] = {"down_since": None, "streams": {"m": {"bytes": 9, "last": time.time()}}}
            await scan((new, mac)); channels(new)
            check("KN7 an old card still gets video: it has not moved, no message", K.view() == [] and not sent)
            F._FEED.clear()
            for c in [c for c in cd.CAMERAS if c.startswith(new)]:
                cd.CAMERAS.pop(c)
            await scan((new, mac)); channels(new)
            o = K.view()[0]
            check("KN8 old cards without video: the message says they are replaced", o["old_cards"] == 3 and len(sent) == 1, str(o))
            await ask(id=o["id"], action="restore")
            check("KN8 ... and Restore settings leaves one card for each camera",
                  page() == ["50", "2", "4", "6", "51"] and not any(c.startswith(old) for c in cd.CAMERAS)
                  and {ch: has(new, ch) for ch in names} == before and not cd._MOTION[f"{old}_554_ch2"]["enabled"],
                  str(sorted(cd.CAMERAS)))

            begin()
            await scan((new, mac)); channels(new)
            s, r = await ask(id=K.view()[0]["id"], action="fresh")
            check("KN9 Start fresh: nothing changes, the old cards stay, the message goes",
                  s == 200 and r["offers"] == [] and page() == ["50", "2", "4", "6", "51", "2", "4", "6"] and has(old, "2") == before["2"]
                  and has(new, "2") == ("Recorder ch2", False, None, False, "global"))
            await scan((new, mac))
            check("KN9 ... and a later scan does not ask again", K.view() == [] and len(sent) == 1)

            # it moves again before the answer
            begin()
            await scan((new, mac)); channels(new)
            await scan(("10.0.0.40", mac))
            cd.CAMERAS["10.0.0.40_554"]["status"] = "needs_credentials"
            channels("10.0.0.40")
            o = K.view()[0]
            await ask(id=o["id"], action="restore")
            check("KN10 it moves again before the answer: the first settings count, one card each",
                  o["was"] == old and len(sent) == 2 and page() == ["50", "2", "4", "6", "51"]
                  and {ch: has("10.0.0.40", ch) for ch in names} == before, str(sorted(cd.CAMERAS)))

            # single camera, no password; an unknown one beside it
            begin()
            cd.CAMERAS.clear()
            one = camera(id="10.0.0.20_554", ip="10.0.0.20", port=554, name="Shed", mac_addr=new_mac,
                         manufacturer="Recorder", status="ready", user_saved=True, stream_url="rtsp://10.0.0.20:554/s")
            cd.CAMERAS[one["id"]] = one
            await scan(("10.0.0.21", new_mac), ("10.0.0.22", "AA:BB:CC:00:07:77"))
            check("KN11 a camera without a password: Restore at once; a camera AnyCam never saw: no message",
                  [o["cameras"] for o in K.view()] == [["10.0.0.21_554"]]
                  and sent[0][1]["title"] == "AnyCam: Shed found at a new address"
                  and sent[0][1]["message"] == "Open AnyCam to restore the settings.", f"{K.view()} {sent}")
            cd.CAMERAS.clear(); cd.REMOVED_CAMERAS.clear(); K._STATE.update(offers={}, answered={})
            cd.CAMERAS["10.0.0.20_554"] = {**one, "name": "10.0.0.20"}
            await scan(("10.0.0.21", new_mac))
            K._STATE.update(offers={}, answered={})
            cd.CAMERAS.clear(); cd.CAMERAS["10.0.0.20_554"] = dict(one)
            sys.modules["anycam_scan"].LIVE_HOST_MACS["10.0.0.23"] = new_mac
            await cd.deeper_scan_cards({"10.0.0.23": [{"port": 554, "service": "rtsp"}]})
            check("KN14 a Deeper Scan asks too", [o["ip"] for o in K.view()] == ["10.0.0.23"], str(K.view()))
            K._STATE.update(offers={}, answered={})
            cd.CAMERAS.clear(); cd.CAMERAS["10.0.0.20_554"] = {**one, "name": "10.0.0.20"}
            await scan(("10.0.0.21", new_mac))
            check("KN12 nothing to give back (no settings, no name of its own): no message", K.view() == [])
            s1, _r = await ask(id="x", action="restore")
            s2, _r = await ask(id="x", action="other")
            s3, _r = await ask(id="x", action="restore", cameras="all")
            check("KN13 wrong or late answers are refused", (s1, s2, s3) == (404, 400, 400), str((s1, s2, s3)))
    finally:
        (cd.MOTION_FILE, cd.SETTINGS_COPY_DIR) = keep[:2]
        K.DATA_DIR, F.DATA_DIR = keep[5:7]
        for d, was in ((cd.CAMERAS, keep[2]), (cd.REMOVED_CAMERAS, keep[3]), (F._ALERTS, keep[7]), (cd._SNAP, keep[9])):
            d.clear(); d.update(was)
        cd.BLACKLIST.clear(); cd.BLACKLIST.update(keep[4])
        F._ALERTS_LOADED["done"] = keep[8]
        for d in (cd._MOTION, cd._MOTION_CFG, Z.ZONES, F._FEED):
            d.clear()
        K._STATE.update(offers={}, answered={}, loaded=False)


async def main():
    test_pure()
    fake = FakeGo2rtc()
    await fake.start()
    try:
        await test_register(fake)
        await test_focus_api(fake)
        await test_proxy(fake)          # stops the fake at the end
    finally:
        try:
            await fake.stop()
        except Exception:
            pass
    # The go2rtc tests above leave it True; the tests below run without
    # go2rtc unless they say otherwise (3.3.0: ffmpeg jobs read through it).
    cd._GO2RTC_READY = False
    await test_focus_engine()
    await test_265()
    await test_motion()
    await test_cards()
    await test_b9_b10()
    await test_tuning_line()
    await test_cam_settings()
    await test_preroll()
    await test_night()
    await test_confirm()
    await test_acd_classic()
    await test_location_check()
    await test_redaction()
    await test_http_identity()
    await test_empty_text()
    await test_scan()
    await test_brand()
    await test_page_builder()
    await test_focus_more()
    await test_snapshot_loop()
    await test_credentials()
    await test_301()
    await test_310()
    await test_320()
    await test_330()
    await test_340()
    await test_350()
    await test_360()
    await test_370()
    await test_370_rc2()
    await test_371()
    await test_372()
    await test_373()
    await test_374()
    await test_375()
    await test_375_rc2()
    await test_b54_walk()
    await test_381()
    await test_382()
    await test_383()
    await test_384()
    await test_390()
    await test_390_rc2()
    await test_400()
    await test_410()
    await test_411()
    await test_420()
    await test_b96_c37()
    await test_431()
    await test_432()
    await test_440()
    await test_441()
    await test_443()
    await test_445()
    await test_b120()
    await test_446()
    await test_447()
    await test_462()
    await test_470()
    await test_500_ptz()
    await test_500()
    await test_500_ignore()
    await test_500_rc2()
    await test_rec_feed()
    await test_no_sound()
    await test_link()
    await test_known()
    os.environ["FAKE_LIFETIME"] = "1.5"
    await test_supervisor()

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    for name, _, detail in failed:
        print(f"  FAILED: {name}  {detail}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    asyncio.run(main())

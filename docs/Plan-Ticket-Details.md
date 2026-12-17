# Build plan ticket details

The build plan's tickets are short summaries (rule 12 in CLAUDE.md). Evidence, log measurements, research and design detail live here, under the ticket's ID. Add to this file when a ticket needs more than its summary. A ticket that closes keeps its section here as a record.

The sections below hold each open ticket's full text as of 6 December 2026, when the tickets were trimmed.

## C37: Automatic quality in Enhanced View (4.5.0)

Asked by CrystalHeeler on 2026-12-11: "live view" and "classic view" made no sense, since both are live; label by quality, pick the best quality for each feed by itself, switch only after the connection stays poor for 10 to 20 s, switch back when it recovers, and keep a menu to choose by hand. CrystalHeeler chose the staged plan: 4.5.0 adds automatic quality on the go2rtc path, 4.6.0 removes the classic engine (C21).

C3 (automatic quality in live view) was dropped on 2026-10-04 under "quality over bandwidth". C37 keeps that rule: it starts on the best stream and steps down only after sustained poor video.

- Levels: the camera's streams from `_go2rtc_profiles`, best first, sent with Enhanced View's stream answer as size and codec only. MJPEG and, in a browser without it, H.265 are no level.
- A poor second: no new picture (camera at 3 or more per second), rate under 40% of its usual, 5% lost packets or a freeze (WebRTC), a quarter of the pictures dropped, reconnecting, or an MSE jump to the live edge.
- Down: 10 poor seconds in 15. Up: 60 s with at most 2 poor seconds; a level reached by stepping up that fails within 10 minutes doubles the wait, up to 10 minutes. A new open within 10 minutes starts on the last automatic level.
- A level that gives no first picture after a switch goes back one level and is skipped for the visit; only the first level of an open falls to Basic quality.
- Cost: nothing on the Pi (go2rtc passes each stream through). A switch shows the last picture for about 1 to 3 s while the new stream waits for its keyframe. High opens the camera's main stream, which matters for the DVR (B104).

## B101: AnyCam's page answers every device on the network

*Discovered 6 Dec 2026 in 4.3.1 from the code; confirmed on a Pi by CrystalHeeler the same day. Status then: Ready.*

**Problem.**

The add-on runs on the host network (host_network: true), and its web server listens on 0.0.0.0:8099 with no access check. Home Assistant's login protects only the ingress path. Any device on the network can open AnyCam's page and its API, see the cameras and enter or change logins.

**Solution(s).**

- Accept requests only from the Supervisor's ingress address (172.30.32.2) and 127.0.0.1; answer 403 to all others.
- D10's integration connects through 127.0.0.1 with a token from AnyCam, so it keeps working.

## B88: Driveway-left records cars on the street, with their headlights

*Discovered 26 Oct 2026 in 4.1.0 running on Test System B. Status then: Discuss.*

**Problem.**

Driveway-left (classic engine) recorded about 13 night headlight passes (19:39:48, 20:08:31, 20:55:55, 21:16:20, 00:07:26, 06:07:43 and more), most through the slow-movement check. They are cars driving on the street, inside the gravel zone and the zones over the neighbours' yards. Tried in 4.1.1: the headlight test inside the slow-movement check stopped 2 of 13 and lost 7 people on other cameras, so it was left out; the object engine records 9 of 13 too, as the cars are real moving objects

**Solution(s).**

- CrystalHeeler draws the gravel and neighbour zones clear of the street.
- Later: a classifier (person, vehicle) with per-zone types

## B86: Insects record the back yard for minutes at night

*Discovered 25 Oct 2026 in 3.9.0-rc1.0 running on Test System B. Status then: Discuss.*

**Problem.**

The back yard made 9 insect recordings from 04:55 to 06:00, one of 15.5 min (31 files). It records at 0.8% of the picture at night (sensitivity 90, night +15) and outside its zones; insects flying in the infrared change 1-3% over several pictures, so the one-picture rule does not stop them. The light by the hot tub is a motion-sensitive light (CrystalHeeler, 25 Oct: insects switch it on most of the time, a rabbit once); 3.9.0-rc2.0 no longer records it switching (B85)

**Solution(s).**

- CrystalHeeler lowers the back yard's night sensitivity or turns on "Recording in zones only".
- C32's minimum object size and tracking

## B91: After a DVR outage, one recording stream stayed off for 11 minutes

*Discovered 30 Oct 2026 in 4.1.2 running on Test System B. Status then: Discuss.*

**Problem.**

Every DVR channel timed out at once at 02:03 and 06:22 (the DVR or the network, for about 1-2 min). Detection came back in 1-2 min, and four recording streams in 2-4 min. Channel 7's recording stream came back only at 06:33:45, after 6 tries, because the retries wait longer each time. In that time a recording has no seconds from before the movement

**Solution(s).**

- Retry every 10 s while go2rtc shows video from the camera again.
- Cap the wait at 1 min

## B62: On the phone, live video freezes, then jumps and speeds up

*Discovered 15 Oct 2026 in 3.8.0 running on Test System A. Status then: You.*

**Problem.**

- Cards and Enhanced View on the phone freeze and skip, for the Microseven and the Hikvision. Found 24 Oct 2026 in 3.9.0-rc1.0 (LIVE-PLAY lines, Test System A): the phone's video loses about a quarter of its packets on the route through ZeroTier.
- Hikvision card: 27% of packets lost, 9 freezes, 13.3 of 20 s frozen.
- Microseven card: 26% lost at only 255 kbit/s, so the loss is the route, not the amount of video.
- The phone decodes what arrives (0-1 pictures dropped).
- Jitter 63-147 ms, against 6-13 ms in a session without loss. 26 Oct: `zerotier-cli peers` on the Pi shows the phone's link as RELAY (ZeroTier's public relays, best-effort, lossy under steady video). CrystalHeeler will not open firewall ports. 30 Oct 2026 (4.1.2, Test System A): Automatic switched to Remote after 7% lost; over WebRTC the Hikvision card got 12 pictures in 20 s. Over MSE the Microseven card played 46 pictures in 20 s, and the Hikvision card never started. MSE runs over TCP, which resends each lost packet and slows down, so at 7% loss the relay carries too little video. CrystalHeeler, 30 Oct: Test System B's cameras play well from anywhere, also away from home; only Test System A's freeze. So the difference is the site. 30 Oct 10:21-10:34, phone on mobile data: `zerotier-cli peers` shows Test System A RELAY, Test System B DIRECT. The LIVE-DIAG routes show more: Test System B's video does not use ZeroTier at all. It goes over the internet, the phone's public address to the Pi's public address (srflx to srflx), with 0 lost; no port is open for it (see B92). Test System A's video goes to the Pi's home address (host candidate) through ZeroTier, because ZeroTier routes that home network (a route is by address, not by program, so every program on the phone uses it), and WebRTC ranks a home address above a public one. That route is the relayed one. Remote (MSE) through the relay got no video at all (10:21, 10:30). `zerotier-cli info -j`: Test System A's router gave ZeroTier 7 different public ports for one address (a symmetric NAT: a new port for each destination, which blocks direct paths), and Test System A has no IPv6. Test System B's router keeps ZeroTier's own ports and has IPv6. Test System A's ZeroTier network routes its home network for file sharing (CrystalHeeler, 30 Oct). 31 Oct 2026 (4.2.0, Test System A, phone on Test System B's Wi-Fi): no public route any more. The video went from the phone's VPN address to the add-on's home address through that VPN route, and still froze: Hikvision card 84 of 6360 packets lost, 2 freezes, 2.8 s frozen, jitter 38 ms, 3 pictures/s. The add-on's VPN address was not offered (B95). `zerotier-cli info -j` on 30 and 31 Oct: Test System A's one public address shows 7 and 8 different ports, none equal to ZeroTier's own ports (a symmetric NAT); no public IPv6; ZeroTier's port mapping is on, but the router gave no mapping (no UPnP or NAT-PMP). Test System B: 2 ports, both equal to ZeroTier's own, and 2 public IPv6 addresses. 5 Dec 2026: CrystalHeeler reports that Test System A's network took an IPv6 address in the last 1-2 months, and ZeroTier now connects direct. Live view on the phone not yet checked

**Solution(s).**

- Test System A's router: turn on IPv6 (prefix delegation from the gateway in passthrough), so the Pi gets a public IPv6 address as Test System B has; IPv6 has no NAT, so the link can go direct, with no port opened.
- Or turn on NAT-PMP or UPnP: ZeroTier then maps one UDP port by itself (that is an open port; CrystalHeeler's decision).
- Or a static-port (endpoint-independent) NAT rule for the Pi's UDP traffic.
- Check that the router's WAN address is the public address, which proves the passthrough.
- After each change: `zerotier-cli peers` shows the phone DIRECT.
- B95: offer the add-on's VPN address, so the video does not need the file-sharing route.
- Test, no code: each camera's sub-stream at about 512 kbit/s in the camera's own settings, Live set to Remote.
- A relay server with enough bandwidth (TURN) on a machine both ends reach directly; AnyCam gives it to go2rtc.
- Not useful alone: removing the route, or AnyCam hiding the home address; the internet path meets the same symmetric NAT.
- Is Test System A's Pi on Ethernet or Wi-Fi; its site's upload speed.
- A small copy made on the Pi for Remote viewing (640x360, about 400 kbit/s).
- Or Tailscale (relays over TCP, no open ports); CrystalHeeler deferred VPN changes

## B76: Insects are still recorded

*Discovered 24 Oct 2026 in 3.8.3 running on Test System B. Status then: You.*

**Problem.**

Insects near the lens at night still start recordings. In the sample clip the cause was B78.

**Solution(s).**

- CrystalHeeler checks the night recordings of 3.9.0-rc1.0 for insects (B78 is fixed).
- Tracking objects over several pictures (C32).

## B77: Light changes are still recorded

*Discovered 24 Oct 2026 in 3.8.3 running on Test System B. Status then: You.*

**Problem.**

The day-to-night switch still starts a recording; the night-to-day switch does not. The cause is B73.

**Solution(s).**

- CrystalHeeler checks a day-to-night switch on 3.9.0-rc1.0 (B73 is fixed).

## B33: One Amcrest camera gets two cards

*Discovered 06 Oct 2026 in 3.7.0 running on Test System C. Status then: You.*

**Problem.**

The scan made one card for port 554 and one for port 37777 (Dahua's admin port). Both play the same stream, and go2rtc runs two streams for one camera.

**Solution(s).**

- Rescan Test System C: since 3.8.0 the scan leaves an identified camera's other ports alone, which may already fix it.
- CrystalHeeler investigates why it happens before any change.

## B57: An ONVIF NVR becomes one card

*Discovered 09 Oct 2026 in 3.7.5-rc2.0 from the code (no test system). Status then: Later.*

**Problem.**

Password entry keeps one ONVIF profile per resolution and codec, so an NVR with 4 cameras at one resolution gives 1 card. Not seen on a test system: the Lorex DVR's ONVIF returns no profiles.

**Solution(s).**

- Group ONVIF profiles by video source and give each source its own card, as channel enumeration does on the RTSP path.

## B59: Reolink battery cameras behind a Home Hub or NVR: long timeout and 5-minute reconnect

*Discovered 09 Oct 2026 in 3.7.5-rc2.0 by research (no test system). Status then: Later.*

**Problem.**

A Reolink battery camera's stream through a Home Hub or NVR needs about 20 s to wake and stops after 5 minutes. AnyCam's timeout is too short, and its unused long-timeout code sits on the wrong brand entry.

**Solution(s).**

- Move the long timeout to the Reolink NVR / Home Hub entry and remove the unused code.
- Reconnect after the 5-minute cap in cards and Enhanced View.

## B56: Stream types and servers the scan does not know: Reolink HTTP-FLV, Synology Surveillance Station, rpos

*Discovered 09 Oct 2026 in 3.7.5-rc2.0 by research (no test system). Status then: Later.*

**Problem.**

- Reolink's HTTP-FLV streams, more reliable than RTSP on a Pi 4, are not offered.
- Synology Surveillance Station's stream paths are not in the brand table.
- A second camera server on the same Pi (rpos) is skipped by the scan.

**Solution(s).**

- Add a Synology brand entry with its paths.
- Make a scan exception for rpos.
- Offer Reolink's HTTP-FLV streams through go2rtc.

## B95: go2rtc drops the add-on's 172.16/12 address from its offer

*Discovered 31 Oct 2026 in 4.2.0 running on Test System A. Status then: Later.*

**Problem.**

AnyCam gave go2rtc 2 addresses: the home network and the VPN, which is inside 172.16.0.0/12. go2rtc listened on both but offered only the home address. Its FilterCandidate removes every 172.16/12 candidate before sending it, and no setting turns this off (go2rtc 1.9.14, internal/webrtc/candidates.go). So the phone reaches the add-on only through a VPN route to the home network. The same on Test System B. 5 Dec 2026: ZeroTier no longer runs on Test System A's Pi (CrystalHeeler), so no such address exists there now. B95 matters only for a VPN that runs on the Pi with a 172.16/12 address

**Solution(s).**

- Give go2rtc each offered 172.16/12 address as a `candidates:` entry (address:28555); go2rtc sends those without the filter.
- Test: the config check; in the field, LIVE-DIAG shows a host 172.x candidate from go2rtc

## C36: Remove the Live choice and the automatic switch (C35)?

*Requested 30 Oct 2026 in 4.1.2 by CrystalHeeler. Status then: Discuss.*

**Problem.**

C35 was built for B62. The cause of B62 was outside AnyCam's player: go2rtc's STUN servers sent the video over the internet, go2rtc hid the add-on's 172.16/12 addresses (both fixed in 4.2.0), and Test System A's router keeps its VPN link relayed. The player falls back to MSE by itself when WebRTC does not connect (mode webrtc,mse), without C35

**Solution(s).**

- Field-test 4.2.0 first.
- If WebRTC plays steadily on both systems: remove the Live choice, the automatic switch and its toast.
- Decide whether to keep the MSE live-edge jump, which helps the built-in MSE fall-back

## C23: Storage tab revamp

*Discovered 05 Oct 2026 in 3.7.0-rc2.0 (CrystalHeeler's request). Status then: You.*

**Problem.**

CrystalHeeler wants a larger revamp of the Storage tab; details to follow. Known fault: on a phone held upright the file names are hidden, because the fixed columns need 480 px.

**Solution(s).**

- CrystalHeeler sends the revamp list.
- A design discussion before any code.

## C25: A better on/off design for Remote Storage

*Discovered 05 Oct 2026 in 3.7.0-rc2.0 (CrystalHeeler's request). Status then: Later.*

**Problem.**

The camera choice "Do not upload" is an awkward way to turn Remote Storage off.

**Solution(s).**

- Design an "Enable remote storage" toggle or checkbox; discuss when CrystalHeeler picks it up.

## C21: Remove the classic engine

*Discovered 04 Oct 2026 in 3.1.0-rc1.0 from the code (no test system). Status then: Later.*

**Problem.**

The classic engine (snapshot loop, adaptive ladder, Adaptive Quality) stays as the fallback when a camera or browser cannot play live video. It was still needed on 15 and 23 Oct, when phone cards got no live video.

**Solution(s).**

- Remove it once no camera or browser needs the fallback.

**Done in 4.6.0 (2026-12-11).** CrystalHeeler found the 4.5.0 wording meaningless: MJPEG is the ESP32 boards' full quality, the browser plays it, and nothing should be converted.

- Measured on test system B: go2rtc 1.9.14 passed a CamProxy board's RTSP MJPEG to its WebSocket in mjpeg mode (about 3 pictures a second, 17 KB each) once its mjpeg module was on; AnyCam's config had left that module out, so go2rtc ignored the request and sent nothing.
- Enhanced View and cards ask for mjpeg mode when the stream is MJPEG; each picture becomes the player's poster, counted for the first frame, the rate and the size.
- Removed: native_res snap_loop, the adaptive ladder, B51 Quality Switch and its endpoint, adaptive_quality, the X-Step/X-Focus/X-Stream headers.
- Last resort, only for H.265 a browser cannot play with no H.264 stream: the card's snapshots, labelled "Snapshots".

## D11: AnyCam's detections and controls as Home Assistant entities

*Requested 6 Dec 2026 in 4.3.1 by CrystalHeeler. Status then: Ready.*

**Problem.**

D10's camera entity gives video and pictures only. An automation starts from a state or an event, so alerts and chained automations need what AnyCam knows (motion, zones, recordings, camera health) as entities of their own. Needs D10's integration.

**Solution(s).**

- **One device per camera**, with the camera entity and the ones below, named as the card (D10's name rule).
- **Motion:** a motion binary sensor for each camera and for each detection zone.
- **Events:** an event entity that fires motion started, recording saved (with the file) and camera offline.
- **Controls:** switches for motion detection and for recording, each camera.
- **Health:** online and logged-in binary sensors.
- **Recordings in Home Assistant's Media panel** (a media source), so a notification can link to the clip.
- Not in D11: PTZ buttons (AnyCam has no PTZ control yet).

## D12: Open or closed zones (shelved)

*Requested 6 Dec 2026 in 4.3.1 by CrystalHeeler, shelved the same day. Status then: Later.*

**Problem.**

Motion says that something moved, not that a door is open now. Example: confirm that the garage opened after the opener was pressed.

**Solution(s).**

- Without AnyCam work: a Home Assistant automation asks AI Task about a D10 snapshot (the user's AI service).
- Local: the user marks a zone and saves an open and a closed picture; AnyCam compares the zone with both and publishes a sensor (open or closed).

## D10: AnyCam's cameras as Home Assistant camera entities

*Requested 6 Dec 2026 in 4.3.1 by CrystalHeeler. Status then: Ready.*

**Problem.**

Home Assistant dashboards cannot use AnyCam's cameras. AnyCam's go2rtc holds one connection to each camera, but only the Pi and AnyCam's page can reach it. A dashboard card that opens its own connection costs a second one, and the Microseven cannot take two. CrystalHeeler's rules: no setup and no second login; the entities match AnyCam's cards as they are; a camera with no login shows AnyCam's login prompt on the dashboard, as in AnyCam. A Home Assistant camera entity gives only pictures and a stream, so it cannot show a form.

**Solution(s).**

- **Install with no input:** AnyCam copies a small integration into Home Assistant's custom_components folder (new map homeassistant_config, read-write) and announces itself through Supervisor discovery. The integration accepts the announcement with no form. Checked in the source: the Supervisor accepts any service name, and Home Assistant starts the flow of the integration with that name (supervisor/discovery/validate.py, homeassistant/components/hassio/discovery.py). Home Assistant loads a new integration only at a restart: AnyCam shows a Home Assistant notice with a Restart button and never restarts Home Assistant by itself (CrystalHeeler, 6 Dec).
- **Camera entities:** one for each AnyCam card, with the card's name; a new card adds one, a removed card removes it. With a login: the stream is AnyCam's go2rtc RTSP relay on 127.0.0.1, never on the network, with go2rtc's password asked from AnyCam at that moment. Home Assistant's own go2rtc plays it on the dashboard, so the camera keeps one connection. Without a login: the entity shows a picture that says "Log in to this camera". A camera that AnyCam polls over HTTP gives still pictures, not a stream.
- **Names:** the entity's key is the camera's MAC address and channel (the key anycam_backup.py already matches on), or AnyCam's camera id when the MAC is not known; never the name, never the address alone. A card renamed in AnyCam renames the entity in Home Assistant at once. The entity id (camera.…) stays, because Home Assistant never changes it by itself, so dashboards and automations keep working. A camera that gets a new address keeps its entity. A rename in Home Assistant also renames AnyCam's card: one name in both places (CrystalHeeler, 6 Dec).
- **The login prompt on the dashboard:** the integration also adds an AnyCam card to the dashboard's card list, with no resource to add by hand. It shows AnyCam's own card for that camera, login prompt included, through Home Assistant's ingress; a login there is AnyCam's login. Ingress is open to administrators only, so other users see the camera entity without the prompt.
- **Not this:** go2rtc's API or RTSP server on the network; go2rtc runs exec: sources. Known issue to accept: the integration folder stays after AnyCam is removed.

## D9: Anona HM1010 (Anona Pano): a live picture in AnyCam?

*Requested 2 Nov 2026 in 4.2.0 by CrystalHeeler. Status then: Later.*

**Problem.**

Port 1911, the only open TCP port, is the camera's setup socket. The Anona app 1.7.3 (decompiled with jadx; Google Play signature) uses it only while it adds the camera: the cloud's createBindSession gives a signed setup packet, the app passes it to the camera unchanged, and the camera's reply goes back to the cloud's deviceBind. Frame: hex text of a 5-byte head (version 1, type 0, encoding 2, length in hex characters, big-endian) + Packet. With that exact frame, the camera did not answer the status query. The app's local sign-in (AUTH_SYNC) for cameras goes over Bluetooth, not this port. After setup, all control and the video start go through the Anona cloud (anona-ha-bridge; its author allowed AnyCam to use its code, 2 Nov). So the camera has no local video path

**Solution(s).**

- Approved (CrystalHeeler, 2 Nov): Anona cards are the only exception to the B92 rule.
- Before sign-in, the card says it is an Anona camera that needs a cloud sign-in, and shows the usual sign-in fields. They sign in to the Anona account through the Anona engine (anona-ha-bridge, run inside the add-on); the card then plays from the engine's local stream through go2rtc.
- Detection: port 1911 open and no other port marks a possible Anona camera; the account's camera list (one LAN address for each camera) confirms it. One sign-in covers every Anona card in that account.
- The video stays on the LAN if the engine sends the camera no STUN/TURN servers (to test).
- Detection (3 Nov): the test camera's MAC prefix is registered to 70mai Co., Ltd. in the IEEE list, which gives 70mai two prefixes (44:27:F3, B8:59:C8). 70mai also makes dash cams, so a 70mai prefix plus port 1911 marks an Anona camera.
- Licence: the bridge's author allows its use under AnyCam's licence (verbal, 2 Nov). AnyCam has no licence file yet.
- Not scheduled: CrystalHeeler sets the version when the build is ordered

## F12: Test the Home Assistant integration (D10, D11)

*Discovered 6 Dec 2026 in 4.3.1 from the D10 design. Status then: Ready.*

**Problem.**

The release gate tests AnyCam's own code. It cannot load D10's integration in Home Assistant, so a broken entity, discovery flow or rename would ship untested. Home Assistant does not run on Windows.

**Solution(s).**

- Test the integration with Home Assistant's own test helpers (pytest-homeassistant-custom-component) in WSL or Docker on the PC, against a fake AnyCam.
- Add it to the release gate.

## F11: Home Assistant cannot update one rc to the next

*Discovered 25 Oct 2026 in 3.9.0-rc2.0 running on a store install. Status then: Discuss.*

**Problem.**

The update dialog shows "Up-to-date" and a grey Update button for 3.9.0-rc1.0 → 3.9.0-rc2.0, while the add-on page shows "Update available" (also 3.7.0-rc1.0 → rc2.0, 5 Oct). Home Assistant compares versions with AwesomeVersion, which cannot read "rc2.0" (the ".0" after the rc number), so rc2.0 is not newer than rc1.0. The Supervisor only checks that the versions differ, so its command updates

**Solution(s).**

- Now: update with the Supervisor command (Terminal & SSH add-on).
- Release the next build as the final 3.9.0, or with a higher base (3.9.1-rc1.0); both read as newer.
- Or change the rc format to "rcN" (3.9.1-rc1, rc2 …); CrystalHeeler's decision.
- A release-gate check that the new version is newer by Home Assistant's rule


## C38: Request a keyframe when live view is slow to start (maybe)

Raised 2026-12-14/15 after a friend's 4.6.2 system (Test System C, camera IPC-BO) showed "no video within 15 s (video arrived, no picture)" and then the snapshot fallback, which looked like live video. Cause, without logs: keyframes far apart (Smart Codec, H.264+/H.265+, or an I-frame interval counted in frames at a low frame rate) or keyframes damaged on the way. CrystalHeeler wants a picture within about 5 s if a request is made; the small bandwidth cost is fine. On 2026-12-17 he shelved it as a maybe: not convinced it is worth it. No measurement was run. Outcome (2026-12-17): the Test System C camera already sent a keyframe every 2 s; the real cause was its connection, fixed by a lower-quality feed. So C38 was not the fix there.

Research (49 sites for RTSP, about 60 for brand APIs): https://claude.ai/artifact/X4J9o9NQhw2ergx7b1zoAH

- ONVIF SetSynchronizationPoint(ProfileToken), Media and Media2: mandatory for a device with RTSP streaming; untested per brand. The Test System B Lorex DVR's ONVIF returns 0 profiles to AnyCam.
- Brand calls: Axis RTSP SET_PARAMETER Renew-Stream: yes; Hikvision ISAPI /ISAPI/Streaming/channels/<id>/requestKeyFrame (DVRs need not support it); i-PRO /cgi-bin/h264_I_insert, h265_I_insert; Arecont /h264?iframe=1; Sony InsertIFrame; Xiongmai DVRIP OPForceIframe.
- RTCP PLI/FIR: ignored by cameras (go2rtc's author tested Dahua, Tapo, Reolink).
- go2rtc 1.10.0: #keyframe=play (some Dahua), resetup/replay (UniFi Protect), pli/fir; fires on every new viewer, at most once a second (pkg/rtsp/keyframe.go, internal/streams/add_consumer.go). AnyCam ships 1.9.14 with patches 0001/0002.
- Plan if picked up: measure time to first keyframe per camera with no request and with each method; then request at 5 s with no picture (cards and Enhanced View), remember the method that works per camera, keep the 15 s give-up.

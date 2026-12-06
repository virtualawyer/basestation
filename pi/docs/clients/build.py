#!/usr/bin/env python3
"""Client kit builder: the per-device setup pages and the yes/no flowcharts for
BaseStation users, as self-contained HTML (inline CSS and SVG, nothing fetched) so
they open on any phone from the node's public Manuals route with no login.

    BASESTATION_LXMF=<lxmf> BASESTATION_PROP=<propagation hash> python3 build.py --host 192.168.1.50   # writes ./out/
    python3 build.py --host 192.168.1.10 --halow "BaseStation-HaLow"

Rebuild with your node's address and hashes (the console shows both) before copying out/ to the Pi.
Edit the PAGES text and the CHARTS trees below; the layout is computed.
"""
import argparse
import html
import os
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
LXMF = os.environ.get("BASESTATION_LXMF") or "<your node's LXMF address>"
PROP = os.environ.get("BASESTATION_PROP") or "<hash>"   # [:8] is shown
RADIO = ("915.000 MHz", "250 kHz", "SF9", "CR 4:5")

# ------------------------------------------------------------------ flowcharts --
# A chart is a vertical spine of steps. A question (Q) continues DOWN on one answer
# and sends the other answer to a SIDE box on the right. A side box can end there
# (kind "ok"/"warn"/"bad") or come back into the spine below ("then": "continue").


class Q:
    def __init__(self, text, no=None, yes=None):
        self.text, self.no, self.yes = text, no, yes
        assert (no is None) != (yes is None), "a question sends exactly one answer sideways"


class A:
    def __init__(self, text):
        self.text = text


class End:
    def __init__(self, text, kind="ok"):
        self.text, self.kind = text, kind


class Side:
    def __init__(self, text, then=None, kind="action"):
        self.text, self.then, self.kind = text, then, kind


COL = {"ink": "#12211a", "muted": "#5d6b61", "green": "#1d7a3f", "green_soft": "#dff0e2", "cyan": "#0a97b7",
       "cyan_soft": "#d8f1f6", "amber": "#d98c0a", "amber_soft": "#fbead0", "red": "#c0392b", "red_soft": "#f8dcd8",
       "line": "#d6cfbd", "card": "#fbf8f0", "bg": "#f3eee2"}
W, SX, SW, XX, XW, LH, PAD, GAP = 760, 40, 330, 420, 300, 19, 14, 40


def wrap(text, width):
    lines = []
    for para in text.split("\n"):
        lines += textwrap.wrap(para, width) or [""]
    return lines


def box(x, y, w, lines, kind):
    hgt = LH * len(lines) + PAD * 2
    fill, stroke, rx, weight = COL["card"], COL["ink"], 8, "600"
    if kind == "q":
        fill, stroke, rx = COL["cyan_soft"], COL["cyan"], 14
    elif kind == "start":
        fill, stroke, rx = COL["green"], COL["green"], hgt / 2
    elif kind == "ok":
        fill, stroke, rx = COL["green_soft"], COL["green"], hgt / 2
    elif kind == "warn":
        fill, stroke, rx = COL["amber_soft"], COL["amber"], hgt / 2
    elif kind == "bad":
        fill, stroke, rx = COL["red_soft"], COL["red"], hgt / 2
    color = "#ffffff" if kind == "start" else COL["ink"]
    svg = f'<rect x="{x}" y="{y}" width="{w}" height="{hgt}" rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="2"/>'
    ty = y + PAD + LH - 5
    for i, ln in enumerate(lines):
        svg += f'<text x="{x + w / 2}" y="{ty + i * LH}" text-anchor="middle" fill="{color}" font-weight="{weight}">{html.escape(ln)}</text>'
    return svg, hgt


def arrow(points, label=None, label_at=None):
    d = "M" + " L".join(f"{x},{y}" for x, y in points)
    svg = f'<path d="{d}" fill="none" stroke="{COL["ink"]}" stroke-width="2" marker-end="url(#ah)"/>'
    if label:
        lx, ly = label_at
        svg += (f'<rect x="{lx - 18}" y="{ly - 11}" width="36" height="20" rx="10" fill="{COL["bg"]}" stroke="{COL["line"]}"/>'
                f'<text x="{lx}" y="{ly + 4}" text-anchor="middle" font-size="12" font-weight="700" fill="{COL["muted"]}">{label}</text>')
    return svg


def chart_svg(title, steps, note=""):
    y = 70
    body = ""
    pending_side_return = None   # (x_mid_bottom, y_bottom) of a side box that continues into the next spine step
    for i, st in enumerate(steps):
        kind = "start" if i == 0 else ("q" if isinstance(st, Q) else (st.kind if isinstance(st, End) else "action"))
        lines = wrap(st.text, 38)
        svg, hgt = box(SX, y, SW, lines, kind)
        if i > 0:
            prev_bottom = y - GAP
            lbl = None
            prev = steps[i - 1]
            if isinstance(prev, Q):
                lbl = "No" if prev.yes is not None else "Yes"
            body += arrow([(SX + SW / 2, prev_bottom + 2), (SX + SW / 2, y - 3)], lbl, (SX + SW / 2 - 40, prev_bottom + GAP / 2))
        if pending_side_return:
            mx, my = pending_side_return
            body += (f'<path d="M{mx},{my + 2} L{mx},{y - GAP / 2} L{SX + SW / 2 + 1},{y - GAP / 2}" fill="none" '
                     f'stroke="{COL["ink"]}" stroke-width="2"/>')
            pending_side_return = None
        body += svg
        if isinstance(st, Q):
            side = st.no if st.no is not None else st.yes
            lbl = "No" if st.no is not None else "Yes"
            slines = wrap(side.text, 34)
            skind = side.kind if side.kind != "action" else "action"
            ssvg, shgt = box(XX, y, XW, slines, skind)
            body += arrow([(SX + SW + 2, y + hgt / 2), (XX - 3, y + hgt / 2)], lbl, (SX + SW + (XX - SX - SW) / 2, y + hgt / 2 - 16))
            body += ssvg
            if side.then == "continue":
                pending_side_return = (XX + XW / 2, y + shgt)
            hgt = max(hgt, shgt)
        y += hgt + GAP
    height = y - GAP + 30
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {height}" width="{W}" height="{height}" '
            f'font-family="-apple-system, Segoe UI, Roboto, Helvetica, Arial, sans-serif" font-size="15">'
            f'<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
            f'<path d="M0,0 L10,5 L0,10 z" fill="{COL["ink"]}"/></marker></defs>'
            f'<rect width="{W}" height="{height}" fill="{COL["bg"]}"/>'
            f'<text x="{SX}" y="36" font-size="22" font-weight="800" fill="{COL["ink"]}">{html.escape(title)}</text>'
            f'<text x="{W - 20}" y="36" text-anchor="end" font-size="12" fill="{COL["muted"]}">BaseStation · yes/no guide</text>')
    foot = ""
    if note:
        foot = f'<text x="{SX}" y="{height - 10}" font-size="12" fill="{COL["muted"]}">{html.escape(note)}</text>'
    return head + body + foot + "</svg>"


def charts(host, halow):
    return [
        ("flowchart-reach-node", "Can I reach the BaseStation node?", [
            A("Start: you want the Command Center, maps or Mesher"),
            Q("Is your phone or laptop on BaseStation900's Wi-Fi or HaLow?",
              no=Side("Join it. No BaseStation900 in range? Skip to the LoRa chart: the node still answers over radio.", kind="warn")),
            Q(f"Does http://{host}/ open in the browser?",
              no=Side("Check the address on the node's Network page, or try http://basestation.local/. Still nothing: the node or BaseStation900 is down. Use LoRa.", kind="bad")),
            Q("In Sideband or Ratspeak, is 'BaseStation Pi' listed in Peers?",
              no=Side(f"Turn on the local-network interface, or add a TCP client interface to {host} port 4242, then Announce and wait 30 s.", then="continue")),
            Q("Send !ping to BaseStation Pi. Did it answer?",
              no=Side("Open the node's Network page: is Mesher up? Ask it to Announce (Mesh tile), then try again.", kind="warn")),
            End("You are on the Primary tier: everything works, full speed."),
        ], "Printed copy lives in the node's Manuals; the live version is at /manuals/clients/"),
        ("flowchart-pace-tier", "Which tier am I on, and what can I send?", [
            A("Start: pick the best link you have right now"),
            Q("Can you reach BaseStation900 (its Wi-Fi, or HaLow through a bridge or dongle) and open the node's page?",
              yes=Side("P / A tier. Everything on Wi-Fi; on HaLow skip video. Messaging, maps, Mesher dashboard, boards all work.", kind="ok")),
            Q("Is your RNode attached (BLE or USB) and does 'BaseStation Pi' appear in Peers?",
              yes=Side("C tier: LoRa. Text only, no images (one photo blocks everyone for minutes). Set the node as propagation node: messages queue and sync later.", kind="ok")),
            Q("Is the RNode on and showing a GPS fix?",
              no=Side("Power it, give the antenna sky, wait for the fix.", then="continue")),
            End("E tier: beacon only. Your position goes out on the hour; nobody can reply. Follow the rally plan on paper.", kind="warn"),
        ], "The node is a transport node: the same LXMF address works on every tier."),
        ("flowchart-message-stuck", "My message is not getting through", [
            A("Start: a message sits at 'sending' or never arrives"),
            Q("Is the recipient (or BaseStation Pi) in your Peers list with a path?",
              no=Side("Announce, wait 30 s. Still missing: request the path (long-press the peer). On LoRa, move for a better signal.", then="continue")),
            Q("Are you on LoRa right now (no Wi-Fi, no HaLow)?",
              yes=Side("Send text only and keep it short. Delivery takes a few seconds per message; wait before resending.", then="continue")),
            Q("Is the propagation node set to BaseStation Pi and 'try propagation if direct fails' on?",
              no=Side(f"Set it: LXMF Propagation, node {PROP[:8]}… (pick it from the announced list). Then send again.", then="continue")),
            Q("Did the message reach 'sent' (handed to the propagation node)?",
              no=Side("The node is not hearing you: check its Network page, radio noise and airtime. Try again from closer.", kind="bad")),
            End("Delivered or queued: the recipient gets it the next time they sync with the node.", kind="ok"),
        ], "Ratspeak: messages to the node work without any of this; it carries the key in its contact card."),
    ]


# ------------------------------------------------------------------ pages --

CSS = """
*{box-sizing:border-box}html,body{margin:0;background:#f3eee2;color:#12211a;font:17px/1.5 -apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}

.top{display:flex;align-items:center;gap:12px;padding:12px 16px;border-bottom:2px solid #1d7a3f}.top b{font-size:18px}.top small{color:#5d6b61;display:block;line-height:1.1}
.wrap{max-width:860px;margin:0 auto;padding:16px}h1{font-size:28px;margin:10px 0 4px}h2{font-size:21px;margin:26px 0 8px}h3{font-size:17px;margin:16px 0 6px}
.lead{color:#5d6b61;margin:0 0 14px}.nav{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 18px}.nav a{display:inline-flex;align-items:center;min-height:44px;padding:0 14px;border:1px solid #d6cfbd;border-radius:10px;background:#fbf8f0;color:#12211a;text-decoration:none;font-weight:700}
.nav a.on{background:#1d7a3f;color:#e9f7ea;border-color:#155c30}.card{background:#fbf8f0;border:1px solid #d6cfbd;border-radius:12px;padding:14px 16px;margin:12px 0}
ol li,ul li{margin:8px 0}code,kbd{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.92em;background:#e9e2d0;padding:1px 6px;border-radius:6px}
a{color:#0a97b7}.check{border-left:4px solid #1d7a3f;padding-left:12px}.amber{color:#d98c0a;font-weight:600}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px}
.tile{display:block;padding:16px;border-radius:12px;background:#1d7a3f;color:#e9f7ea;text-decoration:none;min-height:96px}.tile b{display:block;font-size:19px}.tile span{opacity:.9;font-size:14px}
@media(prefers-color-scheme:dark){.tile{background:#0f2a18;color:#2ee36a;border:1px solid #2ee36a}}
.chart{margin:14px 0}.chart svg{width:100%;height:auto;display:block;border-radius:12px;border:1px solid #d6cfbd}.print{font-size:14px;color:#5d6b61}
@media print{.top,.nav,.print{display:none}.chart{page-break-inside:avoid}}
@media(prefers-color-scheme:dark){html,body{background:#000;color:#d9f2dd}.card{background:#0d1410;border-color:#1f2b23}a{color:#27e4ff}code,kbd{background:#0f2a18;color:#9df5b4}.top{border-color:#2ee36a}.nav a{background:#0d1410;border-color:#1f2b23;color:#d9f2dd}.nav a.on{background:#0f2a18;color:#2ee36a;border-color:#2ee36a}.check{border-color:#2ee36a}}
"""

NAV = [("index", "Client kit"), ("flowcharts", "Flowcharts"), ("sideband-android", "Sideband Android"),
       ("sideband-desktop", "Sideband desktop"), ("ratspeak", "Ratspeak"), ("halow-laptop", "HaLow laptop"),
       ("halow-bridge", "HaLow pocket bridge")]


def shell(key, title, body):
    nav = "".join(f'<a class="{"on" if k == key else ""}" href="{k}.html">{html.escape(t)}</a>' for k, t in NAV)
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)} · BaseStation client kit</title><style>{CSS}</style></head><body>'
            f'<div class="top"><span><b>BaseStation</b><small>client kit</small></span></div><div class="wrap"><nav class="nav">{nav}</nav>'
            f'{body}<p class="print">BaseStation client kit · served from the node\'s SD card at /manuals/clients/ · no login, no internet.</p></div></body></html>')


def checks(host):
    return f"""<h2>The three checks</h2><div class="card check"><ol>
<li><b>Console opens.</b> On BaseStation900's network, open <a href="http://{host}/">http://{host}/</a>. You should see the BaseStation sign-in page. (On LoRa only, skip this one.)</li>
<li><b>The node is in Peers.</b> In your app, <b>BaseStation Pi</b> appears in the peers or announces list. If not, press Announce in your app and wait 30 seconds; on LoRa, wait for the node's own announce (every 30 minutes) or request the path.</li>
<li><b>A message round-trips.</b> Open a conversation with BaseStation Pi and send <code>!ping</code>. The node answers within seconds on Wi-Fi, within about a minute on LoRa. <code>!help</code> lists what else it answers.</li></ol></div>"""


def radio_card():
    f, b, s, c = RADIO
    return f"""<div class="card"><h3>The one radio standard</h3><p>Every BaseStation radio uses <b>{f}</b>, bandwidth <b>{b}</b>, spreading factor <b>{s}</b>, coding rate <b>{c}</b>. In Ratspeak that is region <b>Americas</b>, preset <b>Medium Fast</b>, the defaults. Never "reach farther" by changing the spreading factor: a radio on other settings simply vanishes from the mesh. Range comes from relays, not from SF12.</p></div>"""


def pages(host, halow):
    tcp = f"{host} port 4242"
    return {
        "index": ("Client kit", f"""
<h1>Get a device onto the BaseStation mesh</h1><p class="lead">Pick your device. Each page takes about ten minutes and ends with the same three checks. No command line anywhere.</p>
<div class="grid">
<a class="tile" href="sideband-android.html"><b>Sideband on Android</b><span>Phone with an RNode over Bluetooth, plus Wi-Fi. The everyday kit.</span></a>
<a class="tile" href="sideband-desktop.html"><b>Sideband on a laptop</b><span>Mac or Linux with the RNode on USB.</span></a>
<a class="tile" href="ratspeak.html"><b>Ratspeak</b><span>Phone or desktop. Simplest radio setup: the defaults are the standard.</span></a>
<a class="tile" href="halow-laptop.html"><b>Laptop with a HaLow dongle</b><span>Long-range Wi-Fi to BaseStation900, then any app.</span></a>
<a class="tile" href="halow-bridge.html"><b>Phone behind a pocket HaLow bridge</b><span>The bridge talks HaLow; the phone talks normal Wi-Fi to the bridge.</span></a>
<a class="tile" href="flowcharts.html"><b>Yes/no flowcharts</b><span>Can I reach the node? Which tier am I on? Why is my message stuck?</span></a>
</div>
<h2>What you are joining</h2><div class="card"><p>The BaseStation Pi is a Reticulum transport node. It speaks LoRa (radio), Wi-Fi and HaLow at once, so the same address, <code>{LXMF}</code>, reaches it from any of them. Its propagation node (<code>{PROP}</code>) stores messages for people who are out of range and hands them over when they are back.</p>
<p>The node's current address on BaseStation900's network is <b>{host}</b> (also <code>basestation.local</code> on Wi-Fi). Its Reticulum TCP entry is <code>{tcp}</code>. Both are on the node's Network page with QR codes.</p></div>
{radio_card()}
<h2>PACE in one line each</h2><div class="card"><ul>
<li><b>P</b> Primary: BaseStation900 Wi-Fi. Everything, full speed.</li>
<li><b>A</b> Alternate: HaLow through BaseStation900. Messaging, maps, Mesher, boards. No video.</li>
<li><b>C</b> Contingency: LoRa through your RNode. Text, positions, store-and-forward mail. Think mail, not chat.</li>
<li><b>E</b> Emergency: the BaseStation beacon alone. Your position goes out; nobody can answer. Rally points on paper.</li></ul></div>
{checks(host)}"""),
        "flowcharts": ("Flowcharts", f"""
<h1>Yes/no flowcharts</h1><p class="lead">Three decisions people hit in the field. Follow the arrows; each box is one thing to check or do. Print this page (it fits on three sheets) and keep it with the radio.</p>
<p class="print">Standalone images for printing: <a href="flowchart-reach-node.svg">reach the node</a> · <a href="flowchart-pace-tier.svg">which tier</a> · <a href="flowchart-message-stuck.svg">message stuck</a>.</p>
%%CHARTS%%
<h2>Words used above</h2><div class="card"><ul>
<li><b>Peers</b>: the list of nodes your app has heard announce. Sideband calls it Announces or Peers; Ratspeak calls it Peers.</li>
<li><b>Announce</b>: your app shouting its address so others learn the path. Free on Wi-Fi, costs airtime on LoRa, so the node relays LAN announces to the radio slowly on purpose.</li>
<li><b>Path</b>: the route your app knows to a destination. No path, no delivery. Request one from the peer's menu.</li>
<li><b>Propagation node</b>: the node's mailbox. Messages that cannot be delivered directly wait there until the recipient syncs.</li></ul></div>"""),
        "sideband-android": ("Sideband on Android", f"""
<h1>Sideband on Android</h1><p class="lead">The everyday kit: a phone, Sideband, and a Heltec V4 RNode paired over Bluetooth. Wi-Fi gets you the fast tier; the RNode keeps you reachable when Wi-Fi is gone.</p>
<h2>1. Install</h2><div class="card"><p>Sideband by Mark Qvist, from F-Droid, Google Play or the APK on GitHub (markqvist/Sideband). First start creates your identity and your LXMF address; back it up later from Settings.</p></div>
<h2>2. Wi-Fi and HaLow (tiers P and A)</h2><div class="card"><ol>
<li>Join <b>BaseStation900</b>'s Wi-Fi (or the pocket bridge's Wi-Fi if you are on HaLow).</li>
<li>Sideband <b>Settings › Connectivity</b>: turn on <b>Connect via local WiFi/Ethernet</b>. This is auto-discovery; it finds the node on the same network with nothing typed.</li>
<li>Also turn on <b>Connect via TCP</b> and enter host <code>{host}</code>, port <code>4242</code>. This is the deterministic path: it works even where auto-discovery does not pass (some HaLow bridges filter it).</li></ol></div>
<h2>3. The RNode over Bluetooth (tier C)</h2><div class="card"><ol>
<li>Power the RNode. Pair it in Android's Bluetooth settings first (the Heltec shows up as <b>RNode XXXX</b>; use the PIN on its screen).</li>
<li>Sideband <b>Settings › Connectivity</b>: turn on <b>Connect via RNode</b>, choose the paired RNode under <b>RNode device</b> (Bluetooth), and set the radio exactly to the standard below.</li>
<li>TX power 17 dBm is plenty with the stock antenna. Leave the interface on; Sideband keeps all its interfaces live and uses whichever has a path.</li></ol></div>
{radio_card()}
<h2>4. Add the node and its mailbox</h2><div class="card"><ol>
<li><b>Conversations › +</b>, scan the Sideband QR from the node's Network or Radio page (it encodes <code>lxma://{LXMF}</code>), or paste the address. Name it BaseStation Pi.</li>
<li><b>Settings › LXMF Propagation</b>: set the propagation node to the BaseStation Pi entry (hash begins <code>{PROP[:8]}</code>; it appears in the list once you have heard the node announce). Turn on <b>Try propagation if direct delivery fails</b> and leave auto-sync on.</li>
<li>Press <b>Announce</b> once so the node learns you.</li></ol></div>
<h2>5. Field manners on LoRa</h2><div class="card"><ul>
<li>Text only. A 200-byte message takes under a second of airtime; a photo takes minutes and blocks everyone.</li>
<li>Do not spam Announce. Once after setup, once when you arrive somewhere new.</li>
<li>Out of range? Write the message anyway. It queues and syncs through the node's mailbox when the radio hears it again.</li>
<li>Sideband's map shows the node's position and your own; the node's <a href="http://{host}/maps/">offline map</a> is the better map when you have Wi-Fi.</li></ul></div>
{checks(host)}"""),
        "sideband-desktop": ("Sideband on a laptop", f"""
<h1>Sideband on a laptop</h1><p class="lead">Mac or Linux, the RNode on a USB cable. Same setup as Android, with a serial port instead of Bluetooth.</p>
<h2>1. Install</h2><div class="card"><p>Python 3 and <code>pip install sbapp</code>, then run <code>sideband</code>. (Pre-built desktop packages also exist on GitHub, markqvist/Sideband, Releases.) First start creates your identity.</p></div>
<h2>2. Wi-Fi and HaLow</h2><div class="card"><ol>
<li>Join BaseStation900's Wi-Fi, or plug the HaLow dongle in and join HaLow (see the <a href="halow-laptop.html">HaLow laptop</a> page).</li>
<li><b>Settings › Connectivity</b>: turn on <b>Connect via local WiFi/Ethernet</b>, and <b>Connect via TCP</b> with host <code>{host}</code>, port <code>4242</code>.</li></ol></div>
<h2>3. The RNode on USB</h2><div class="card"><ol>
<li>Plug the Heltec V4 in with a data cable (charge-only cables give you nothing: no port appears). The port is <code>/dev/cu.usbmodemXXXX</code> on a Mac, <code>/dev/ttyACM0</code> on Linux.</li>
<li><b>Settings › Connectivity › Connect via RNode</b>: choose the port, set the standard radio below, TX power 17.</li>
<li>If the port vanished after a replug, press the board's RST button or replug; macOS sometimes leaves a half-enumerated device behind.</li></ol></div>
{radio_card()}
<h2>4. Node and mailbox</h2><div class="card"><p>As on Android: add <code>lxma://{LXMF}</code> as a conversation, set the propagation node to BaseStation Pi (<code>{PROP[:8]}…</code>), turn on <b>Try propagation if direct delivery fails</b>, announce once.</p>
<p class="amber">Only one program can own the RNode's USB port. Quit Ratspeak or any rnsd before starting Sideband with the same RNode.</p></div>
{checks(host)}"""),
        "ratspeak": ("Ratspeak", f"""
<h1>Ratspeak</h1><p class="lead">Phone (Android) or desktop. The least setup of all: Ratspeak's default radio preset <em>is</em> the BaseStation standard, and its contact card carries the node's key, so messages to the node work before any announce.</p>
<h2>1. Install and radio</h2><div class="card"><ol>
<li>Install Ratspeak (ratspeak.org, or the APK from its GitHub releases).</li>
<li><b>Settings › Reticulum interfaces › RNode</b>: on Android pick the RNode over Bluetooth (pair it in Android settings first, PIN on the board's screen); on desktop pick the USB port.</li>
<li>Region <b>Americas</b>, preset <b>Medium Fast</b>. That is 915 MHz, 250 kHz, SF9, CR 4:5, 17 dBm: the standard. Leave the preset alone; it overrides anything typed under it.</li></ol></div>
<h2>2. Wi-Fi and HaLow</h2><div class="card"><p>On BaseStation900's network, add a <b>TCP client</b> interface to <code>{host}</code> port <code>4242</code> and switch it on. Ratspeak then reaches the node over Wi-Fi or HaLow and keeps the radio for when those are gone.</p></div>
<h2>3. Add the node</h2><div class="card"><ol>
<li><b>Contacts › scan</b>, and scan the <b>Ratspeak</b> QR on the node's Network or Radio page. It is Ratspeak's own contact card (name, address, identity, public key); the Sideband code will not scan here.</li>
<li>Press <b>Announce</b> once. The node appears in <b>Peers</b> as BaseStation Pi within a minute over LoRa, seconds over Wi-Fi.</li>
<li>Open the chat and send <code>!ping</code>. <code>!help</code> lists the node's commands: status, where, boards when enabled.</li></ol></div>
<h2>4. Field manners</h2><div class="card"><ul><li>Text only on LoRa. Short messages. One announce per arrival, not per minute.</li><li>Ratspeak has no propagation mailbox of its own; a message to someone out of range waits on your phone until a path appears. For store-and-forward through the node, use Sideband.</li></ul></div>
{checks(host)}"""),
        "halow-laptop": ("Laptop with a HaLow dongle", f"""
<h1>Laptop with a HaLow dongle</h1><p class="lead">HaLow (802.11ah, 900 MHz) is Wi-Fi with kilometres of reach at a fraction of the speed. Phones cannot speak it; a laptop can, with a USB dongle. BaseStation900 is the HaLow access point.</p>
<h2>1. Join HaLow</h2><div class="card"><ol>
<li>Plug the HaLow dongle in and install its driver or utility (it comes with the dongle; keep the installer on the Files share so it is available offline).</li>
<li>Join BaseStation900's HaLow network: <b>{html.escape(halow)}</b>. The password is the one on the station's label.</li>
<li>Check you got an address from BaseStation900 (the dongle utility or your OS network panel). BaseStation900 bridges HaLow and Wi-Fi onto one network, so you are now on the same LAN as the node.</li></ol></div>
<h2>2. Reach the node</h2><div class="card"><ol>
<li>Open <a href="http://{host}/">http://{host}/</a>. The Command Center, the map, Kiwix and Kavita all work; expect page loads of a few seconds and skip video.</li>
<li>Set up your messenger as on the <a href="sideband-desktop.html">Sideband desktop</a> or <a href="ratspeak.html">Ratspeak</a> page. Auto-discovery usually passes through BaseStation900's bridge; if the node does not appear in Peers within a minute, the TCP interface to <code>{host}</code> port <code>4242</code> is the one that works.</li></ol></div>
<h2>3. Antennas</h2><div class="card"><p class="amber">HaLow shares the 900 MHz band with the LoRa channel at 915.0 MHz. Keep the HaLow dongle and any RNode a few metres apart, and keep BaseStation900's HaLow channels at the band edges (below 909 or above 919 MHz). A HaLow transmitter next to an RNode deafens it.</p></div>
{checks(host)}"""),
        "halow-bridge": ("Phone behind a pocket HaLow bridge", f"""
<h1>Phone behind a pocket HaLow bridge</h1><p class="lead">A pocket bridge is a small battery box that talks HaLow to BaseStation900 on one side and ordinary Wi-Fi to your phone on the other. The phone never knows HaLow exists.</p>
<h2>1. Bring the bridge up</h2><div class="card"><ol>
<li>Charge it, switch it on, and let it join BaseStation900's HaLow network <b>{html.escape(halow)}</b> (set once in the bridge's own admin page; the password is on the station's label).</li>
<li>On the phone, join the <b>bridge's own Wi-Fi</b> (its name and password are on the bridge).</li>
<li>Open <a href="http://{host}/">http://{host}/</a>. If the Command Center loads, the whole path works: phone › bridge › HaLow › BaseStation900 › node.</li></ol></div>
<h2>2. Messaging</h2><div class="card"><ol>
<li>Set up Sideband as on the <a href="sideband-android.html">Android page</a>, or Ratspeak as on <a href="ratspeak.html">its page</a>.</li>
<li>Many pocket bridges do not pass the multicast that auto-discovery uses. If BaseStation Pi does not show in Peers after an announce, rely on the <b>TCP client</b> interface to <code>{host}</code> port <code>4242</code>; it crosses any bridge.</li>
<li>Keep the RNode paired as well. When you walk out of HaLow range, Sideband falls back to the radio by itself.</li></ol></div>
<h2>3. What to expect</h2><div class="card"><ul><li>Throughput is a few hundred kbit/s to a few Mbit/s: messaging, the map, Mesher's dashboard and Kiwix articles are fine; video and big downloads are not.</li><li>The bridge's battery is the weak link. Carry the charger; the RNode outlasts it.</li></ul></div>
{checks(host)}"""),
    }


def build(host, halow, out):
    os.makedirs(out, exist_ok=True)
    svgs = {}
    for key, title, steps, note in charts(host, halow):
        svg = chart_svg(title, steps, note)
        svgs[key] = svg
        with open(os.path.join(out, key + ".svg"), "w") as fh:
            fh.write(svg)
    written = list(svgs)
    for key, (title, body) in pages(host, halow).items():
        if key == "flowcharts":
            body = body.replace("%%CHARTS%%", "".join(f'<div class="chart">{s}</div>' for s in svgs.values()))
        with open(os.path.join(out, key + ".html"), "w") as fh:
            fh.write(shell(key, title, body))
        written.append(key)
    return written


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="basestation.local", help="the node's address on the HaLow router's network")
    ap.add_argument("--halow", default="BaseStation900 HaLow (name on the router's label)", help="HaLow network name")
    ap.add_argument("--out", default=os.path.join(HERE, "out"))
    a = ap.parse_args()
    for w in build(a.host, a.halow, a.out):
        print("wrote", w)

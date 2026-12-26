"""Phone link: a tiny LAN web page to type/paste text into the device and copy text off it.

Only reachable with a random token in the URL, only while the app runs, and it stops itself
after 15 minutes without use.
"""
import html, json, secrets, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import sysinfo

PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>WAVE · {title}</title>
<style>
:root{{--c:#f5f5f7;--v:#a0a0a6}}
*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;background:radial-gradient(120% 80% at 70% 0%,#1c1c1f 0%,#000 60%);
color:#f5f5f7;font:16px/1.4 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;padding:20px}}
h1{{font-size:20px;margin:0 0 4px;font-weight:600}}
.sub{{color:#8e8e93;font-size:13px;margin-bottom:18px}}
.wave{{height:2px;border-radius:1px;background:linear-gradient(90deg,#f5f5f7,#f5f5f700);margin:10px 0 18px;width:96px}}
textarea{{width:100%;min-height:140px;border-radius:14px;border:1px solid #2e2e32;background:#0c0c0d;color:#f5f5f7;
padding:12px;font:15px ui-monospace,SFMono-Regular,Menlo,monospace;resize:vertical}}
textarea:focus{{outline:none;border-color:#8e8e93;box-shadow:0 0 0 3px #ffffff14}}
.row{{display:flex;gap:10px;align-items:center;margin:12px 0 26px;flex-wrap:wrap}}
button{{border:0;border-radius:12px;padding:12px 20px;font-weight:600;font-size:15px;cursor:pointer;
background:#f2f2f4;color:#060607}}
button.ghost{{background:#1c1c1f;color:#e5e5ea;border:1px solid #2e2e32}}
label{{color:#a4a4aa;font-size:14px}}
pre{{white-space:pre-wrap;word-break:break-all;background:#0c0c0d;border:1px solid #232326;border-radius:14px;
padding:12px;font:12px ui-monospace,Menlo,monospace;color:#d1d1d6;max-height:40vh;overflow:auto}}
.ok{{color:#66d68c;font-size:14px}}
a.lnk{{display:block;margin:8px 0;padding:12px 14px;border-radius:12px;background:#0c0c0d;border:1px solid #2e2e32;
color:var(--c);text-decoration:none;word-break:break-all;font-size:14px}}
</style></head><body>
<h1>{title}</h1><div class="sub">CardputerZero · WAVE OS</div><div class="wave"></div>
<textarea id="t" placeholder="Type or paste here…" autofocus></textarea>
<div class="row"><button onclick="send()">Send to device</button>
<label><input type="checkbox" id="e"> press Enter after</label><span id="s" class="ok"></span></div>
<div id="lk" style="display:none;margin:0 0 22px"><b>Links on the device</b><div id="ll"></div></div>
<div class="row" style="margin-bottom:8px"><b>From the device</b>
<button class="ghost" onclick="copy()">Copy</button><button class="ghost" onclick="load()">Refresh</button></div>
<pre id="f">…</pre>
<script>
const base=location.pathname.replace(/\\/$/,'');
async function send(){{const t=document.getElementById('t');if(!t.value)return;
 const r=await fetch(base+'/send',{{method:'POST',headers:{{'Content-Type':'application/json'}},
 body:JSON.stringify({{text:t.value,enter:document.getElementById('e').checked}})}});
 document.getElementById('s').textContent=r.ok?'Sent ✓':'Failed';if(r.ok)t.value='';
 setTimeout(()=>document.getElementById('s').textContent='',2500)}}
async function load(){{const r=await fetch(base+'/share');document.getElementById('f').textContent=await r.text();
 try{{const l=await (await fetch(base+'/links')).json();const ll=document.getElementById('ll');ll.innerHTML='';
 for(const u of l.reverse()){{const a=document.createElement('a');a.className='lnk';a.href=u;a.target='_blank';
 a.rel='noopener';a.textContent=u;ll.appendChild(a)}}
 document.getElementById('lk').style.display=l.length?'block':'none'}}catch(e){{}}}}
function copy(){{const v=document.getElementById('f').textContent;
 if(navigator.clipboard)navigator.clipboard.writeText(v);else{{const a=document.createElement('textarea');a.value=v;
 document.body.appendChild(a);a.select();document.execCommand('copy');a.remove()}}}}
load();
</script></body></html>"""


def _emulator_forward():
    """In the CardputerZero emulator the guest is behind NAT: the emulator forwards a port on the
    host's 127.0.0.1 to the phone-link port and passes it as cp0emu.phone=HOST:PORT."""
    try:
        with open("/proc/cmdline") as f:
            for part in f.read().split():
                if part.startswith("cp0emu.phone="):
                    return part.split("=", 1)[1]
    except OSError:
        pass
    return None


def in_emulator():
    try:
        with open("/proc/cmdline") as f:
            return "cp0emu=1" in f.read().split()
    except OSError:
        return False


class PhoneLink:
    def __init__(self, app, on_text, share=None, title="Phone link", port=8765, links=None, get_hook=None):
        self.app, self.on_text, self.share, self.title, self.port = app, on_text, share, title, port
        self.links = links
        # get_hook(handler, parts) serves extra pages (parts = the path after the token);
        # it returns True when it answered
        self.get_hook = get_hook
        self.token = secrets.token_urlsafe(6)
        self.server = None
        self.last_use = time.time()

    def start(self):
        fwd = _emulator_forward()
        ip = sysinfo.ip_address()
        if not ip and not fwd:
            return None
        if not self.server:
            link = self

            class H(BaseHTTPRequestHandler):
                def log_message(self, *a):
                    pass

                def _ok(self, body, ctype="text/html; charset=utf-8", code=200):
                    b = body.encode() if isinstance(body, str) else body
                    self.send_response(code)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(b)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(b)

                def _path_ok(self):
                    parts = self.path.split("?")[0].strip("/").split("/")
                    if not parts or parts[0] != link.token:
                        self._ok("not found", "text/plain", 404)
                        return None
                    link.last_use = time.time()
                    return parts[1] if len(parts) > 1 else ""

                def do_GET(self):
                    sub = self._path_ok()
                    if sub is None:
                        return
                    if link.get_hook:
                        parts = self.path.split("?")[0].strip("/").split("/")[1:]
                        try:
                            if link.get_hook(self, parts):
                                return
                        except (BrokenPipeError, ConnectionResetError):
                            return
                        except Exception as e:
                            self._ok(f"error: {e}", "text/plain", 500)
                            return
                        if parts:
                            self._ok("not found", "text/plain", 404)
                            return
                    if sub == "share":
                        try:
                            txt = link.share() if link.share else ""
                        except Exception as e:
                            txt = f"({e})"
                        self._ok(txt, "text/plain; charset=utf-8")
                    elif sub == "links":
                        try:
                            urls = [u for u in (link.links() if link.links else [])
                                    if u.startswith(("http://", "https://"))][-12:]
                        except Exception:
                            urls = []
                        self._ok(json.dumps(urls), "application/json")
                    else:
                        self._ok(PAGE.format(title=html.escape(link.title)))

                def do_POST(self):
                    sub = self._path_ok()
                    if sub is None:
                        return
                    try:
                        n = min(max(int(self.headers.get("Content-Length") or 0), 0), 256 * 1024)
                    except ValueError:
                        n = 0
                    try:
                        data = json.loads(self.rfile.read(n) or b"{}")
                    except ValueError:
                        data = {}
                    if sub == "send" and isinstance(data.get("text"), str):
                        link.on_text(data["text"], bool(data.get("enter")))
                        self._ok("ok", "text/plain")
                    else:
                        self._ok("bad request", "text/plain", 400)

            for port in range(self.port, self.port + 20):
                try:
                    self.server = ThreadingHTTPServer(("0.0.0.0", port), H)
                    self.port = port
                    break
                except OSError:
                    continue
            if not self.server:
                return None
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
            threading.Thread(target=self._idle_watch, daemon=True).start()
        self.last_use = time.time()
        if fwd and self.port == 8765:
            return f"http://{fwd}/{self.token}"
        return f"http://{ip}:{self.port}/{self.token}"

    def _idle_watch(self):
        while self.server:
            time.sleep(30)
            if time.time() - self.last_use > 900:
                self.stop()

    def stop(self):
        s, self.server = self.server, None
        if s:
            threading.Thread(target=s.shutdown, daemon=True).start()

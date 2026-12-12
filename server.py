#!/usr/bin/env python3
"""
padito — convierte un iPad viejo en macropad + tablero de widgets para tu Mac.

Solo usa la librería estándar de Python. Correr:  python3 server.py
Después abrir en Safari del iPad la URL que imprime la terminal e ingresar el PIN.
"""
import hashlib
import json
import plistlib
import os
import re
import secrets
import shutil
import tempfile
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ical  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(ROOT, "config.json")
EXAMPLE_CONFIG_PATH = os.path.join(ROOT, "config.example.json")
TOKENS_PATH = os.path.join(ROOT, ".tokens")
INDEX_PATH = os.path.join(ROOT, "static", "index.html")
PORT = int(os.environ.get("PADITO_PORT", "8765"))
ICON_DIR = os.path.join(ROOT, ".icons")
APP_DIRS = os.environ.get("PADITO_APP_DIRS", "/Applications:/System/Applications:/System/Applications/Utilities:~/Applications").split(":")

LOCK = threading.Lock()
PIN = "".join(secrets.choice("0123456789") for _ in range(6))
FAILED = {}          # ip -> [intentos, bloqueado_hasta]
PAIR_FAILS = {"total": 0}  # si hay demasiados errores en total, se apaga el emparejamiento hasta reiniciar
MAX_TOTAL_PAIR_FAILS = 30
STATE_CACHE = {"t": 0, "data": None}
WEATHER_CACHE = {"t": 0, "data": None}
MIC_SAVED = {"level": 75}
APPS_CACHE = {"t": 0, "apps": []}
APPS_LOCK = threading.Lock()
CAL_CACHE = {"t": 0, "events": [], "error": None}
CLIP_IMG = "/tmp/padito_clip.png"
UPLOAD_DIR = os.path.expanduser("~/Downloads/padito")
SKIP_APP_WORDS = ("uninstall", "helper", "updater", "installer", "migration", "boot camp")


# ---------------------------------------------------------------- utilidades
def load_config():
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_tokens():
    if not os.path.exists(TOKENS_PATH):
        return set()
    with open(TOKENS_PATH) as f:
        return {line.strip() for line in f if line.strip()}


def save_token(tok):
    with LOCK:
        with open(TOKENS_PATH, "a") as f:
            f.write(tok + "\n")
        os.chmod(TOKENS_PATH, 0o600)


def run(cmd, timeout=10):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except FileNotFoundError:
        return 127, "", "comando no encontrado: %s" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def osa(script):
    return run(["osascript", "-e", script])


def as_str(s):
    """Escapa un string para meterlo dentro de un literal de AppleScript."""
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def app_installed(name):
    return any(os.path.exists(os.path.join(d, name + ".app"))
               for d in ("/Applications", "/System/Applications",
                         os.path.expanduser("~/Applications")))


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


# ---------------------------------------------------------------- acciones
PLAYERS = [p for p in ("Spotify", "Music") if app_installed(p)]


MEDIA_KEYS = {"playpause": 16, "next": 17, "previous": 18}


def media_key(op):
    """Simula las teclas multimedia del teclado (▶︎⏸, ⏭, ⏮). Sirven para Spotify web, YouTube, etc."""
    js = ('ObjC.import("Cocoa");'
          '[0xa, 0xb].forEach(function (st) {'
          ' var ev = $.NSEvent.otherEventWithTypeLocationModifierFlagsTimestampWindowNumberContextSubtypeData1Data2('
          '  14, $.NSMakePoint(0, 0), st << 8, 0, 0, $(), 8, (%d << 16) | (st << 8), -1);'
          ' $.CGEventPost(0, ev.CGEvent); });' % MEDIA_KEYS[op])
    code, _, err = run(["osascript", "-l", "JavaScript", "-e", js])
    return code == 0, err


def media(op):
    verb = {"playpause": "playpause", "next": "next track",
            "previous": "previous track"}.get(op)
    if not verb:
        return False, "op de media inválida"
    # Si hay una app de música de escritorio abierta, la controlamos directo
    for p in PLAYERS:
        code, out, _ = osa('if application "%s" is running then return "yes"' % p)
        if code == 0 and out == "yes":
            code, _, err = osa('tell application "%s" to %s' % (p, verb))
            return code == 0, err
    # Spotify web / YouTube Music en el navegador: apretamos el botón del reproductor en la pestaña
    ok, err = browser_control(op)
    if ok or err != "sin_pestaña":
        STATE_CACHE["t"] = 0
        return ok, err
    # Último recurso: teclas multimedia del sistema
    ok, err = media_key(op)
    if ok:
        STATE_CACHE["t"] = 0
    return ok, err


def volume(op, value=None):
    if op == "up":
        s = "set volume output volume ((output volume of (get volume settings)) + 6)"
    elif op == "down":
        s = "set volume output volume ((output volume of (get volume settings)) - 6)"
    elif op == "mute":
        s = "set volume output muted (not (output muted of (get volume settings)))"
    elif op == "set":
        s = "set volume output volume %d" % max(0, min(100, int(value)))
    else:
        return False, "op de volumen inválida"
    code, _, err = osa(s)
    return code == 0, err


def mic_toggle():
    code, out, err = osa("input volume of (get volume settings)")
    if code != 0:
        return False, err
    level = int(out or 0)
    if level > 0:
        MIC_SAVED["level"] = level
        code, _, err = osa("set volume input volume 0")
    else:
        code, _, err = osa("set volume input volume %d" % MIC_SAVED["level"])
    return code == 0, err


MOD_MAP = {"cmd": "command", "command": "command", "shift": "shift",
           "alt": "option", "option": "option", "opt": "option",
           "ctrl": "control", "control": "control"}


def keys(action):
    mods = [MOD_MAP[m.lower()] + " down" for m in action.get("modifiers", [])
            if m.lower() in MOD_MAP]
    using = (" using {%s}" % ", ".join(mods)) if mods else ""
    if "key_code" in action:
        s = 'tell application "System Events" to key code %d%s' % (int(action["key_code"]), using)
    else:
        s = 'tell application "System Events" to keystroke %s%s' % (as_str(action["key"]), using)
    code, _, err = osa(s)
    return code == 0, err


def screenshot(mode):
    if mode == "clipboard":
        cmd = ["screencapture", "-x", "-c"]
    elif mode == "selection":
        cmd = ["screencapture", "-i", "-c"]
    else:
        path = os.path.expanduser(time.strftime("~/Desktop/padito %Y-%m-%d %H.%M.%S.png"))
        cmd = ["screencapture", "-x", path]
    code, _, err = run(cmd, timeout=60)
    return code == 0, err


def do_action(a):
    t = a.get("type")
    if t == "media":
        return media(a.get("op"))
    if t == "volume":
        return volume(a.get("op"), a.get("value"))
    if t == "mic":
        return mic_toggle()
    if t == "app":
        if a.get("path"):
            code, _, err = run(["open", a["path"]])
        elif find_app(a["name"]) or not a.get("fallback_url"):
            code, _, err = run(["open", "-a", a["name"]])
        else:  # la app no está instalada: abrimos la versión web
            code, _, err = run(["open", a["fallback_url"]])
        return code == 0, err
    if t == "url":
        code, _, err = run(["open", "-g", a["url"]] if a.get("background") else ["open", a["url"]])
        return code == 0, err
    if t == "shortcut":   # app Atajos de macOS
        code, _, err = run(["shortcuts", "run", a["name"]], timeout=120)
        if code != 0 and "find" in (err or "").lower():
            err = "No existe el atajo \"%s\" en la app Atajos de la Mac" % a["name"]
        if code == 0 and a.get("toggle_state"):  # estado recordado por padito (ej. No molestar)
            OPTIMISTIC[a["toggle_state"]] = not OPTIMISTIC.get(a["toggle_state"], False)
        return code == 0, err
    if t == "display":    # apagar / prender la pantalla
        if system_flags().get("asleep"):
            return wake_display()
        code, _, err = run(["pmset", "displaysleepnow"])
        return code == 0, err
    if t == "lock":       # bloquear; si ya está bloqueada, prende la pantalla para que aparezca el login
        if system_flags().get("locked"):
            ok, err = wake_display()
            return ok, err
        return keys({"key": "q", "modifiers": ["cmd", "ctrl"]})
    if t == "meet":
        return meet_toggle(a.get("op", "mic"))
    if t == "zoom":
        return zoom_toggle(a.get("op", "mic"))
    if t == "keys":
        return keys(a)
    if t == "screenshot":
        return screenshot(a.get("mode", "file"))
    if t == "sleep_display":  # compatibilidad con configs viejas
        return do_action({"type": "display"})
    if t == "applescript":
        code, _, err = osa(a["script"])
        return code == 0, err
    if t == "shell":
        code, _, err = run(["/bin/zsh", "-c", a["command"]], timeout=60)
        return code == 0, err
    return False, "tipo de acción desconocido: %s" % t


# ---------------------------------------------------------------- apps e íconos
def find_app(name):
    for d in APP_DIRS:
        p = os.path.join(os.path.expanduser(d), name + ".app")
        if os.path.exists(p):
            return p
    return None


def app_icon(path):
    """Extrae el ícono real de la app (.icns -> .png) y devuelve su URL, o None."""
    key = hashlib.sha1(path.encode()).hexdigest()[:16]
    png = os.path.join(ICON_DIR, key + ".png")
    if os.path.exists(png):
        return "/icons/%s.png" % key
    try:
        with open(os.path.join(path, "Contents", "Info.plist"), "rb") as f:
            info = plistlib.load(f)
    except Exception:
        return None
    res = os.path.join(path, "Contents", "Resources")
    names = [info.get("CFBundleIconFile"), info.get("CFBundleIconName"), "AppIcon", "app"]
    icns = None
    for n in names:
        if not n:
            continue
        cand = os.path.join(res, n if n.endswith(".icns") else n + ".icns")
        if os.path.exists(cand):
            icns = cand
            break
    if not icns:
        return None
    os.makedirs(ICON_DIR, exist_ok=True)
    code, _, _ = run(["sips", "-s", "format", "png", "-Z", "160", icns, "--out", png])
    return "/icons/%s.png" % key if code == 0 and os.path.exists(png) else None


def last_used(path):
    code, out, _ = run(["mdls", "-name", "kMDItemLastUsedDate", "-raw", path], timeout=5)
    return out if code == 0 and out and out != "(null)" else ""


def scan_apps():
    seen, apps = set(), []
    for d in APP_DIRS:
        d = os.path.expanduser(d)
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if not fn.endswith(".app"):
                continue
            name = fn[:-4]
            if name in seen or any(w in name.lower() for w in SKIP_APP_WORDS):
                continue
            seen.add(name)
            path = os.path.join(d, fn)
            apps.append({"name": name, "path": path, "used": last_used(path),
                         "image": app_icon(path)})
    # las que más usás primero, después alfabético
    apps.sort(key=lambda a: a["name"].lower())
    apps.sort(key=lambda a: a["used"], reverse=True)
    return apps


def get_apps(refresh=False):
    with APPS_LOCK:
        if refresh or not APPS_CACHE["apps"] or time.time() - APPS_CACHE["t"] > 600:
            APPS_CACHE.update(t=time.time(), apps=scan_apps())
        return APPS_CACHE["apps"]


def effective_pages(refresh=False):
    """Páginas del config + páginas automáticas (todas las apps de la Mac)."""
    pages = []
    for p in load_config().get("pages", []):
        p = dict(p)
        if p.get("auto_apps"):
            limit = int(p.get("limit", 200))
            p["buttons"] = [{"label": a["name"], "image": a["image"], "icon": "🧩",
                             "action": {"type": "app", "name": a["name"], "path": a["path"]}}
                            for a in get_apps(refresh)[:limit]]
        else:
            btns = []
            for b in p.get("buttons", []):
                b = dict(b)
                act = b.get("action", {})
                if act.get("type") == "app" and not b.get("image") and not b.get("emoji_only"):
                    path = find_app(act.get("name", ""))
                    if path:
                        b["image"] = app_icon(path)
                btns.append(b)
            p["buttons"] = btns
        pages.append(p)
    return pages



# ---------------------------------------------------------------- calendario
def get_calendar(force=False):
    cal = load_config().get("calendar") or {}
    urls = [u for u in (cal.get("ics_urls") or []) if u.strip().startswith("http")]
    if not urls:
        return {"events": [], "error": "sin_configurar"}
    now = time.time()
    if not force and now - CAL_CACHE["t"] < 300:
        return {"events": CAL_CACHE["events"], "error": CAL_CACHE["error"]}
    texts, err = [], None
    for u in urls:
        code, out, e = run(["curl", "-sfL", "--max-time", "15", u], timeout=20)
        if code == 0 and "BEGIN:VCALENDAR" in out:
            texts.append(out)
        else:
            err = "No pude bajar un calendario (revisá el link en config.json)"
    if texts:
        try:
            events = ical.upcoming(texts, days=int(cal.get("days", 7)), my_email=cal.get("my_email"))
            CAL_CACHE.update(t=now, events=events, error=err)
        except Exception as ex:  # no tirar abajo el server por un .ics raro
            print("  ✗ calendario: %s" % ex)
            CAL_CACHE.update(t=now, error="Error leyendo el calendario")
    else:
        CAL_CACHE.update(t=now, error=err)
    return {"events": CAL_CACHE["events"], "error": CAL_CACHE["error"]}


def join_event(eid):
    for ev in CAL_CACHE["events"]:
        if ev["id"] == eid and ev.get("link"):
            code, _, err = run(["open", ev["link"]])
            return code == 0, err
    return False, "Ese evento no tiene link de videollamada"


# ---------------------------------------------------------------- portapapeles
def clip_get_text():
    code, out, _ = run(["pbpaste"])
    return out if code == 0 else ""


def clip_set_text(text):
    try:
        p = subprocess.run(["pbcopy"], input=text, text=True, timeout=5)
        return p.returncode == 0, ""
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        return False, str(e)


def clip_get_image():
    """Si el portapapeles de la Mac tiene una imagen, la guarda como PNG y devuelve True."""
    script = ('try\n set d to the clipboard as «class PNGf»\non error\n return "none"\nend try\n'
              'set fh to open for access (POSIX file "%s") with write permission\n'
              'set eof fh to 0\nwrite d to fh\nclose access fh\nreturn "ok"' % CLIP_IMG)
    code, out, _ = osa(script)
    return code == 0 and out == "ok" and os.path.exists(CLIP_IMG)


def save_upload(data, filename):
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    ext = os.path.splitext(filename)[1].lower() or ".jpg"
    if ext not in (".jpg", ".jpeg", ".png", ".gif", ".heic", ".mov", ".mp4", ".pdf", ".txt"):
        ext = ".bin"
    path = os.path.join(UPLOAD_DIR, time.strftime("ipad %Y-%m-%d %H.%M.%S") + ext)
    with open(path, "wb") as f:
        f.write(data)
    # si es imagen, además la dejamos en el portapapeles
    cls = {".jpg": "JPEG picture", ".jpeg": "JPEG picture", ".png": "«class PNGf»"}.get(ext)
    if cls:
        osa('set the clipboard to (read (POSIX file "%s") as %s)' % (path, cls))
    return path


# ---------------------------------------------------------------- Claude rápido
def find_claude_cli():
    cfg = load_config().get("claude") or {}
    if cfg.get("cli_path"):
        return os.path.expanduser(cfg["cli_path"])
    found = shutil.which("claude")
    if found:
        return found
    for p in ("~/.claude/local/claude", "~/.local/bin/claude", "/opt/homebrew/bin/claude",
              "/usr/local/bin/claude"):
        p = os.path.expanduser(p)
        if os.path.exists(p):
            return p
    return None


def build_prompt(prompt, preset_index):
    presets = (load_config().get("claude") or {}).get("presets", [])
    if preset_index is not None:
        tpl = presets[int(preset_index)]["prompt"]
        if "{texto}" in tpl:
            prompt = tpl.replace("{texto}", prompt or "")
        else:
            prompt = tpl + ("\n\n" + prompt if prompt else "")
    if "{clipboard}" in prompt:
        prompt = prompt.replace("{clipboard}", clip_get_text()[:50000])
    return prompt.strip()


def ask_claude(prompt):
    cli = find_claude_cli()
    if not cli:
        return False, ("No encontré Claude Code en la Mac. Instalalo o usá "
                       "\"Abrir en la Mac\".")
    cfg = load_config().get("claude") or {}
    cmd = [cli, "-p", prompt, "--output-format", "text",
           "--disallowedTools", "Bash", "Edit", "Write", "NotebookEdit"]
    if cfg.get("model"):
        cmd += ["--model", cfg["model"]]
    workdir = tempfile.mkdtemp(prefix="padito-claude-")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300, cwd=workdir)
    except subprocess.TimeoutExpired:
        return False, "Claude tardó demasiado (más de 5 min)"
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "Claude devolvió un error").strip()[:500]
    return True, r.stdout.strip()


def open_claude_web(prompt):
    code, _, err = run(["open", "https://claude.ai/new?q=" + quote(prompt)])
    return code == 0, err


# ---------------------------------------------------------------- interruptores (estado de la Mac)
OPTIMISTIC = {"dnd": False}

# ---------------------------------------------------------------- aprobaciones de Claude Code
HOOK_TOKEN_PATH = os.path.join(ROOT, ".hook_token")
APPROVALS = {}            # id -> {"id", "tool", "title", "detail", "project", "created", "expires", "decision"}
APPROVALS_COND = threading.Condition()
IPAD_SEEN = {"t": 0}      # última vez que un iPad con padito abierto preguntó por aprobaciones


def hook_token():
    if not os.path.exists(HOOK_TOKEN_PATH):
        with open(HOOK_TOKEN_PATH, "w") as f:
            f.write(secrets.token_urlsafe(24))
        os.chmod(HOOK_TOKEN_PATH, 0o600)
    with open(HOOK_TOKEN_PATH) as f:
        return f.read().strip()


def describe_request(tool, inp):
    """Título y detalle legibles para la tarjeta del iPad."""
    inp = inp if isinstance(inp, dict) else {}
    short = lambda v, n=400: (str(v) if len(str(v)) <= n else str(v)[:n] + "…")
    home = os.path.expanduser("~")
    path = lambda p: str(p).replace(home, "~")
    if tool == "Bash":
        return "Ejecutar un comando", short(inp.get("command", "")), inp.get("description", "")
    if tool in ("Edit", "MultiEdit"):
        return "Editar un archivo", path(inp.get("file_path", "")), ""
    if tool == "Write":
        return "Crear o reescribir un archivo", path(inp.get("file_path", "")), ""
    if tool == "NotebookEdit":
        return "Editar un notebook", path(inp.get("notebook_path", "")), ""
    if tool == "Read":
        return "Leer un archivo", path(inp.get("file_path", "")), ""
    if tool == "WebFetch":
        return "Abrir una página web", short(inp.get("url", ""), 200), short(inp.get("prompt", ""), 160)
    if tool == "WebSearch":
        return "Buscar en la web", short(inp.get("query", ""), 200), ""
    if tool == "ExitPlanMode":
        return "Aprobar el plan y empezar a trabajar", short(inp.get("plan", ""), 600), ""
    if tool.startswith("mcp__"):
        parts = tool.split("__")
        server = parts[1] if len(parts) > 1 else ""
        name = parts[2] if len(parts) > 2 else tool
        return "Usar %s · %s" % (server.replace("_", " "), name.replace("_", " ")), short(json.dumps(inp, ensure_ascii=False), 300), ""
    return "Usar la herramienta %s" % tool, short(json.dumps(inp, ensure_ascii=False), 300), ""


def wait_for_decision(req, timeout):
    """Crea la tarjeta para el iPad y espera la respuesta. None = nadie respondió."""
    tool = req.get("tool_name", "?")
    title, detail, note = describe_request(tool, req.get("tool_input"))
    aid = secrets.token_hex(6)
    now = time.time()
    item = {"id": aid, "tool": tool, "title": title, "detail": detail, "note": note,
            "project": os.path.basename(req.get("cwd") or "") or "",
            "created": now, "expires": now + timeout, "decision": None}
    with APPROVALS_COND:
        APPROVALS[aid] = item
        APPROVALS_COND.notify_all()
    print("  ? Claude Code pide permiso: %s — %s" % (title, detail[:80]))
    deadline = now + timeout
    with APPROVALS_COND:
        while item["decision"] is None and time.time() < deadline:
            APPROVALS_COND.wait(timeout=min(1.0, max(0.05, deadline - time.time())))
        APPROVALS.pop(aid, None)
        APPROVALS_COND.notify_all()
    return item["decision"]


def system_flags():
    """¿Pantalla dormida? ¿Sesión bloqueada?"""
    js = ('ObjC.import("CoreGraphics");'
          'var d = ObjC.deepUnwrap($.CGSessionCopyCurrentDictionary()) || {};'
          'JSON.stringify({asleep: !!$.CGDisplayIsAsleep($.CGMainDisplayID()),'
          ' locked: !!d.CGSSessionScreenIsLocked});')
    code, out, _ = run(["osascript", "-l", "JavaScript", "-e", js], timeout=5)
    try:
        return json.loads(out) if code == 0 else {}
    except ValueError:
        return {}


def wake_display():
    # simula actividad del usuario: prende la pantalla (si está bloqueada, muestra el login)
    try:
        subprocess.Popen(["caffeinate", "-u", "-t", "3"])
        return True, ""
    except OSError as e:
        return False, str(e)


def run_in_tab(url_part, js):
    """Ejecuta JavaScript en la primera pestaña cuyo URL contenga url_part (Chrome/Brave/Edge/Safari)."""
    if not BROWSERS:
        return None, "sin_pestaña"
    parts = ['set res to "sin_pestaña"']
    for b in BROWSERS:
        run_js = ('do JavaScript "%s" in t' if b == "Safari" else 'execute t javascript "%s"') % js
        parts.append(
            'if res is "sin_pestaña" and application "%s" is running then\n'
            ' tell application "%s"\n'
            '  repeat with w in windows\n'
            '   repeat with t in tabs of w\n'
            '    if res is "sin_pestaña" and (URL of t) contains "%s" then\n'
            '     try\n'
            '      set res to %s\n'
            '     on error e\n'
            '      set res to "ERR:" & e\n'
            '     end try\n'
            '    end if\n'
            '   end repeat\n'
            '  end repeat\n'
            ' end tell\n'
            'end if' % (b, b, url_part, run_js))
    parts.append("return res")
    code, out, err = osa("\n".join(parts))
    if code != 0:
        return None, err
    if out == "sin_pestaña":
        return None, "sin_pestaña"
    if out.startswith("ERR:"):
        return None, JS_OFF_MSG if "JavaScript" in out else out[4:200]
    return out, ""


# En Meet, los botones de mic y cámara tienen data-is-muted; el de mic menciona "+ d" y el de cámara "+ e"
MEET_JS = ("(function(){var els=[].slice.call(document.querySelectorAll('[data-is-muted]'));"
           "function pick(k){for(var i=0;i<els.length;i++){var l=(els[i].getAttribute('aria-label')||'').toLowerCase();"
           "if(l.indexOf('+ '+k+')')>=0||l.indexOf('+'+k+')')>=0)return els[i];}return null;}"
           "var mic=pick('d')||els[0],cam=pick('e')||els[1];%s"
           "return (mic?mic.getAttribute('data-is-muted'):'')+'|'+(cam?cam.getAttribute('data-is-muted'):'');})()")


def meet_state():
    out, err = run_in_tab("meet.google.com/", MEET_JS % "")
    if not out or "|" not in out:
        return {}
    mic, cam = out.split("|", 1)
    st = {}
    if mic in ("true", "false"):
        st["meet_mic_off"] = mic == "true"
    if cam in ("true", "false"):
        st["meet_cam_off"] = cam == "true"
    return st


def meet_toggle(op):
    click = "if(mic)mic.click();" if op == "mic" else "if(cam)cam.click();"
    out, err = run_in_tab("meet.google.com/", MEET_JS % click)
    if out is None:
        return False, "No hay ninguna reunión de Meet abierta en el navegador" if err == "sin_pestaña" else err
    if out == "|":
        return False, "No encontré los botones del Meet (¿ya entraste a la reunión?)"
    return True, ""


ZOOM_MENUS = ("Meeting", "Reunión")


def zoom_state():
    code, out, _ = run(["pgrep", "-x", "zoom.us"], timeout=3)
    if code != 0:
        return {}
    for menu in ZOOM_MENUS:
        code, out, _ = osa('tell application "System Events" to tell process "zoom.us" to '
                           'get name of every menu item of menu 1 of menu bar item "%s" of menu bar 1' % menu)
        if code == 0 and out:
            low = out.lower()
            st = {}
            if "audio" in low:
                st["zoom_mic_off"] = "unmute audio" in low or "reactivar audio" in low or "activar audio" in low
            if "video" in low or "vídeo" in low:
                st["zoom_cam_off"] = "start video" in low or "iniciar video" in low or "iniciar vídeo" in low
            return st
    return {}


def zoom_toggle(op):
    code, _, _ = run(["pgrep", "-x", "zoom.us"], timeout=3)
    if code != 0:
        return False, "Zoom no está abierto"
    osa('tell application "zoom.us" to activate')
    time.sleep(0.3)
    return keys({"key": "a" if op == "mic" else "v", "modifiers": ["cmd", "shift"]})


def toggle_states(data):
    flags = system_flags()
    t = {
        "playing": bool(data.get("player") and data["player"].get("state") == "playing"),
        "muted": bool(data.get("muted")),
        "mic_off": data.get("mic") == 0,
        "display_asleep": bool(flags.get("asleep")),
        "locked": bool(flags.get("locked")),
    }
    t.update(OPTIMISTIC)
    try:
        t.update(meet_state())
        t.update(zoom_state())
    except Exception as ex:
        print("  ✗ estado de reuniones: %s" % ex)
    return t


# ---------------------------------------------------------------- estado
def player_script():
    parts = ['set np to ""']
    for p in PLAYERS:
        parts.append(
            'if np is "" and application "%s" is running then\n'
            ' tell application "%s"\n'
            '  try\n'
            '   if player state is playing or player state is paused then '
            'set np to "%s" & linefeed & (player state as text) & linefeed & '
            '(name of current track) & linefeed & (artist of current track) & linefeed & %s\n'
            '  end try\n'
            ' end tell\n'
            'end if' % (p, p, p, '(artwork url of current track)' if p == "Spotify" else '""'))
    parts.append('if np is "" then set np to linefeed & linefeed & linefeed & linefeed')
    parts.append('set v to get volume settings')
    parts.append('return np & linefeed & (output volume of v) & linefeed & '
                 '(output muted of v) & linefeed & (input volume of v)')
    return "\n".join(parts)


PLAYER_SCRIPT = player_script()

BROWSERS = [b for b in ("Google Chrome", "Brave Browser", "Microsoft Edge", "Safari") if app_installed(b)]
MUSIC_SITES = ("open.spotify.com", "music.youtube.com", "youtube.com/watch")
LAST_WEB_TRACK = {}
SEP = "\x1f"

# Lee el reproductor de la pestaña (Spotify web, YouTube Music o YouTube). Sin comillas dobles: va dentro de AppleScript.
INFO_JS = ("(function(){var S=String.fromCharCode(31),h=location.hostname,v=document.querySelector('video');"
           "function tx(q){var e=document.querySelector(q);return e?e.textContent.trim():'';}"
           "if(h.indexOf('spotify')>=0){var b=document.querySelector('[data-testid=control-button-playpause]');"
           "var i=document.querySelector('[data-testid=now-playing-widget] img');var l=b?(b.getAttribute('aria-label')||''):'';"
           "return ['Spotify',b?(/paus/i.test(l)?'playing':'paused'):'',tx('[data-testid=context-item-info-title]'),"
           "tx('[data-testid=context-item-info-artist]'),i?i.src:''].join(S);}"
           "if(h.indexOf('music.youtube')>=0){var i2=document.querySelector('ytmusic-player-bar img');"
           "return ['YouTube Music',v?(v.paused?'paused':'playing'):'',tx('ytmusic-player-bar .title'),"
           "tx('ytmusic-player-bar .byline').split(String.fromCharCode(8226))[0].trim(),i2?i2.src:''].join(S);}"
           "var id=(location.search.match(/[?&]v=([^&]+)/)||[])[1];"
           "return ['YouTube',v?(v.paused?'paused':'playing'):'',tx('ytd-watch-metadata h1'),"
           "tx('ytd-watch-metadata #channel-name a')||tx('#owner #channel-name a'),"
           "id?'https://i.ytimg.com/vi/'+id+'/mqdefault.jpg':''].join(S);})()")


def _tab_loop(body_per_tab):
    """AppleScript que recorre las pestañas de música de cada navegador instalado y abierto."""
    cond = " or ".join('(URL of t) contains "%s"' % site for site in MUSIC_SITES)
    parts = ['set out to ""']
    for b in BROWSERS:
        tab_title = "name" if b == "Safari" else "title"
        run_js = 'do JavaScript "%s" in t' if b == "Safari" else 'execute t javascript "%s"'
        parts.append(
            'if application "%s" is running then\n'
            ' tell application "%s"\n'
            '  repeat with w in windows\n'
            '   repeat with t in tabs of w\n'
            '    if (%s) then\n%s\n'
            '    end if\n'
            '   end repeat\n'
            '  end repeat\n'
            ' end tell\n'
            'end if' % (b, b, cond, body_per_tab(b, tab_title, run_js)))
    parts.append("return out")
    return "\n".join(parts)


def browser_script():
    def body(b, tab_title, run_js):
        return ('     set extra to ""\n'
                '     try\n'
                '      set extra to ' + (run_js % INFO_JS) + '\n'
                '     on error e\n'
                '      set extra to "ERR:" & e\n'
                '     end try\n'
                '     set out to out & "%s" & (character id 30) & (URL of t) & (character id 30) & (%s of t) & '
                '(character id 30) & extra & linefeed' % (b, tab_title))
    return _tab_loop(body)


BROWSER_SCRIPT = browser_script() if BROWSERS else None


def browser_tabs():
    """Lista de pestañas de música: (navegador, url, titulo, info_js | None si JS está desactivado)."""
    if not BROWSER_SCRIPT:
        return []
    code, out, _ = osa(BROWSER_SCRIPT)
    if code != 0 or not out:
        return []
    tabs = []
    for line in out.split("\n"):
        f = line.split("\x1e")
        if len(f) < 4:
            continue
        browser, url, title, extra = f[0], f[1], f[2], "\x1e".join(f[3:])
        info = extra.split(SEP) if SEP in extra and not extra.startswith("ERR:") else None
        tabs.append((browser, url, title, info))
    return tabs


def _from_title(url, title):
    """Si Chrome no deja ejecutar JavaScript, sacamos lo que se pueda del título de la pestaña."""
    title = re.sub(r"^\(\d+\)\s*", "", title)  # "(4) Video - YouTube" → notificaciones de YouTube
    if "spotify" in url:
        if " • " in title:
            t, a = title.split(" • ", 1)
            return "Spotify", "playing", t, a, ""
        return "Spotify", "", "", "", ""
    if "music.youtube" in url:
        title = re.sub(r"\s*[-–|]\s*YouTube Music\s*$", "", title)
        t, _, a = title.partition(" • ")
        return "YouTube Music", "", t, a, ""
    title = re.sub(r"\s*-\s*YouTube\s*$", "", title)
    m = re.search(r"[?&]v=([^&]+)", url)
    return "YouTube", "", title, "", ("https://i.ytimg.com/vi/%s/mqdefault.jpg" % m.group(1)) if m else ""


def browser_player():
    """Lo que suena en el navegador. Si hay varias pestañas, gana la que está reproduciendo."""
    tabs = browser_tabs()
    if not tabs:
        return None
    items = []
    for browser, url, title, info in tabs:
        site, state, track, artist, art = (info + [""] * 5)[:5] if info else _from_title(url, title)
        if site == "Spotify" and not track:
            # Spotify en pausa puede no mostrar la canción: usamos la última que vimos
            if LAST_WEB_TRACK.get("site") == "Spotify":
                track, artist = LAST_WEB_TRACK["track"], LAST_WEB_TRACK["artist"]
                art = art or LAST_WEB_TRACK.get("art", "")
            elif " • " in title:
                track, artist = title.split(" • ", 1)
        if not track:
            continue
        items.append({"site": site, "browser": browser, "url": url, "state": state or "playing",
                      "track": track, "artist": artist, "art": art if art.startswith("http") else None})
    if not items:
        return None
    best = next((i for i in items if i["state"] == "playing"), items[0])
    LAST_WEB_TRACK.update(site=best["site"], track=best["track"], artist=best["artist"],
                          art=best["art"] or "", url=best["url"])
    return {"app": "%s · %s" % (best["site"], best["browser"].replace("Google ", "")), "state": best["state"],
            "track": best["track"], "artist": best["artist"], "art": best["art"], "url": best["url"]}


# Controles: Spotify y YouTube Music por sus botones; YouTube con el video directamente
CONTROL_JS = {
    "playpause": ("(function(){var h=location.hostname,v=document.querySelector('video');"
                  "if(h.indexOf('spotify')>=0){var b=document.querySelector('[data-testid=control-button-playpause]');if(b){b.click();return 'ok';}return 'nobtn';}"
                  "if(h.indexOf('music.youtube')>=0){var c=document.querySelector('#play-pause-button');if(c){c.click();return 'ok';}}"
                  "if(v){if(v.paused){v.play();}else{v.pause();}return 'ok';}return 'nobtn';})()"),
    "next": ("(function(){var q=['[data-testid=control-button-skip-forward]','.next-button','.ytp-next-button'];"
             "for(var i=0;i<q.length;i++){var b=document.querySelector(q[i]);if(b&&b.offsetParent!==null){b.click();return 'ok';}}"
             "return 'nobtn';})()"),
    "previous": ("(function(){var q=['[data-testid=control-button-skip-back]','.previous-button','.ytp-prev-button'];"
                 "for(var i=0;i<q.length;i++){var b=document.querySelector(q[i]);if(b&&b.offsetParent!==null){b.click();return 'ok';}}"
                 "var v=document.querySelector('video');if(v){v.currentTime=0;return 'ok';}return 'nobtn';})()"),
}
JS_OFF_MSG = ("Para controlar la música del navegador, activá en Chrome: Ver → Desarrollador → "
              "Permitir JavaScript de eventos de Apple")


def browser_control(op):
    """Aprieta play/pausa/siguiente en la pestaña que está sonando (o la última que sonó), sin cambiar de ventana."""
    if not BROWSERS:
        return False, "sin_pestaña"
    target = browser_player()
    if not target:
        return False, "sin_pestaña"
    url = target["url"].replace('"', '\\"')
    js = CONTROL_JS[op]

    def body(b, tab_title, run_js):
        return ('     if out is "" and (URL of t) is "%s" then\n'
                '      try\n'
                '       set out to ' % url + (run_js % js) + '\n'
                '      on error e\n'
                '       set out to "ERR:" & e\n'
                '      end try\n'
                '     end if')
    code, out, err = osa(_tab_loop(body))
    if code != 0:
        return False, err
    if out == "ok":
        return True, ""
    if out == "":
        return False, "sin_pestaña"
    if "JavaScript" in out or "Apple" in out:
        return False, JS_OFF_MSG
    if out == "nobtn":
        return False, "No encontré el control del reproductor en la pestaña"
    return False, out.replace("ERR:", "")[:200]


def battery():
    code, out, _ = run(["pmset", "-g", "batt"])
    m = re.search(r"(\d+)%", out) if code == 0 else None
    return int(m.group(1)) if m else None


def clock_offsets():
    """Offset UTC actual (en minutos) de cada reloj mundial; respeta horario de verano."""
    out = []
    try:
        from zoneinfo import ZoneInfo
        from datetime import datetime
    except ImportError:
        return out
    for c in load_config().get("clocks", []):
        try:
            off = datetime.now(ZoneInfo(c["tz"])).utcoffset().total_seconds() / 60
            out.append({"label": c.get("label", c["tz"]), "offset": int(off)})
        except Exception:
            pass
    return out


def get_state():
    now = time.time()
    if STATE_CACHE["data"] and now - STATE_CACHE["t"] < 1.5:
        return STATE_CACHE["data"]
    data = {"player": None, "volume": None, "muted": None, "mic": None}
    code, out, _ = osa(PLAYER_SCRIPT)
    if code == 0:
        f = out.split("\n")
        if len(f) >= 8:
            if f[0]:
                data["player"] = {"app": f[0], "state": f[1], "track": f[2], "artist": f[3],
                                  "art": f[4] if f[4].startswith("http") else None}
            data["volume"] = int(f[5]) if f[5].isdigit() else None
            data["muted"] = f[6] == "true"
            data["mic"] = int(f[7]) if f[7].isdigit() else None
    try:
        load = os.getloadavg()[0]
        data["cpu"] = min(100, round(100 * load / (os.cpu_count() or 1)))
    except OSError:
        data["cpu"] = None
    if not data["player"]:
        try:
            data["player"] = browser_player()
        except Exception as ex:
            print("  ✗ navegador: %s" % ex)
    du = shutil.disk_usage("/")
    data["disk_free_gb"] = round(du.free / 1e9)
    data["disk_pct_free"] = round(100 * du.free / du.total)
    data["battery"] = battery()
    data["clocks"] = clock_offsets()
    data["toggles"] = toggle_states(data)
    STATE_CACHE.update(t=now, data=data)
    return data


def get_weather():
    now = time.time()
    if WEATHER_CACHE["data"] and now - WEATHER_CACHE["t"] < 900:
        return WEATHER_CACHE["data"]
    w = load_config().get("weather")
    if not w:
        return None
    url = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
           "&current=temperature_2m,weather_code&daily=temperature_2m_max,"
           "temperature_2m_min&timezone=auto&forecast_days=1" % (w["lat"], w["lon"]))
    code, out, _ = run(["curl", "-s", "--max-time", "8", url])
    if code != 0:
        return WEATHER_CACHE["data"]
    try:
        j = json.loads(out)
        data = {"city": w.get("city", ""),
                "temp": round(j["current"]["temperature_2m"]),
                "code": j["current"]["weather_code"],
                "max": round(j["daily"]["temperature_2m_max"][0]),
                "min": round(j["daily"]["temperature_2m_min"][0])}
    except (ValueError, KeyError, IndexError):
        return WEATHER_CACHE["data"]
    WEATHER_CACHE.update(t=now, data=data)
    return data


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "padito"

    def log_message(self, fmt, *args):
        pass  # silencioso; los errores se imprimen aparte

    def send_json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 5000000:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return {}

    def authed(self):
        tok = self.headers.get("X-Token") or parse_qs(urlparse(self.path).query).get("t", [""])[0]
        return bool(tok) and tok in load_tokens()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/static/symbols.js":
            with open(os.path.join(ROOT, "static", "symbols.js"), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Cache-Control", "max-age=3600")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path in ("/", "/index.html"):
            with open(INDEX_PATH, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if not path.startswith(("/api/", "/icons/")):
            return self.send_json({"error": "no encontrado"}, 404)
        if not self.authed():
            return self.send_json({"error": "no autorizado"}, 401)
        if path.startswith("/icons/"):
            fn = os.path.basename(path)
            fp = os.path.join(ICON_DIR, fn)
            if not re.match(r"^[0-9a-f]{16}\.png$", fn) or not os.path.exists(fp):
                return self.send_json({"error": "no encontrado"}, 404)
            with open(fp, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "max-age=86400")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/config":
            cfg = load_config()
            pages = [{"name": p.get("name", ""), "columns": p.get("columns"), "type": p.get("type", "buttons"),
                      "symbol": p.get("symbol"),
                      "layout": p.get("layout") or ("springboard" if p.get("auto_apps") else "tiles"),
                      "buttons": [{"label": b.get("label", ""), "icon": b.get("icon", ""),
                                   "color": b.get("color", ""), "image": b.get("image"),
                                   "symbol": b.get("symbol"), "toggle": b.get("toggle"),
                                   "on": b.get("on"), "confirm": b.get("confirm"),
                                   "confirm_ok": b.get("confirm_ok")}
                                  for b in p.get("buttons", [])]}
                     for p in effective_pages()]
            return self.send_json({"title": cfg.get("title", "padito"),
                                   "columns": cfg.get("columns", 4),
                                   "theme": cfg.get("theme", "ios"),
                                   "widgets": cfg.get("widgets", ["clock", "calendar", "music", "pomodoro"]),
                                   "pomodoro": cfg.get("pomodoro", {"work": 25, "break": 5}),
                                   "claude_presets": [{"label": x.get("label", ""), "icon": x.get("icon", "✳️")}
                                                      for x in (cfg.get("claude") or {}).get("presets", [])],
                                   "calendar_on": any(u.startswith("http") for u in (cfg.get("calendar") or {}).get("ics_urls", [])),
                                   "pages": pages})
        if path == "/api/state":
            return self.send_json(get_state())
        if path == "/api/weather":
            return self.send_json(get_weather())
        if path == "/api/calendar":
            return self.send_json(get_calendar())
        if path == "/api/approvals":
            now = time.time()
            IPAD_SEEN["t"] = now
            with APPROVALS_COND:
                items = [dict(i, seconds_left=max(0, int(i["expires"] - now)))
                         for i in sorted(APPROVALS.values(), key=lambda x: x["created"])]
            return self.send_json({"items": items})
        if path == "/api/clipboard":
            has_img = clip_get_image()
            return self.send_json({"text": clip_get_text()[:20000], "image": has_img})
        if path == "/api/clipboard.png":
            if not os.path.exists(CLIP_IMG):
                return self.send_json({"error": "no hay imagen"}, 404)
            with open(CLIP_IMG, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        return self.send_json({"error": "no encontrado"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        ip = self.client_address[0]
        if path == "/api/pair":
            if PAIR_FAILS["total"] >= MAX_TOTAL_PAIR_FAILS:
                return self.send_json({"error": "Emparejamiento bloqueado por seguridad. Reiniciá padito en la Mac."}, 429)
            tries, until = FAILED.get(ip, [0, 0])
            if time.time() < until:
                return self.send_json({"error": "Demasiados intentos. Esperá un minuto."}, 429)
            if secrets.compare_digest(str(self.body().get("pin", "")), PIN):
                FAILED.pop(ip, None)
                tok = secrets.token_urlsafe(24)
                save_token(tok)
                print("  ✓ Dispositivo emparejado desde %s" % ip)
                return self.send_json({"token": tok})
            tries += 1
            PAIR_FAILS["total"] += 1
            if PAIR_FAILS["total"] == MAX_TOTAL_PAIR_FAILS:
                print("  ⚠ Demasiados PIN incorrectos: emparejamiento bloqueado hasta reiniciar.")
            FAILED[ip] = [0, time.time() + 60] if tries >= 5 else [tries, 0]
            return self.send_json({"error": "PIN incorrecto"}, 403)

        if path == "/api/hook/permission":
            # Lo llama el hook de Claude Code desde esta misma Mac, nunca el iPad
            if ip not in ("127.0.0.1", "::1") or not secrets.compare_digest(
                    self.headers.get("X-Hook-Token", ""), hook_token()):
                return self.send_json({"error": "no autorizado"}, 401)
            req = self.body()
            if time.time() - IPAD_SEEN["t"] > 8:
                # el iPad no está mostrando padito: que Claude Code pregunte en la Mac sin esperar
                return self.send_json({"decision": None})
            timeout = int((load_config().get("approvals") or {}).get("timeout", 90))
            decision = wait_for_decision(req, timeout)
            return self.send_json({"decision": decision})
        if not self.authed():
            return self.send_json({"error": "no autorizado"}, 401)
        if path == "/api/upload":
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 60 * 1024 * 1024:
                return self.send_json({"error": "Archivo vacío o de más de 60 MB"}, 400)
            raw = self.rfile.read(n)
            fname = self.headers.get("X-Filename") or "foto.jpg"
            p = save_upload(raw, fname)
            print("  ⇣ Recibí %s" % p)
            return self.send_json({"ok": True, "path": p.replace(os.path.expanduser("~"), "~")})
        data = self.body()
        if path == "/api/approvals":
            aid, decision = str(data.get("id", "")), data.get("decision")
            if decision not in ("allow", "deny", "mac"):
                return self.send_json({"error": "decisión inválida"}, 400)
            with APPROVALS_COND:
                item = APPROVALS.get(aid)
                if not item:
                    return self.send_json({"ok": False, "error": "Ese pedido ya no está (se respondió o venció)"})
                item["decision"] = decision
                APPROVALS_COND.notify_all()
            print("  %s: %s" % ({"allow": "✓ Permitido desde el iPad", "deny": "✗ Denegado desde el iPad",
                                 "mac": "→ Se responde en la Mac"}[decision], item["title"]))
            return self.send_json({"ok": True})
        if path == "/api/media":
            ok, err = media(str(data.get("op", "")))
            STATE_CACHE["t"] = 0
            return self.send_json({"ok": ok, "error": err if not ok else None})
        if path == "/api/join":
            ok, err = join_event(str(data.get("id", "")))
            return self.send_json({"ok": ok, "error": err if not ok else None})
        if path == "/api/clipboard":
            ok, err = clip_set_text(str(data.get("text", ""))[:200000])
            return self.send_json({"ok": ok, "error": err if not ok else None})
        if path == "/api/claude":
            try:
                prompt = build_prompt(str(data.get("prompt", "")), data.get("preset"))
            except (IndexError, ValueError, KeyError, TypeError):
                return self.send_json({"error": "prompt inválido"}, 400)
            if not prompt:
                return self.send_json({"ok": False, "error": "Escribí o dictá algo primero"})
            if data.get("where") == "mac":
                ok, err = open_claude_web(prompt)
                return self.send_json({"ok": ok, "error": err if not ok else None})
            ok, out = ask_claude(prompt)
            return self.send_json({"ok": ok, "answer": out if ok else None, "error": None if ok else out})
        if path == "/api/press":
            try:
                btn = effective_pages()[int(data["page"])]["buttons"][int(data["index"])]
            except (KeyError, IndexError, ValueError, TypeError):
                return self.send_json({"error": "botón inexistente"}, 400)
            ok, err = do_action(btn.get("action", {}))
            if not ok:
                print("  ✗ %s: %s" % (btn.get("label"), err))
            STATE_CACHE["t"] = 0
            return self.send_json({"ok": ok, "error": err if not ok else None})
        if path == "/api/volume":
            try:
                ok, err = volume("set", int(data.get("value", 50)))
            except (TypeError, ValueError):
                return self.send_json({"error": "valor inválido"}, 400)
            STATE_CACHE["t"] = 0
            return self.send_json({"ok": ok, "error": err if not ok else None})
        return self.send_json({"error": "no encontrado"}, 404)


def main():
    if "--forget" in sys.argv and os.path.exists(TOKENS_PATH):
        os.remove(TOKENS_PATH)
        print("Olvidé todos los dispositivos emparejados.")
    if not os.path.exists(CONFIG_PATH):
        shutil.copy(EXAMPLE_CONFIG_PATH, CONFIG_PATH)
        print("  Creé config.json a partir de config.example.json: editalo a gusto.")
    load_config()  # falla temprano si el JSON está roto
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    threading.Thread(target=get_apps, daemon=True).start()
    hook_token()  # escanea apps e íconos en segundo plano
    ip = lan_ip()
    print("\n  padito corriendo 🎛")
    print("  En el iPad abrí:  http://%s:%d" % (ip, PORT))
    print("  (o http://%s.local:%d)" % (socket.gethostname().split(".")[0], PORT))
    print("  PIN de emparejamiento:  %s\n" % PIN)
    print("  Ctrl+C para cortar.\n")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nChau 👋")


if __name__ == "__main__":
    main()

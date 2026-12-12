#!/usr/bin/env python3
"""
Agrega (o quita, con --quitar) el hook de padito en ~/.claude/settings.json.
No toca el resto de tu configuración y guarda una copia de seguridad antes de cambiar algo.
"""
import json
import os
import shutil
import sys
import time

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "padito_approve.py")
SETTINGS = os.path.expanduser("~/.claude/settings.json")
CMD = '/usr/bin/env python3 "%s"' % HOOK


def es_de_padito(h):
    return "padito_approve.py" in (h.get("command") or "")


def main():
    quitar = "--quitar" in sys.argv
    cfg = {}
    if os.path.exists(SETTINGS):
        with open(SETTINGS) as f:
            cfg = json.load(f)
        backup = SETTINGS + ".antes-de-padito-%s" % time.strftime("%Y%m%d-%H%M%S")
        shutil.copy(SETTINGS, backup)
        print("Copia de seguridad: %s" % backup)
    else:
        os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
    hooks = cfg.setdefault("hooks", {})
    grupos = hooks.get("PermissionRequest", [])
    # sacamos cualquier versión anterior de padito
    for g in grupos:
        g["hooks"] = [h for h in g.get("hooks", []) if not es_de_padito(h)]
    grupos = [g for g in grupos if g.get("hooks")]
    if not quitar:
        grupos.append({"matcher": "", "hooks": [{"type": "command", "command": CMD, "timeout": 600}]})
    if grupos:
        hooks["PermissionRequest"] = grupos
    else:
        hooks.pop("PermissionRequest", None)
    if not hooks:
        cfg.pop("hooks", None)
    with open(SETTINGS, "w") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print("Listo: hook de padito %s en %s" % ("quitado" if quitar else "instalado", SETTINGS))
    if not quitar:
        print("Abrí una sesión nueva de Claude Code para que lo tome.")


if __name__ == "__main__":
    main()

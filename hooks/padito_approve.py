#!/usr/bin/env python3
"""
Hook "PermissionRequest" de Claude Code: manda cada pedido de permiso a padito para
aprobarlo desde el iPad. Si padito no está corriendo o nadie responde a tiempo, no
decide nada y Claude Code te pregunta en la Terminal como siempre.
"""
import json
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = int(os.environ.get("PADITO_PORT", "8765"))


def main():
    try:
        req = json.load(sys.stdin)
        with open(os.path.join(ROOT, ".hook_token")) as f:
            token = f.read().strip()
    except Exception:
        return  # sin datos o padito nunca arrancó: que pregunte la Terminal
    http = urllib.request.Request(
        "http://127.0.0.1:%d/api/hook/permission" % PORT,
        data=json.dumps(req).encode(),
        headers={"Content-Type": "application/json", "X-Hook-Token": token},
        method="POST")
    try:
        with urllib.request.urlopen(http, timeout=600) as r:
            decision = json.load(r).get("decision")
    except Exception:
        return  # padito apagado: que pregunte la Terminal
    if decision == "allow":
        out = {"behavior": "allow"}
        if req.get("tool_name") == "ExitPlanMode":
            out["updatedInput"] = req.get("tool_input") or {}  # este pedido lo necesita para aplicar
    elif decision == "deny":
        out = {"behavior": "deny", "message": "Pablo lo rechazó desde el iPad (padito)."}
    else:
        return  # nadie respondió a tiempo
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": out}}))


if __name__ == "__main__":
    main()

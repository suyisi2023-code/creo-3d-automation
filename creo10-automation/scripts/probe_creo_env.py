#!/usr/bin/env python3
"""Probe local Creo automation environment and print a JSON capability report."""

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

BRIDGE_URL = "http://127.0.0.1:8790/api"


def module_available(name):
    try:
        __import__(name)
        return True
    except Exception:
        return False


def probe_bridge():
    result = {"url": BRIDGE_URL, "reachable": False, "status": None}
    try:
        req = urllib.request.Request(BRIDGE_URL, method="GET")
        with urllib.request.urlopen(req, timeout=2) as resp:
            result["reachable"] = True
            result["status"] = resp.status
    except Exception as exc:
        result["status"] = type(exc).__name__
    return result


def probe_processes():
    names = ["parametric.exe", "xtop.exe", "nmsd.exe", "creoson.exe"]
    found = {name.replace(".exe", ""): False for name in names}
    tasklist = shutil.which("tasklist")
    if not tasklist:
        return found
    for name in names:
        try:
            raw = subprocess.run(
                [tasklist, "/FI", "IMAGENAME eq " + name],
                capture_output=True,
                timeout=5,
            ).stdout
            out = raw.decode("gbk", errors="ignore") if isinstance(raw, bytes) else str(raw)
            found[name.replace(".exe", "")] = name.lower() in out.lower()
        except Exception:
            pass
    return found


def probe_jlink_hints():
    hints = []
    roots = []
    for key in ("CREO_HOME", "PTC_CREO_HOME", "CREO_PARAMETRIC_HOME"):
        value = os.environ.get(key)
        if value:
            roots.append(value)
    roots.extend(
        [
            r"C:\Program Files\PTC",
            r"C:\Program Files (x86)\PTC",
        ]
    )
    markers = ["pfcasyncmt.dll", "pfc.jar", "protk.dat", "pfcacom.dll"]
    seen = set()
    for root in roots:
        if not root or root in seen or not os.path.isdir(root):
            continue
        seen.add(root)
        for marker in markers:
            candidate = os.path.join(root, marker)
            if os.path.exists(candidate):
                hints.append(candidate)
    return hints[:12]


def main():
    ocp = module_available("OCP")
    cadquery = module_available("cadquery")
    bridge = probe_bridge()
    processes = probe_processes()
    jlink_hints = probe_jlink_hints()

    if bridge["reachable"]:
        suggested = "live_pending_tool_check"
    elif not ocp and not cadquery:
        suggested = "offline_analytic_only"
    else:
        suggested = "offline_step_synthesis"

    report = {
        "python": sys.version.split()[0],
        "kernel": {"ocp": ocp, "cadquery": cadquery},
        "creo_js_bridge": bridge,
        "processes": processes,
        "jlink_hints": jlink_hints,
        "suggested_mode": suggested,
        "next_action": (
            "Inspect session tools for mcp__creo10__*, mcp__dnk-mcp-creo__*, or mcp__creoson__*. "
            "If none exist, stay in offline mode."
        ),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

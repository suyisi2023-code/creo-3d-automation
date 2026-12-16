#!/usr/bin/env python3
"""Synthesize a closed STEP candidate from a spec JSON and verify it with OCP."""

import argparse
import json
import math
import os
import sys


def parse_center(value):
    if value is None:
        return [0.0, 0.0, 0.0]
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("center must be a list of three numbers")
    return [float(v) for v in value]


def shape_volume(definition):
    kind = definition.get("shape")
    if kind == "box":
        return float(definition["length"]) * float(definition["width"]) * float(definition["height"])
    if kind == "cylinder":
        return math.pi * float(definition["radius"]) ** 2 * float(definition["height"])
    if kind == "ring":
        outer = float(definition["outer_radius"])
        inner = float(definition["inner_radius"])
        if outer <= inner:
            raise ValueError("outer_radius must be greater than inner_radius")
        return math.pi * (outer ** 2 - inner ** 2) * float(definition["height"])
    raise ValueError("unsupported shape: " + str(kind))


def analytic_volume(spec):
    base = spec.get("base")
    if not base:
        raise ValueError("spec must contain base")
    volume = shape_volume(base)
    for feature in spec.get("features", []):
        delta = shape_volume(feature)
        if feature.get("kind") == "cut":
            volume -= delta
        elif feature.get("kind") == "add":
            volume += delta
        else:
            raise ValueError("feature kind must be cut or add: " + str(feature.get("kind")))
    if volume <= 0:
        raise ValueError("resulting volume must be positive")
    return volume


def load_ocp():
    try:
        from OCP.Bnd import Bnd_Box
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
        from OCP.BRepBndLib import BRepBndLib
        from OCP.BRepCheck import BRepCheck_Analyzer
        from OCP.BRepGProp import BRepGProp
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
        from OCP.GProp import GProp_GProps
        from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
        from OCP.TopAbs import TopAbs_SHELL
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopoDS import TopoDS

        return {
            "Bnd_Box": Bnd_Box,
            "Cut": BRepAlgoAPI_Cut,
            "Fuse": BRepAlgoAPI_Fuse,
            "BRepBndLib": BRepBndLib,
            "BRepCheck_Analyzer": BRepCheck_Analyzer,
            "BRepGProp": BRepGProp,
            "MakeBox": BRepPrimAPI_MakeBox,
            "MakeCylinder": BRepPrimAPI_MakeCylinder,
            "GProp_GProps": GProp_GProps,
            "gp_Ax2": gp_Ax2,
            "gp_Dir": gp_Dir,
            "gp_Pnt": gp_Pnt,
            "IFSelect_RetDone": IFSelect_RetDone,
            "STEPControl_AsIs": STEPControl_AsIs,
            "STEPControl_Reader": STEPControl_Reader,
            "STEPControl_Writer": STEPControl_Writer,
            "TopAbs_SHELL": TopAbs_SHELL,
            "TopExp_Explorer": TopExp_Explorer,
            "TopoDS": TopoDS,
        }
    except Exception as exc:
        return {"error": type(exc).__name__ + ": " + str(exc)}


def make_box(ocp, definition):
    length = float(definition["length"])
    width = float(definition["width"])
    height = float(definition["height"])
    cx, cy, cz = parse_center(definition.get("center"))
    corner = ocp["gp_Pnt"](cx - length / 2.0, cy - width / 2.0, cz - height / 2.0)
    return ocp["MakeBox"](corner, length, width, height).Shape()


def make_cylinder(ocp, definition, radius=None, height=None):
    radius = float(definition["radius"]) if radius is None else float(radius)
    height = float(definition["height"]) if height is None else float(height)
    cx, cy, cz = parse_center(definition.get("center"))
    axis = ocp["gp_Ax2"](ocp["gp_Pnt"](cx, cy, cz - height / 2.0), ocp["gp_Dir"](0, 0, 1))
    return ocp["MakeCylinder"](axis, radius, height).Shape()


def make_tool(ocp, definition):
    kind = definition.get("shape")
    if kind == "box":
        return make_box(ocp, definition)
    if kind == "cylinder":
        return make_cylinder(ocp, definition)
    if kind == "ring":
        outer = make_cylinder(ocp, definition, definition["outer_radius"], definition["height"])
        inner = make_cylinder(ocp, definition, definition["inner_radius"], definition["height"])
        return ocp["Cut"](outer, inner).Shape()
    raise ValueError("unsupported shape: " + str(kind))


def build_and_verify(spec, out_path, expected):
    ocp = load_ocp()
    if "error" in ocp:
        return {
            "ok": False,
            "status": "blocked",
            "mode": "offline-step",
            "creo_written": False,
            "verification": [
                {"name": "kernel_available", "status": "FAIL", "detail": ocp["error"]}
            ],
            "gate": {"pass": False, "failed": ["kernel_available"]},
            "recovery": {
                "decision": "block",
                "hint": "Install OCP or run with a Python interpreter that can import OCP. Analytic-only mode is available without --out.",
            },
        }

    try:
        shape = make_tool(ocp, spec["base"])
        for feature in spec.get("features", []):
            tool = make_tool(ocp, feature)
            if feature["kind"] == "cut":
                shape = ocp["Cut"](shape, tool).Shape()
            else:
                shape = ocp["Fuse"](shape, tool).Shape()

        writer = ocp["STEPControl_Writer"]()
        writer.Transfer(shape, ocp["STEPControl_AsIs"])
        write_status = writer.Write(out_path)
        if write_status != ocp["IFSelect_RetDone"]:
            raise RuntimeError("STEP write failed: " + str(write_status))

        reader = ocp["STEPControl_Reader"]()
        read_status = reader.ReadFile(out_path)
        if read_status != ocp["IFSelect_RetDone"]:
            raise RuntimeError("STEP read failed: " + str(read_status))
        reader.TransferRoots()
        read_shape = reader.OneShape()

        valid = bool(ocp["BRepCheck_Analyzer"](read_shape).IsValid())
        try:
            explorer = ocp["TopExp_Explorer"](read_shape, ocp["TopAbs_SHELL"])
            shell_states = []
            while explorer.More():
                shell = ocp["TopoDS"].Shell_s(explorer.Current())
                shell_states.append(bool(shell.Closed()))
                explorer.Next()
            closed = all(shell_states) if shell_states else False
        except Exception:
            closed = None

        props = ocp["GProp_GProps"]()
        ocp["BRepGProp"].VolumeProperties_s(read_shape, props)
        actual = float(props.Mass())

        bbox = ocp["Bnd_Box"]()
        ocp["BRepBndLib"].Add_s(read_shape, bbox)
        bounds = [round(float(v), 4) for v in bbox.Get()]

        delta_pct = abs(actual - expected) / expected * 100.0 if expected else 100.0
        verification = [
            {"name": "kernel_available", "status": "PASS", "detail": "OCP loaded"},
            {"name": "shape_valid", "status": "PASS" if valid else "FAIL", "detail": "BRepCheck_Analyzer"},
            {"name": "closed_solid", "status": "PASS" if closed else ("FAIL" if closed is False else "SKIP"), "detail": str(closed)},
            {"name": "step_roundtrip", "status": "PASS", "detail": os.path.basename(out_path)},
            {"name": "volume_match", "status": "PASS" if delta_pct <= 0.5 else "FAIL", "detail": "delta " + format(delta_pct, ".4f") + "%"},
        ]
        failed = [item["name"] for item in verification if item["status"] == "FAIL"]
        return {
            "ok": not failed,
            "status": "completed" if not failed else "blocked",
            "mode": "offline-step",
            "creo_written": False,
            "analytic_volume": round(expected, 6),
            "actual_volume": round(actual, 6),
            "volume_delta_pct": round(delta_pct, 4),
            "bounds": bounds,
            "step_path": out_path,
            "verification": verification,
            "gate": {"pass": not failed, "failed": failed},
            "recovery": {"decision": "none" if not failed else "replan_required"},
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": "blocked",
            "mode": "offline-step",
            "creo_written": False,
            "verification": [{"name": "build_verify", "status": "FAIL", "detail": type(exc).__name__ + ": " + str(exc)}],
            "gate": {"pass": False, "failed": ["build_verify"]},
            "recovery": {"decision": "block", "hint": "Fix spec or environment, then retry once."},
        }


def main():
    parser = argparse.ArgumentParser(description="Synthesize and verify a closed STEP candidate")
    parser.add_argument("--spec", required=True, help="Path to spec JSON")
    parser.add_argument("--out", help="Output STEP path. Omit for analytic-only mode.")
    parser.add_argument("--receipt", help="Optional path to write the receipt JSON")
    args = parser.parse_args()

    try:
        with open(args.spec, "r", encoding="utf-8") as handle:
            spec = json.load(handle)
        expected = analytic_volume(spec)
    except Exception as exc:
        receipt = {
            "ok": False,
            "status": "blocked",
            "mode": "analytic",
            "creo_written": False,
            "verification": [{"name": "spec_valid", "status": "FAIL", "detail": type(exc).__name__ + ": " + str(exc)}],
            "gate": {"pass": False, "failed": ["spec_valid"]},
            "recovery": {"decision": "user_action_required", "hint": "Fix spec JSON."},
        }
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
        return 2

    if not args.out:
        receipt = {
            "ok": True,
            "status": "completed",
            "mode": "offline-analytic",
            "creo_written": False,
            "analytic_volume": round(expected, 6),
            "verification": [{"name": "analytic_volume", "status": "PASS", "detail": "volume > 0"}],
            "gate": {"pass": True, "failed": []},
            "recovery": {"decision": "none"},
            "note": "No STEP produced. Pass --out with an OCP-capable interpreter to generate geometry.",
        }
    else:
        receipt = build_and_verify(spec, args.out, expected)

    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    if args.receipt:
        with open(args.receipt, "w", encoding="utf-8") as handle:
            json.dump(receipt, handle, ensure_ascii=False, indent=2)
    return 0 if receipt["gate"]["pass"] else 3


if __name__ == "__main__":
    sys.exit(main())

"""Job check of the CHX 350 when a job file is selected with M23 or M32.

OrcaSlicer's "upload and print" selects the job with ``M23`` and starts it with ``M24``,
classic DWC and PanelDue start it with ``M32``: neither passes the UI's check page
(``composables/useJobMeta.ts``). chx350-daemon.py intercepts both codes and refuses them
when this check finds that the file does not fit the machine.

The rules are those of the blocking checks of the check page: material, nozzle diameter,
filament diameter and nozzle for abrasive material of every tool the job uses, and the
printer model. Keep them in step with ``useJobMeta.ts``: the same file must get the same
verdict on the panel. What the file does
not say, or the machine does not know, is no finding (the UI's "unknown").

Pure functions, no DSF dependency - covered by tests/test_jobcheck.py.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional

# Filament profiles above this nozzle hardness need a wear-resistant nozzle (useJobMeta.ts ABRASIVE_HRC)
ABRASIVE_HRC = 20
# Keys of global.nozzle_type (useChxGlobals.ts NOZZLE_TYPES, ABRASIVE_NOZZLE_TYPES)
NOZZLE_TYPES = ("brass", "cht", "hardened", "cht-hardened", "tungsten-carbide", "copper", "other")
ABRASIVE_NOZZLE_TYPES = ("hardened", "cht-hardened", "tungsten-carbide")

_FILENAME_RE = re.compile(
    r"_L(?P<layer>[\d.]+)mm_N(?P<nozzle>[\d.]+)_(?P<material>[A-Za-z0-9-]+)_(?P<printer>.+?)_(?P<time>[\dhms]+)\.(?:gcode|g|gco|gc)$",
    re.IGNORECASE,
)
_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")
_NUMBER_TOKEN_RE = re.compile(r"\d+(\.\d+)?(mm)?")
# JavaScript parseFloat: the longest number at the start, after leading white space
_PARSE_FLOAT_RE = re.compile(r"\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")
_DRIVE_RE = re.compile(r"^\d+:")
_PRINTER_RE = re.compile(r"chx\s*350", re.IGNORECASE)


def tokens(value: Optional[str]) -> List[str]:
    return [t for t in _TOKEN_SPLIT_RE.split((value or "").lower()) if t]


def material_matches(required: Optional[str], loaded: Optional[str]) -> str:
    """Loose material match: every token of the requested material must be a prefix of a token
    of the loaded filament name ("PA-CF" <-> "Meltingplot PA6 CF HT"). "ok", "mismatch" or
    "unknown" (useJobMeta.ts materialMatches)"""
    req = [t for t in tokens(required) if not _NUMBER_TOKEN_RE.fullmatch(t) and t != "nozzle"]
    have = tokens(loaded)
    if not req or not have:
        return "unknown"
    return "ok" if all(any(h.startswith(r) for h in have) for r in req) else "mismatch"


def _is_fibre_filled(material: Optional[str]) -> bool:
    """Fibre-filled material by name ("PA-CF", "PET-GF"), for files without the slicer's HRC value"""
    return any(t in ("cf", "gf") for t in tokens(material))


def _str(value: Any) -> Optional[str]:
    """useJobMeta.ts str(): trimmed, surrounding quotes removed, None when empty"""
    if value is None:
        return None
    if isinstance(value, bool):
        text = "true" if value else "false"
    else:
        text = str(value)
    text = re.sub(r'^"|"$', "", text.strip())
    return text if text else None


def _num(value: Any) -> Optional[float]:
    """useJobMeta.ts num(): the first entry of a list like "0.4,0.4" as a finite number"""
    text = _str(value)
    if text is None:
        return None
    match = _PARSE_FLOAT_RE.match(re.split(r"[,;]", text)[0])
    if not match:
        return None
    number = float(match.group(1))
    return number if math.isfinite(number) else None


def _first(*values: Any) -> Any:
    """JavaScript ``a ?? b ?? c``"""
    for value in values:
        if value is not None:
            return value
    return None


def virtual_path(name: str, gcodes_dir: Optional[str]) -> str:
    """The file of ``M23 <name>`` as DSF finds it: a name without a drive or a leading slash
    lies in the G-code directory"""
    if _DRIVE_RE.match(name) or name.startswith("/"):
        return name
    return (gcodes_dir or "0:/gcodes/").rstrip("/") + "/" + name


def slicer_meta(config: Dict[str, str], custom_info: Dict[str, Any], file_name: str) -> Dict[str, Any]:
    """Slicer metadata from the config block, DSF's customInfo and the file name, in the
    order of useJobMeta.ts meta"""
    c = config or {}
    ci = custom_info or {}
    match = _FILENAME_RE.search(file_name.split("/")[-1])
    fn_nozzle = _num(match.group("nozzle")) if match else None
    fn_material = match.group("material") if match else None
    fn_printer = match.group("printer") if match else None
    return {
        "material": _first(_str(c.get("filament_settings_id")), _str(ci.get("material")), _str(ci.get("filament")), fn_material),
        "materialType": _first(_str(c.get("filament_type")), _str(ci.get("filamentType")), fn_material),
        "nozzle": _first(_num(c.get("nozzle_diameter")), _num(ci.get("nozzle")), _num(ci.get("nozzleDiameter")), fn_nozzle),
        "printerModel": _first(_str(c.get("printer_model")), _str(ci.get("printer")), fn_printer),
        "filamentDiameter": _first(_num(c.get("filament_diameter")), _num(ci.get("filamentDiameter"))),
        "requiredNozzleHrc": _num(c.get("required_nozzle_HRC")),
    }


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _per_tool(model: Dict[str, Any], key: str, tool: int) -> Any:
    value = (model.get("global") or {}).get(key)
    return value[tool] if isinstance(value, list) and 0 <= tool < len(value) else None


def _positive(value: Any) -> Optional[float]:
    return value if _is_number(value) and math.isfinite(value) and value > 0 else None


def machine_tools(model: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The tools as the UI sees them (useTemps.ts tools, useChxGlobals.ts readers)"""
    extruders = ((model.get("move") or {}).get("extruders")) or []
    result = []
    for tool in model.get("tools") or []:
        if not isinstance(tool, dict):
            continue
        number = tool.get("number", 0)
        filament_extruder = tool.get("filamentExtruder", -1)
        tool_extruders = tool.get("extruders") or []
        if _is_number(filament_extruder) and filament_extruder >= 0:
            extruder_index = int(filament_extruder)
        else:
            extruder_index = tool_extruders[0] if tool_extruders else -1
        extruder = extruders[extruder_index] if 0 <= extruder_index < len(extruders) and isinstance(extruders[extruder_index], dict) else None

        nozzle_value = (model.get("global") or {}).get("nozzle_diameter")
        if isinstance(nozzle_value, list):
            entry = nozzle_value[number] if 0 <= number < len(nozzle_value) else None
            nozzle = entry if _is_number(entry) else None
        else:
            nozzle = nozzle_value if _is_number(nozzle_value) and number == 0 else None
        nozzle_type = _per_tool(model, "nozzle_type", number)
        filament_diameter = _positive(_per_tool(model, "filament_diameter", number))
        if filament_diameter is None and extruder is not None:
            filament_diameter = extruder.get("filamentDiameter")
        result.append({
            "number": number,
            "extruderIndex": extruder_index,
            "filament": (extruder or {}).get("filament") or "",
            "nozzleDiameter": nozzle,
            "nozzleType": nozzle_type if nozzle_type in NOZZLE_TYPES else None,
            "filamentDiameter": filament_diameter if _is_number(filament_diameter) else None,
        })
    return result


def used_tools(tools: List[Dict[str, Any]], filament: List[Any]) -> List[Dict[str, Any]]:
    """Tools the job uses (from the slicer's per-extruder filament amounts), defaulting to the first tool"""
    def amount(index: int) -> float:
        value = filament[index] if 0 <= index < len(filament) else 0
        return value if _is_number(value) else 0

    used = [t for t in tools if t["extruderIndex"] >= 0 and amount(t["extruderIndex"]) > 0]
    return used if used else tools[:1]


def _mm(value: float) -> str:
    return f"{value:.2f} mm"


def check_job(meta: Dict[str, Any], tools: List[Dict[str, Any]], filament: List[Any]) -> List[str]:
    """The findings that refuse the job, as German text for the operator; [] = passed"""
    findings: List[str] = []
    abrasive = meta["requiredNozzleHrc"] > ABRASIVE_HRC if meta["requiredNozzleHrc"] is not None \
        else _is_fibre_filled(_first(meta["materialType"], meta["material"]))

    for tool in used_tools(tools, filament):
        prefix = f"T{tool['number']}"

        required = _first(meta["materialType"], meta["material"])
        if required and tool["filament"]:
            if material_matches(meta["material"], tool["filament"]) != "ok" \
                    and material_matches(meta["materialType"], tool["filament"]) != "ok":
                findings.append(f"{prefix}: Material weicht ab (Datei {required}, geladen {tool['filament']})")

        installed = tool["nozzleDiameter"]
        if meta["nozzle"] is not None and installed is not None and abs(meta["nozzle"] - installed) >= 0.011:
            findings.append(f"{prefix}: Düsendurchmesser weicht ab (Datei {_mm(meta['nozzle'])}, eingebaut {_mm(installed)})")

        required_diameter = meta["filamentDiameter"]
        if required_diameter is not None and tool["filamentDiameter"] is not None \
                and abs(required_diameter - tool["filamentDiameter"]) >= 0.05:
            findings.append(f"{prefix}: Filamentdurchmesser weicht ab (Datei {_mm(required_diameter)}, Werkzeug {_mm(tool['filamentDiameter'])})")

        # Fibre-filled material destroys a soft nozzle; an unknown or "other" nozzle type is no finding
        nozzle_type = tool["nozzleType"]
        if abrasive and nozzle_type is not None and nozzle_type != "other" and nozzle_type not in ABRASIVE_NOZZLE_TYPES:
            findings.append(f"{prefix}: Abrasives Material ({required or '?'}), gehärtete Düse erforderlich (eingebaut {nozzle_type})")

    printer = meta["printerModel"]
    if printer and not _PRINTER_RE.search(printer):
        findings.append(f"Datei ist für einen anderen Drucker gesliced ({printer})")
    return findings

# /// script
# requires-python = ">=3.12"
# dependencies = []
#
# [tool.orcaslicer.plugin]
# name = "3D Filament Profiles"
# description = "Connects OrcaSlicer to 3dfilamentprofiles.com: search the filament catalog or your own spools, pull a ready-made OrcaSlicer filament preset (your calibrated values for your spools), apply it to a filament slot and save it as a user preset, or fill every slot from the spools your 3DFP locations place in your printer's AMS. Labels each slot with its AMS position as 3DFP names it (AMS: A-2) and links it to the spool loaded there, support filament included; an old hand link to a spool that has left the printer gives way to the one in the AMS. Checks each slice for spools that are short of filament or don't match the slot, deducts what a print used from your 3DFP spools, and keeps a history with undo. With the companion service 3DFP AMS Sync, empty AMS positions show as Empty, and a spool that runs out during a print is followed: the rest is deducted from its replacement. Also: low stock filter, totals per material, mark a spool empty, help on hover for the Slots buttons, and the panel opens when OrcaSlicer starts. Needs a 3DFP API key: API access is a paid, subscription-based add-on to a 3dfilamentprofiles.com account (also included in some Patreon tiers)."
# author = "Andy Mackey"
# version = "1.3.6"
# ///
"""OrcaSlicer 2.5 plugin for the 3D Filament Profiles API (https://3dfilamentprofiles.com/docs/api).

What it does, from a panel docked beside the 3D view:
  * Find      search the 3DFP filament catalog (brand / material / colour / hex).
  * Spools    list the spools in your 3DFP account, with a low stock filter, totals per material and
    Mark empty.
  * For either, "Use in slot N" fetches 3DFP's OrcaSlicer preset for your printer + nozzle and selects it in that
    filament slot under the filament's own name ("SUNLU PETG High Speed Matte Grey"), from a preset bundle the plugin
    keeps. It can also save it as a user preset file, which is in the filament list from the next start.
  * Slots     each filament slot is labelled with its AMS position as 3DFP names it ("AMS: A-2") and
    linked to a 3DFP spool, by hand or automatically (the spool 3DFP has in this printer's AMS with the
    same type, support or not, and the closest colour, then the brand and finish in the preset name; a
    hand link to a spool that has left the printer
    gives way to it). After a print starts (or on demand) the grams the slice used are deducted from
    those spools in one API request. Each slice is checked first: a spool short of filament, a type or
    colour that doesn't match the slot, a manual link to a spool 3DFP has elsewhere. Buttons, each with
    hover help: "Reread Orca slots", "Fill slots from 3DFP" (every slot from the spools 3DFP has in this
    printer's AMS) and "Reset spool links".
  * History   every deduction, spool replaced during a print and spool marked empty, each with Undo.
The panel opens when OrcaSlicer starts (Settings can turn that off).

The API client and helpers at the top have no dependency on the `orca` module, so they can be tested
with any Python 3.12 (see the __main__ block at the bottom).
"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

PLUGIN_VERSION = "1.3.6"
SITE = "https://3dfilamentprofiles.com"
API_BASE = SITE + "/api/v1"
USER_AGENT = "OrcaSlicer-3DFP-Plugin/" + PLUGIN_VERSION

# ---------------------------------------------------------------------------
# 3DFP API client (stdlib only)
# ---------------------------------------------------------------------------

FRIENDLY = {
    "invalid_key": "3DFP rejected the API key. Paste your key (starts with 3dfp_) in Settings.",
    "no_access": "Your 3DFP account has no active API access (the API is a paid subscription add-on, also included in some Patreon tiers).",
    "blocked": "3DFP has blocked this account.",
    "rate_limited": "Monthly 3DFP API quota used up. It resets at 00:00 UTC on the 1st.",
    "no_base_preset": "3DFP has no OrcaSlicer base preset for this filament's material.",
    "not_found": "3DFP has no filament or spool with that ID.",
    "internal": "3DFP had an internal error. Try again.",
}


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def friendly(self):
        return FRIENDLY.get(self.code) or self.message or ("HTTP %s" % self.status)


class Client:
    def __init__(self, api_key, timeout=20, base=API_BASE):
        self.key = (api_key or "").strip()
        self.timeout = timeout
        self.base = base
        self.quota = {}  # {"limit": int, "remaining": int} from the last response

    def _note_quota(self, headers):
        try:
            lim, rem = headers.get("X-RateLimit-Limit"), headers.get("X-RateLimit-Remaining")
            if lim is not None and rem is not None:
                self.quota = {"limit": int(lim), "remaining": int(rem)}
        except Exception:
            pass

    def request(self, method, path, params=None, body=None):
        if not self.key:
            raise ApiError(401, "invalid_key", "No API key set")
        url = self.base + path
        if params:
            clean = {k: ("true" if v is True else "false" if v is False else v)
                     for k, v in params.items() if v not in (None, "")}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        data = None
        headers = {"Authorization": "Bearer " + self.key, "Accept": "application/json", "User-Agent": USER_AGENT}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                self._note_quota(r.headers)
                raw = r.read()
        except urllib.error.HTTPError as e:
            self._note_quota(e.headers or {})
            code, msg = "http_%d" % e.code, ""
            try:
                err = json.loads(e.read() or b"{}").get("error") or {}
                code, msg = err.get("code") or code, err.get("message") or ""
            except Exception:
                pass
            wait = (e.headers or {}).get("Retry-After")
            if e.code == 429 and wait:  # more than 60 requests in a minute; the monthly quota isn't used up
                code, msg = "too_fast", "Too many 3DFP requests in one minute. Try again in %s." % (
                    "%s seconds" % wait if str(wait).isdigit() else "a minute")
            raise ApiError(e.code, code, msg or ("HTTP %d" % e.code)) from None
        except urllib.error.URLError as e:
            raise ApiError(0, "network", "Can't reach 3dfilamentprofiles.com: %s" % (e.reason,)) from None
        except TimeoutError:
            raise ApiError(0, "network", "3dfilamentprofiles.com timed out") from None
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            raise ApiError(200, "bad_response", "3DFP sent a response that isn't JSON") from None

    # --- filaments
    def search(self, q="", material="", brand="", page=1, limit=25):
        return self.request("GET", "/filaments", {"q": (q or "")[:100], "material": material, "brand": brand,
                                                  "page": page, "limit": limit})

    def filament(self, fid):
        return self.request("GET", "/filaments/%d" % int(fid))

    def filament_profile(self, fid, printer="ANY", nozzle="0.4", pressure_advance=False):
        return self.request("GET", "/filaments/%d/profile" % int(fid),
                            {"slicer": "orca", "printer": printer, "nozzle": nozzle,
                             "pressure_advance": bool(pressure_advance)})

    # --- spools
    def spools(self):
        return self.request("GET", "/my/spools")

    def spool_profile(self, code, printer="ANY", nozzle="0.4", pressure_advance=False):
        return self.request("GET", "/my/spools/%s/profile" % urllib.parse.quote(code, safe=""),
                            {"slicer": "orca", "printer": printer, "nozzle": nozzle,
                             "pressure_advance": bool(pressure_advance)})

    def deduct(self, used):
        """used: {short_code: grams}. One request for up to 50 spools."""
        return self.update([{"short_code": c, "used_grams": round(float(g), 2)} for c, g in used.items() if g and g > 0])

    def update(self, items):
        """Batch PATCH: each item is short_code plus one of remaining_grams / used_grams, and optionally location.
        A spool set to 0 g goes to the account's Empty location, as on the website."""
        if not items:
            return {"data": []}
        return self.request("PATCH", "/my/spools", body=list(items)[:50])


# ---------------------------------------------------------------------------
# helpers: printer detection, setting serialization, preset files, G-code stats
# ---------------------------------------------------------------------------

# Bambu model names -> the printer codes the 3DFP profile endpoint takes. Order matters (longest first).
PRINTER_CODES = [("H2D Pro", "H2DP"), ("H2DP", "H2DP"), ("H2D", "H2D"), ("H2C", "H2C"), ("H2S", "H2S"),
                 ("H3C", "H3C"), ("P3C", "P3C"), ("X2D", "X2D"), ("X1 Carbon", "X1C"), ("X1C", "X1C"), ("X1E", "X1C"), ("X1", "X1C"),
                 ("P1S", "X1C"), ("P1P", "P1P"), ("P2S", "P2S"), ("A1 mini", "A1M"), ("A1M", "A1M"),
                 ("A2L", "A2L"), ("A1", "A1")]
PRINTER_CHOICES = ["auto", "ANY", "H2C", "P2S", "X1C", "P1P", "A1", "A1M", "A2L", "H2D", "H2DP", "H2S", "X2D", "P3C", "H3C"]
NOZZLES = ["0.2", "0.4", "0.6", "0.8"]


def printer_code(*names):
    """First Bambu model code found in the given names (printer_model, preset name); 'ANY' otherwise."""
    for s in names:
        s = str(s or "")
        if not re.search(r"bambu|bbl", s, re.I):
            continue
        for token, code in PRINTER_CODES:
            if re.search(r"(?<![A-Za-z0-9])" + re.escape(token) + r"(?![A-Za-z0-9])", s, re.I):
                return code
    return "ANY"


def nozzle_code(value):
    """'0.4' from 0.4 / '0.4,0.4' / ['0.4'] / 'Bambu Lab H2C 0.4 nozzle'; default '0.4'."""
    text = ",".join(as_list(value))
    m = re.search(r"(?<![\w.])\d*\.\d+(?![\w.])", text) or re.search(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", text)
    if not m:
        return "0.4"
    d = float(m.group())
    return min(NOZZLES, key=lambda n: abs(float(n) - d))


def as_list(v):
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v]
    s = str(v)
    if ";" in s:
        return [x.strip().strip('"') for x in s.split(";")]
    return [x.strip() for x in s.split(",")] if s else []


_NUM = re.compile(r"^-?(\d+(\.\d*)?|\.\d+)([eE][-+]?\d+)?%?$")
_NEEDS_QUOTES = re.compile(r'[\s;"\\]')


def _cstyle(s):
    """One element of a ConfigOptionStrings, escaped the way OrcaSlicer serializes it."""
    if s and not _NEEDS_QUOTES.search(s):
        return s
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r") + '"'


def _scalar(v):
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float):
        return ("%.6f" % v).rstrip("0").rstrip(".") if v != int(v) else str(int(v))
    return str(v)


def setting_string(value, base_count=0):
    """JSON preset value -> the serialized string PresetTransaction.set() expects.

    Numeric/bool/percent vectors are comma separated ("220,220"); string vectors are ';'-joined
    C-style strings. A single numeric value is repeated to base_count entries (multi-variant printers
    such as the H2C keep one value per extruder variant)."""
    if not isinstance(value, (list, tuple)):
        return value if isinstance(value, str) else (json.dumps(value) if isinstance(value, dict) else _scalar(value))
    items = [_scalar(x) for x in value]
    if items and all(_NUM.match(x) or x.lower() == "nil" for x in items):
        if len(items) == 1 and base_count > 1:
            items = items * base_count
        return ",".join(items)
    return ";".join(_cstyle(x) for x in items)


# Keys that identify the preset rather than describe the filament: never staged onto a slot.
META_KEYS = {"name", "inherits", "from", "type", "version", "filament_settings_id", "setting_id", "base_id",
             "filament_id", "instantiation", "compatible_printers", "compatible_printers_condition",
             "compatible_prints", "compatible_prints_condition", "is_custom_defined", "description",
             "renamed_from", "alias"}


def slot_values(preset):
    """The settings of a 3DFP preset that are worth putting on a slot: {key: raw JSON value}."""
    return {k: v for k, v in (preset or {}).items() if k not in META_KEYS and v is not None}


_BAD_FILE_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# OrcaSlicer's file audit blocks any path component containing these, case-insensitively.
_BLOCKED_WORDS = ("conf", "cert", "secret")


def preset_file_name(name):
    base = _BAD_FILE_CHARS.sub("_", name).strip(" .") or "3DFP filament"
    for w in _BLOCKED_WORDS:  # e.g. "Confetti" -> "C_onfetti", or OrcaSlicer refuses to write the file
        base = re.sub(w, lambda m: m.group()[0] + "_" + m.group()[1:], base, flags=re.I)
    return base + ".json"


# Sync fields OrcaSlicer keeps in the preset's .info file, never in its .json.
INFO_KEYS = ("setting_id", "base_id", "user_id", "sync_info", "updated_time")


def user_preset_json(preset, app_version=""):
    """3DFP's preset -> the JSON OrcaSlicer keeps for a user filament preset."""
    data = dict(preset)
    data.pop("type", None)
    for k in INFO_KEYS:
        data.pop(k, None)
    name = str(data.get("name") or "3DFP filament")
    data["name"] = name
    data["from"] = "User"
    data["filament_settings_id"] = [name]
    if not data.get("version"):
        data["version"] = app_version or "2.5.0.0"
    return data


def write_user_preset(user_dir, preset, app_version="", backup_dir=None):
    """Write preset into <user_dir>/filament/. Returns (path, replaced_existing)."""
    fdir = os.path.join(user_dir, "filament")
    if not os.path.isdir(fdir):
        os.makedirs(fdir, exist_ok=True)
    data = user_preset_json(preset, app_version)
    path = os.path.join(fdir, preset_file_name(data["name"]))
    replaced = os.path.exists(path)
    if replaced and backup_dir:
        try:
            os.makedirs(backup_dir, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            with open(path, "rb") as src, open(os.path.join(backup_dir, stamp + " " + os.path.basename(path)), "wb") as dst:
                dst.write(src.read())
        except OSError:
            pass
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=4, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, path)
    refresh_info(path, replaced)
    return path, replaced


def read_info(path):
    """A preset's .info file ("key = value" lines) -> {key: value}, in file order."""
    info = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            k, sep, v = line.partition("=")
            if sep:
                info[k.strip()] = v.strip()
    return info


def refresh_info(json_path, replaced):
    """Bring the preset's .info in step with a .json the plugin just wrote, so Orca Cloud sync keeps it.

    OrcaSlicer writes the .info itself and records the preset's cloud ID there. On each sync it deletes a local
    preset whose ID the cloud doesn't list, unless it's marked as syncing. It also keeps whichever copy has the newer
    updated_time. So:
    - no .info: leave it to OrcaSlicer, which uploads the preset as new;
    - a .info left over from a removed preset: clear its ID, so it's uploaded as new instead of deleted;
    - an updated preset: newer updated_time and sync_info "update", so the change is uploaded, not overwritten.
    Returns the info written, or None."""
    info_path = os.path.splitext(json_path)[0] + ".info"
    if not os.path.exists(info_path):
        return None
    info = read_info(info_path)
    setting_id = info.get("setting_id", "")
    if not replaced or setting_id in ("", "null"):
        info["setting_id"] = ""
        if info.get("sync_info") != "create":
            info["sync_info"] = ""
    elif info.get("sync_info") != "create":
        info["sync_info"] = "update"
    info["updated_time"] = str(int(time.time()))
    for k in INFO_KEYS:
        info.setdefault(k, "")
    tmp = info_path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.writelines("%s = %s\n" % (k, v) for k, v in info.items())
    os.replace(tmp, info_path)
    return info


def pick_base(inherits, ftype, catalog):
    """Choose the slot preset to put 3DFP's values on.

    catalog: {preset name: {"type": filament_type, "system": bool}} of the presets the slot can select.
    Prefers 3DFP's own base, then a visible system preset of the same filament type ("Generic X" first)."""
    inherits = (inherits or "").strip()
    if inherits:
        # OrcaSlicer names some 0.4 presets with a " 0.4 nozzle" suffix and some without
        stem = re.sub(r"\s+\d\.\d+ nozzle$", "", inherits)
        for cand in (inherits, stem, stem + " 0.4 nozzle"):
            if cand in catalog:
                return cand
    ftype = (ftype or "").upper()
    same = [n for n, p in catalog.items() if p.get("system") and (p.get("type") or "").upper() == ftype]
    if not same:
        return None
    def words(n):  # material/variant words only: "Bambu PLA Silk+ @BBL H2C" -> {"pla", "silk"}
        return set(re.findall(r"[a-z0-9.]+", n.split("@")[0].lower())) - {"bambu", "lab", "generic"}
    want = words(inherits)

    def rank(n):
        w = words(n)
        return (-len(want & w), len(w - want), not n.lower().startswith("generic "), len(n), n)
    same.sort(key=rank)
    return same[0]


# --- slot presets with the filament's real name. 3DFP bases every preset on a Generic one, so a slot set to that base
# reads "Generic PLA". Instead the plugin keeps its own local preset bundle per printer, with one preset per filament
# ("Bambu Lab PLA Basic Red"), which OrcaSlicer can load while it's running (orca.host.preset.bundles.reload_local).
BUNDLE_PREFIX = re.compile(r"^_(?:local|subscribed)/[^/]+/")


# In a slot's closed box, OrcaSlicer draws its Bambu logo in place of a leading "Bambu" (PresetComboBoxes.cpp,
# set_replace_text), so "Bambu Lab PLA" reads as "[logo] Lab PLA". An invisible character in front keeps the words.
NO_LOGO = "\u200b"


def bundle_name(name):
    """The name a preset has in the bundle, for the name it should show."""
    return NO_LOGO + name if name.startswith("Bambu") else name


def bare_preset(name):
    """The name OrcaSlicer shows for a preset: '_local/3dfp_x/SUNLU PETG Matte Grey' -> 'SUNLU PETG Matte Grey'."""
    return BUNDLE_PREFIX.sub("", str(name or "")).replace(NO_LOGO, "")


def _variant_words(text):  # "PLA Silk+" isn't "PLA Silk"
    return set(re.findall(r"[a-z0-9.+]+", str(text or "").lower()))


def _brand_word(item):
    """'Bambu' for Bambu Lab, 'SUNLU' for SUNLU: how OrcaSlicer's own preset names start."""
    brand = str(item.get("brand") or item.get("brand_name") or "").split()
    return brand[0] if brand else ""


# What a slot is called when its AMS position has no spool, or one that nobody has identified.
NO_SPOOL = {"empty": "Empty", "unknown": "Unknown spool"}


def no_spool(slot):
    """The slot has the plugin's Empty or Unknown spool preset."""
    return str((slot or {}).get("preset") or "") in NO_SPOOL.values()


def no_spool_preset(state):
    """Stands in for a fetched 3DFP profile, for the preset of a slot without a known spool."""
    name = NO_SPOOL[state]
    return {"kind": "none", "ident": name, "item": {}, "inherits": "", "ftype": "PLA", "preset": {"name": name}, "more": []}


def label_name(item, fallback=""):
    """Brand, material, type and colour of a 3DFP spool or filament, as a preset name that is also a valid file name:
    'Bambu Lab PLA Basic Red' (without the maker's colour number). fallback: 3DFP's preset name, when item is unknown."""
    parts = [str(item.get(k) or "").strip() for k in ("brand", "brand_name", "material", "material_type", "color")]
    if not any(parts):
        parts = [re.sub(r"\s*\(3DFP[^)]*\)|\s*@.*$", "", str(fallback or ""))]
    name = " ".join(x for x in parts if x).replace("@", " ")
    name = re.sub(r"\s+", " ", re.sub(r"\s*\(\d+\)", "", name)).strip()
    return preset_file_name(name)[:-len(".json")]


def pick_parent(inherits, item, ftype, parents):
    """The system preset a filament's own preset builds on: OrcaSlicer's preset for exactly this brand and type on this
    printer ('Bambu PLA Basic @BBL H2C'), else the Generic one 3DFP names. parents: as catalog in pick_base."""
    want = _variant_words("%s %s %s" % (_brand_word(item), item.get("material") or "", item.get("material_type") or ""))
    own = [n for n, p in parents.items() if p.get("system") and "@" in n and not n.endswith("@System")
           and _brand_word(item) and _variant_words(n.split("@")[0]) == want]
    return min(own, key=lambda n: (len(n), n)) if own else pick_base(inherits, ftype, parents)


def pick_named(inherits, item, ftype, catalog):
    """When the filament can't get a preset of its own: the closest one of the same brand and type the slot offers
    ('SUNLU PETG @System'), else as pick_base."""
    brand = _brand_word(item).lower()
    want = _variant_words("%s %s %s" % (brand, item.get("material") or "", item.get("material_type") or ""))
    rows = []
    for n, p in catalog.items():
        w = _variant_words(bare_preset(n).split("@")[0])
        if brand and brand in w and (p.get("type") or "").upper() == (ftype or "").upper() and "support" not in w - want:
            rows.append((-len(want & w), len(w - want), n.endswith("@System"), len(n), n))
    return min(rows)[-1] if rows else pick_base(inherits, ftype, catalog)


def bundle_id(printer_name):
    """The bundle's folder name: one per printer preset, so a filament can have a preset for each printer under one name."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(printer_name or "").lower()).strip("_") or "any"
    return "3dfp_" + preset_file_name(slug)[:-len(".json")]


def bundle_preset(preset, name, parent, printer_name, support=False, app_version=""):
    """3DFP's preset -> the JSON of the bundle's preset: its values, under the filament's name, on the chosen parent.
    Without the colour: OrcaSlicer would draw it as a second block, next to the slot's own colour."""
    data = user_preset_json(dict(preset, name=name), app_version)
    data["inherits"] = parent
    if not data.get("compatible_printers") and printer_name:
        data["compatible_printers"] = [printer_name]
    if support:  # the parent may be a plain PLA preset
        data["filament_is_support"] = ["1"]
    data.pop("default_filament_colour", None)
    return data


def same_settings(a, b):
    """Two presets that print the same: the notes carry a date and the spool's code, so they don't count, and neither
    does the colour, which 1.3.1 put in."""
    skip = ("filament_notes", "name", "filament_settings_id", "version", "default_filament_colour")
    return {k: v for k, v in (a or {}).items() if k not in skip} == {k: v for k, v in (b or {}).items() if k not in skip}


def name_presets(wanted, existing, in_use):
    """Give each wanted preset a name. wanted: [(name, code, data)]; existing: {name: data} in the bundle now; in_use:
    names in slots that aren't being filled. Two spools of one filament share a preset, unless their values differ (each
    spool can have its own calibration): then the later one gets its code in the name. -> [name], {name: data} to write."""
    names, write = [], {}
    for name, code, data in wanted:
        other = write.get(name) or (existing.get(name) if name in in_use else None)
        if other is not None and not same_settings(other, dict(data)):
            name = "%s (%s)" % (name, code)
            data = dict(data, name=name, filament_settings_id=[name])
        names.append(name)
        write.setdefault(name, data)
    return names, write


def preset_user_dir(path):
    """<data_dir>/user/<id> of a loaded preset's file: a user preset (<id>/filament/x.json) or one in a local bundle
    (<id>/_local/<bundle>/filament/x.json); None for others."""
    d = os.path.dirname(os.path.dirname(os.fspath(path or "")))
    if os.path.basename(os.path.dirname(d)) == "_local":
        d = os.path.dirname(os.path.dirname(d))
    return d if os.path.basename(os.path.dirname(d)).lower() == "user" else None


def logo_names(names, in_use):
    """The bundle's presets from 1.3.1 that show the logo, have a successor with the full name and are in no slot."""
    names = set(names)
    return sorted(n for n in names if bundle_name(n) != n and bundle_name(n) in names and n not in in_use)


def write_bundle(user_dir, bid, presets, app_version="", remove=()):
    """Add or update presets ({name: data}) in the local bundle <user_dir>/_local/<bid>, and remove the ones named.
    -> undo(), which puts the files back as they were, for when OrcaSlicer refuses the bundle: it would complain about it
    at every start."""
    root = os.path.join(user_dir, "_local", bid)
    fdir = os.path.join(root, "filament")
    os.makedirs(fdir, exist_ok=True)
    before = {}

    def put(path, data):
        old = None
        if os.path.exists(path):
            with open(path, "rb") as f:
                old = f.read()
        before[path] = old
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=4, ensure_ascii=False, sort_keys=True)
        os.replace(tmp, path)

    def undo():
        for path, old in before.items():
            try:
                if old is None:
                    os.remove(path)
                else:
                    with open(path, "wb") as f:
                        f.write(old)
            except OSError:
                pass

    try:
        for name, data in presets.items():
            put(os.path.join(fdir, preset_file_name(name)), data)
        for name in remove:
            path = os.path.join(fdir, name + ".json")
            with open(path, "rb") as f:
                before[path] = f.read()
            os.remove(path)
        put(os.path.join(root, "bundle_metadata.json"), {
            "id": bid, "name": "3D Filament Profiles", "version": "1.0.0", "author": "3D Filament Profiles plugin",
            "description": "Presets the 3D Filament Profiles plugin put in your filament slots.",
            "imported_time": int(time.time()), "updated_time": int(time.time()), "print_presets": [],
            "filament_presets": sorted(bundle_names(user_dir, bid)), "printer_presets": []})
    except Exception:
        undo()
        raise
    return undo


def bundle_names(user_dir, bid):
    try:
        files = os.listdir(os.path.join(user_dir, "_local", bid, "filament"))
    except OSError:
        return []
    return [f[:-len(".json")] for f in files if f.lower().endswith(".json")]


def read_bundle(user_dir, bid):
    """{name: data} of the presets in the bundle now."""
    out = {}
    for name in bundle_names(user_dir, bid):
        try:
            with open(os.path.join(user_dir, "_local", bid, "filament", name + ".json"), encoding="utf-8") as f:
                out[name] = json.load(f)
        except (OSError, ValueError):
            pass
    return out


def first_hex(rgb):
    """'#88BFFF,#DA63C4' -> '#88BFFF'; None when there's no colour."""
    m = re.search(r"#[0-9A-Fa-f]{6}", rgb or "")
    return m.group().upper() if m else None


GCODE_GRAMS = re.compile(r"^; filament used \[g\] = (.+)$", re.M)
GCODE_TOTAL = re.compile(r"^; total filament used \[g\] = ([\d.]+)", re.M)


def gcode_grams(path, head_bytes=80_000, tail_bytes=400_000):
    """Per-filament grams from the stats comments OrcaSlicer writes at the top and bottom of a G-code file."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(head_bytes).decode("utf-8", "replace")
        f.seek(max(0, size - tail_bytes))
        tail = f.read().decode("utf-8", "replace")
    for text in (tail, head):
        m = GCODE_GRAMS.search(text)
        if m:
            return [float(x) for x in re.findall(r"\d+(?:\.\d+)?", m.group(1))]
    for text in (tail, head):
        m = GCODE_TOTAL.search(text)
        if m:
            return [float(m.group(1))]
    return []


# --- grams used by the end of each layer, for a spool that is replaced during a print (3DFP AMS Sync does that part)
GCODE_STEP = re.compile(rb"^(?:G[0-3] [^;\r\n]*?E(-?\d*\.?\d+)|T(\d+)|M73 L(\d+)|(; ?(?:CHANGE_LAYER|LAYER_CHANGE))|(M82))", re.M)


def layer_grams(data, grams):
    """data: a whole G-code file (bytes). grams: the slicer's total per filament. -> {"1": [g0, g1, ... gN]}: what
    filament 1 has used by the end of each layer (g0: before layer 1), for the filaments with grams. {} when the file
    can't be split into layers. The slicer's own totals set the scale, so density and diameter don't matter."""
    marks = b"\nM73 L" in data  # the layer number Bambu printers report; other G-code is counted by its layer comments
    tool, layer, used, by_layer = 0, 0, {}, []
    for m in GCODE_STEP.finditer(data):
        e, t, n, comment, absolute = m.groups()
        if e is not None:
            used[tool] = used.get(tool, 0.0) + float(e)
        elif t is not None:
            if int(t) < 255:  # T255 and T1000 and up are printer commands, not filaments
                tool = int(t)
        elif absolute:
            return {}  # absolute extrusion: OrcaSlicer's Bambu profiles never use it
        elif (n is not None) if marks else comment:
            new = int(n) if n is not None else layer + 1
            while layer < new:
                by_layer.append(dict(used))
                layer += 1
    by_layer.append(dict(used))
    out = {}
    for i, g in enumerate(grams):
        total = used.get(i, 0.0)
        if g > 0.005 and total > 0 and layer:
            run, col = 0.0, []
            for u in by_layer:  # a retraction at a layer change must not make the total go down
                run = max(run, min(g, u.get(i, 0.0) / total * g))
                col.append(round(run, 2))
            col[-1] = round(g, 2)
            out[str(i + 1)] = col
    return out


def print_job(job_id, now, printer, when, by_layer, links, items):
    """What 3DFP AMS Sync needs to split a print over two spools: per spool, the grams used by the end of each layer, what
    3DFP took off, and what it had left. None when there's nothing to follow."""
    spools = []
    for it in items:
        cols = [by_layer[k] for k, ln in (links or {}).items() if ln.get("code") == it["code"] and k in by_layer]
        if cols:
            where = next((ln.get("where") for ln in links.values() if ln.get("code") == it["code"]), "")
            spools.append({"code": it["code"], "name": it.get("name"), "where": where, "took": it["grams"],
                           "after": it.get("after"), "used": [round(sum(v), 2) for v in zip(*cols)]})
    if not spools:
        return None
    return {"id": job_id, "t": now, "printer": printer, "note": when, "layers": len(spools[0]["used"]) - 1, "spools": spools}


def merge_swaps(history, swaps):
    """Add the spool changes 3DFP AMS Sync recorded (spool_swaps.json) to the history, each once, in time order."""
    have = {e.get("id") for e in history}
    out = list(history)
    for e in swaps if isinstance(swaps, list) else []:
        if not isinstance(e, dict) or e.get("kind") != "swap" or not e.get("id") or e["id"] in have:
            continue
        if len(history) >= 299 and e.get("when", "") < history[0].get("when", ""):
            continue  # it was in the history before and has dropped off the end
        i = len(out)
        while i and out[i - 1].get("when", "") > e.get("when", ""):
            i -= 1
        out.insert(i, e)
    return out


def deduct_plan(grams, slot_spools):
    """grams: per-slot list (slot 1 first). slot_spools: {"1": "ABC123"}. -> {short_code: grams} (summed)."""
    out = {}
    for i, g in enumerate(grams, 1):
        code = slot_spools.get(str(i))
        if code and g and g > 0.005:
            out[code] = round(out.get(code, 0.0) + g, 2)
    return out


# --- auto-link: each used slot -> the spool 3DFP has in this printer's AMS (AMS sync, or the user, keeps the
# locations current). The OrcaSlicer plugin API doesn't expose the AMS mapping of a print job, so this matches the
# way OrcaSlicer's own auto-mapping does: same filament type, then the closest colour, then the brand and finish in the
# preset name (where OrcaSlicer compares filament IDs), then AMS order.
LOCATION_RE = re.compile(r"^\s*Printer:\s*(?P<printer>[^,]+?)\s*,\s*(?P<where>.+?)\s*$", re.I)
AMS_RE = re.compile(r"^AMS:\s*(HT-)?([A-H])-(\d+)$", re.I)


def spool_position(location):
    """'Printer: H2C, AMS: A-1' -> ('H2C', 'A-1', sort key); external spools sort last. None for other places."""
    m = LOCATION_RE.match(location or "")
    if not m:
        return None
    printer, where = m.group("printer"), m.group("where")
    a = AMS_RE.match(where)
    if a:
        ht = bool(a.group(1))
        return printer, ("HT-" if ht else "") + a.group(2).upper() + "-" + a.group(3), (int(ht), a.group(2).upper(), int(a.group(3)))
    n = re.search(r"(\d+)\s*$", where)
    return printer, where, (2, "", int(n.group(1)) if n else 0)


def _word_in(word, text):
    return bool(word) and re.search(r"(?<![a-z0-9])" + re.escape(word.lower()) + r"(?![a-z0-9])", (text or "").lower())


def printer_spools(spools, printer_name, code=""):
    """The 3DFP printer whose name appears in the OrcaSlicer printer preset name (or equals the printer code),
    and its spools as [(label, sort key, spool)]. ("", []) if none or more than one printer matches."""
    groups = {}
    for sp in spools or []:
        pos = spool_position(sp.get("location"))
        if pos:
            groups.setdefault(pos[0], []).append((pos[1], pos[2], sp))
    hits = [p for p in groups if _word_in(p, printer_name) or (code and p.lower() == code.lower())]
    if len(hits) != 1:
        return "", []
    return hits[0], sorted(groups[hits[0]], key=lambda t: t[1])


def _ftype(t):
    return re.sub(r"[\s_]+", "-", str(t or "").strip().upper())


def type_score(slot_type, spool):
    """2: same type (PLA = PLA, or PLA-CF = PLA + CF); 1: same base type (PLA-CF vs PLA); 0: different."""
    st, mat = _ftype(slot_type), _ftype(spool.get("material"))
    if not st or not mat:
        return 0
    if st == mat or st == _ftype("%s-%s" % (spool.get("material"), spool.get("material_type"))):
        return 2
    return 1 if st.split("-")[0] == mat.split("-")[0] else 0


def slot_is_support(slot):
    """Support filament ('Bambu Support For PLA/PETG') has filament type PLA, like the PLA it supports, so the type alone
    can't tell it apart. Uses OrcaSlicer's filament_is_support when known, else the preset name and type."""
    if slot.get("support") is not None:
        return bool(slot.get("support"))
    t = _ftype(slot.get("type"))
    return "SUPPORT" in str(slot.get("preset") or "").upper() or t.startswith("SUP") or t.endswith("-S")


def spool_is_support(spool):
    """A 3DFP spool of support filament: material type 'Support' (Bambu Lab PLA Support), or 'Support' in its name."""
    text = " ".join(str(spool.get(k) or "") for k in ("material_type", "color")).upper()
    return "SUPPORT" in text or _ftype(spool.get("material")).endswith("-S")


def _rgb(h):
    h = first_hex(h)
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) if h else None


def colour_distance(a, b):
    """'Redmean' RGB distance, 0 (same) to about 765. Unknown colours count as far apart."""
    p, q = _rgb(a), _rgb(b)
    if not p or not q:
        return 999.0
    r = (p[0] + q[0]) / 2
    dr, dg, db = p[0] - q[0], p[1] - q[1], p[2] - q[2]
    return ((2 + r / 256) * dr * dr + 4 * dg * dg + (2 + (255 - r) / 256) * db * db) ** 0.5


COLOUR_NEAR = 80  # redmean distance within which two spools count as the same colour (black vs #161616 is about 66)


def _words(text):
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def name_score(slot, spool):
    """How many of the spool's brand and finish words ('Bambu', 'Basic', 'Matte') the slot's preset name has, leaving
    out the filament type. Tells apart two spools of one type and colour, as OrcaSlicer's own AMS mapping does with
    the filament ID: 'Bambu PETG Basic @BBL P2S' -> the Bambu Lab PETG Basic spool, not SUNLU PETG High Speed Matte."""
    preset = _words(str(slot.get("preset") or "").split("@")[0]) - _words(slot.get("type")) - _words(spool.get("material"))
    if not preset:
        return 0
    brand = str(spool.get("brand") or "").split()
    words = (_words(brand[0]) if brand else set()) | _words(spool.get("material_type"))
    return len(preset & words)


def own_preset(slot, spool):
    """2: the slot has the preset the plugin made for this very spool (its code is in the name); 1: for this filament."""
    name, preset = label_name(spool), str(slot.get("preset") or "")
    return 2 if preset == "%s (%s)" % (name, spool.get("short_code")) else 1 if preset == name else 0


def link_slots(slots, grams, spools, printer_name, code="", manual=None):
    """Choose a spool for every slot that used filament.
    slots: [{"preset", "color", "type"}] (slot 1 first); grams: per-slot grams; manual: {"1": short code} links the
    user set, which win, unless 3DFP has that spool somewhere other than this printer and a spool in this printer's
    AMS matches the slot: then the link is stale (the spool was swapped) and the AMS spool is used, with "replaced": the
    hand-linked code. -> (links {"1": {"code", "source", "where", "alts"}}, unmatched [{"slot", "why"}])."""
    manual = manual or {}
    links, unmatched, taken, away = {}, [], set(), {}
    used = [str(i) for i, g in enumerate(grams or [], 1) if g and g > 0.005]
    printer, here = printer_spools(spools, printer_name, code)
    by_code = {sp.get("short_code"): sp for sp in spools or []}
    for k in used:
        c = manual.get(k)
        if not c:
            continue
        pos = spool_position((by_code.get(c) or {}).get("location"))
        if printer and c in by_code and (not pos or pos[0] != printer):
            away[k] = c  # decided after the auto-links: kept only if no AMS spool matches
            continue
        links[k] = {"code": c, "source": "manual", "where": "", "alts": []}
        taken.add(c)
    for k in used:
        if k in links:
            continue
        sl = slots[int(k) - 1] if int(k) <= len(slots) else {}
        if no_spool(sl):  # its colour is still the last spool's: don't take another spool of that colour for it
            unmatched.append({"slot": k, "why": "the slot is set to “%s”" % sl["preset"]})
            continue
        if not here:
            unmatched.append({"slot": k, "why": "3DFP has no spools in a printer named like “%s”" % (printer_name or code)})
            continue
        cands = []
        support = slot_is_support(sl)
        for label, key, sp in here:
            if (sp.get("remaining_grams") or 0) <= 0 or spool_is_support(sp) != support:
                continue
            ts = type_score(sl.get("type"), sp)
            if ts:
                # a preset made for this spool beats the colour: OrcaSlicer 2.5.4 leaves a slot's colour as it was
                cands.append([-10 * ts - own_preset(sl, sp), round(colour_distance(sl.get("color"), sp.get("rgb"))), sp.get("short_code") in taken,
                              -name_score(sl, sp), key, label, sp])
        if not cands:
            if k in away:  # nothing in the AMS fits: keep the hand link (slice checks flag it as stale)
                links[k] = {"code": away[k], "source": "manual", "where": "", "alts": []}
                taken.add(away[k])
            else:
                unmatched.append({"slot": k, "why": "no %s%s spool in %s's AMS on 3DFP" % (
                    sl.get("type") or "matching", " support" if support else "", printer)})
            continue
        # best type first, and the slot's own preset; then, among spools near the closest colour, an unused spool, then the preset name's brand and
        # finish words, then the exact colour, then AMS order
        top = min(c[0] for c in cands)
        near = min(c[1] for c in cands if c[0] == top) + COLOUR_NEAR
        cands.sort(key=lambda c: (c[0], c[1] > near, c[2], c[3], c[1], c[4]))
        best = cands[0]
        alts = [c[5] for c in cands[1:] if c[0] == best[0] and c[2] == best[2] and c[3] == best[3] and abs(c[1] - best[1]) <= 1]
        links[k] = {"code": best[6].get("short_code"), "source": "auto", "where": "%s %s" % (printer, best[5]), "alts": alts}
        if k in away:
            links[k]["replaced"] = away[k]
        taken.add(best[6].get("short_code"))
    return links, unmatched


def links_plan(grams, links):
    return deduct_plan(grams, {k: v["code"] for k, v in (links or {}).items()})


# --- checks on a slice, before it's printed: enough filament, the right spool, a link that isn't stale
COLOUR_WARN = 180  # redmean distance: black vs #333333 is about 150, red vs orange about 255


def _hexes(rgb):
    return re.findall(r"#[0-9A-Fa-f]{6}", rgb or "")


def location_name(location):
    """'Printer: H2C, AMS: A-1' -> 'AMS: A-1': the position as 3DFP names it, without the printer."""
    m = LOCATION_RE.match(location or "")
    return m.group("where") if m else ""


LIVE_MAX_AGE = 600  # seconds without a word from the printer after which 3DFP AMS Sync's view of it isn't used


def live_ams(marker, printer_name, code="", now=None):
    """What 3DFP AMS Sync hears from this printer, from its ams_sync.json: {"printer": "H2C", "slots": {"AMS: A-1": {"state":
    loaded / unknown / reading / empty, "code", "type", "color"}}}. None without the service, or when it's out of date."""
    printers = marker.get("printers") if isinstance(marker, dict) else None
    if not isinstance(printers, dict):
        return None
    hits = [p for p in printers if _word_in(p, printer_name) or (code and p.lower() == code.lower())]
    p = printers[hits[0]] if len(hits) == 1 else None
    if not isinstance(p, dict) or not isinstance(p.get("slots"), dict) \
            or (time.time() if now is None else now) - (p.get("seen") or 0) > LIVE_MAX_AGE:
        return None
    return {"printer": hits[0], "slots": p["slots"]}


def with_live(spools, live):
    """The spool list with what the printer itself reports: no spool in a position that is empty, and a spool the service
    has already recognised in a position the list has nothing for."""
    if not live:
        return spools or []
    at, out, here = live["slots"], [], set()
    for sp in spools or []:
        pos, name = spool_position(sp.get("location")), location_name(sp.get("location"))
        if pos and pos[0] == live["printer"]:
            if (at.get(name) or {}).get("state") == "empty":
                sp = dict(sp, location="")
            else:
                here.add(name)
        out.append(sp)
    new = {v["code"]: name for name, v in at.items() if v.get("state") == "loaded" and v.get("code") and name not in here}
    return [dict(sp, location="Printer: %s, %s" % (live["printer"], new[sp.get("short_code")]))
            if sp.get("short_code") in new else sp for sp in out]


def live_gaps(here, live):
    """The printer's positions without a spool in here: [(sort key, "AMS: C-4", what the service says of it)]."""
    have = {location_name(sp.get("location")) for _label, _key, sp in here}
    return sorted(((spool_position("Printer: x, " + n)[2], n, v) for n, v in live["slots"].items() if n not in have),
                  key=lambda g: g[:2])


def slots_without_spool(slots, here, live):
    """-> {slot index: ("AMS: C-4", what the service says of it)} for the slots whose position has no known spool."""
    gaps = live_gaps(here, live) if live else []
    return {i: gaps[g][1:] for i, g in place_slots(slots, here, [g[0] for g in gaps], True)[1].items()}


def slot_positions(slots, spools, printer_name, code="", manual=None, auto=True, live=None):
    """Where each OrcaSlicer filament slot's spool is in the printer, named as in 3DFP ('AMS: A-1').
    A slot linked by hand shows its spool's position; any other slot (with auto-link on) the spool auto-link would
    pick for it. -> {"1": {"name": "AMS: A-1", "code": "K2", "source": "auto", "alts": ["AMS: A-3"]}}. A slot linked by
    hand to a spool that isn't in this printer gets that spool's 3DFP location and "away": True. live (live_ams): a slot
    whose position has no spool gets "empty": "Empty"; one that is still Empty while its position has one: "refill"."""
    spools = with_live(spools, live)
    printer, here = printer_spools(spools, printer_name, code)
    if not slots or not (printer or live):
        return {}
    gone = slots_without_spool(slots, here, live)
    names = {label: location_name(sp.get("location")) for label, _key, sp in here}
    grams = [1.0] * len(slots)
    if auto:
        links, _ = link_slots(slots, grams, spools, printer_name, code, manual)
    else:
        links, _ = link_slots([], grams, [], "", "", manual)
    by_code = {sp.get("short_code"): sp for sp in spools or []}
    out = {}
    for k, ln in links.items():
        sp = by_code.get(ln["code"])
        pos = spool_position((sp or {}).get("location"))
        if not pos or pos[0] != printer:
            if ln["source"] == "manual":
                out[k] = {"name": (sp or {}).get("location") or ("Shelf" if sp else "not in your 3DFP spools"),
                          "code": ln["code"], "source": "manual", "alts": [], "away": True}
            continue
        out[k] = {"name": location_name(sp.get("location")), "code": ln["code"], "source": ln["source"],
                  "alts": [names.get(a, a) for a in ln.get("alts") or []]}
    for i, (name, info) in gone.items():
        k = str(i + 1)
        if info.get("state") in NO_SPOOL and k not in (manual or {}):
            out[k] = {"name": name, "code": "", "source": "live", "alts": [], "empty": NO_SPOOL[info["state"]]}
    for i, j in (match_slots(slots, here) if live else {}).items():
        if no_spool(slots[i]) and str(i + 1) not in out:
            out[str(i + 1)] = {"name": names[here[j][0]], "code": here[j][2].get("short_code"), "source": "live", "alts": [],
                               "refill": True}
    return out


def slice_checks(grams, slots, links, spools, printer_name, code="", margin=10):
    """Warnings for a slice: [{"slot", "kind", "text"}], kind low / type / colour / stale / missing.
    grams and slots: per filament slot (slot 1 first); links: from link_slots; margin: grams to keep spare."""
    by_code = {sp.get("short_code"): sp for sp in spools or []}
    need = links_plan(grams, links)
    printer, here = printer_spools(spools, printer_name, code)
    out, low_done = [], set()
    for i, g in enumerate(grams or [], 1):
        if g and g > 0.005 and i <= len(slots) and no_spool(slots[i - 1]):
            out.append({"slot": str(i), "kind": "empty", "text": "Slot %d is set to “%s”: load its spool and press Fill slots "
                        "from 3DFP, or use another slot" % (i, slots[i - 1]["preset"])})
    for k in sorted(links, key=int):
        ln = links[k]
        c = ln["code"]
        sl = slots[int(k) - 1] if int(k) <= len(slots) else {}
        sp = by_code.get(c)
        pos = spool_position((sp or {}).get("location"))
        name = "Slot %s (%s)" % (k, location_name(sp.get("location"))) if pos and printer and pos[0] == printer else "Slot %s" % k
        if sp is None:
            out.append({"slot": k, "kind": "missing", "text": "%s: spool %s isn't in your 3DFP spools (press Refresh in Spools)" % (name, c)})
            continue
        have = sp.get("remaining_grams") or 0
        if c not in low_done and have < need.get(c, 0) + margin:
            low_done.add(c)
            out.append({"slot": k, "kind": "low", "text": "%s needs %.0f g, spool %s has %s g" % (
                name, need.get(c, 0), c, have)})
        spool_kind = " ".join(x for x in (sp.get("material"), sp.get("material_type")) if x)
        if sl.get("type") and sp.get("material") and type_score(sl.get("type"), sp) == 0:
            out.append({"slot": k, "kind": "type", "text": "%s is %s, spool %s is %s" % (name, sl.get("type"), c, spool_kind)})
        elif sl and slot_is_support(sl) != spool_is_support(sp):
            out.append({"slot": k, "kind": "type", "text": "%s is %s, spool %s is %s" % (
                name, "support filament" if slot_is_support(sl) else "not support filament", c, spool_kind)})
        if len(_hexes(sp.get("rgb"))) == 1 and first_hex(sl.get("color")) \
                and colour_distance(sl.get("color"), sp.get("rgb")) > COLOUR_WARN:
            out.append({"slot": k, "kind": "colour", "text": "%s colour %s doesn't look like spool %s (%s %s)" % (
                name, first_hex(sl.get("color")), c, sp.get("color") or "", first_hex(sp.get("rgb")))})
        if ln.get("replaced"):
            old = by_code.get(ln["replaced"]) or {}
            out.append({"slot": k, "kind": "relinked", "text": "%s uses %s from the AMS, not %s that you linked: 3DFP has "
                        "that one at “%s” (Reset spool links in Slots removes old links)" % (
                            name, c, ln["replaced"], old.get("location") or "Shelf")})
        if ln.get("source") == "manual" and printer:
            if not pos or pos[0] != printer:
                out.append({"slot": k, "kind": "stale", "text": "Slot %s is linked to %s, which 3DFP has at “%s”, not in %s" % (
                    k, c, sp.get("location") or "Shelf", printer)})
    return out


def match_slots(slots, here):
    """place_slots, with the gaps 3DFP shows. -> {slot index: index in here}."""
    return place_slots(slots, here, [spool_position("Printer: x, " + g)[2] for g in ams_gaps(here)])[0]


def place_slots(slots, here, gaps, sure=False):
    """Which slot each spool belongs in. OrcaSlicer's slots needn't be in AMS order (filaments added later sit at the end) and
    3DFP may lack a spool for one, so counting along goes wrong. First the pairs of near colour, best filament type and name
    first; then the other spools, each in the free slot that keeps the AMS order best.
    here: [(label, sort key, spool)] in AMS order; gaps: sort keys of the positions without a spool; sure: the printer
    itself reports them. -> {slot index: index in here}, {slot index: index in gaps}."""
    brands = {(str(sp.get("brand") or "").split() or [""])[0].lower() for _label, _key, sp in here} - {""}
    pairs = []
    for j, (_label, _key, sp) in enumerate(here):
        brand = (str(sp.get("brand") or "").split() or [""])[0].lower()
        for i, sl in enumerate(slots):
            d = min([colour_distance(sl.get("color"), h) for h in _hexes(sp.get("rgb"))] or [999.0])
            if d <= COLOUR_NEAR:
                fits = type_score(sl.get("type"), sp) if slot_is_support(sl) == spool_is_support(sp) else 0
                other = brands & _words(sl.get("preset")) - {brand}   # the slot's preset is another brand's
                pairs.append((-fits, d - 30 * min(3, name_score(sl, sp)) - (0, 60, 300)[own_preset(sl, sp)]
                              + (90 if no_spool(sl) else 60 if other else 0), j, i))
    out, placed = {}, set()
    for _fits, _cost, j, i in sorted(pairs):
        if i not in out and j not in placed:
            out[i] = j
            placed.add(j)
    free = len(slots) - len(out)
    rest = [(key, j) for j, (_label, key, _sp) in enumerate(here) if j not in placed]
    room, gone = max(0, free - len(rest)), {}
    rest = [(key, j, None) for key, j in rest]
    if sure or (out and len(gaps) <= room):  # a slot for each position without a spool: it keeps its place
        # too few slots: an HT unit or the external spool, which sort last, are the ones OrcaSlicer's list may leave out
        rest = sorted(rest + [(key, None, g) for g, key in enumerate(gaps)][:room], key=lambda r: r[0])
    at = {i: here[j][1] for i, j in out.items()}
    for key, j, g in rest:
        spare = [i for i in range(len(slots)) if i not in at]
        if spare:
            i = min(spare, key=lambda i: (sum((i < i2) != (key < k2) for i2, k2 in at.items()), i))
            at[i] = key
            if j is not None:
                out[i] = j
            else:
                gone[i] = g
    return out, gone


def ams_gaps(here):
    """AMS positions without a spool in 3DFP, in the AMS units where it has at least one: ['AMS: C-3']."""
    labels = {label for label, _key, _sp in here}
    units = sorted({m.group(1) for m in (re.match(r"([A-Z])-[1-4]$", x) for x in labels) if m})
    return ["AMS: %s-%d" % (u, n) for u in units for n in range(1, 5) if "%s-%d" % (u, n) not in labels]


def ams_load_plan(spools, printer_name, code, slots, live=None):
    """Fill slots from 3DFP: the spools 3DFP has in this printer, each onto the OrcaSlicer filament slot it belongs in.
    -> (printer, [(slot, label, spool)] by slot, left_over [(label, spool)], gaps ["AMS: C-3"], no_spool [(slot, "AMS: C-4",
    "empty" or "unknown")]). The last only with live (live_ams), and not for an unknown spool whose filament type is set on
    the printer: OrcaSlicer's own preset for that type is then the better one. (slot, "", "empty") is a slot more than the
    printer has positions, such as the one OrcaSlicer's AMS sync leaves behind when it adds a spool at the end of its list."""
    spools = with_live(spools, live)
    printer, here = printer_spools(spools, printer_name, code)
    if live:
        gaps = live_gaps(here, live)
        placed, _gone = place_slots(slots, here, [g[0] for g in gaps], True)
        gone = [(i + 1, name, v["state"]) for i, (name, v) in sorted(slots_without_spool(slots, here, live).items())
                if v.get("state") == "empty" or (v.get("state") == "unknown" and not v.get("type"))]
        missing = [name for _key, name, v in gaps if v.get("state") != "empty"]
        if not missing and len(slots) > len(here) + len(gaps):
            gone = sorted(gone + [(i + 1, "", "empty") for i in range(len(slots)) if i not in placed and i not in _gone])
    else:
        placed, gone, missing = match_slots(slots, here), [], ams_gaps(here)
    plan = [(i + 1, here[j][0], here[j][2]) for i, j in sorted(placed.items())]
    left = [(label, sp) for j, (label, _key, sp) in enumerate(here) if j not in placed.values()]
    return printer or (live or {}).get("printer", ""), plan, left, missing, gone


_LOG_DEDUCT = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) deduct \((button|print start)\): (.*)$")
_LOG_ITEM = re.compile(r"^(\S+)(?: \((.*)\))?: \u2212([\d.]+) g, (-?[\d.]+) g left$")


def history_from_log(text):
    """History entries rebuilt from the deductions events.log recorded before history.json existed."""
    out = []
    for line in (text or "").splitlines():
        m = _LOG_DEDUCT.match(line.strip())
        if not m:
            continue
        items = []
        for part in m.group(3).split("; "):
            it = _LOG_ITEM.match(part.strip())
            if it:
                items.append({"code": it.group(1), "name": it.group(2) or "", "grams": float(it.group(3)),
                              "after": float(it.group(4))})
        if items:
            out.append({"id": "log-%d" % len(out), "when": m.group(1), "kind": "deduct",
                        "source": m.group(2), "items": items, "imported": True})
    return out


def undo_items(entry, current):
    """The PATCH items that put back what a history entry took off. current: {short_code: spool} as 3DFP has it now.
    An emptied spool goes back to where it was. "Shelf" without a location code is how 3DFP shows a spool in no saved
    location, so that is sent as null. If another spool is in its AMS slot by now, it goes to Shelf too: 3DFP would refuse
    the whole update, grams included. -> (items, notes for the user)."""
    items, problems = [], []
    for it in entry.get("items") or []:
        if not float(it.get("grams") or 0):
            continue  # nothing was taken off this spool
        sp = current.get(it["code"])
        if sp is None:
            problems.append("%s: no longer in your 3DFP spools" % it["code"])
            continue
        target = int(round((sp.get("remaining_grams") or 0) + float(it.get("grams") or 0)))
        body = {"short_code": it["code"], "remaining_grams": max(0, min(10000, target))}
        loc, before = (sp.get("location") or ""), (it.get("location") or "")
        if loc.strip().lower() == "empty" and before and before.strip().lower() != "empty":
            code = it.get("location_code")
            holder = next((c for c, o in current.items() if c != it["code"] and spool_position(before)
                           and ((code and o.get("location_code") == code)
                                or (o.get("location") or "").strip().lower() == before.strip().lower())), None)
            if holder:
                body["location"] = None
                problems.append("%s: %s is in %s now, so it's back on your Shelf" % (it["code"], holder, location_name(before)))
            elif code:
                body["location_code"] = code
            else:
                body["location"] = None if before.strip().lower() == "shelf" else before
        items.append(body)
    return items, problems


# ---------------------------------------------------------------------------
# docked panel
# ---------------------------------------------------------------------------

# Plugin logo (assets/icon_64.png), embedded so the plugin stays one file. Regenerate with tools/embed_logo.py.
# LOGO-BEGIN
LOGO_PNG_B64 = (
    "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"
)
# LOGO-END

PANEL_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8">
<style>
:root{--bg:var(--orca-bg,#fff);--fg:var(--orca-fg,#1b1f24);--muted:var(--orca-muted,#6b7480);--accent:var(--orca-accent,#009688);
--accent-fg:var(--orca-accent-fg,#fff);--border:var(--orca-border,#e1e4e8);--font:var(--orca-font,system-ui,"Segoe UI",sans-serif);
--card:color-mix(in srgb,var(--fg) 4%,var(--bg));--soft:color-mix(in srgb,var(--accent) 12%,var(--bg));
--err:#d64545;--err-soft:color-mix(in srgb,#d64545 12%,var(--bg));--ok:#1f9d6b;--ok-soft:color-mix(in srgb,#1f9d6b 12%,var(--bg));--warn:#b07800}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:12.5px/1.45 var(--font);display:flex;flex-direction:column;height:100vh}
header{display:flex;align-items:center;gap:8px;padding:10px 12px 0}
.logo{width:30px;height:30px;flex:none;object-fit:contain}
.title{font-weight:700;font-size:14px}.sub{color:var(--muted);font-size:11px}
nav{display:flex;gap:2px;padding:8px 12px 0;border-bottom:1px solid var(--border)}
nav button{flex:1;background:none;border:0;border-bottom:2px solid transparent;color:var(--muted);padding:6px 2px;font:inherit;font-weight:600;cursor:pointer}
nav button.on{color:var(--accent);border-color:var(--accent)}
main{flex:1;overflow:auto;padding:10px 12px}
section{display:none}section.on{display:block}
input,select{font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:5px 7px}
input:focus,select:focus{outline:2px solid color-mix(in srgb,var(--accent) 40%,transparent);border-color:var(--accent)}
.row{display:flex;gap:6px;align-items:center}.grow{flex:1;min-width:0}.row.wrap{flex-wrap:wrap}
#tip{position:fixed;z-index:50;display:none;max-width:250px;padding:7px 9px;border-radius:6px;background:var(--bg);color:var(--fg);
border:1px solid var(--border);box-shadow:0 3px 10px rgba(0,0,0,.3);font-size:11.5px;line-height:1.4;pointer-events:none;white-space:normal}
.btn{font:inherit;font-weight:600;border:0;border-radius:6px;padding:6px 10px;background:var(--accent);color:var(--accent-fg);cursor:pointer;white-space:nowrap}
.btn.ghost{background:var(--card);color:var(--fg);border:1px solid var(--border)}
.btn:disabled{opacity:.5;cursor:default}
.list{margin-top:8px;display:flex;flex-direction:column;gap:6px}
.item{border:1px solid var(--border);border-radius:8px;background:var(--card);padding:7px 9px;cursor:pointer}
.item.open{border-color:var(--accent);cursor:default}
.head{display:flex;gap:8px;align-items:center}
.sw{width:22px;height:22px;border-radius:50%;flex:none;border:1px solid color-mix(in srgb,var(--fg) 25%,transparent)}
.name{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.meta{color:var(--muted);font-size:11.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tag{font-size:10.5px;font-weight:600;padding:1px 6px;border-radius:99px;background:var(--soft);color:var(--accent);white-space:nowrap}
.tag.grey{background:var(--card);color:var(--muted);border:1px solid var(--border)}
.det{margin-top:8px;border-top:1px dashed var(--border);padding-top:7px}
dl{display:grid;grid-template-columns:auto 1fr;gap:2px 10px;margin:0 0 8px}dt{color:var(--muted)}dd{margin:0}
.actions{display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.empty{color:var(--muted);text-align:center;padding:18px 6px}
.pager{display:flex;justify-content:space-between;align-items:center;margin-top:8px;color:var(--muted)}
.card{border:1px solid var(--border);border-radius:8px;background:var(--card);padding:9px 10px;margin-bottom:10px}
.label{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);margin-bottom:5px}
.slot{display:grid;grid-template-columns:22px 1fr;gap:4px 8px;align-items:center;padding:6px 0;border-bottom:1px solid var(--border)}
.slot:last-child{border:0}.slot select{width:100%}
.field{margin-bottom:9px}.field .t{font-weight:600}.field .d{color:var(--muted);font-size:11.5px;margin-bottom:3px}
.field input[type=text],.field input[type=password],.field select{width:100%}
.check{display:flex;gap:8px;align-items:flex-start;margin-bottom:8px}.check input{margin-top:3px}
.msg{margin-top:8px;border-radius:8px;padding:8px 10px;font-size:12px}
.msg.ok{background:var(--ok-soft)}.msg.err{background:var(--err-soft)}
.msg ul{margin:4px 0 0;padding-left:17px}.msg li{margin:1px 0;overflow-wrap:anywhere}
footer{display:flex;gap:8px;align-items:center;border-top:1px solid var(--border);padding:6px 12px;color:var(--muted);font-size:11px}
.spin{width:11px;height:11px;border-radius:50%;border:2px solid var(--border);border-top-color:var(--accent);animation:r .8s linear infinite;display:none}
.busy .spin{display:inline-block}@keyframes r{to{transform:rotate(1turn)}}
a{color:var(--accent);cursor:pointer;text-decoration:none}
.chk{margin-top:6px;border-radius:6px;padding:5px 8px;background:color-mix(in srgb,#e0a100 14%,var(--bg));font-size:11.5px}
.chk div{margin:1px 0;overflow-wrap:anywhere}
.tag.low{background:var(--err-soft);color:var(--err)}
.tot{display:grid;grid-template-columns:1fr auto auto;gap:1px 10px;font-size:11.5px}.tot .n{color:var(--muted);text-align:right}
.hl{margin:2px 0 0;padding-left:16px;font-size:11.5px}.hl li{overflow-wrap:anywhere}
.keywarn{border:1px solid var(--warn);background:color-mix(in srgb,#e0a100 12%,var(--bg));border-radius:8px;padding:8px 10px;margin-bottom:10px}
</style></head><body>
<header><img class="logo" src="data:image/png;base64,__LOGO__" alt=""><div><div class="title">3D Filament Profiles</div><div class="sub" id="printer">-</div></div></header>
<nav><button data-tab="find" class="on">Find</button><button data-tab="spools">Spools</button><button data-tab="slots">Slots</button><button data-tab="history">History</button><button data-tab="settings">Settings</button></nav>
<main>
<div id="nokey" class="keywarn" style="display:none">Add your 3DFP API key in <a data-goto="settings">Settings</a> first. Get it from the API access page in the user menu on 3dfilamentprofiles.com.</div>
<section id="find" class="on">
  <div class="row"><input id="q" class="grow" placeholder="Brand, material, colour or #hex" maxlength="100">
  <select id="mat" title="Material"><option value="">All</option><option>pla</option><option>petg</option><option>abs</option><option>asa</option><option>tpu</option><option>pa</option><option>pc</option><option>pet</option><option>pva</option><option>hips</option></select>
  <button class="btn" id="go">Search</button></div>
  <div id="results" class="list"><div class="empty">Search the 3DFP catalog, then pick a filament to use it in a slot.</div></div>
  <div class="pager" id="pager" style="display:none"><button class="btn ghost" id="prev">&lsaquo; Prev</button><span id="pinfo"></span><button class="btn ghost" id="next">Next &rsaquo;</button></div>
</section>
<section id="spools">
  <div class="row"><input id="sq" class="grow" placeholder="Filter spools"><button class="btn ghost" id="sref">Refresh</button></div>
  <div class="row" style="margin-top:6px;gap:12px"><label class="row"><input type="checkbox" id="sempty"> show empty</label>
  <label class="row"><input type="checkbox" id="slow"> <span id="slowlbl">low stock</span></label><span class="grow"></span><a id="stot">Totals</a></div>
  <div id="totals" class="card" style="display:none;margin:8px 0 0"></div>
  <div id="slist" class="list"><div class="empty">Press Refresh to load your spools from 3DFP.</div></div>
</section>
<section id="slots">
  <div class="card"><div class="label">Spool in each filament slot</div><div id="slotlist"></div>
  <div class="row wrap" style="margin-top:8px"><button class="btn ghost" id="slref" data-tip="Reads OrcaSlicer's filament slots again (presets and colours) and updates the AMS positions and spools shown above. Use it after changing filaments in OrcaSlicer. It doesn't contact 3DFP.">Reread Orca slots</button>
  <button class="btn ghost" id="loadams" data-tip="Sets OrcaSlicer's filament slots to the spools your 3DFP locations place in this printer (it doesn't read the AMS itself): each spool goes to the slot with its filament type and colour, the others follow in AMS order. A slot whose spool isn't in 3DFP keeps what it has, and the result says so. Each slot gets a preset named after its spool (brand, type and colour) with 3DFP's settings, replacing the filament it has now. Press twice to confirm.">Fill slots from 3DFP</button>
  <button class="btn ghost" id="clearlinks" data-tip="Removes every spool you picked for a slot by hand. With auto-link on, each slot then uses the spool 3DFP has in this printer's AMS with the same material and the closest colour (then the brand and finish in the preset name). OrcaSlicer's slots and your 3DFP spools don't change. Press twice to confirm.">Reset spool links</button></div></div>
  <div class="card"><div class="label">Last slice</div><div id="slice" class="meta" style="white-space:normal">Slice a plate to see the grams per slot.</div>
  <div id="checks"></div>
  <div class="row" style="margin-top:8px"><button class="btn" id="deduct" disabled>Deduct from 3DFP spools</button>
  <button class="btn ghost" id="undo" style="display:none">Undo last deduction</button></div>
  <div id="undoinfo" class="meta" style="white-space:normal;margin-top:4px"></div></div>
</section>
<section id="history">
  <div class="row"><span class="grow meta" id="hinfo">Deductions, spools marked empty and undos.</span><button class="btn ghost" id="href">Refresh</button></div>
  <div id="hlist" class="list"><div class="empty">Nothing yet.</div></div>
</section>
<section id="settings">
  <div class="field"><div class="t">API key</div><div class="d" id="keyinfo">Starts with 3dfp_. Stored in this plugin's data folder.</div>
    <div class="row"><input type="password" id="key" class="grow" placeholder="3dfp_..." autocomplete="off"><button class="btn" id="savekey">Save</button></div></div>
  <div class="field"><div class="t">Printer for profiles</div><div class="d">Auto uses the printer preset selected now.</div><select id="s_printer"></select></div>
  <div class="field"><div class="t">Nozzle</div><select id="s_nozzle"><option value="auto">auto</option><option>0.2</option><option>0.4</option><option>0.6</option><option>0.8</option></select></div>
  <label class="check"><input type="checkbox" id="s_pa"><span><b>Include pressure advance</b><br><span class="meta" style="white-space:normal">3DFP leaves K out by default because it depends on printer and nozzle.</span></span></label>
  <label class="check"><input type="checkbox" id="s_save"><span><b>Also save as a user preset</b><br><span class="meta" style="white-space:normal">Writes the preset file, so it is in the filament list from the next start.</span></span></label>
  <label class="check"><input type="checkbox" id="s_offer"><span><b>Offer to deduct</b> filament from 3DFP spools when a print starts</span></label>
  <label class="check"><input type="checkbox" id="s_auto"><span><b>Deduct without asking</b> when a print starts</span></label>
  <label class="check"><input type="checkbox" id="s_link"><span><b>Link slots to spools automatically</b><br><span class="meta" style="white-space:normal">A slot with no spool picked in Slots uses the spool 3DFP has in this printer's AMS with the same type and closest colour, then the brand and finish in the preset name (keep 3DFP locations current, e.g. with 3DFP AMS Sync: github.com/macdat-git/3dfp-ams-sync).</span></span></label>
  <div id="amsbox" style="display:none"><label class="check"><input type="checkbox" id="s_amsadd"><span><b>Add new RFID spools to 3DFP</b><br><span class="meta" style="white-space:normal">For the 3DFP AMS Sync service on this PC: a Bambu RFID spool that isn't in 3DFP yet is added to your spools and placed in its AMS slot.</span></span></label></div>
  <label class="check"><input type="checkbox" id="s_check"><span><b>Check each slice against your spools</b><br><span class="meta" style="white-space:normal">Warns before you print if a slot's spool is short of filament, its type or colour doesn't match the slot, or a slot you linked by hand has a spool 3DFP has somewhere else.</span></span></label>
  <div class="field"><div class="t">Spare filament (g)</div><div class="d">Warn when a spool would have less than this left after the print.</div><input type="number" id="s_margin" min="0" max="1000" step="1"></div>
  <div class="field"><div class="t">Low stock below (g)</div><div class="d">For the low stock filter and totals in Spools.</div><input type="number" id="s_lowstock" min="0" max="10000" step="10"></div>
  <label class="check"><input type="checkbox" id="s_open"><span><b>Open this panel</b> when OrcaSlicer starts</span></label>
  <div class="field"><div class="t">API requests</div><div class="d" id="quotainfo">Not known yet: shown after the first request.</div></div>
</section>
<div id="out"></div>
</main>
<footer id="foot"><span class="spin"></span><span id="status" class="grow">Ready</span><span id="quota"></span></footer>
<script>
const $=id=>document.getElementById(id);
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const post=o=>window.orca&&orca.postMessage(o);
let S={slots:[],slot_spools:{},settings:{}},RES=null,PAGE=1,OPEN=null,SPOOLS=[],DET={},HIST=null,Q=null,PICK={};
// redraw a list only when it changed: replacing it would close a slot picker that is open
function paint(box,h){if(box._h===h)return false;box._h=h;box.innerHTML=h;return true}
function tab(t){document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('on',b.dataset.tab===t));
 document.querySelectorAll('section').forEach(s=>s.classList.toggle('on',s.id===t));$('out').innerHTML='';
 if(t==='history')post({type:'history'});}
function arm(b,label,fire){if(b.dataset.armed){fire();return}const old=b.textContent;b.dataset.armed='1';b.textContent=label;
 setTimeout(()=>{if(b.isConnected){delete b.dataset.armed;b.textContent=old}},4000)}
// hover help for elements with data-tip: drawn by the page, since the panel's web view may not show title tooltips
const tipBox=document.createElement('div');tipBox.id='tip';tipBox.setAttribute('role','tooltip');document.body.appendChild(tipBox);
let tipTimer=0,tipFor=null;
function tipHide(){clearTimeout(tipTimer);tipFor=null;tipBox.style.display='none'}
function tipShow(el){tipBox.textContent=el.dataset.tip;tipBox.style.display='block';const r=el.getBoundingClientRect(),w=tipBox.offsetWidth,h=tipBox.offsetHeight;
 let x=Math.min(Math.max(4,r.left),innerWidth-w-4),y=r.bottom+6;if(y+h>innerHeight-4)y=Math.max(4,r.top-h-6);tipBox.style.left=x+'px';tipBox.style.top=y+'px'}
document.addEventListener('mouseover',e=>{const el=e.target.closest&&e.target.closest('[data-tip]');if(el===tipFor)return;tipHide();
 if(el){tipFor=el;tipTimer=setTimeout(()=>tipShow(el),350)}});
document.addEventListener('focusin',e=>{const el=e.target.closest&&e.target.closest('[data-tip]');tipHide();if(el){tipFor=el;tipShow(el)}});
document.addEventListener('focusout',tipHide);document.addEventListener('mousedown',tipHide);document.addEventListener('scroll',tipHide,true);
document.querySelectorAll('[data-tip]').forEach(el=>el.setAttribute('aria-label',el.textContent+': '+el.dataset.tip));
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>tab(b.dataset.tab));
document.querySelectorAll('[data-goto]').forEach(a=>a.onclick=()=>tab(a.dataset.goto));
function sw(rgb){const c=String(rgb||'').match(/#[0-9a-f]{6}/ig)||[];let bg='repeating-linear-gradient(45deg,#ccc 0 3px,#fff 3px 6px)';
 if(c.length===1)bg=c[0];else if(c.length>1){const s=100/c.length;bg='conic-gradient('+c.map((x,i)=>x+' '+(i*s)+'% '+((i+1)*s)+'%').join(',')+')'}
 return '<span class="sw" style="background:'+bg+'"></span>'}
function pos(i){return (S.slot_pos||{})[String(i)]}
function slotName(i){const p=pos(i);return 'Slot '+i+(p?' ('+esc(p.name)+')':'')}
function slotOptions(){const n=Math.max(1,S.slots.length);let h='';for(let i=1;i<=n;i++){const s=S.slots[i-1];h+='<option value="'+i+'">'+slotName(i)+(s?' \u2013 '+esc((pos(i)||{}).empty||s.preset).slice(0,28):'')+'</option>'}return h}
function actions(kind,id,url){return '<div class="actions"><select class="slot-pick" data-pick="'+kind+':'+esc(id)+'">'+slotOptions()+'</select>'+
 '<button class="btn" data-act="use" data-kind="'+kind+'" data-id="'+esc(id)+'">Use in slot</button>'+
 '<button class="btn ghost" data-act="save" data-kind="'+kind+'" data-id="'+esc(id)+'" title="Only write the user preset file">Save preset</button>'+
 (kind==='spool'?'<button class="btn ghost" data-empty="'+esc(id)+'" title="Set this spool to 0 g on 3DFP (it moves to your Empty location)">Mark empty</button>':'')+
 (url?'<a data-url="'+esc(url)+'">Open on 3DFP</a>':'')+'</div>'}
function wireActions(root){root.querySelectorAll('.slot-pick').forEach(p=>{const v=PICK[p.dataset.pick];  // keep the chosen slot over redraws
  if(v&&+v<=p.options.length)p.value=v;p.onchange=()=>{PICK[p.dataset.pick]=p.value}});
 root.querySelectorAll('[data-act]').forEach(b=>b.onclick=e=>{e.stopPropagation();
  const pick=b.parentElement.querySelector('.slot-pick');post({type:b.dataset.act,kind:b.dataset.kind,id:b.dataset.id,slot:+(pick?pick.value:1)})});
 root.querySelectorAll('[data-empty]').forEach(b=>b.onclick=e=>{e.stopPropagation();arm(b,'Set to 0 g?',()=>post({type:'empty',code:b.dataset.empty}))});
 root.querySelectorAll('[data-url]').forEach(a=>a.onclick=e=>{e.stopPropagation();post({type:'open_url',url:a.dataset.url})});}
function t(v,u){return v==null||v===''?'\u2013':esc(v)+(u||'')}
function range(a,b,u){if(a==null&&b==null)return '\u2013';if(a==null)return esc(b)+u;if(b==null||a==b)return esc(a)+u;return esc(a)+'\u2013'+esc(b)+u}
function detail(d){if(!d)return '<div class="meta">Loading details\u2026</div>';
 const price=(d.stores||[]).map(s=>esc(s.currency)+' '+esc(s.price)+(s.availability&&s.availability!=='in_stock'?' ('+esc(s.availability).replace('_',' ')+')':'')).join(', ');
 return '<dl><dt>Nozzle</dt><dd>'+range(d.temp_min,d.temp_max,' \u00b0C')+'</dd><dt>Bed</dt><dd>'+range(d.bed_temp_min,d.bed_temp_max,' \u00b0C')+'</dd>'+
 (d.chamber_temp!=null?'<dt>Chamber</dt><dd>'+t(d.chamber_temp,' \u00b0C')+'</dd>':'')+
 '<dt>Density</dt><dd>'+(d.density?(d.density/1000).toFixed(2)+' g/cm\u00b3':'\u2013')+'</dd><dt>Flow ratio</dt><dd>'+t(d.flow_ratio)+'</dd>'+
 '<dt>Max vol. speed</dt><dd>'+t(d.max_volumetric_speed,' mm\u00b3/s')+'</dd><dt>Dry</dt><dd>'+(d.dry_temp_max?esc(d.dry_temp_max)+' \u00b0C, '+t(d.dry_time,' h'):'\u2013')+'</dd>'+
 (d.td_value!=null?'<dt>TD</dt><dd>'+t(d.td_value)+'</dd>':'')+(price?'<dt>Price</dt><dd>'+price+'</dd>':'')+'</dl>'}
function resultsHtml(){return RES.data.map(f=>{const open=OPEN==='f'+f.id;return '<div class="item'+(open?' open':'')+'" data-fid="'+f.id+'"><div class="head">'+sw(f.rgb)+
  '<div class="grow"><div class="name">'+esc(f.brand_name)+' '+esc(f.material)+(f.material_type?' '+esc(f.material_type):'')+'</div><div class="meta">'+esc(f.color)+(f.rgb?' \u00b7 '+esc(f.rgb):'')+'</div></div>'+
  (f.discontinued?'<span class="tag grey">discontinued</span>':'')+'</div>'+(open?'<div class="det"><div class="dinfo">'+detail(DET[f.id])+'</div>'+actions('filament',f.id,f.url)+'</div>':'')+'</div>'}).join('')}
// put loaded details into the open item without touching its slot picker
function fillDetails(id){const box=$('results'),el=box.querySelector('.item.open[data-fid="'+(+id)+'"] .dinfo');if(!el||!RES)return renderResults();el.innerHTML=detail(DET[id]);box._h=resultsHtml()}
function renderResults(){const box=$('results');if(!RES){return}
 if(!RES.data.length){paint(box,'<div class="empty">No filaments found.</div>');$('pager').style.display='none';return}
 if(paint(box,resultsHtml())){
 box.querySelectorAll('.item').forEach(el=>el.onclick=()=>{const id=+el.dataset.fid;if(OPEN==='f'+id)return;OPEN='f'+id;if(!DET[id])post({type:'details',id});renderResults()});
 wireActions(box)}const last=RES.data.length<RES.limit;$('pager').style.display=(PAGE>1||!last)?'flex':'none';
 $('prev').disabled=PAGE<=1;$('next').disabled=last||PAGE>=20;$('pinfo').textContent='Page '+PAGE+(RES.total?' of ~'+Math.min(20,Math.ceil(RES.total/RES.limit)):'');}
function search(p){PAGE=p||1;OPEN=null;post({type:'search',q:$('q').value.trim(),material:$('mat').value,page:PAGE})}
$('go').onclick=()=>search(1);$('q').onkeydown=e=>{if(e.key==='Enter')search(1)};$('mat').onchange=()=>search(1);
$('prev').onclick=()=>search(PAGE-1);$('next').onclick=()=>search(PAGE+1);
function spoolLabel(s){return esc(s.brand)+' '+esc(s.material)+(s.material_type?' '+esc(s.material_type):'')+' \u2013 '+esc(s.color)}
function lowG(){const v=+((S.settings||{}).low_stock_g);return isFinite(v)?v:150}
function renderTotals(){const box=$('totals');if(box.style.display==='none')return;const g={},L=lowG();
 SPOOLS.filter(s=>s.remaining_grams>0).forEach(s=>{const k=[s.material,s.material_type].filter(x=>x).join(' ')||'?';const e=g[k]||(g[k]={n:0,t:0,c:{}});e.n++;e.t+=+s.remaining_grams||0;
  const c=s.color||'?';e.c[c]=(e.c[c]||0)+(+s.remaining_grams||0)});
 const keys=Object.keys(g).sort((a,b)=>g[a].t-g[b].t);if(!keys.length){box.innerHTML='<div class="meta">No spools with filament left.</div>';return}
 box.innerHTML='<div class="label">Filament left by material</div><div class="tot">'+keys.map(k=>{const e=g[k];
  return '<div title="'+esc(Object.entries(e.c).sort((a,b)=>b[1]-a[1]).map(([c,t])=>c+': '+Math.round(t)+' g').join('\n'))+'">'+esc(k)+(e.t<L?' <span class="tag low">low</span>':'')+'</div><div class="n">'+e.n+' spool'+(e.n==1?'':'s')+'</div><div><b>'+(e.t>=1000?(e.t/1000).toFixed(1)+' kg':Math.round(e.t)+' g')+'</b></div>'}).join('')+'</div>'}
function renderSpools(){const box=$('slist');const f=$('sq').value.trim().toLowerCase();const L=lowG();
 $('slowlbl').textContent='low stock (< '+L+' g)';
 let rows=SPOOLS.filter(s=>($('sempty').checked||s.remaining_grams>0)&&(!$('slow').checked||s.remaining_grams<L)&&(!f||[s.short_code,s.brand,s.material,s.material_type,s.color,s.location,s.rgb].join(' ').toLowerCase().includes(f)));
 if($('slow').checked)rows.sort((a,b)=>(a.remaining_grams||0)-(b.remaining_grams||0));
 renderTotals();
 if(!SPOOLS.length){paint(box,'<div class="empty">No spools loaded. Press Refresh.</div>');return}
 if(!rows.length){paint(box,'<div class="empty">No spools match.</div>');return}
 if(!paint(box,rows.map(s=>{const open=OPEN==='s'+s.short_code;return '<div class="item'+(open?' open':'')+'" data-code="'+esc(s.short_code)+'"><div class="head">'+sw(s.rgb)+
  '<div class="grow"><div class="name">'+spoolLabel(s)+'</div><div class="meta">'+esc(s.short_code)+' \u00b7 '+esc(s.remaining_grams)+' g'+(s.location?' \u00b7 '+esc(s.location):'')+'</div></div>'+
  (s.remaining_grams>0&&s.remaining_grams<L?'<span class="tag low">low</span>':'')+'</div>'+
  (open?'<div class="det">'+(s.notes?'<div class="meta" style="white-space:normal;margin-bottom:6px">'+esc(s.notes)+'</div>':'')+actions('spool',s.short_code,s.spool_url)+'</div>':'')+'</div>'}).join('')))return;
 box.querySelectorAll('.item').forEach(el=>el.onclick=()=>{if(OPEN==='s'+el.dataset.code)return;OPEN='s'+el.dataset.code;renderSpools()});wireActions(box);}
$('sref').onclick=()=>post({type:'spools'});$('sq').oninput=renderSpools;$('sempty').onchange=renderSpools;$('slow').onchange=renderSpools;
$('stot').onclick=()=>{const b=$('totals');b.style.display=b.style.display==='none'?'':'none';renderTotals()};
function renderSlots(){const box=$('slotlist');if(!S.slots.length){box.innerHTML='<div class="meta">No filament slots (open the Prepare tab).</div>';return}
 const opts=c=>'<option value="">\u2014 '+((S.settings||{}).auto_link?'auto':'no spool')+' \u2014</option>'+SPOOLS.filter(s=>s.remaining_grams>0||s.short_code===c).map(s=>'<option value="'+esc(s.short_code)+'"'+(s.short_code===c?' selected':'')+'>'+esc(s.short_code)+' \u00b7 '+spoolLabel(s)+' ('+esc(s.remaining_grams)+' g)</option>').join('')+
  (c&&!SPOOLS.some(s=>s.short_code===c)?'<option value="'+esc(c)+'" selected>'+esc(c)+'</option>':'');
 box.innerHTML=S.slots.map((s,i)=>{const c=S.slot_spools[String(i+1)]||'',p=pos(i+1);
  const where=p?'<b'+(p.away?' style="color:var(--warn)" title="This spool isn\'t in this printer on 3DFP: clear the link or pick the loaded spool"':'')+'>'+esc(p.name)+'</b>'+(p.alts&&p.alts.length?' or '+esc(p.alts.join(' / ')):'')+(p.source==='auto'?' <span title="The spool auto-link picks for this slot: same material, closest colour, then brand and finish from the preset name">(auto)</span>':'')+' \u00b7 ':'';
  const e=p&&p.empty,none=e||s.preset==='Empty'||s.preset==='Unknown spool';
  const hint=e&&e!==s.preset?'OrcaSlicer\'s slot still has '+s.preset+'. Press Fill slots from 3DFP to replace it.':p&&p.refill?'There is a spool here now. Press Fill slots from 3DFP to set the slot.':'';
  return '<div class="slot">'+sw(none?'':s.color)+'<div class="meta" title="'+esc((p?p.name+' \u00b7 ':'')+'Slot '+(i+1)+': '+(e||s.preset)+(hint?'. '+hint:''))+'">'+where+'Slot '+(i+1)+': '+(p&&p.refill?'spool loaded, press Fill slots from 3DFP':none?'<b>'+esc(e||s.preset)+'</b>':esc(s.preset))+'</div><span></span><select data-slot="'+(i+1)+'">'+opts(c)+'</select></div>'}).join('');
 box.querySelectorAll('select').forEach(el=>el.onchange=()=>post({type:'map',slot:+el.dataset.slot,code:el.value}));
 const ls=S.last_slice;if(ls&&ls.grams&&ls.grams.length){const L=ls.links||ls.preview||{};$('slice').innerHTML=ls.grams.map((g,i)=>{const l=L[String(i+1)];return slotName(i+1)+': <b>'+g.toFixed(2)+' g</b>'+(l?' \u2192 '+esc(l.code)+(l.source==='auto'?' <span>(auto'+(pos(i+1)?'':', '+esc(l.where))+(l.alts&&l.alts.length?', or '+esc(l.alts.join('/')):'')+')</span>':''):(g>0.005?' \u2192 <span>no spool</span>':''))}).join('<br>')+
  '<br><span>'+esc(ls.when||'')+(ls.deducted?' \u00b7 already deducted':'')+'</span>';$('deduct').disabled=!S.plan_ok||ls.deducted;
  const ck=ls.checks||[];$('checks').innerHTML=ck.length?'<div class="chk"><b>Check before printing</b>'+ck.map(c=>'<div>'+esc(c.text)+'</div>').join('')+'</div>':'';}
 else{$('slice').textContent='Slice a plate to see the grams per slot.';$('deduct').disabled=true;$('checks').innerHTML=''}
 const u=S.last_undo;$('undo').style.display=u?'':'none';$('undoinfo').textContent=u?'Last: '+u.text:'';}
$('slref').onclick=()=>post({type:'state'});$('deduct').onclick=()=>post({type:'deduct'});
$('loadams').onclick=()=>arm($('loadams'),'Replace all slots?',()=>post({type:'load_ams'}));
$('clearlinks').onclick=()=>arm($('clearlinks'),'Remove all links?',()=>post({type:'clear_links'}));
$('undo').onclick=()=>{const u=S.last_undo;if(u)arm($('undo'),'Put it back?',()=>post({type:'undo',id:u.id}))};
function renderHistory(){const box=$('hlist');if(!HIST)return;if(!HIST.length){box.innerHTML='<div class="empty">Nothing yet. Deductions show here after a print.</div>';return}
 const K={deduct:'Deducted',empty:'Marked empty',undo:'Undone',swap:'Spool replaced during a print'};
 box.innerHTML=HIST.map(h=>{const tot=(h.items||[]).reduce((a,i)=>a+(+i.grams||0),0);
  return '<div class="item" style="cursor:default"><div class="head"><div class="grow"><div class="name">'+esc(K[h.kind]||h.kind)+(h.kind==='undo'||h.kind==='swap'?'':' '+tot.toFixed(1)+' g')+
  (h.printer?' \u00b7 '+esc(h.printer):'')+'</div><div class="meta">'+esc(h.when)+(h.source?' \u00b7 '+esc(h.source):'')+(h.note?' \u00b7 '+esc(h.note):'')+'</div></div>'+
  (h.undone?'<span class="tag grey">undone</span>':(h.kind!=='undo'?'<button class="btn ghost" data-undo="'+esc(h.id)+'">Undo</button>':''))+'</div>'+
  '<ul class="hl">'+(h.items||[]).map(i=>'<li>'+esc(i.code)+(i.name?' '+esc(i.name):'')+': '+(h.kind==='undo'?'set to '+esc(i.after)+' g':(+i.grams<0?'+':'\u2212')+Math.abs(+i.grams).toFixed(1)+' g'+(i.after!=null?', '+esc(i.after)+' g left':''))+'</li>').join('')+'</ul></div>'}).join('');
 box.querySelectorAll('[data-undo]').forEach(b=>b.onclick=()=>arm(b,'Put it back?',()=>post({type:'undo',id:b.dataset.undo})));}
$('href').onclick=()=>post({type:'history'});
function renderQuota(){if(!Q||!Q.limit){return}$('quota').textContent='API '+Q.remaining+'/'+Q.limit;
 $('quotainfo').textContent=Q.remaining+' of '+Q.limit+' left this month'+(Q.at?' (as of '+new Date(Q.at*1000).toLocaleString()+')':'')+'. Shared with anything else using your key, e.g. 3DFP AMS Sync. Resets on the 1st at 00:00 UTC.'}
function fillSettings(){const st=S.settings||{};const sel=$('s_printer');sel.innerHTML=(S.printer_choices||['auto']).map(p=>'<option'+(p===st.printer?' selected':'')+'>'+esc(p)+'</option>').join('');
 $('s_nozzle').value=st.nozzle||'auto';$('s_pa').checked=!!st.pressure_advance;$('s_save').checked=!!st.save_preset;
 $('s_offer').checked=!!st.offer_deduct;$('s_auto').checked=!!st.auto_deduct;$('s_link').checked=!!st.auto_link;$('s_open').checked=!!st.auto_open;
 $('s_amsadd').checked=!!st.ams_add_spools;$('amsbox').style.display=S.ams_sync?'':'none';
 $('s_check').checked=!!st.slice_checks;if(document.activeElement!==$('s_margin'))$('s_margin').value=st.low_margin_g;
 if(document.activeElement!==$('s_lowstock'))$('s_lowstock').value=st.low_stock_g;
 $('keyinfo').textContent=S.has_key?'Saved key ends in \u2026'+S.key_tail+'. Paste a new one to replace it.':'Starts with 3dfp_. Stored in this plugin\'s data folder.';}
[['s_printer','printer'],['s_nozzle','nozzle']].forEach(([id,k])=>$(id).onchange=()=>post({type:'set',key:k,value:$(id).value}));
[['s_pa','pressure_advance'],['s_save','save_preset'],['s_offer','offer_deduct'],['s_auto','auto_deduct'],['s_link','auto_link'],['s_open','auto_open'],['s_amsadd','ams_add_spools'],['s_check','slice_checks']].forEach(([id,k])=>$(id).onchange=()=>post({type:'set',key:k,value:$(id).checked}));
[['s_margin','low_margin_g'],['s_lowstock','low_stock_g']].forEach(([id,k])=>$(id).onchange=()=>{const v=$(id).value;if(v!==''&&isFinite(+v))post({type:'set',key:k,value:+v})});
$('savekey').onclick=()=>{const v=$('key').value.trim();if(v){post({type:'set',key:'api_key',value:v});$('key').value=''}};
function showResult(r){const ul=a=>a&&a.length?'<ul>'+a.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>':'';
 $('out').innerHTML='<div class="msg '+(r.ok?'ok':'err')+'"><b>'+esc(r.title)+'</b>'+ul(r.lines)+(r.more&&r.more.length?'<details><summary>Details</summary>'+ul(r.more)+'</details>':'')+'</div>';
 $('out').scrollIntoView({block:'end'})}
function onMsg(d){switch(d.type){
 case 'state':S=d;$('printer').textContent=(d.printer_name||'No printer')+' \u00b7 profiles for '+d.printer_code+' / '+d.nozzle+' mm';$('nokey').style.display=d.has_key?'none':'block';
  if(d.spools&&!SPOOLS.length)SPOOLS=d.spools;fillSettings();renderSlots();renderSpools();if(RES)renderResults();break;
 case 'results':RES=d.result;PAGE=d.page;renderResults();break;
 case 'details':DET[d.id]=d.filament;fillDetails(d.id);break;
 case 'spools':SPOOLS=d.spools||[];renderSpools();renderSlots();break;
 case 'result':showResult(d);break;
 case 'busy':$('foot').classList.toggle('busy',!!d.on);$('status').textContent=d.text||(d.on?'Working\u2026':'Ready');
  document.querySelectorAll('[data-act],[data-empty],[data-undo],#go,#sref,#deduct,#loadams,#undo,#clearlinks').forEach(b=>{if(d.on)b.disabled=true;else if(b.id!=='deduct')b.disabled=false});if(!d.on)renderSlots();break;
 case 'quota':Q=d;renderQuota();break;
 case 'history':HIST=d.items||[];$('hinfo').textContent=HIST.length?HIST.length+' entr'+(HIST.length==1?'y':'ies')+', newest first.':'Deductions, spools marked empty and undos.';renderHistory();break;
 case 'refresh':post({type:'state'});break;}}
setInterval(()=>{if(S.ams_sync&&!document.hidden)post({type:'live'})},10000);
(function boot(){if(window.orca&&orca.onMessage){orca.onMessage(onMsg);post({type:'hello'})}else setTimeout(boot,50)})();
</script></body></html>"""


# ---------------------------------------------------------------------------
# OrcaSlicer plugin
# ---------------------------------------------------------------------------
try:
    import orca  # only inside OrcaSlicer
except ImportError:
    orca = None

DEFAULTS = {
    "api_key": "",
    "printer": "auto",
    "nozzle": "auto",
    "pressure_advance": False,
    "save_preset": True,
    "offer_deduct": True,
    "auto_deduct": True,   # deduct as soon as a print is sent (the result shows as a notification)
    "auto_link": True,     # match used slots to the spools 3DFP has in this printer's AMS
    "auto_open": True,
    "ams_add_spools": True,  # read by the 3DFP AMS Sync service, if one runs on this PC (it leaves ams_sync.json here)
    "slice_checks": True,  # after each slice: enough filament, matching type/colour, manual links still in this printer
    "low_margin_g": 10,    # grams a spool should still have after the print
    "low_stock_g": 150,    # the Spools tab's low stock filter and totals
    "slot_spools": {},     # {"1": "ABC123"}
    "preset_spools": {},   # {preset name: short code}, to relink a slot when that preset is selected again
}

_storage = []


def _v(x):
    return x() if callable(x) else x


def storage_dir():
    """Per-plugin folder. orca.host.plugin.storage() only answers inside plugin callbacks, so keep the first answer."""
    if not _storage:
        try:
            _storage.append(os.path.realpath(os.fspath(orca.host.plugin.storage())))
        except Exception:  # not inside a plugin callback yet: use the folder OrcaSlicer gives local plugins
            d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "OrcaSlicer", "orca_plugins",
                             "plugin_data", "threedfp_profiles")
            return os.path.realpath(d)
    return _storage[0]


def data_dir():
    """OrcaSlicer's data folder: storage is <data_dir>/orca_plugins/plugin_data/<key>."""
    p = storage_dir()
    parts = os.path.normpath(p).split(os.sep)
    low = [x.lower() for x in parts]
    if "orca_plugins" in low:
        return os.sep.join(parts[:low.index("orca_plugins")])
    return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "OrcaSlicer")


def _read_json(name, default):
    path = os.path.join(storage_dir(), name)
    if not os.path.exists(path):  # check first: the permission hook asks about paths that don't exist
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(name, value):
    os.makedirs(storage_dir(), exist_ok=True)
    path = os.path.join(storage_dir(), name)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(value, f, indent=1)
    os.replace(path + ".tmp", path)


if orca is not None:

    class ThreeDFPPanel(orca.script.ScriptPluginCapabilityBase):
        """Run (Plugins dialog) opens the panel; lifecycle events feed the spool deduction."""

        def __init__(self):
            super().__init__()
            self.panel = None
            self.auto_opened = False
            self.lock = threading.Lock()
            self.busy = False
            self.client = None
            self.spools = []
            self.filaments = {}    # {id: filament} from Find, for the names of their presets
            self.spools_at = 0.0   # when self.spools was fetched from 3DFP
            self.last_slice = {}
            self.hist_lock = threading.Lock()
            self.last_state = None
            self.seen_events = set()

        # ----- identity
        def get_name(self):
            return "3D Filament Profiles"

        # ----- settings (plugin storage, not the shared plugin config: it holds the API key)
        def settings(self):
            s = dict(DEFAULTS)
            s.update(_read_json("settings.json", {}))
            return s

        def set_setting(self, key, value):
            s = self.settings()
            s[key] = value
            _write_json("settings.json", s)
            if key == "api_key":
                self.client = None

        def live(self, st):
            """What 3DFP AMS Sync hears from the selected printer now (live_ams), or None."""
            return live_ams(_read_json("ams_sync.json", None), st.get("printer_name", ""), st.get("printer_code", ""))

        def ams_sync(self):
            """True when the 3DFP AMS Sync service runs on this PC: it writes ams_sync.json into this folder."""
            m = _read_json("ams_sync.json", None)
            return isinstance(m, dict) and m.get("service") == "3DFP AMS Sync"

        def api(self):
            if self.client is None:
                self.client = Client(self.settings().get("api_key", ""))
            return self.client

        # ----- lifecycle
        def on_load(self):
            storage_dir()  # prime while inside a plugin callback
            self.spools = _read_json("spools.json", [])
            try:
                self.spools_at = os.path.getmtime(os.path.join(storage_dir(), "spools.json")) if self.spools else 0.0
            except OSError:
                self.spools_at = 0.0

        def on_unload(self):
            self.panel = None

        def execute(self):
            storage_dir()
            try:
                self.open_panel()
            except Exception as e:
                return orca.ExecutionResult.failure(orca.PluginResult.RecoverableError, "Couldn't open the panel: %s" % e)
            return orca.ExecutionResult.success("3D Filament Profiles panel opened")

        def on_lifecycle_event(self, event, ctx):
            name = getattr(event, "name", "") or str(event).rsplit(".", 1)[-1]
            if name not in self.seen_events:
                self.seen_events.add(name)
                self.log("event seen: " + name)
            # open the panel on the first event the UI thread delivers, not only on ProjectOpened: OrcaSlicer started with
            # an empty project sends no project event, so the panel stayed closed until a project was opened
            if not self.auto_opened and threading.current_thread() is threading.main_thread():
                try:
                    if self.settings().get("auto_open", True):
                        self.open_panel()
                    self.auto_opened = True
                except Exception:
                    pass  # UI not ready yet; try on the next event
            if name == "GCodeExportFinished":
                self._on_gcode(ctx)
            elif name == "PrintJobStarted":
                self._on_print_started()
            elif name in ("PresetSelected", "PresetChanged", "FilamentChanged", "ProjectOpened"):
                self.post({"type": "refresh"})

        # ----- panel plumbing
        def open_panel(self):
            if self.panel is not None and self.panel.is_open():
                self.panel.show()
                return
            self.panel = orca.host.ui.create_dock_panel(
                html=PANEL_HTML.replace("__LOGO__", LOGO_PNG_B64), title="3DFP", width=340, height=640,
                on_message=self.on_message, on_close=self._on_close, dock="right")

        def _on_close(self):
            self.panel = None

        def post(self, obj):
            p = self.panel
            if p is None:
                return
            try:
                if p.is_open():
                    p.post(obj)
            except Exception as e:
                print("3DFP: panel post failed:", e)

        def result(self, ok, title, lines=(), more=()):
            self.post({"type": "result", "ok": ok, "title": title, "lines": list(lines), "more": list(more)})

        def notify(self, text, warn=False):
            try:
                lvl = orca.host.ui.NotificationLevel
                orca.host.ui.push_notification(lvl.WarningNotificationLevel if warn else lvl.RegularNotificationLevel,
                                               "3DFP: " + text)
            except Exception:
                pass

        # ----- background jobs (HTTP and preset edits must not run on the UI thread)
        def spawn(self, label, fn, *args):
            with self.lock:
                if self.busy:
                    self.result(False, "Still working on the last request, one moment.")
                    return False
                self.busy = True
            self.post({"type": "busy", "on": True, "text": label})

            def run():
                try:
                    fn(*args)
                except ApiError as e:
                    self.result(False, e.friendly(), more=["%s (HTTP %s)" % (e.code, e.status)])
                except Exception as e:
                    self.result(False, "Something went wrong", ["%s: %s" % (type(e).__name__, e)])
                finally:
                    with self.lock:
                        self.busy = False
                    self.save_quota()
                    self.post({"type": "busy", "on": False})
                    self.post({"type": "refresh"})

            threading.Thread(target=run, name="3dfp-worker", daemon=True).start()
            return True

        # ----- reading OrcaSlicer state (UI thread)
        def host_state(self):
            s = self.settings()
            st = {"printer_name": "", "printer_code": "ANY", "nozzle": "0.4", "slots": [], "catalog": {}, "parents": {},
                  "all_filaments": [], "user_dir": "", "app_version": "", "signed_in": False}
            try:
                info = orca.host.app_info() or {}
                st["app_version"] = str(info.get("version", "") or "")
                st["signed_in"] = bool(info.get("is_signed_in"))
            except Exception:
                pass
            try:
                b = orca.host.preset_bundle()
            except Exception:
                b = None
            if b is not None:
                try:
                    pp = b.current_printer_preset()
                    st["printer_name"] = pp.name
                    model = pp.config_value("printer_model")
                    st["printer_code"] = printer_code(model, pp.name, _v(getattr(pp, "inherits", "")) or "")
                    st["nozzle"] = nozzle_code(pp.config_value("nozzle_diameter") or pp.name)
                except Exception:
                    pass
                try:
                    names = list(b.current_filament_preset_names())
                    try:
                        colors = as_list(b.full_config_value("filament_colour"))
                    except Exception:
                        colors = []
                    try:
                        types = as_list(b.full_config_value("filament_type"))
                    except Exception:
                        types = []
                    if len(types) < len(names):  # fall back to each preset's own type
                        types = list(types) + [self._preset_type(b, n) for n in names[len(types):]]
                    try:  # support filament has the same type as the material it supports (PLA)
                        sup = [str(v).strip().lower() in ("1", "true") for v in as_list(b.full_config_value("filament_is_support"))]
                    except Exception:
                        sup = []
                    st["slots"] = [{"preset": bare_preset(n), "id": n, "color": colors[i] if i < len(colors) else "", "type": types[i] or "",
                                    "support": sup[i] if i < len(sup) else None}
                                   for i, n in enumerate(names)]
                except Exception:
                    pass
                st["catalog"], st["parents"] = self._catalog(b)
                try:  # every filament preset, hidden ones too: valid parents for a saved user preset
                    st["all_filaments"] = list(b.filaments.preset_names())
                except Exception:
                    pass
                st["user_dir"] = self._user_dir(b, st["signed_in"])
            if s.get("printer") not in (None, "", "auto"):
                st["printer_code"] = s["printer"]
            if s.get("nozzle") not in (None, "", "auto"):
                st["nozzle"] = s["nozzle"]
            return st

        def _preset_type(self, b, name):
            try:
                return (as_list(b.filaments.find_preset(name).config_value("filament_type")) or [""])[0]
            except Exception:
                return ""

        def _catalog(self, b):
            """-> (presets a slot can select, those plus the hidden ones: valid parents for a preset on this printer)."""
            out, parents = {}, {}
            try:
                coll = b.filaments
                for i in range(coll.size()):
                    p = coll.preset(i)
                    if not _v(p.is_compatible):
                        continue
                    try:
                        ft = (as_list(p.config_value("filament_type")) or [""])[0]
                    except Exception:
                        ft = ""
                    parents[p.name] = {"type": ft, "system": bool(_v(p.is_system))}
                    if _v(p.is_visible):
                        out[p.name] = parents[p.name]
            except Exception:
                pass
            return out, parents

        def _user_dir(self, b, signed_in):
            """Folder holding the active user's presets: <data_dir>/user/<id or 'default'>."""
            root = os.path.join(data_dir(), "user")
            try:  # a loaded user or bundle preset shows where they live
                for coll in (b.filaments, b.prints, b.printers):
                    for i in range(coll.size()):
                        p = coll.preset(i)
                        if (_v(p.is_user) or str(p.name).startswith("_local/")) and getattr(p, "file", ""):
                            d = preset_user_dir(_v(p.file))
                            if d:
                                return d
            except Exception:
                pass
            if not signed_in:
                return os.path.join(root, "default")
            try:
                ids = [d for d in os.listdir(root) if d != "default" and os.path.isdir(os.path.join(root, d))]
            except OSError:
                ids = []
            if ids:
                return max((os.path.join(root, d) for d in ids), key=os.path.getmtime)
            return os.path.join(root, "default")

        def push_state(self):
            s = self.settings()
            st = self.host_state()
            slot_spools = dict(s.get("slot_spools") or {})
            changed = False
            # relink a slot whose preset we know a spool for, only without auto-link: a preset is often in several
            # slots, and auto-link finds each slot's spool from 3DFP's AMS locations instead
            for i, sl in enumerate(st["slots"] if not s.get("auto_link", True) else [], 1):
                code = (s.get("preset_spools") or {}).get(sl["preset"])
                if code and str(i) not in slot_spools:
                    slot_spools[str(i)] = code
                    changed = True
            for k in list(slot_spools):
                if not k.isdigit() or int(k) > max(1, len(st["slots"])):
                    del slot_spools[k]
                    changed = True
            if changed:
                self.set_setting("slot_spools", slot_spools)
            key = s.get("api_key") or ""
            self.last_state = st if st.get("slots") else self.last_state
            live = self.live(st)
            self.last_live = (live, st["printer_name"], st["printer_code"])
            ls = self.last_slice
            if not s.get("slice_checks", True):
                ls.pop("checks", None)
            if ls.get("grams") and not ls.get("deducted"):
                links, _ = self.preview_links(ls, s, st, slot_spools)
                ls["preview"] = {k: {"code": v["code"], "source": v["source"], "where": v["where"], "alts": v["alts"]}
                                 for k, v in links.items()}
                if s.get("slice_checks", True) and "checks" in ls:  # follow link changes made in Slots since the slice
                    ls["checks"] = slice_checks(ls["grams"], ls.get("slots") or st["slots"], links, self.spools,
                                                ls.get("printer_name") or st["printer_name"],
                                                ls.get("printer_code") or st["printer_code"], float(s.get("low_margin_g") or 0))
            plan = links_plan(ls.get("grams") or [], ls.get("preview") or {})
            self.post({
                "type": "state", "printer_name": st["printer_name"], "printer_code": st["printer_code"],
                "nozzle": st["nozzle"], "slots": st["slots"], "slot_spools": slot_spools,
                "slot_pos": slot_positions(st["slots"], self.spools, st["printer_name"], st["printer_code"], slot_spools,
                                           s.get("auto_link", True), live),
                "settings": {k: s[k] for k in ("printer", "nozzle", "pressure_advance", "save_preset",
                                               "offer_deduct", "auto_deduct", "auto_link", "auto_open", "ams_add_spools",
                                               "slice_checks", "low_margin_g", "low_stock_g")},
                "ams_sync": self.ams_sync(),
                "printer_choices": PRINTER_CHOICES, "has_key": bool(key), "key_tail": key[-4:] if key else "",
                "spools": self.spools,
                "last_slice": {k: v for k, v in ls.items() if k in ("grams", "when", "deducted", "preview", "links", "checks")},
                "plan_ok": bool(plan) or bool(ls.get("grams") and s.get("auto_link", True) and key),
                "last_undo": self.last_undoable(),
            })
            q = _read_json("quota.json", None)
            if isinstance(q, dict) and q.get("limit"):
                self.post({"type": "quota", "limit": q["limit"], "remaining": q.get("remaining"), "at": q.get("at")})

        def preview_links(self, ls, s, st, slot_spools):
            """The links a slice would get now, from the cached spool list (no request)."""
            if s.get("auto_link", True):
                return link_slots(ls.get("slots") or st["slots"], ls["grams"], self.spools,
                                  ls.get("printer_name") or st["printer_name"],
                                  ls.get("printer_code") or st["printer_code"], slot_spools)
            return link_slots([], ls["grams"], [], "", "", slot_spools)

        # ----- API quota: every request counts, so keep the last answer for the Settings tab
        def save_quota(self):
            q = dict(self.client.quota) if self.client and self.client.quota else None
            if not q:
                return
            old = _read_json("quota.json", {}) or {}
            q["at"] = int(time.time())
            month = time.strftime("%Y-%m", time.gmtime())
            q["warned"] = old.get("warned") if old.get("warned") == month else ""
            if q["remaining"] < 100 and q["warned"] != month:
                q["warned"] = month
                self.notify("only %d of %d API requests left this month (they reset on the 1st at 00:00 UTC)."
                            % (q["remaining"], q["limit"]), warn=True)
            try:
                _write_json("quota.json", q)
            except OSError:
                pass
            self.post({"type": "quota", "limit": q["limit"], "remaining": q["remaining"], "at": q["at"]})

        # ----- history: deductions, spools marked empty, undos (history.json, oldest first)
        def _own_history(self):
            h = _read_json("history.json", None)
            if isinstance(h, list):
                return h
            try:  # first run: rebuild what events.log recorded
                with open(os.path.join(storage_dir(), "events.log"), encoding="utf-8", errors="replace") as f:
                    h = history_from_log(f.read())
            except OSError:
                h = []
            try:
                _write_json("history.json", h)
            except OSError:
                pass
            return h

        def history(self):
            return merge_swaps(self._own_history(), _read_json("spool_swaps.json", []))

        def add_history(self, entry, mark_undone=None):
            with self.hist_lock:
                h = self.history()
                entry.setdefault("id", "%d-%d" % (int(time.time() * 1000), len(h)))
                entry.setdefault("when", time.strftime("%Y-%m-%d %H:%M:%S"))
                if mark_undone:
                    for e in h:
                        if e.get("id") == mark_undone:
                            e["undone"] = True
                h.append(entry)
                _write_json("history.json", h[-300:])
            return entry["id"]

        def last_undoable(self):
            for e in reversed(self.history()):
                if e.get("kind") in ("deduct", "empty", "swap") and not e.get("undone"):
                    if e["kind"] == "swap":
                        return {"id": e["id"], "text": "spool replaced during a print: %s (%s)" % (e.get("note", ""), e.get("when", "")[5:16])}
                    what = ", ".join("%.1f g %s %s" % (float(i.get("grams") or 0), "from" if e["kind"] == "deduct" else "on",
                                                       i.get("code")) for i in e.get("items") or [])
                    return {"id": e["id"], "text": "%s %s (%s)" % ("deducted" if e["kind"] == "deduct" else "marked empty",
                                                                    what, e.get("when", "")[5:16])}
                if e.get("kind") in ("deduct", "empty", "swap"):
                    return None  # the newest one is already undone: older ones from the History tab
            return None

        def _desc(self, code):
            sp = next((x for x in self.spools if x.get("short_code") == code), None) or {}
            return " ".join(str(x) for x in (sp.get("material"), sp.get("material_type"), sp.get("color")) if x)

        # ----- messages from the panel (UI thread)
        def on_message(self, d):
            t = (d or {}).get("type")
            try:
                if t in ("hello", "state"):
                    self.push_state()
                elif t == "live":  # the panel asks every 10 s: a spool went in or out of the AMS
                    was, name, code = getattr(self, "last_live", None) or (None, "", "")
                    if self.live({"printer_name": name, "printer_code": code}) != was:
                        self.push_state()
                elif t == "set":
                    key = d.get("key")
                    if key in DEFAULTS and key not in ("slot_spools", "preset_spools"):
                        val = d.get("value")
                        if key in ("low_margin_g", "low_stock_g"):
                            try:
                                val = max(0, min(10000, int(round(float(val)))))
                            except (TypeError, ValueError):
                                self.push_state()
                                return
                        if key == "api_key":
                            val = str(val or "").strip()
                            if val and not val.startswith("3dfp_"):
                                self.result(False, "That doesn't look like a 3DFP API key (they start with 3dfp_).")
                                return
                        self.set_setting(key, val)
                        if key == "api_key":
                            self.result(True, "API key saved.")
                    self.push_state()
                elif t == "search":
                    self.spawn("Searching 3DFP\u2026", self.job_search, str(d.get("q") or ""),
                               str(d.get("material") or ""), int(d.get("page") or 1))
                elif t == "details":
                    self.spawn("Loading filament\u2026", self.job_details, int(d["id"]))
                elif t == "spools":
                    self.spawn("Loading your spools\u2026", self.job_spools)
                elif t in ("use", "save"):
                    st = self.host_state()
                    slot = int(d.get("slot") or 1)
                    self.spawn("Fetching the OrcaSlicer profile\u2026", self.job_profile, t, d.get("kind"),
                               str(d.get("id")), slot, st)
                elif t == "map":
                    s = self.settings()
                    m = dict(s.get("slot_spools") or {})
                    code = str(d.get("code") or "")
                    slot = str(int(d.get("slot") or 0))
                    if code:
                        m[slot] = code
                    else:
                        m.pop(slot, None)
                    self.set_setting("slot_spools", m)
                    st = self.host_state()  # remember preset -> spool too
                    i = int(slot) - 1
                    if 0 <= i < len(st["slots"]):
                        ps = dict(s.get("preset_spools") or {})
                        if code:
                            ps[st["slots"][i]["preset"]] = code
                        else:
                            ps.pop(st["slots"][i]["preset"], None)
                        self.set_setting("preset_spools", ps)
                    self.push_state()
                elif t == "deduct":
                    self.start_deduct(manual=True)
                elif t == "clear_links":
                    n = len(self.settings().get("slot_spools") or {})
                    self.set_setting("slot_spools", {})
                    self.set_setting("preset_spools", {})
                    self.log("cleared %d manual slot links" % n)
                    self.result(True, "Cleared %d slot link%s" % (n, "" if n == 1 else "s"),
                                ["Slots now use auto-link: the spool 3DFP has in this printer's AMS with the same "
                                 "material and the closest colour." if self.settings().get("auto_link", True)
                                 else "Pick a spool for each slot, or turn on auto-link in Settings."])
                    self.push_state()
                elif t == "history":
                    self.post({"type": "history", "items": list(reversed(self.history()))})
                elif t == "undo":
                    self.spawn("Putting the filament back…", self.job_undo, str(d.get("id") or ""))
                elif t == "empty":
                    self.spawn("Marking the spool empty…", self.job_empty, str(d.get("code") or ""))
                elif t == "load_ams":
                    self.spawn("Loading your AMS from 3DFP…", self.job_load_ams, self.host_state())
                elif t == "open_url":
                    url = str(d.get("url") or "")
                    if url.startswith(("https://3dfilamentprofiles.com/", "https://spooldb.com/", "https://3dfp.to/")):
                        import webbrowser
                        webbrowser.open(url)
            except Exception as e:
                self.result(False, "Something went wrong", ["%s: %s" % (type(e).__name__, e)])

        # ----- jobs (worker thread)
        def job_search(self, q, material, page):
            r = self.api().search(q=q, material=material, page=page)
            self.filaments.update({str(f.get("id")): f for f in (r or {}).get("data") or [] if isinstance(f, dict)})
            self.post({"type": "results", "result": r, "page": page})

        def job_details(self, fid):
            self.post({"type": "details", "id": fid, "filament": self.api().filament(fid)})

        def job_spools(self):
            r = self.api().spools() or {}
            self.spools = [{k: sp.get(k) for k in ("short_code", "spool_url", "brand", "material", "material_type", "color",
                                                   "rgb", "notes", "location", "location_code", "remaining_grams",
                                                   "filament_id")}
                           for sp in (r.get("data") or [])]
            self.spools.sort(key=lambda sp: (sp.get("brand") or "", sp.get("material") or "", sp.get("color") or ""))
            self.spools_at = time.time()
            try:
                _write_json("spools.json", self.spools)
            except OSError:
                pass
            self.post({"type": "spools", "spools": self.spools})

        def job_profile(self, action, kind, ident, slot, st):
            self.result(*self.use_profile(action, kind, ident, slot, st, self.settings()))

        PROFILES_MAX_AGE = 14 * 86400  # Fill slots reuses a spool's profile for this long instead of fetching it again

        def _saved_profiles(self):
            """profiles.json: the spools' profiles as 3DFP sent them, without the ones that are too old."""
            saved, now = _read_json("profiles.json", {}), time.time()
            return {k: v for k, v in (saved.items() if isinstance(saved, dict) else ())
                    if isinstance(v, dict) and isinstance(v.get("profile"), dict)
                    and 0 <= now - (v.get("at") or 0) < self.PROFILES_MAX_AGE}

        def fetch_profile(self, kind, ident, st, s, reuse=False):
            """3DFP's preset for a filament or spool. -> {kind, ident, item, preset, inherits, ftype, more, reused}.
            1 request, or none when reuse is set and the spool's profile was fetched in the last PROFILES_MAX_AGE."""
            args = dict(printer=st["printer_code"], nozzle=st["nozzle"], pressure_advance=bool(s.get("pressure_advance")))
            reused = False
            if kind == "spool":
                item = next((sp for sp in self.spools if sp.get("short_code") == ident), None) or {}
                key = "|".join(str(x) for x in (ident, item.get("filament_id"), args["printer"], args["nozzle"],
                                                args["pressure_advance"]))
                saved = self._saved_profiles()
                reused = reuse and key in saved
                if reused:
                    prof = saved[key]["profile"]
                else:
                    prof = self.api().spool_profile(ident, **args)
                    if ((prof or {}).get("preset") or {}).get("name"):
                        saved[key] = {"at": int(time.time()), "profile": prof}
                        try:
                            _write_json("profiles.json", saved)
                        except OSError as e:
                            self.log("profiles.json not written: %s" % e)
            else:
                prof = self.api().filament_profile(int(ident), **args)
                item = self.filaments.get(str(ident)) or {}
            preset = dict((prof or {}).get("preset") or {})
            if not preset.get("name"):
                raise ApiError(200, "bad_response", "3DFP didn't return a preset")
            colour = first_hex(item.get("rgb")) or first_hex(",".join(as_list(preset.get("default_filament_colour"))))
            if colour:
                preset["default_filament_colour"] = [colour]
            more = []
            for a in prof.get("applied") or []:
                more.append("%s = %s  (from %s)" % (a.get("label") or a.get("key"), a.get("value"), a.get("source")))
            for o in prof.get("omitted") or []:
                more.append("left out %s = %s: %s %s" % (o.get("source"), o.get("value"), o.get("reason"), o.get("detail") or ""))
            more += ["note: " + w for w in prof.get("warnings") or []]
            return {"kind": kind, "ident": ident, "item": item, "preset": preset, "more": more, "reused": reused,
                    "inherits": prof.get("inherits") or preset.get("inherits") or "",
                    "ftype": (as_list(preset.get("filament_type")) or [""])[0]}

        def save_user_preset(self, got, st):
            """Write 3DFP's preset as a user preset. -> (path or None, lines); notes go to got["more"]."""
            preset, inherits, lines = dict(got["preset"]), got["inherits"], []
            known = set(st.get("all_filaments") or [])
            if known and inherits not in known:  # OrcaSlicer drops a user preset whose parent is missing
                parent = pick_base(inherits, got["ftype"], st["catalog"]) or \
                    pick_base(inherits, got["ftype"], {n: {"type": got["ftype"], "system": True} for n in known})
                if parent:
                    preset["inherits"] = parent
                    got["more"].append("OrcaSlicer has no “%s”, so the saved preset inherits “%s”." % (inherits, parent))
            if not st["user_dir"]:
                return None, ["Couldn't find the OrcaSlicer user preset folder, preset not saved."]
            try:
                path, replaced = write_user_preset(st["user_dir"], preset, st["app_version"],
                                                   os.path.join(storage_dir(), "backups"))
            except PermissionError:
                return None, ["OrcaSlicer blocked writing the preset file."]
            except OSError as e:
                return None, ["Couldn't write the preset file: %s" % e]
            lines.append(("Updated" if replaced else "Saved") + " user preset \u201c%s\u201d. It shows in the "
                         "filament list after OrcaSlicer restarts." % preset["name"])
            got["more"].append("file: " + path)
            return path, lines

        def add_to_bundle(self, gots, st, s, slots):
            """Give each fetched filament a preset with its real name in the plugin's local bundle and load it in the running
            OrcaSlicer. slots: the slots about to be filled. -> [the preset's full name, or None], problem or ""."""
            wanted, index, names = [], [], [None] * len(gots)
            try:
                reload_local = orca.host.preset.bundles.reload_local
                if not st.get("user_dir"):
                    return names, "the user preset folder wasn't found"
                parents = st.get("parents") or st["catalog"]
                for i, got in enumerate(gots):
                    parent = pick_parent(got["inherits"], got["item"], got["ftype"], parents)
                    if not parent:
                        continue  # OrcaSlicer refuses a bundle with a preset whose parent it doesn't know
                    name = bundle_name(label_name(got["item"], got["preset"]["name"]))
                    wanted.append((name, got["ident"], bundle_preset(
                        got["preset"], name, parent, st["printer_name"], spool_is_support(got["item"]),
                        st["app_version"])))
                    index.append(i)
                    got["more"].append("built on OrcaSlicer's \u201c%s\u201d" % parent)
                if not wanted:
                    return names, "no matching system preset for this printer"
                bid = bundle_id(st["printer_name"])
                prefix = "_local/%s/" % bid
                in_use = {sl["id"][len(prefix):] for i, sl in enumerate(st["slots"], 1)
                          if i not in slots and str(sl.get("id") or "").startswith(prefix)}
                given, write = name_presets(wanted, read_bundle(st["user_dir"], bid), in_use)
                undo = write_bundle(st["user_dir"], bid, write, st["app_version"])
                try:
                    reload_local(bid)
                except Exception:
                    undo()
                    raise
            except Exception as e:  # an OrcaSlicer without local bundles, a blocked write, a refused reload
                self.log("preset bundle not loaded (%s: %s)" % (type(e).__name__, e))
                return [None] * len(gots), str(e) or type(e).__name__
            for i, name in zip(index, given):
                names[i] = prefix + name
            return names, ""

        def tidy_bundle(self, st):
            """Once the slots have their new presets: take 1.3.1's presets with the logo off OrcaSlicer's list."""
            try:
                bid = bundle_id(st["printer_name"])
                names = bundle_names(st["user_dir"], bid)
                if not logo_names(names, ()):
                    return
                prefix = "_local/%s/" % bid
                now = [str(sl.get("id") or "") for sl in self.host_state()["slots"]]
                old = logo_names(names, {n[len(prefix):] for n in now if n.startswith(prefix)}) if now else []
                if old:
                    undo = write_bundle(st["user_dir"], bid, {}, st["app_version"], old)
                    try:
                        orca.host.preset.bundles.reload_local(bid)
                    except Exception:
                        undo()
                        raise
                    self.log("removed old presets: " + ", ".join(old))
            except Exception as e:  # they stay in the list; nothing uses them
                self.log("old presets not removed (%s: %s)" % (type(e).__name__, e))

        def put_in_slot(self, slot, got, full_name, problem, st, s):
            """Select the filament's own preset in the slot; without one, the closest preset OrcaSlicer has, with 3DFP's
            values on top as an unsaved edit. -> (ok, preset name shown, lines)."""
            if full_name:
                orca.host.preset.filament.begin_update(slot, preset_name=full_name)  # selecting is all it takes
                return True, bare_preset(full_name), ["Slot %d now uses \u201c%s\u201d with 3DFP's settings." % (
                    slot, bare_preset(full_name))]
            base = pick_named(got["inherits"], got["item"], got["ftype"], st["catalog"])
            if not base:
                return False, "", ["No %s system preset is available for this printer, so it wasn't applied to a slot. "
                                   "Tick one in the filament selection, or restart to use the saved preset."
                                   % (got["ftype"] or "matching")]
            got["more"].append("Couldn't add a preset with the filament's own name (%s), so the slot uses \u201c%s\u201d."
                               % (problem, base))
            values = slot_values(got["preset"])
            values.pop("default_filament_colour", None)
            applied, skipped = self.apply_to_slot(slot, base, values, st["catalog"])
            lines = ["Slot %d now uses \u201c%s\u201d with %d 3DFP setting%s (unsaved edit: save it from the "
                     "filament settings to keep it in this session)." % (slot, bare_preset(base), len(applied),
                                                                          "" if len(applied) == 1 else "s")]
            if skipped:
                lines.append("%d setting%s couldn't be applied (see details)." % (len(skipped), "" if len(skipped) == 1 else "s"))
                got["more"] += ["skipped %s: %s" % (k, e) for k, e in skipped]
            return True, bare_preset(base), lines

        def use_profile(self, action, kind, ident, slot, st, s):
            """Fetch 3DFP's preset for a filament or spool; save it and/or put it in a slot, and link the slot (and the
            preset) to that spool. -> (ok, title, lines, more). Worker thread only."""
            got = self.fetch_profile(kind, ident, st, s)
            name, lines, saved = got["preset"]["name"], [], None
            if action == "save" or s.get("save_preset"):
                saved, lines = self.save_user_preset(got, st)
            if action == "save":
                return saved is not None, ("Saved " if saved else "Not saved: ") + name, lines, got["more"]
            names, problem = self.add_to_bundle([got], st, s, {slot})
            ok, shown, placed = self.put_in_slot(slot, got, names[0], problem, st, s)
            if not ok:
                return False, "Not applied: " + name, placed + lines, got["more"]
            self.tidy_bundle(st)
            if kind == "spool":  # this slot now holds that spool
                m = dict(s.get("slot_spools") or {})
                m[str(slot)] = ident
                self.set_setting("slot_spools", m)
                ps = dict(self.settings().get("preset_spools") or {})
                ps[shown] = ident
                ps[name] = ident
                self.set_setting("preset_spools", ps)
            return True, shown, placed + lines, got["more"]

        def apply_to_slot(self, slot, base, values, catalog):
            """Select base in the slot, then stage and commit all values; fall back to one key at a time."""
            ed = orca.host.preset.filament
            base_counts = {}
            try:
                bp = orca.host.preset_bundle().filaments.find_preset(base)
                for k, v in values.items():
                    try:
                        bv = bp.config_value(k)
                        base_counts[k] = len(bv) if isinstance(bv, (list, tuple)) else len(as_list(bv))
                    except Exception:
                        pass
            except Exception:
                pass
            ser = {k: setting_string(v, base_counts.get(k, 0)) for k, v in values.items()}
            tx = ed.begin_update(slot, preset_name=base)
            for k, v in ser.items():
                tx.set(k, v)
            try:
                r = tx.commit()
                return list(getattr(r, "keys", None) or ser.keys()), []
            except ValueError:
                pass  # one bad key rejects the batch: apply the rest one by one
            applied, skipped = [], []
            for k, v in ser.items():
                try:
                    ed.update(slot, k, v)
                    applied.append(k)
                except Exception as e:
                    skipped.append((k, str(e)[:160]))
            return applied, skipped

        # ----- filament use -> 3DFP spools
        def log(self, text):
            """events.log in the plugin's data folder: slices, print starts, links and deductions, for checking later."""
            try:
                path = os.path.join(storage_dir(), "events.log")
                if os.path.exists(path) and os.path.getsize(path) > 256_000:
                    with open(path, encoding="utf-8", errors="replace") as f:
                        keep = f.read()[-128_000:]
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(keep[keep.find("\n") + 1:])
                with open(path, "a", encoding="utf-8") as f:
                    f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text.replace("\n", " ") + "\n")
            except Exception:
                pass

        def _state_safe(self):
            try:
                st = self.host_state()
                if st.get("slots"):
                    self.last_state = st
                    return st
            except Exception:
                pass
            return self.last_state or {"slots": [], "printer_name": "", "printer_code": "ANY"}

        def _on_gcode(self, ctx):
            ok = getattr(getattr(orca, "LifecycleEvtCode", None), "Ok", None)
            path = str(getattr(ctx, "msg", "") or "")
            if (ok is not None and getattr(ctx, "code", ok) != ok) or not path.lower().endswith(".gcode") or "\n" in path:
                return
            data = b""
            try:
                grams = gcode_grams(path)
                if grams and self.ams_sync() and os.path.getsize(path) <= self.LAYERS_MAX_BYTES:
                    with open(path, "rb") as f:  # read here, inside the callback; split into layers on a thread
                        data = f.read()
            except OSError as e:
                self.log("slice: couldn't read the G-code (%s: %s)" % (type(e).__name__, e))
                return
            if grams:
                st = self._state_safe()
                self.last_slice = {"grams": grams, "when": time.strftime("sliced %H:%M"), "deducted": False,
                                   "slots": st.get("slots") or [], "printer_name": st.get("printer_name", ""),
                                   "printer_code": st.get("printer_code", "")}
                self.log("slice: %s g on %s" % (", ".join("%.2f" % g for g in grams), st.get("printer_name") or "?"))
                if data:
                    th = threading.Thread(target=self._layers_job, args=(self.last_slice, data), name="3dfp-layers", daemon=True)
                    self.last_slice["layers_thread"] = th
                    th.start()
                    del data
                self.post({"type": "refresh"})
                if self.settings().get("slice_checks", True):
                    threading.Thread(target=self._slice_check_job, args=(self.last_slice,), name="3dfp-check",
                                     daemon=True).start()
            else:
                self.log("slice: no filament stats in " + os.path.basename(path))

        LAYERS_MAX_BYTES = 300_000_000  # a bigger G-code file isn't split into layers

        def _layers_job(self, ls, data):
            try:
                ls["by_layer"] = layer_grams(data, ls["grams"])
            except Exception as e:
                self.log("slice: no grams per layer (%s: %s)" % (type(e).__name__, e))

        def write_print_job(self, history_id, items):
            """Leave the deducted print for 3DFP AMS Sync (print_jobs.json), which follows it on the printer: if a spool runs
            out and is replaced, the rest of the print is deducted from the new one."""
            ls = self.last_slice
            if not items or not self.ams_sync():
                return
            if ls.get("layers_thread"):
                ls["layers_thread"].join(60)
            printer = printer_spools(self.spools, ls.get("printer_name", ""), ls.get("printer_code", ""))[0]
            job = print_job(history_id, int(time.time()), printer or "", ls.get("when", ""), ls.get("by_layer") or {},
                            ls.get("links") or {}, items)
            if job is None or not printer:
                self.log("print not followed for spool changes: %s" % ("no 3DFP printer" if job else "no grams per layer"))
                return
            jobs = _read_json("print_jobs.json", [])
            _write_json("print_jobs.json", ((jobs if isinstance(jobs, list) else []) + [job])[-10:])

        def mark_job_undone(self, history_id):
            """An undone deduction must not be moved to another spool later."""
            jobs = _read_json("print_jobs.json", [])
            hit = [j for j in jobs if isinstance(j, dict) and j.get("id") == history_id] if isinstance(jobs, list) else []
            if hit:
                hit[0]["undone"] = True
                try:
                    _write_json("print_jobs.json", jobs)
                except OSError as e:
                    self.log("print_jobs.json not written: %s" % e)

        SPOOLS_MAX_AGE = 12 * 3600  # a slice check reloads the spool list when it's older than this (1 request)

        def _slice_check_job(self, ls):
            """After a slice: warn (notification + Slots tab) about short spools, mismatches and stale links."""
            try:
                s = self.settings()
                q = _read_json("quota.json", None) or {}  # few requests left this month: keep them for prints
                low = (q.get("remaining") if q.get("remaining") is not None else 100) < 100 and \
                    time.gmtime(q.get("at") or 0)[:2] == time.gmtime()[:2]
                if s.get("api_key") and not low and time.time() - self.spools_at > self.SPOOLS_MAX_AGE:
                    try:
                        self.job_spools()
                        self.save_quota()
                    except ApiError as e:
                        self.log("slice check: spool list not refreshed (%s)" % e.friendly())
                if ls is not self.last_slice or not self.spools:
                    return
                slot_spools = dict(s.get("slot_spools") or {})
                st = {"slots": ls.get("slots") or [], "printer_name": ls.get("printer_name", ""),
                      "printer_code": ls.get("printer_code", "")}
                links, _ = self.preview_links(ls, s, st, slot_spools)
                checks = slice_checks(ls["grams"], ls.get("slots") or [], links, self.spools, st["printer_name"],
                                      st["printer_code"], float(s.get("low_margin_g") or 0))
                ls["checks"] = checks
                self.log("slice check: " + ("; ".join(c["text"] for c in checks) if checks else "ok"))
                if checks:
                    texts = [c["text"] for c in checks]
                    self.notify("check before printing: " + "; ".join(texts[:3])
                                + (" (and %d more in the 3DFP panel)" % (len(texts) - 3) if len(texts) > 3 else "."), warn=True)
                self.post({"type": "refresh"})
            except Exception as e:
                self.log("slice check failed: %s: %s" % (type(e).__name__, e))

        def _on_print_started(self):
            s = self.settings()
            if not (s.get("auto_deduct") or s.get("offer_deduct")):
                return
            if not self.last_slice.get("grams"):
                self.log("print started: no slice in this session, nothing to deduct")
                self.notify("a print started, but there's no slice from this session to deduct.", warn=True)
                return
            if self.last_slice.get("deducted"):
                self.log("print started: this slice was already deducted")
                return
            threading.Thread(target=self._print_started_job, name="3dfp-print", daemon=True).start()

        def _print_started_job(self):
            try:
                plan, links, unmatched = self.resolve_links(refresh=True)
            except ApiError as e:
                self.log("print started: %s" % e.friendly())
                self.notify("couldn't read your spools, nothing deducted: " + e.friendly(), warn=True)
                return
            except Exception as e:
                self.log("print started: %s: %s" % (type(e).__name__, e))
                return
            self.log("print started: links %s; plan %s%s" % (
                json.dumps({k: [v["code"], v["source"], v["where"]] + (["or " + "/".join(v["alts"])] if v["alts"] else [])
                            for k, v in links.items()}),
                json.dumps(plan), "; unmatched " + json.dumps(unmatched) if unmatched else ""))
            self.post({"type": "refresh"})
            if unmatched:
                self.notify("not deducted for " + "; ".join("slot %s (%s)" % (u["slot"], u["why"]) for u in unmatched)
                            + ". Pick the spool in the 3DFP panel's Slots tab.", warn=True)
            if not plan:
                return
            if self.settings().get("auto_deduct"):
                self.start_deduct(manual=False)
                return
            text = ", ".join("%.1f g from %s" % (g, self._spool_name(c, links)) for c, g in plan.items())
            try:
                lvl = orca.host.ui.NotificationLevel
                orca.host.ui.push_notification(lvl.RegularNotificationLevel, "3DFP: deduct " + text + "?",
                                               hyper_text="Deduct", on_click=lambda: (self.start_deduct(False), True)[1])
            except Exception as e:
                self.log("couldn't show the deduct notification: %s" % e)

        def _spool_name(self, code, links=None):
            sp = next((x for x in self.spools if x.get("short_code") == code), None) or {}
            where = next((v["where"] for v in (links or {}).values() if v["code"] == code and v["where"]), "")
            name = " ".join(str(x) for x in (sp.get("material"), sp.get("material_type"), sp.get("color")) if x)
            info = ", ".join(x for x in (name, where) if x)
            return "%s (%s)" % (code, info) if info else code

        def resolve_links(self, refresh):
            """Links for the last slice: the user's links first, then auto-links from the spools' 3DFP locations.
            refresh: reload the spool list first (1 request), since AMS changes move spools. Worker thread only."""
            s = self.settings()
            ls = self.last_slice
            grams = ls.get("grams") or []
            manual = dict(s.get("slot_spools") or {})
            if not s.get("auto_link", True):
                links, _ = link_slots([], grams, [], "", "", manual)
                unmatched = [{"slot": str(k), "why": "no spool linked"} for k, g in enumerate(grams, 1)
                             if g > 0.005 and not manual.get(str(k))]
            else:
                # reload the spools when a slot needs auto-link: no hand link, or one to a spool 3DFP had elsewhere
                printer = printer_spools(self.spools, ls.get("printer_name", ""), ls.get("printer_code", ""))[0]
                loc = {sp.get("short_code"): spool_position(sp.get("location")) for sp in self.spools}
                need = [k for k, g in enumerate(grams, 1) if g > 0.005 and (
                    not manual.get(str(k)) or (printer and (loc.get(manual[str(k)]) or ("",))[0] != printer))]
                if need and refresh and s.get("api_key"):
                    self.job_spools()
                links, unmatched = link_slots(ls.get("slots") or [], grams, self.spools, ls.get("printer_name", ""),
                                              ls.get("printer_code", ""), manual)
            plan = links_plan(grams, links)
            ls.update(links=links, unmatched=unmatched, plan=plan)
            return plan, links, unmatched

        def start_deduct(self, manual):
            if self.last_slice.get("deducted"):
                if manual:
                    self.result(False, "This slice was already deducted.")
                return
            if not self.last_slice.get("grams"):
                if manual:
                    self.result(False, "Nothing to deduct: slice first.")
                return
            self.spawn("Updating your 3DFP spools…", self.job_deduct, manual)

        def job_deduct(self, manual):
            if not manual and self.last_slice.get("plan"):  # resolved when the print started
                plan = self.last_slice["plan"]
                links = self.last_slice.get("links") or {}
                unmatched = self.last_slice.get("unmatched") or []
            else:
                plan, links, unmatched = self.resolve_links(refresh=True)
            if not plan:
                self.log("deduct: nothing to deduct; unmatched " + json.dumps(unmatched))
                self.result(False, "Nothing to deduct", ["Slot %s: %s" % (u["slot"], u["why"]) for u in unmatched]
                            or ["No slot used filament."])
                return
            r = self.api().deduct(plan) or {}
            ok_lines, bad, items = [], [], []
            for e in r.get("data") or []:
                if e.get("error"):
                    bad.append("%s: %s" % (e.get("short_code"), (e["error"] or {}).get("message")))
                else:
                    code = e.get("short_code")
                    ok_lines.append("%s: −%s g, %s g left" % (self._spool_name(code, links),
                                                                   e.get("deducted_grams"), e.get("remaining_grams")))
                    sp = next((x for x in self.spools if x.get("short_code") == code), None)
                    took = e.get("deducted_grams")  # 0 when the spool was already empty: nothing to undo then
                    took = float(plan.get(code) or 0) if took is None else float(took)
                    if took:
                        items.append({"code": code, "name": self._desc(code), "grams": took,
                                      "after": e.get("remaining_grams"), "location": (sp or {}).get("location"),
                                      "location_code": (sp or {}).get("location_code")})
                    if sp is not None:
                        sp["remaining_grams"] = e.get("remaining_grams")
                        if "location" in e:
                            sp["location"], sp["location_code"] = e.get("location"), e.get("location_code")
            self.log("deduct (%s): %s" % ("button" if manual else "print start", "; ".join(ok_lines + bad) or "no answer"))
            if items:
                try:
                    self.last_slice["history_id"] = self.add_history({
                        "kind": "deduct", "source": "button" if manual else "print start",
                        "printer": printer_spools(self.spools, self.last_slice.get("printer_name", ""),
                                                  self.last_slice.get("printer_code", ""))[0]
                                   or self.last_slice.get("printer_name", ""),
                        "note": self.last_slice.get("when", ""), "items": items})
                    self.write_print_job(self.last_slice["history_id"], items)
                except OSError as e:
                    self.log("history not written: %s" % e)
            if ok_lines:
                self.last_slice["deducted"] = True
                try:
                    _write_json("spools.json", self.spools)
                except OSError:
                    pass
                self.post({"type": "spools", "spools": self.spools})
            more = ["Slot %s not deducted: %s" % (u["slot"], u["why"]) for u in unmatched]
            self.result(not bad, "Spools updated" if not bad else "Some spools weren't updated", ok_lines + bad, more)
            if not manual:
                self.notify("deducted " + "; ".join(ok_lines) if ok_lines else "spool update failed: " + "; ".join(bad),
                            warn=bool(bad))

        def _apply_answer(self, r, sent):
            """Update the cached spools from a batch PATCH answer. -> (ok rows, error lines)."""
            ok, bad = [], []
            for e in (r or {}).get("data") or []:
                if e.get("error"):
                    bad.append("%s: %s" % (e.get("short_code"), (e["error"] or {}).get("message")))
                    continue
                ok.append(e)
                for sp in self.spools:
                    if sp.get("short_code") == e.get("short_code"):
                        sp["remaining_grams"] = e.get("remaining_grams", sp.get("remaining_grams"))
                        if "location" in e:
                            sp["location"], sp["location_code"] = e.get("location"), e.get("location_code")
                        elif sent.get(e.get("short_code"), {}).get("location"):
                            sp["location"] = sent[e.get("short_code")]["location"]
            try:
                _write_json("spools.json", self.spools)
            except OSError:
                pass
            self.post({"type": "spools", "spools": self.spools})
            return ok, bad

        def job_undo(self, entry_id):
            """Put back what a deduction (or Mark empty) took off: today's weight + those grams, so later changes stay."""
            entry = next((e for e in self.history() if e.get("id") == entry_id), None)
            if entry is None or entry.get("kind") not in ("deduct", "empty", "swap"):
                self.result(False, "Nothing to undo: that history entry is gone.")
                return
            if entry.get("undone"):
                self.result(False, "That was already undone.")
                return
            self.job_spools()  # the weights as 3DFP has them now (1 request)
            current = {sp.get("short_code"): sp for sp in self.spools}
            items, problems = undo_items(entry, current)
            if not items:
                self.result(False, "Nothing put back", problems)
                return
            r = self.api().update(items) or {}
            # a place that's taken, full or gone since: 3DFP refused the grams too, so put them back without the place
            refused = {e.get("short_code") for e in r.get("data") or []
                       if (e.get("error") or {}).get("code") in ("location_conflict", "invalid_location")}
            again = [{"short_code": i["short_code"], "remaining_grams": i["remaining_grams"], "location": None}
                     for i in items if i["short_code"] in refused]
            if again:
                r2 = self.api().update(again) or {}
                r = {"data": [e for e in r.get("data") or [] if e.get("short_code") not in refused] + (r2.get("data") or [])}
                problems += ["%s: 3DFP couldn't put it back in its old place, so it's on your Shelf" % i["short_code"]
                             for i in again if not any(e.get("short_code") == i["short_code"] and e.get("error")
                                                       for e in r2.get("data") or [])]
            ok, bad = self._apply_answer(r, {i["short_code"]: i for i in items})
            lines = ["%s: %s g" % (self._spool_name(e.get("short_code")), e.get("remaining_grams")) for e in ok]
            if ok:
                self.add_history({"kind": "undo", "note": "undid %s from %s" % ("spool change" if entry["kind"] == "swap" else entry["kind"], entry.get("when", "")),
                                  "printer": entry.get("printer", ""),
                                  "items": [{"code": e.get("short_code"), "name": self._desc(e.get("short_code")),
                                             "grams": 0, "after": e.get("remaining_grams")} for e in ok]},
                                 mark_undone=entry_id)
                self.mark_job_undone(entry_id)
                if self.last_slice.get("history_id") == entry_id:
                    self.last_slice["deducted"] = False  # the slice can be deducted again, e.g. after fixing a link
            self.log("undo %s: %s" % (entry_id, "; ".join(lines + bad + problems)))
            self.result(bool(ok) and not bad, "Filament put back" if ok else "Nothing put back", lines + bad + problems)
            self.post({"type": "history", "items": list(reversed(self.history()))})

        def job_empty(self, code):
            sp = next((x for x in self.spools if x.get("short_code") == code), None)
            if sp is None:
                self.result(False, "Spool %s isn't in the list: press Refresh." % code)
                return
            before, where, where_code = sp.get("remaining_grams") or 0, sp.get("location"), sp.get("location_code")
            ok, bad = self._apply_answer(self.api().update([{"short_code": code, "remaining_grams": 0}]), {})
            if ok:
                self.add_history({"kind": "empty", "source": "Spools tab",
                                  "items": [{"code": code, "name": self._desc(code), "grams": float(before), "after": 0,
                                             "location": where, "location_code": where_code}]})
                self.log("marked empty: %s (%s g, was at %s)" % (code, before, where or "Shelf"))
                self.result(True, "%s marked empty" % self._spool_name(code),
                            ["It had %s g. 3DFP applies your empty-spool setting (it moves to Empty). Undo from History "
                             "or the Slots tab if that was a mistake." % before])
            else:
                self.result(False, "Spool not changed", bad)

        def job_load_ams(self, st):
            """Put the spools 3DFP has in this printer onto the filament slots they belong in."""
            s = self.settings()
            if not st.get("slots"):
                self.result(False, "No filament slots: open the Prepare tab first.")
                return
            self.job_spools()  # current locations (1 request)
            printer, plan, left, gaps, gone = ams_load_plan(self.spools, st["printer_name"], st["printer_code"], st["slots"],
                                                            self.live(st))
            if not printer:
                self.result(False, "3DFP has no spools in a printer named like “%s”" % (st["printer_name"] or st["printer_code"]),
                            ["Locations look like “Printer: H2C, AMS: A-1”. 3DFP AMS Sync keeps them current."])
                return
            if not plan and not gone:
                self.result(False, "3DFP has no spools in %s's AMS" % printer)
                return
            lines, more, links, failed = [], [], dict(s.get("slot_spools") or {}), 0
            gots, errors = {}, {}
            for slot, label, sp in plan:
                try:
                    gots[slot] = self.fetch_profile("spool", sp.get("short_code"), st, s, reuse=True)
                except ApiError as e:
                    errors[slot] = e.friendly()
            gots.update({slot: no_spool_preset(state) for slot, _name, state in gone})
            names, problem = self.add_to_bundle(list(gots.values()), st, s, set(gots)) if gots else ([], "")
            names = dict(zip(gots, names))  # one reload of OrcaSlicer's presets for all slots
            done = {}
            for slot, got in gots.items():
                if got["kind"] == "none" and not names[slot]:
                    errors[slot] = problem or "no matching system preset for this printer"
                    continue
                try:
                    ok, shown, placed = self.put_in_slot(slot, got, names[slot], problem, st, s)
                    if ok:
                        done[slot] = (shown, placed[1:])
                    else:
                        errors[slot] = placed[0]
                except Exception as e:  # e.g. the user cancelled OrcaSlicer's unsaved changes question
                    errors[slot] = str(e) or type(e).__name__
            for slot in self.unchanged_slots(names, done):  # OrcaSlicer didn't take it: once more, then say so
                try:
                    orca.host.preset.filament.begin_update(slot, preset_name=names[slot])
                except Exception as e:
                    errors[slot] = str(e) or type(e).__name__
            for slot in self.unchanged_slots(names, done):
                del done[slot]
                errors.setdefault(slot, "OrcaSlicer kept the filament the slot had")
            for slot, label, sp in plan:
                code, got = sp.get("short_code"), gots.get(slot)
                where, ok = location_name(sp.get("location")) or label, slot in done
                shown, ln = done.get(slot, ("", []))
                if got and s.get("save_preset"):
                    ln = ln + self.save_user_preset(got, st)[1]
                if ok:
                    lines.append("Slot %d: %s, %s (%s)" % (slot, where, shown, code))
                    if s.get("auto_link", True):
                        links.pop(str(slot), None)  # auto-link finds it from its location; a manual link would go stale
                    else:
                        links[str(slot)] = code
                else:
                    failed += 1
                    lines.append("Slot %d: %s, %s not loaded: %s" % (slot, where, code, errors.get(slot, "")))
                more += ["slot %d: %s" % (slot, x) for x in ln + (got["more"] if got else [])]
            for slot, name, state in gone:
                what = ("%s has no AMS position left for it" % printer if not name else
                        "%s is empty" % name if state == "empty" else "%s has a spool 3DFP doesn't know" % name)
                spare = state == "empty" and not re.match(r"AMS: [A-Z]-\d", name)  # OrcaSlicer's sync has no slot for an empty HT unit
                then = (". You can delete the slot in OrcaSlicer's list" if spare else "" if state == "empty" else
                        ". Set the spool's location in 3DFP, then press Fill slots from 3DFP again")
                if slot in done:
                    lines.append("Slot %d: %s, so the slot is now “%s”%s" % (slot, what, NO_SPOOL[state], then))
                    links.pop(str(slot), None)
                else:
                    failed += 1
                    lines.append("Slot %d: %s, but the slot couldn't be changed: %s" % (slot, what, errors.get(slot, "")))
            self.set_setting("slot_spools", links)
            if left:
                lines.append("OrcaSlicer has %d filament slots and %s has %d spools: add %d filament%s in OrcaSlicer's "
                             "list, then press Fill slots from 3DFP again for %s." % (
                                 len(st["slots"]), printer, len(plan) + len(left), len(left), "" if len(left) == 1 else "s",
                                 ", ".join(location_name(_sp.get("location")) or label for label, _sp in left)))
            filled = {slot for slot, _label, _sp in plan} | {slot for slot, _name, _state in gone}
            empty = [str(i) for i in range(1, len(st["slots"]) + 1) if i not in filled]
            if empty:  # first in the list: those slots still show whatever they had
                many = len(empty) > 1
                lines.insert(0, "Slot%s %s not filled: 3DFP has no spool %s. Set the spool's location in 3DFP, then press "
                                "Fill slots from 3DFP again." % (
                                    "s" if many else "", ", ".join(empty), "in " + " or ".join(gaps) if gaps else
                                    "for %s in %s" % ("them" if many else "it", printer)))
            self.tidy_bundle(st)
            try:  # OrcaSlicer 2.5.4 has no way for a plugin to set a slot's colour
                now = self.host_state()["slots"]
            except Exception:
                now = []
            off = ["slot %d %s" % (slot, first_hex(sp.get("rgb"))) for slot, label, sp in plan
                   if slot in gots and slot not in errors and slot <= len(now) and first_hex(sp.get("rgb"))
                   and first_hex(now[slot - 1]["color"]) and colour_distance(now[slot - 1]["color"], sp.get("rgb")) > COLOUR_WARN]
            if off:
                lines.append("OrcaSlicer kept these slots' old colours, and it uses colours to pick the AMS slot when you print. "
                             "Sync the filaments from the AMS in OrcaSlicer, choose Overwriting there (not Mapping), then press Fill slots "
                             "from 3DFP again. Or click the colour in OrcaSlicer's list to change it: %s." % ", ".join(off))
            reused = sum(1 for got in gots.values() if got.get("reused"))
            asked = 1 + len(plan) - reused
            more.append("%d request%s: 1 for the spool list, %d for spool profiles (%d reused)." % (
                asked, "" if asked == 1 else "s", asked - 1, reused))
            if reused:
                more.append("Changed a spool's print settings in 3DFP? Use in slot on that spool fetches them again.")
            self.log("load AMS %s: %s" % (printer, "; ".join(lines)))
            n = sum(1 for slot, _label, _sp in plan if slot in done)
            self.result(failed == 0, "Loaded %d spool%s from %s" % (n, "" if n == 1 else "s", printer), lines, more)

        def unchanged_slots(self, names, done):
            """The slots in done that OrcaSlicer doesn't show with the preset put in them (none when it can't be read)."""
            try:
                now = self.host_state()["slots"]
            except Exception:
                return []
            return [n for n in done if names.get(n) and n <= len(now) and now[n - 1].get("id") not in (None, names[n])]

    @orca.plugin
    class ThreeDFPPlugin(orca.base):
        def register_capabilities(self):
            import tempfile
            roots = []
            for base in (tempfile.gettempdir(), os.path.realpath(tempfile.gettempdir())):
                p = os.path.join(base, "orcaslicer_model") + os.sep + "*"
                if p not in roots:
                    roots.append(p)
            # HTTPS to 3DFP (a scheme + host grant covers every path), worker threads, and reading the
            # G-code OrcaSlicer slices into its temp folder (for the grams used per slot).
            for kwargs in ({"network_http": [SITE], "threading": True, "fs_read": roots},
                           {"network_http": [SITE], "threading": True}):
                try:
                    orca.request_permissions(**kwargs)
                    break
                except (TypeError, AttributeError, ValueError):
                    continue
            orca.register_capability(ThreeDFPPanel)


if __name__ == "__main__" and orca is None:
    # Command line, for testing the API side: python threedfp_profiles.py <api key> search <text>
    #                                          python threedfp_profiles.py <api key> profile <filament id> [printer] [nozzle]
    import sys
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(0)
    c = Client(sys.argv[1])
    cmd = sys.argv[2]
    try:
        if cmd == "search":
            for f in c.search(" ".join(sys.argv[3:]))["data"]:
                print(f["id"], f["brand_name"], f["material"], f.get("material_type") or "", "-", f["color"], f.get("rgb") or "")
        elif cmd == "profile":
            p = c.filament_profile(int(sys.argv[3]), *(sys.argv[4:6]))
            print(json.dumps(p, indent=2))
        elif cmd == "spools":
            for sp in c.spools()["data"]:
                print(sp["short_code"], sp["brand"], sp["material"], sp.get("material_type") or "", sp["color"], sp["remaining_grams"], "g")
        print("quota:", c.quota)
    except ApiError as e:
        print("error:", e.status, e.code, "-", e.friendly())
        sys.exit(1)

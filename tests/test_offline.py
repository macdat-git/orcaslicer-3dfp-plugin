"""Offline tests: no OrcaSlicer and no API key needed.

    python tests/test_offline.py

Runs the pure-Python helpers, then loads the plugin against a stub `orca` module to check
registration and the permissions it asks for. Exit code 0 = all passed."""
import importlib.util
import json
import os
import re
import sys
import tempfile
import time
import types

PLUGIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "threedfp_profiles.py")
fails = 0


def load(name, with_orca=None):
    if with_orca is not None:
        sys.modules["orca"] = with_orca
    else:
        sys.modules.pop("orca", None)
    spec = importlib.util.spec_from_file_location(name, PLUGIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(("PASS " if ok else "FAIL ") + label + ("" if ok else f"  got={got!r} want={want!r}"))


m = load("plugin_plain")

# --- printer / nozzle detection
for name, want in [("Bambu Lab H2C", "H2C"), ("Bambu Lab P2S 0.4 nozzle", "P2S"), ("Bambu Lab X1 Carbon", "X1C"),
                   ("Bambu Lab P1S", "X1C"), ("Bambu Lab A1 mini", "A1M"), ("Bambu Lab A1", "A1"),
                   ("Bambu Lab H2D Pro", "H2DP"), ("Bambu Lab H3C", "H3C"), ("Bambu Lab P3C 0.4 nozzle", "P3C"), ("Bambu Lab H2D", "H2D"), ("Voron 2.4 350", "ANY")]:
    check("printer " + name, m.printer_code(name), want)
check("nozzle list", m.nozzle_code(["0.4", "0.4"]), "0.4")
check("nozzle csv", m.nozzle_code("0.6,0.6"), "0.6")
check("nozzle in name", m.nozzle_code("Bambu Lab H2C 0.2 nozzle"), "0.2")
check("nozzle default", m.nozzle_code(None), "0.4")

# --- setting serialization for PresetTransaction.set()
check("floats", m.setting_string(["220", "225"]), "220,225")
check("replicate per variant", m.setting_string(["220"], 3), "220,220,220")
check("percent", m.setting_string(["95%"]), "95%")
check("float scalar", m.setting_string(0.98), "0.98")
check("int-valued float", m.setting_string(21.0), "21")
check("bool", m.setting_string(True), "1")
check("plain string vector", m.setting_string(["PLA"]), "PLA")
check("quoted string vector", m.setting_string(["Bambu Lab", "x"]), '"Bambu Lab";x')
check("newline escaped", m.setting_string(["; start\nM104"]), '"; start\\nM104"')
check("colour", m.setting_string(["#FFAA00"]), "#FFAA00")

# --- a profile shaped like the API's slicer=orca response (values made up)
preset = {"type": "filament", "name": "Example PLA Matte Black (3DFP) @H2C",
          "inherits": "Generic PLA High Speed @BBL H2C 0.4 nozzle", "from": "User", "version": "1.8.0.0",
          "filament_settings_id": ["Example PLA Matte Black (3DFP) @H2C"],
          "filament_notes": ["Generated from community data.\nReview all settings before printing."],
          "compatible_printers": ["Bambu Lab H2C 0.4 nozzle"], "nozzle_temperature": ["200"],
          "filament_flow_ratio": ["1.02"], "filament_density": ["1.36"], "filament_type": ["PLA"],
          "filament_vendor": ["Example"], "default_filament_colour": ["#000000"]}
vals = {k: m.setting_string(v, 2) for k, v in m.slot_values(preset).items()}
check("meta keys not staged", any(k in vals for k in ("name", "inherits", "compatible_printers", "filament_settings_id", "type")), False)
check("temp per variant", vals["nozzle_temperature"], "200,200")
check("notes quoted", vals["filament_notes"].startswith('"Generated') and "\\n" in vals["filament_notes"], True)

with tempfile.TemporaryDirectory() as d:
    path, replaced = m.write_user_preset(d, preset, "2.5.2.0", os.path.join(d, "bk"))
    data = json.load(open(path, encoding="utf-8"))
    check("file name", os.path.basename(path), "Example PLA Matte Black (3DFP) @H2C.json")
    check("from User", data["from"], "User")
    check("type removed", "type" in data, False)
    check("keeps given version", data["version"], "1.8.0.0")
    check("first write", replaced, False)
    _, replaced2 = m.write_user_preset(d, preset, "2.5.2.0", os.path.join(d, "bk"))
    check("rewrite replaces", replaced2, True)
    check("backup kept", len(os.listdir(os.path.join(d, "bk"))), 1)
    check("no .info written for a new preset", os.path.exists(path[:-5] + ".info"), False)

# --- the .info OrcaSlicer keeps for Orca Cloud sync
def info_file(d, name, body):
    p = os.path.join(d, "filament", name + ".info")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(body)
    return p


def touch_json(d, name):
    with open(os.path.join(d, "filament", name + ".json"), "w", encoding="utf-8") as f:
        f.write("{}")


with tempfile.TemporaryDirectory() as d:
    # updating a synced preset: keep its cloud ID, mark it for upload, newer time
    p = info_file(d, preset["name"], "sync_info = \nuser_id = u1\nsetting_id = 4d54290d-b529\nbase_id = GFSL95_19\nupdated_time = 1000\n")
    touch_json(d, preset["name"])
    path, _ = m.write_user_preset(d, dict(preset, setting_id="GFSL95_19", base_id="x", updated_time="1"), "2.5.2.0")
    info = m.read_info(p)
    check("update keeps cloud ID", info["setting_id"], "4d54290d-b529")
    check("update marked for upload", info["sync_info"], "update")
    check("update bumps time", int(info["updated_time"]) > 1000, True)
    check("update keeps user and base", (info["user_id"], info["base_id"]), ("u1", "GFSL95_19"))
    data = json.load(open(path, encoding="utf-8"))
    check("sync fields kept out of the json", [k for k in m.INFO_KEYS if k in data], [])

with tempfile.TemporaryDirectory() as d:
    # a .info left from a removed preset: its old ID would get the new file deleted on the next sync
    p = info_file(d, preset["name"], "sync_info = \nuser_id = u1\nsetting_id = old-id\nbase_id = GFSL95_19\nupdated_time = 1000\n")
    m.write_user_preset(d, preset, "2.5.2.0")
    info = m.read_info(p)
    check("leftover info loses its ID", info["setting_id"], "")
    check("leftover info not marked", info["sync_info"], "")

with tempfile.TemporaryDirectory() as d:
    # a preset waiting for its first upload stays that way
    p = info_file(d, preset["name"], "sync_info = create\nuser_id = u1\nsetting_id = \nbase_id = GFSL95_19\nupdated_time = 1000\n")
    touch_json(d, preset["name"])
    m.write_user_preset(d, preset, "2.5.2.0")
    info = m.read_info(p)
    check("pending upload kept", (info["sync_info"], info["setting_id"]), ("create", ""))
check("blocked word in file name", m.preset_file_name("Elegoo PLA Confetti @BBL P2S"), "Elegoo PLA C_onfetti @BBL P2S.json")
check("bad chars in file name", m.preset_file_name('A/B: "C"?'), "A_B_ _C__.json")

# --- choosing the slot's base preset
cat = {"Bambu PLA Basic @BBL H2C": {"type": "PLA", "system": True},
       "Generic PLA @BBL H2C": {"type": "PLA", "system": True},
       "Generic PLA High Speed @BBL H2C": {"type": "PLA", "system": True},
       "Generic PLA Silk @BBL H2C": {"type": "PLA", "system": True},
       "Generic PETG @BBL H2C": {"type": "PETG", "system": True},
       "My PLA": {"type": "PLA", "system": False}}
check("base exact", m.pick_base("Bambu PLA Basic @BBL H2C", "PLA", cat), "Bambu PLA Basic @BBL H2C")
check("base strips nozzle suffix", m.pick_base("Generic PLA High Speed @BBL H2C 0.4 nozzle", "PLA", cat), "Generic PLA High Speed @BBL H2C")
check("base adds nozzle suffix", m.pick_base("Bambu ABS @BBL H2C", "ABS", {"Bambu ABS @BBL H2C 0.4 nozzle": {"type": "ABS", "system": True}}), "Bambu ABS @BBL H2C 0.4 nozzle")
check("base closest variant", m.pick_base("Bambu PLA Silk+ @BBL H2C", "PLA", cat), "Generic PLA Silk @BBL H2C")
check("base generic fallback", m.pick_base("Bambu PLA Matte @BBL H2C", "PLA", cat), "Generic PLA @BBL H2C")
check("base by type", m.pick_base(None, "petg", cat), "Generic PETG @BBL H2C")
check("base none", m.pick_base(None, "PC", cat), None)

# --- the filament's own preset: its name, what it builds on, and the bundle's files
BAMBU = {"short_code": "BB1", "brand": "Bambu Lab", "material": "PLA", "material_type": "Basic", "color": "Red (10200)", "rgb": "#C12E1F"}
MATTE = {"short_code": "SM1", "brand": "SUNLU", "material": "PETG", "material_type": "High Speed Matte", "color": "Grey", "rgb": "#63666A"}
check("name of a Bambu spool", m.label_name(BAMBU), "Bambu Lab PLA Basic Red")
check("name of a SUNLU spool", m.label_name(MATTE), "SUNLU PETG High Speed Matte Grey")
check("name of a catalog filament", m.label_name({"brand_name": "SUNLU", "material": "PLA", "material_type": None, "color": "Black"}), "SUNLU PLA Black")
check("name from 3DFP's preset", m.label_name({}, "Bambu Lab PLA Red (10200) (3DFP BB1) @H2C"), "Bambu Lab PLA Red")
check("name is a file name", m.label_name(dict(MATTE, color="A/B @x")), "SUNLU PETG High Speed Matte A_B x")
check("bundle prefix hidden", m.bare_preset("_local/3dfp_x/SUNLU PETG Grey"), "SUNLU PETG Grey")
check("other names untouched", m.bare_preset("Bambu PLA/PETG @BBL H2C"), "Bambu PLA/PETG @BBL H2C")
check("bundle per printer", m.bundle_id("Bambu Lab H2C 0.4 nozzle"), "3dfp_bambu_lab_h2c_0_4_nozzle")
GEN = "Generic PLA @BBL H2C 0.4 nozzle"
check("builds on the brand's own preset", m.pick_parent(GEN, BAMBU, "PLA", cat), "Bambu PLA Basic @BBL H2C")
check("another type of the brand isn't used", m.pick_parent(GEN, dict(BAMBU, material_type="Basic+"), "PLA", cat), "Generic PLA @BBL H2C")
check("else on 3DFP's base", m.pick_parent("Generic PETG @BBL H2C 0.4 nozzle", MATTE, "PETG", cat), "Generic PETG @BBL H2C")
check("not on the all-printers library", m.pick_parent("Generic PETG @BBL H2C", dict(MATTE, material_type=""), "PETG",
      dict(cat, **{"SUNLU PETG @System": {"type": "PETG", "system": True}})), "Generic PETG @BBL H2C")
check("closest preset of the brand", m.pick_named("Generic PETG @BBL H2C", MATTE, "PETG",
      dict(cat, **{"SUNLU PETG @System": {"type": "PETG", "system": True}})), "SUNLU PETG @System")
check("closest preset: no such brand", m.pick_named("Generic PETG @BBL H2C 0.4 nozzle", MATTE, "PETG", cat), "Generic PETG @BBL H2C")
raw = {"type": "filament", "name": "x (3DFP SM1) @H2C", "inherits": GEN, "version": "1.8.0.0", "nozzle_temperature": ["250"],
       "filament_notes": ["n1"], "default_filament_colour": ["#63666A"]}
bp = m.bundle_preset(raw, "SUNLU PETG Grey", "Generic PETG @BBL H2C", "My H2C")
check("bundle preset", [bp.get(k) for k in ("name", "inherits", "from", "type", "filament_settings_id", "compatible_printers", "filament_is_support")],
      ["SUNLU PETG Grey", "Generic PETG @BBL H2C", "User", None, ["SUNLU PETG Grey"], ["My H2C"], None])
check("support filament marked", m.bundle_preset(raw, "S", "G", "P", support=True)["filament_is_support"], ["1"])
check("no colour, or a second block shows", "default_filament_colour" in m.bundle_preset(raw, "S", "G", "P"), False)
check("1.3.1's colour doesn't make it another preset", m.name_presets([("N", "C2", bp)], {"N": dict(bp, default_filament_colour=["#63666A"])}, {"N"})[0], ["N"])
check("Bambu is kept from becoming the logo", m.bundle_name("Bambu Lab PLA Basic Red"), "\u200bBambu Lab PLA Basic Red")
check("other brands as they are", m.bundle_name("SUNLU PETG Grey"), "SUNLU PETG Grey")
check("the invisible character isn't shown", m.bare_preset("_local/3dfp_x/\u200bBambu Lab PLA Basic Red"), "Bambu Lab PLA Basic Red")
check("and stays in the file name", m.preset_file_name(m.bundle_name("Bambu Lab PLA")), "\u200bBambu Lab PLA.json")
check("user folder from a user preset", m.preset_user_dir(os.path.join("d", "user", "id1", "filament", "x.json")), os.path.join("d", "user", "id1"))
check("user folder from a bundle preset", m.preset_user_dir(os.path.join("d", "user", "id1", "_local", "b1", "filament", "x.json")), os.path.join("d", "user", "id1"))
check("no user folder from a system preset", m.preset_user_dir(os.path.join("d", "system", "BBL", "filament", "x.json")), None)
check("old logo names", m.logo_names(["Bambu A", "\u200bBambu A", "Bambu B", "Bambu C", "\u200bBambu C", "SUNLU D"], {"Bambu C"}), ["Bambu A"])
check("auto-link by name still works", m.own_preset({"preset": m.bare_preset(m.bundle_name("Bambu Lab PLA Basic Red"))}, BAMBU), 1)
A, A2, B = dict(bp), dict(bp, filament_notes=["n2"]), dict(bp, nozzle_temperature=["240"])
check("spools of one filament share a preset", m.name_presets([("N", "C1", A), ("N", "C2", A2)], {}, set())[0], ["N", "N"])
check("unless calibrated differently", m.name_presets([("N", "C1", A), ("N", "C2", B)], {}, set())[0], ["N", "N (C2)"])
check("a preset in another slot isn't changed", m.name_presets([("N", "C2", B)], {"N": A}, {"N"})[0], ["N (C2)"])
check("an unused one is updated", m.name_presets([("N", "C2", B)], {"N": A}, set())[0], ["N"])
with tempfile.TemporaryDirectory() as td:
    m.write_bundle(td, "b1", {"N": A})
    meta = json.load(open(os.path.join(td, "_local", "b1", "bundle_metadata.json"), encoding="utf-8"))
    check("bundle metadata", (meta["id"], meta["filament_presets"]), ("b1", ["N"]))
    undo = m.write_bundle(td, "b1", {"N": B, "O": A})
    check("bundle updated", sorted((n, d["nozzle_temperature"][0]) for n, d in m.read_bundle(td, "b1").items()), [("N", "240"), ("O", "250")])
    undo()
    check("bundle put back", [(n, d["nozzle_temperature"][0]) for n, d in m.read_bundle(td, "b1").items()], [("N", "250")])
    undo = m.write_bundle(td, "b1", {"O": A}, remove=["N"])
    check("preset removed", (m.bundle_names(td, "b1"), json.load(open(os.path.join(td, "_local", "b1", "bundle_metadata.json"),
          encoding="utf-8"))["filament_presets"]), (["O"], ["O"]))
    undo()
    check("removal undone", m.bundle_names(td, "b1"), ["N"])
check("first hex of multicolour", m.first_hex("#88bfff,#DA63C4"), "#88BFFF")
check("first hex none", m.first_hex(None), None)

# --- G-code stats and the deduction plan
with tempfile.TemporaryDirectory() as d:
    g = os.path.join(d, "plate_1.gcode")
    with open(g, "w") as f:
        f.write("; total filament used [g] = 16.40\n" + "G1 X1\n" * 50000 +
                "; filament used [mm] = 4000.10, 1500.00\n; filament used [g] = 12.30, 4.10\n")
    check("grams per filament", m.gcode_grams(g), [12.3, 4.1])
check("plan", m.deduct_plan([12.3, 4.1, 0.0], {"1": "ABC123", "3": "XYZ"}), {"ABC123": 12.3})
check("plan sums one spool", m.deduct_plan([1.0, 2.5], {"1": "A", "2": "A"}), {"A": 3.5})

# --- auto-link: used slots -> the spools 3DFP places in this printer's AMS (shaped like /my/spools, values made up)
def sp(code, mat, mtype, rgb, loc, grams=500):
    return {"short_code": code, "material": mat, "material_type": mtype, "rgb": rgb, "location": loc, "remaining_grams": grams}


spools = [sp("Y1", "PETG", "Basic", "#FCE300", "Printer: H2C, AMS: A-1"),
          sp("K2", "PETG", "Basic", "#000000", "Printer: H2C, AMS: A-2"),
          sp("K3", "PETG", "Basic", "#000000", "Printer: H2C, AMS: A-3"),
          sp("G4", "PETG", "High Speed Matte", "#63666A", "Printer: H2C, AMS: A-4"),
          sp("B5", "PLA", "Silk+", "#008BDA", "Printer: H2C, AMS: B-4"),
          sp("A6", "ASA", "Basic", "#000000", "Printer: H2C, AMS: HT-A-1"),
          sp("E7", "PLA", "Basic", "#FFFFFF", "Printer: H2C, External Spool 1", 0),
          sp("P8", "PLA", "Basic", "#000000", "Printer: P2S, AMS: A-1"),
          sp("S9", "PLA", "Basic", "#000000", "Shelf")]
check("position AMS", m.spool_position("Printer: H2C, AMS: B-4"), ("H2C", "B-4", (0, "B", 4)))
check("position HT", m.spool_position("Printer: H2C, AMS: HT-A-1"), ("H2C", "HT-A-1", (1, "A", 1)))
check("position external", m.spool_position("Printer: H2C, External Spool 2")[2], (2, "", 2))
check("position shelf", m.spool_position("Shelf: Closet Shelf 3"), None)
check("printer from preset name", m.printer_spools(spools, "Bambu Lab H2C 0.4 nozzle")[0], "H2C")
check("printer P2S", [t[2]["short_code"] for t in m.printer_spools(spools, "Bambu Lab P2S 0.4 nozzle")[1]], ["P8"])
check("printer unknown", m.printer_spools(spools, "Voron 2.4"), ("", []))
check("type same", m.type_score("PLA", spools[4]), 2)
check("type with variant", m.type_score("PLA-CF", sp("x", "PLA", "CF", "", "")), 2)
check("type base only", m.type_score("PLA-CF", spools[4]), 1)
check("type different", m.type_score("ABS", spools[4]), 0)
check("colour same", round(m.colour_distance("#000000", "#000000FF")), 0)
check("colour unknown is far", m.colour_distance("", "#000000") > 700, True)

H2C = "Bambu Lab H2C 0.4 nozzle"
slots = [{"preset": "Bambu PETG Basic @BBL H2C", "color": "#000000", "type": "PETG"},
         {"preset": "Bambu PETG Basic @BBL H2C", "color": "#FCE300", "type": "PETG"},
         {"preset": "Bambu PLA Silk+ @BBL H2C", "color": "#0A8CDC", "type": "PLA"},
         {"preset": "Bambu PETG Basic @BBL H2C", "color": "#000000", "type": "PETG"},
         {"preset": "Generic ABS @BBL H2C", "color": "#FF0000", "type": "ABS"}]
links, unmatched = m.link_slots(slots, [10.0, 2.5, 1.2, 3.0, 0.0], spools, H2C)
check("auto exact colour", (links["1"]["code"], links["1"]["where"]), ("K2", "H2C A-2"))
check("auto tie lists the other spool", links["1"]["alts"], ["A-3"])
check("auto yellow", links["2"]["code"], "Y1")
check("auto nearest colour", links["3"]["code"], "B5")
check("second black slot gets the other black spool", links["4"]["code"], "K3")
check("unused slot not linked", "5" in links, False)
check("all used slots linked", unmatched, [])
check("plan", m.links_plan([10.0, 2.5, 1.2, 3.0], links), {"K2": 10.0, "Y1": 2.5, "B5": 1.2, "K3": 3.0})
links, unmatched = m.link_slots(slots, [1.0, 0, 0, 0, 4.0], spools, H2C, manual={"1": "MANUAL"})
check("manual link wins", (links["1"]["code"], links["1"]["source"]), ("MANUAL", "manual"))
check("no ABS in the AMS", [u["slot"] for u in unmatched], ["5"])
check("empty spool skipped", m.link_slots([{"type": "PLA", "color": "#FFFFFF"}], [1.0], [spools[6]], H2C)[0], {})
check("printer not in 3DFP", m.link_slots(slots, [1.0], spools, "Voron 2.4")[1][0]["slot"], "1")
# support filament is type PLA too: it only matches support spools, and plain PLA never gets a support spool
sup_spools = [sp("BK", "PLA", "Basic", "#000000", "Printer: H2C, AMS: B-3"),
              {"short_code": "SU", "material": "PLA", "material_type": "Support", "color": "Support for PLA/PETG Nature (65102)",
               "rgb": "#FBF5E4", "location": "Printer: H2C, AMS: C-1", "remaining_grams": 700}]
sup_slot = {"preset": "Bambu Support For PLA/PETG @BBL H2C", "color": "#000000", "type": "PLA"}
check("support slot by preset name", m.slot_is_support(sup_slot), True)
check("support from OrcaSlicer's flag wins", m.slot_is_support(dict(sup_slot, support=False)), False)
check("support spool", (m.spool_is_support(sup_spools[1]), m.spool_is_support(sup_spools[0])), (True, False))
links, unmatched = m.link_slots([{"preset": "Bambu PLA Basic @BBL H2C", "color": "#000000", "type": "PLA"}, sup_slot],
                                [1.0, 1.0], sup_spools, H2C)
check("support slot gets the support spool, not the black PLA",
      (links["1"]["code"], links["2"]["code"], links["2"]["where"]), ("BK", "SU", "H2C C-1"))
check("plain PLA slot never gets the support spool",
      m.link_slots([{"preset": "Bambu PLA Basic @BBL H2C", "color": "#FBF5E4", "type": "PLA"}], [1.0], sup_spools[1:], H2C)[1][0]["why"],
      "no PLA spool in H2C's AMS on 3DFP")
check("no support spool: says so", m.link_slots([sup_slot], [1.0], sup_spools[:1], H2C)[1][0]["why"],
      "no PLA support spool in H2C's AMS on 3DFP")
check("slot position for support", m.slot_positions([sup_slot], sup_spools, H2C, "H2C")["1"]["name"], "AMS: C-1")
check("support linked to a plain PLA spool is flagged", [c["text"] for c in m.slice_checks(
    [1.0], [sup_slot], {"1": {"code": "BK", "source": "manual"}}, sup_spools, H2C, "H2C", 0) if c["kind"] == "type"],
      ["Slot 1 (AMS: B-3) is support filament, spool BK is PLA Basic"])
# two black PETG spools in one AMS: the preset name's brand and finish pick the spool (the P2S print of 12 Dec 2026)
P2S = "Bambu Lab P2S 0.4 nozzle"
p2s = [dict(sp("HM", "PETG", "High Speed Matte", "#000000", "Printer: P2S, AMS: A-1"), brand="SUNLU"),
       dict(sp("SG", "PLA", "Silk+", "#F4A925", "Printer: P2S, AMS: A-2"), brand="Bambu Lab"),
       dict(sp("BB", "PETG", "Basic", "#000000", "Printer: P2S, AMS: A-3", 900), brand="Bambu Lab"),
       dict(sp("SM", "PLA", "Matte", "#000000", "Printer: P2S, AMS: A-4"), brand="SUNLU")]
p2s_slots = [{"preset": "Bambu PETG Matte @BBL P2S 0.4 nozzle", "color": "#161616", "type": "PETG"},
             {"preset": "Bambu PLA Silk+ @BBL P2S", "color": "#F4A925", "type": "PLA"},
             {"preset": "Bambu PETG Basic @BBL P2S 0.4 nozzle", "color": "#000000", "type": "PETG"},
             {"preset": "SUNLU PLA Matte @System", "color": "#161616", "type": "PLA"}]
check("name score", (m.name_score(p2s_slots[2], p2s[2]), m.name_score(p2s_slots[2], p2s[0]), m.name_score(p2s_slots[0], p2s[0])),
      (2, 0, 1))
links, unmatched = m.link_slots(p2s_slots, [0, 0, 212.77, 0], p2s, P2S)
check("PETG Basic preset gets the Bambu PETG Basic spool, not AMS order", (links["3"]["code"], links["3"]["where"], links["3"]["alts"]),
      ("BB", "P2S A-3", []))
links, unmatched = m.link_slots(p2s_slots, [5.0, 1.0, 212.77, 3.0], p2s, P2S)
check("each black slot gets its own spool", {k: v["code"] for k, v in links.items()}, {"1": "HM", "2": "SG", "3": "BB", "4": "SM"})
check("slot positions follow", {k: v["name"] for k, v in m.slot_positions(p2s_slots, p2s, P2S, "P2S").items()},
      {"1": "AMS: A-1", "2": "AMS: A-2", "3": "AMS: A-3", "4": "AMS: A-4"})
check("colour still beats the name",
      m.link_slots([{"preset": "Bambu PETG Basic @BBL P2S", "color": "#FCE300", "type": "PETG"}], [1.0],
                   [dict(sp("BK", "PETG", "Basic", "#000000", "Printer: P2S, AMS: A-1"), brand="Bambu Lab"),
                    dict(sp("YL", "PETG", "Basic", "#F4F76E", "Printer: P2S, AMS: A-2"), brand="SUNLU")], P2S)[0]["1"]["code"], "YL")
# a hand link to a spool 3DFP has on a shelf (swapped out) gives way to the matching AMS spool
links, unmatched = m.link_slots(slots, [0, 7.0], spools, H2C, manual={"2": "S9"})
check("stale hand link replaced by the AMS spool", (links["2"]["code"], links["2"]["source"], links["2"].get("replaced")),
      ("Y1", "auto", "S9"))
links, unmatched = m.link_slots(slots, [0, 0, 0, 0, 4.0], spools, H2C, manual={"5": "S9"})
check("stale hand link kept when no AMS spool fits", (links["5"]["code"], links["5"]["source"], unmatched), ("S9", "manual", []))
check("hand link in the printer still wins", m.link_slots(slots, [0, 7.0], spools, H2C, manual={"2": "K2"})[0]["2"]["code"], "K2")
check("hand link to a spool on another printer replaced",
      m.link_slots(slots, [0, 0, 1.0], spools, H2C, manual={"3": "P8"})[0]["3"].get("replaced"), "P8")
check("hand link without a spool list kept", m.link_slots(slots, [0, 7.0], [], H2C, manual={"2": "S9"})[0]["2"]["code"], "S9")
ck = m.slice_checks([0, 7.0], slots, m.link_slots(slots, [0, 7.0], spools, H2C, manual={"2": "S9"})[0], spools, H2C, "H2C", 0)
check("replaced link is reported", [c["kind"] for c in ck], ["relinked"])

# --- slice checks: short spool, type / colour mismatch, stale manual link
low = [sp("K2", "PETG", "Basic", "#000000", "Printer: H2C, AMS: A-2", 12),
       sp("Y1", "PETG", "Basic", "#FCE300", "Printer: H2C, AMS: A-1"),
       sp("S9", "PLA", "Basic", "#FFFFFF", "Shelf: Closet Shelf 3"),
       sp("M1", "PLA", "Silk", "#FF0000,#0000FF", "Printer: H2C, AMS: B-1")]
links = {"1": {"code": "K2", "source": "auto", "where": "H2C A-2", "alts": []},
         "2": {"code": "S9", "source": "manual", "where": "", "alts": []},
         "3": {"code": "M1", "source": "manual", "where": "", "alts": []},
         "4": {"code": "GONE", "source": "manual", "where": "", "alts": []}}
cslots = [{"type": "PETG", "color": "#000000"}, {"type": "PETG", "color": "#000000"},
          {"type": "PLA", "color": "#00FF00"}, {"type": "PLA", "color": "#000000"}]
ck = m.slice_checks([10.0, 5.0, 1.0, 1.0], cslots, links, low, H2C, "H2C", margin=10)
kinds = sorted((c["slot"], c["kind"]) for c in ck)
check("checks found", kinds, [("1", "low"), ("2", "colour"), ("2", "stale"), ("2", "type"), ("4", "missing")])
check("low names grams", [c["text"] for c in ck if c["kind"] == "low"], ["Slot 1 (AMS: A-2) needs 10 g, spool K2 has 12 g"])
check("multicolour spool: no colour warning", ("3", "colour") in kinds, False)
check("manual link inside this printer isn't stale", ("3", "stale") in kinds, False)
check("enough filament: no warning", m.slice_checks([1.0], cslots, {"1": links["1"]}, low, H2C, "H2C", 0), [])
two = {"1": {"code": "Y1", "source": "auto"}, "2": {"code": "Y1", "source": "auto"}}
check("one spool used by two slots is summed", [c["text"] for c in m.slice_checks(
    [300.0, 250.0], [{"type": "PETG", "color": "#FCE300"}] * 2, two, low, H2C, "H2C", 10)], ["Slot 1 (AMS: A-1) needs 550 g, spool Y1 has 500 g"])
check("printer not tracked: no stale warning", [c["kind"] for c in m.slice_checks(
    [1.0], [{"type": "PLA", "color": "#FFFFFF"}], {"1": links["2"]}, low, "Voron 2.4", "ANY", 0)], [])
check("stale warning has no position", [c["text"] for c in ck if c["kind"] == "stale"][0].startswith("Slot 2 is linked"), True)

# --- slot names: where each slot's spool is, named as in 3DFP
check("location name AMS", m.location_name("Printer: H2C, AMS: A-1"), "AMS: A-1")
check("location name HT", m.location_name("Printer: H2C, AMS: HT-A-1"), "AMS: HT-A-1")
check("location name external", m.location_name("Printer: P2S, External Spool"), "External Spool")
check("location name shelf", m.location_name("Shelf: Closet Shelf 3"), "")
ps = m.slot_positions(slots, spools, H2C, "H2C", {"5": "S9"})
check("positions from auto-link", {k: v["name"] for k, v in ps.items() if not v.get("away")},
      {"1": "AMS: A-2", "2": "AMS: A-1", "3": "AMS: B-4", "4": "AMS: A-3"})
check("tie shows the other position", ps["1"]["alts"], ["AMS: A-3"])
check("manual link on a shelf shows where the spool is", (ps["5"]["name"], ps["5"]["away"]), ("Shelf", True))
check("manual link to an unknown spool", m.slot_positions(slots[:1], spools, H2C, "H2C", {"1": "GONE"})["1"]["name"],
      "not in your 3DFP spools")
check("manual link in the printer", m.slot_positions(slots[:1], spools, H2C, "H2C", {"1": "A6"})["1"]["name"], "AMS: HT-A-1")
check("auto-link off: only manual links", list(m.slot_positions(slots, spools, H2C, "H2C", {"2": "G4"}, auto=False)), ["2"])
check("printer not in 3DFP: no positions", m.slot_positions(slots, spools, "Voron 2.4"), {})

# --- Fill slots from 3DFP: each of this printer's spools onto the slot it belongs in
new = [{"preset": "Generic PLA", "color": "#26A69A", "type": "PLA"}] * 4   # a new project: nothing matches, so AMS order
pr, plan, left, gaps, gone = m.ams_load_plan(spools, H2C, "H2C", new)
check("load printer", pr, "H2C")
check("load order", [(i, label, s["short_code"]) for i, label, s in plan],
      [(1, "A-1", "Y1"), (2, "A-2", "K2"), (3, "A-3", "K3"), (4, "A-4", "G4")])
check("load leftovers", [label for label, _ in left], ["B-4", "HT-A-1", "External Spool 1"])
check("load fewer spools than slots", len(m.ams_load_plan(spools, "Bambu Lab P2S 0.4 nozzle", "P2S", new)[1]), 1)
check("load unknown printer", m.ams_load_plan(spools, "Voron", "ANY", new)[0], "")
# 2026-12-24: C-3 and C-4 were loaded later, so OrcaSlicer has them after the AMS HTs, and 3DFP had no spool for C-3
ams14 = [("A-1", "SUNLU", "PETG", "High Speed Matte", "#898989"), ("A-2", "Bambu Lab", "PETG", "Basic", "#FCE300"),
         ("A-3", "SUNLU", "PETG", "Basic", "#C12E1F"), ("A-4", "SUNLU", "PETG", "Basic", "#000000"),
         ("B-1", "Bambu Lab", "PLA", "Basic", "#C12E1F"), ("B-2", "SUNLU", "PLA", "Meta", "#7C4B00"),
         ("B-3", "Bambu Lab", "PLA", "Basic", "#FEC600"), ("B-4", "Bambu Lab", "PLA", "Basic", "#FFFFFF"),
         ("C-1", "SUNLU", "PLA", "Basic", "#FF6A13"), ("C-2", "Bambu Lab", "PLA", "Basic", "#000000"),
         ("HT-A-1", "SUNLU", "PETG", "High Speed Matte", "#FFFFF9"), ("HT-B-1", "SUNLU", "ASA", "Basic", "#161616"),
         ("C-3", "SUNLU", "PLA", "Matte", "#000000"), ("C-4", "Bambu Lab", "PETG", "Basic", "#000000")]
sp14 = [{"short_code": p, "brand": br, "material": ma, "material_type": ty, "color": "c", "rgb": c, "remaining_grams": 500,
         "location": "Printer: H2C, AMS: " + p} for p, br, ma, ty, c in ams14]
no_c3 = [x for x in sp14 if x["short_code"] != "C-3"]
def synced(rows):  # the slots as OrcaSlicer's own AMS sync makes them
    return [{"preset": "%s %s%s @BBL H2C" % (br.split()[0] if br != "SUNLU" else "Generic", ma, " " + ty if br != "SUNLU" else ""),
             "color": c, "type": ma, "support": False} for p, br, ma, ty, c in rows]
def filled(sps, sls):
    got = m.ams_load_plan(sps, H2C, "H2C", sls)
    return {i: s["short_code"] for i, _l, s in got[1]}, [l for l, _ in got[2]], got[3]
want14 = {i: r[0] for i, r in enumerate(ams14, 1)}
check("slots out of AMS order", filled(sp14, synced(ams14)), (want14, [], []))
check("a spool missing in 3DFP doesn't shift the others", filled(no_c3, synced(ams14)),
      ({i: c for i, c in want14.items() if c != "C-3"}, [], ["AMS: C-3"]))
in_order = sorted(ams14, key=lambda r: m.spool_position("Printer: H2C, AMS: " + r[0])[2])
check("the same in AMS order", filled(no_c3, synced(in_order))[0],
      {i: r[0] for i, r in enumerate(in_order, 1) if r[0] != "C-3"})
swapped = [dict(x, rgb="#00AE42", material_type="Matte") if x["short_code"] == "C-4" else x for x in no_c3]
check("a changed spool goes to the slot that keeps the AMS order", filled(swapped, synced(in_order))[0],
      {i: r[0] for i, r in enumerate(in_order, 1) if r[0] != "C-3"})
again = [dict(sl, preset=m.label_name(x)) for sl, x in zip(synced(ams14), sp14)]
check("filling again changes nothing", filled(sp14, again)[0], want14)
check("too few slots: the rest is left over", filled(sp14, synced(ams14)[:12])[1:], (["C-3", "C-4"], []))

# --- empty positions, as 3DFP AMS Sync hears them from the printer
def marker(printer="H2C", seen=1000, **states):   # C_4="empty" -> AMS: C-4
    base = {p: "loaded" for p, *_ in ams14} if printer == "H2C" else {}
    base.update({k.replace("_", "-"): v for k, v in states.items()})
    at = {("" if "External" in p else "AMS: ") + p: {"state": v, "code": p if v == "loaded" else None, "type": "", "color": ""}
          for p, v in base.items()}
    return {"service": "3DFP AMS Sync", "printers": {printer: {"seen": seen, "slots": at}}}
def live(**kw):
    return m.live_ams(marker(**kw), H2C, "H2C", 1100)
check("live: this printer", live()["printer"], "H2C")
check("live: another printer", m.live_ams(marker(), P2S, "P2S", 1100), None)
check("live: out of date", m.live_ams(marker(seen=100), H2C, "H2C", 1100), None)
check("live: no service, or an older one", [m.live_ams(x, H2C, "H2C", 1100) for x in (None, {"service": "3DFP AMS Sync"})], [None, None])
def gone_of(sps, sls, lv):
    got = m.ams_load_plan(sps, H2C, "H2C", sls, lv)
    return {i: s["short_code"] for i, _l, s in got[1]}, got[3], got[4]
no_c4 = [dict(x, location="Shelf: To Review") if x["short_code"] == "C-4" else x for x in sp14]
ext = {"External Spool 1": "empty", "External Spool 2": "empty"}
want13 = {i: c for i, c in want14.items() if c != "C-4"}
check("an empty position", gone_of(no_c4, again, live(C_4="empty", **ext)), (want13, [], [(14, "AMS: C-4", "empty")]))
check("empty in the printer, 3DFP still has the spool there", gone_of(sp14, again, live(C_4="empty", **ext)),
      (want13, [], [(14, "AMS: C-4", "empty")]))
check("without the service no slot is called empty", gone_of(no_c4, again, None), (want13, ["AMS: C-4"], []))
now_empty = again[:13] + [dict(again[13], preset="Empty", type="PLA")]
check("filling again: still empty", gone_of(no_c4, now_empty, live(C_4="empty", **ext)), (want13, [], [(14, "AMS: C-4", "empty")]))
check("a spool in it again", gone_of(sp14, now_empty, live(**ext)), (want14, [], []))
other_black = [dict(x, brand="eSun", material_type="Basic") if x["short_code"] == "C-2" else x for x in no_c4]
check("a new black PLA in C-2 doesn't take the empty slot", gone_of(other_black, now_empty, live(C_4="empty"))[0], want13)
check("a gap in the middle", gone_of(no_c3, synced(in_order), live(C_3="empty"))[2], [(11, "AMS: C-3", "empty")])
check("a spool nobody identified", gone_of(no_c3, synced(ams14), live(C_3="unknown"))[1:], (["AMS: C-3"], [(13, "AMS: C-3", "unknown")]))
typed = live(C_3="unknown"); typed["slots"]["AMS: C-3"]["type"] = "PLA"
check("not identified, but its type is set: the slot stays", gone_of(no_c3, synced(ams14), typed)[1:], (["AMS: C-3"], []))
check("being read: the slot stays", gone_of(no_c3, synced(ams14), live(C_3="reading"))[1:], (["AMS: C-3"], []))
# OrcaSlicer's AMS sync in Mapping mode: the blue spool was added as slot 6 and its old slot 3 stayed black
p2s = [("A-1", "PETG", "#161616"), ("A-2", "PLA", "#F4A925"), ("A-3", "PETG", "#456DF1"), ("A-4", "PLA", "#161616")]
p2s_sp = [{"short_code": "P%d" % n, "brand": "SUNLU", "material": t, "material_type": "Matte", "rgb": c, "location": "Printer: P2S, AMS: " + p}
          for n, (p, t, c) in enumerate(p2s, 1)]
p2s_sl = [{"preset": "x", "type": t, "color": c} for t, c in (("PETG", "#161616"), ("PLA", "#F4A925"), ("PETG", "#161616"), ("PLA", "#161616"),
                                                              ("PETG", "#456DF1"))]
p2s_lv = lambda **o: {"printer": "P2S", "slots": dict({"AMS: " + p: {"state": "loaded"} for p, _t, _c in p2s}, **o)}
def p2s_plan(lv, sps=p2s_sp):
    _p, plan, _left, gaps, gone = m.ams_load_plan(sps, "Bambu Lab P2S 0.4 nozzle", "P2S", p2s_sl, lv)
    return {n: sp["short_code"] for n, _l, sp in plan}, gaps, gone
at4 = {1: "P1", 2: "P2", 4: "P4", 5: "P3"}
check("a slot too many is empty", p2s_plan(p2s_lv()), (at4, [], [(3, "", "empty")]))
check("a slot too many, with a position nobody identified: left alone",
      (3, "", "empty") in p2s_plan(p2s_lv(**{"External Spool": {"state": "unknown", "type": "TPU"}}))[2], False)
check("a slot too many without the service: left alone", p2s_plan(None)[2], [])
check("everything unloaded", [x[2] for x in gone_of([], again, live(**{p.replace("-", "_"): "empty" for p, *_ in ams14}))[2]], ["empty"] * 14)
p2 = [{"preset": n, "color": c, "type": t, "support": False} for n, c, t in (
    ("SUNLU PETG High Speed Matte Black", "#161616", "PETG"), ("Bambu Lab PLA Silk+ Gold", "#F4A925", "PLA"),
    ("Bambu PETG Matte", "#000000", "PETG"), ("SUNLU PLA Matte Black", "#161616", "PLA"), ("SUNLU TPU 95A Black", "#000000", "TPU"))]
p2s4 = [dict(short_code=c, brand=b, material=ma, material_type=ty, color=co, rgb=h, remaining_grams=9, location="Printer: P2S, " + w)
        for c, b, ma, ty, co, h, w in (("k1", "SUNLU", "PETG", "High Speed Matte", "Black", "#161616", "AMS: A-1"),
        ("k2", "Bambu Lab", "PLA", "Silk+", "Gold", "#F4A925", "AMS: A-2"), ("k4", "SUNLU", "PLA", "Matte", "Black", "#161616", "AMS: A-4"),
        ("k5", "SUNLU", "TPU", "95A", "Black", "#000000", "External Spool"))]
lp = m.live_ams(marker("P2S", A_1="loaded", A_2="loaded", A_3="empty", A_4="loaded", HT_A_1="empty", **{"External Spool": "loaded"}), P2S, "P2S", 1100)
got = m.ams_load_plan(p2s4, P2S, "P2S", p2, lp)
check("P2S 2026-12-25: A-3 empty, and an empty HT unit OrcaSlicer has no slot for", ([i for i, *_ in got[1]], got[4]), ([1, 2, 4, 5], [(3, "AMS: A-3", "empty")]))
sp_ = m.slot_positions(p2, p2s4, P2S, "P2S", {}, True, lp)
check("panel: the slot is Empty", {k: v.get("empty") for k, v in sp_.items()}, {"1": None, "2": None, "3": "Empty", "4": None, "5": None})
check("panel: its position", sp_["3"]["name"], "AMS: A-3")
back = m.slot_positions(p2[:2] + [dict(p2[2], preset="Empty", type="PLA")] + p2[3:], p2s4 + [dict(p2s4[0], short_code="k3", location="Printer: P2S, AMS: A-3")],
                        P2S, "P2S", {}, True, dict(lp, slots=dict(lp["slots"], **{"AMS: A-3": {"state": "loaded", "code": "k3"}})))["3"]
check("panel: a spool in it again", (back["name"], back["code"], back["refill"]), ("AMS: A-3", "k3", True))
check("panel: recognised by the service before the list is reloaded", m.slot_positions(p2, p2s4[1:] + [dict(p2s4[0], location="Shelf: X", short_code="A-1")],
      P2S, "P2S", {}, True, lp)["1"]["name"], "AMS: A-1")
links_, un_ = m.link_slots(now_empty, [0.0] * 13 + [12.0], sp14, H2C, "H2C")
check("grams of an Empty slot go to no spool", (links_, [u["slot"] for u in un_]), ({}, ["14"]))
check("a slice that uses an Empty slot", [c["kind"] for c in m.slice_checks([0.0] * 13 + [12.0], now_empty, {}, sp14, H2C, "H2C")], ["empty"])
none = m.no_spool_preset("empty")
check("Empty has a preset", m.label_name(none["item"], none["preset"]["name"]), "Empty")
two_same = [dict(sp14[9], short_code=c, location="Printer: H2C, AMS: A-%d" % n) for n, c in enumerate(("T1", "T2"), 1)]
check("two of one filament: AMS order", filled(two_same, [synced(ams14)[9]] * 2)[0], {1: "T1", 2: "T2"})

# --- history: rebuilt from events.log, and undo puts the grams back on today's weight
logtext = ("2026-11-24 10:00:00 slice: 12.30 g on H2C\n"
           "2026-11-24 10:02:00 deduct (print start): K2 (PETG Basic Black, H2C A-2): −12.3 g, 487.7 g left; "
           "Y1: −2.5 g, 497.5 g left\n2026-11-24 11:00:00 deduct (button): nothing\n")
hist = m.history_from_log(logtext)
check("history from log", [(h["when"], h["source"], [(i["code"], i["grams"], i["after"]) for i in h["items"]]) for h in hist],
      [("2026-11-24 10:02:00", "print start", [("K2", 12.3, 487.7), ("Y1", 2.5, 497.5)])])
entry = {"items": [{"code": "K2", "grams": 12.3}, {"code": "E0", "grams": 30.0, "location": "Printer: H2C, AMS: A-4"},
                   {"code": "NOPE", "grams": 1.0}]}
items, probs = m.undo_items(entry, {"K2": {"remaining_grams": 480}, "E0": {"remaining_grams": 0, "location": "Empty"}})
check("undo adds to today's weight", items[0], {"short_code": "K2", "remaining_grams": 492})
check("undo of an emptied spool puts it back", items[1], {"short_code": "E0", "remaining_grams": 30, "location": "Printer: H2C, AMS: A-4"})
one = lambda loc, code=None: {"items": [{"code": "E0", "grams": 30.0, "location": loc, "location_code": code}]}
gone = {"remaining_grams": 0, "location": "Empty", "location_code": None}
check("undo to Shelf clears the location (Shelf isn't a name 3DFP takes)", m.undo_items(one("Shelf"), {"E0": gone}),
      ([{"short_code": "E0", "remaining_grams": 30, "location": None}], []))
check("undo uses the location code", m.undo_items(one("Shelf: A", "q43"), {"E0": gone})[0],
      [{"short_code": "E0", "remaining_grams": 30, "location_code": "q43"}])
check("undo when the slot holds another spool", m.undo_items(one("Printer: H2C, AMS: C-2"), {
    "E0": gone, "N1": {"remaining_grams": 930, "location": "Printer: H2C, AMS: C-2"}}),
      ([{"short_code": "E0", "remaining_grams": 30, "location": None}], ["E0: N1 is in AMS: C-2 now, so it's back on your Shelf"]))
check("undo to a shared shelf keeps it", m.undo_items(one("Shelf: A"), {
    "E0": gone, "N1": {"remaining_grams": 930, "location": "Shelf: A"}})[0][0]["location"], "Shelf: A")
check("undo skips spools nothing was taken from", m.undo_items({"items": [{"code": "E0", "grams": 0}]}, {"E0": gone}), ([], []))
check("undo names missing spools", probs, ["NOPE: no longer in your 3DFP spools"])

# --- embedded logo: a 64x64 PNG, and the panel HTML has the slot it goes into
import base64, struct
png = base64.b64decode(m.LOGO_PNG_B64)
check("logo is a PNG", png[:8], b"\x89PNG\r\n\x1a\n")
check("logo is 64x64", struct.unpack(">II", png[16:24]), (64, 64))
check("panel has logo slot", m.PANEL_HTML.count("__LOGO__"), 1)

# --- the panel's script is extracted so it can be syntax-checked: node --check <file>
js = re.search(r"<script>(.*)</script>", m.PANEL_HTML, re.S).group(1)
js_path = os.path.join(tempfile.gettempdir(), "threedfp_panel.js")
with open(js_path, "w", encoding="utf-8") as f:
    f.write(js)

# the slot picker must survive clicks and background refreshes (it used to fall back to slot 1)
check("clicking inside an open spool doesn't redraw it", "if(OPEN==='s'+el.dataset.code)return;" in js, True)
check("clicking inside an open filament doesn't redraw it", "if(OPEN==='f'+id)return;" in js, True)
bodies = {n: re.split(r"\n(?:function |\$\()", js.split("function %s()" % n, 1)[1])[0] for n in ("renderResults", "renderSpools")}
check("the lists are only replaced through paint()", [n for n, b in bodies.items() if "innerHTML=" in b or "paint(" not in b], [])
check("the chosen slot is restored after a redraw", "PICK[p.dataset.pick]" in js, True)

# --- load against a stub orca module
calls = {}
orca = types.ModuleType("orca")
orca.base = type("Base", (), {})
orca.script = types.SimpleNamespace(ScriptPluginCapabilityBase=type("ScriptBase", (), {"__init__": lambda self: None}))
orca.plugin = lambda cls: calls.setdefault("plugin", cls) or cls
orca.register_capability = lambda cls: calls.setdefault("caps", []).append(cls)
orca.request_permissions = lambda **kw: calls.setdefault("perms", kw)
store = os.path.realpath(tempfile.mkdtemp())
storage = os.path.join(store, "orca_plugins", "plugin_data", "k")
os.makedirs(storage)
orca.host = types.SimpleNamespace(plugin=types.SimpleNamespace(storage=lambda: storage))
mo = load("plugin_orca", orca)
calls["plugin"]().register_capabilities()
check("one capability", [c.__name__ for c in calls["caps"]], ["ThreeDFPPanel"])
check("network grant is host-wide", calls["perms"]["network_http"], ["https://3dfilamentprofiles.com"])
check("threads requested", calls["perms"]["threading"], True)
cap = mo.ThreeDFPPanel()
check("capability name", cap.get_name(), "3D Filament Profiles")
check("data_dir from storage path", mo.data_dir(), store)
cap.set_setting("printer", "P2S")
check("settings persist", cap.settings()["printer"], "P2S")
check("defaults kept", cap.settings()["save_preset"], True)
check("auto-link on by default", cap.settings()["auto_link"], True)
check("auto-deduct on by default", m.DEFAULTS["auto_deduct"], True)
check("AMS add-spools on by default", cap.settings()["ams_add_spools"], True)
check("AMS sync setting hidden without the service", cap.ams_sync(), False)
mo._write_json("ams_sync.json", {"service": "3DFP AMS Sync", "mode": "live"})
check("AMS sync setting shown when the service left its marker", cap.ams_sync(), True)
cap.set_setting("auto_deduct", False)  # the offer-to-deduct path below

# the panel opens on the first UI-thread event, also when OrcaSlicer starts with an empty project (no ProjectOpened)
opened = []
orca.host.ui = types.SimpleNamespace(create_dock_panel=lambda **kw: opened.append(kw) or types.SimpleNamespace(
    is_open=lambda: True, show=lambda: opened.append("show"), post=lambda o: None))
cap2 = mo.ThreeDFPPanel()
cap2.on_lifecycle_event(types.SimpleNamespace(name="PrintStateChanged"), None)
cap2.on_lifecycle_event(types.SimpleNamespace(name="ObjectAdded"), None)
check("panel opens on the first event", [o["title"] for o in opened if isinstance(o, dict)], ["3DFP"])
check("panel opened once", len(opened), 1)
cap3 = mo.ThreeDFPPanel()
orca.host.ui = types.SimpleNamespace(create_dock_panel=lambda **kw: (_ for _ in ()).throw(RuntimeError("UI not ready")))
cap3.on_lifecycle_event(types.SimpleNamespace(name="PrintStateChanged"), None)
check("UI not ready: tries again on the next event", cap3.auto_opened, False)

# the print-start path with a stub UI and API: auto-links, then offers to deduct
notes = []
orca.host.ui = types.SimpleNamespace(NotificationLevel=types.SimpleNamespace(RegularNotificationLevel=0, WarningNotificationLevel=1),
                                     push_notification=lambda lvl, text, **kw: notes.append((lvl, text)))
cap.set_setting("api_key", "3dfp_test")
cap.spools = spools
cap.job_spools = lambda: None  # no network
cap.last_slice = {"grams": [10.0, 2.5], "slots": slots[:2], "printer_name": H2C, "printer_code": "H2C", "deducted": False}
cap._print_started_job()
check("offer names the spools", notes and "10.0 g from K2" in notes[-1][1] and "2.5 g from Y1" in notes[-1][1], True)
check("plan kept for the click", cap.last_slice["plan"], {"K2": 10.0, "Y1": 2.5})
log = open(os.path.join(storage, "events.log"), encoding="utf-8").read()
check("events.log records the links", '"1": ["K2", "auto", "H2C A-2", "or A-3"]' in log, True)
cap.last_slice = {"grams": [4.0], "slots": [slots[4]], "printer_name": H2C, "printer_code": "H2C", "deducted": False}
notes.clear()
cap._print_started_job()
check("unmatched slot warns", notes and notes[0][0] == 1 and "slot 1" in notes[0][1], True)

# deduct -> history -> undo, Mark empty, quota, with a stub API
class StubApi:
    def __init__(self):
        self.sent, self.quota = [], {"limit": 1000, "remaining": 90}

    def deduct(self, used):
        self.sent.append(("deduct", dict(used)))
        return {"data": [{"short_code": c, "deducted_grams": g, "remaining_grams": 500 - g} for c, g in used.items()]}

    def update(self, items):
        self.sent.append(("update", list(items)))
        return {"data": [{"short_code": i["short_code"], "remaining_grams": i.get("remaining_grams")} for i in items]}


api = StubApi()
cap.client = api
cap.post = lambda obj: None
cap.result = lambda ok, title, lines=(), more=(): notes.append(("result", ok, title, list(lines), list(more)))
cap.spools = [dict(s) for s in spools]
cap.last_slice = {"grams": [10.0, 2.5], "slots": slots[:2], "printer_name": H2C, "printer_code": "H2C", "deducted": False,
                  "when": "sliced 10:00"}
cap.resolve_links(refresh=False)
cap.job_deduct(manual=True)
h = cap.history()
check("deduction recorded", [(e["kind"], e["printer"], [(i["code"], i["grams"], i["after"], i["location"]) for i in e["items"]])
                             for e in h if not e.get("imported")],
      [("deduct", "H2C", [("K2", 10.0, 490.0, "Printer: H2C, AMS: A-2"), ("Y1", 2.5, 497.5, "Printer: H2C, AMS: A-1")])])
check("last deduction can be undone", (cap.last_undoable() or {}).get("id"), h[-1]["id"])
check("low quota warns once", sum("API requests left" in n[1] for n in notes if n[0] == 1), 0)
cap.save_quota()
cap.save_quota()
check("low quota warns once", sum("API requests left" in str(n[1]) for n in notes), 1)
check("quota kept for Settings", mo._read_json("quota.json", {})["remaining"], 90)
cap.spools[1]["remaining_grams"] = 470  # used again since the deduction
cap.job_undo(h[-1]["id"])
check("undo sends today's weight plus the grams", api.sent[-1],
      ("update", [{"short_code": "K2", "remaining_grams": 480}, {"short_code": "Y1", "remaining_grams": 500}]))
h = cap.history()
check("undo recorded and the deduction marked", (h[-1]["kind"], h[-2].get("undone")), ("undo", True))
check("nothing left to undo", cap.last_undoable(), None)
check("slice can be deducted again", cap.last_slice["deducted"], False)
cap.job_undo(h[-2]["id"])
check("no double undo", notes[-1][1:3], (False, "That was already undone."))
cap.job_empty("G4")
check("mark empty sends 0 g", api.sent[-1], ("update", [{"short_code": "G4", "remaining_grams": 0}]))
check("mark empty can be undone", cap.history()[-1]["items"][0]["grams"], 500.0)

# a spool that was already empty isn't recorded, so an undo can't add grams that were never taken off
cap.last_slice = {"grams": [10.0, 2.5], "slots": slots[:2], "printer_name": H2C, "printer_code": "H2C", "deducted": False}
cap.resolve_links(refresh=False)
api.deduct = lambda used: {"data": [{"short_code": c, "deducted_grams": 0 if c == "K2" else g, "remaining_grams": 0}
                                    for c, g in used.items()]}
cap.job_deduct(manual=True)
check("0 g deducted isn't recorded", [i["code"] for i in cap.history()[-1]["items"]], ["Y1"])
# undo when 3DFP refuses the old place: the grams still go back
answers = [{"data": [{"short_code": "Y1", "error": {"code": "location_conflict", "message": "taken"}}]},
           {"data": [{"short_code": "Y1", "remaining_grams": 3, "location": "Shelf", "location_code": None}]}]
api.update = lambda items: (api.sent.append(("update", list(items))), answers.pop(0))[1]
cap.job_undo(cap.history()[-1]["id"])
check("undo retried without the place", (api.sent[-1][1][0]["location"], len(answers)), (None, 0))
check("undo succeeded and says where it went", (notes[-1][1], "on your Shelf" in " ".join(notes[-1][3])), (True, True))
check("undone entry marked", cap.history()[-2].get("undone"), True)
cap.spools = [dict(s) for s in spools]

# --- a spool replaced during a print: grams per layer, the record for 3DFP AMS Sync, and its answer in the history
GC = b"""; total layer number: 3
M83
T0
G1 X1 E-.8
G1 X1 E.8
; CHANGE_LAYER
M73 L1
G1 X1 Y1 E10
G1 X1 E-.5 F1800
; CHANGE_LAYER
M73 L2
T1000
G2 X1 Y1 I1 E10.5
M620 S1A H-1
T1 H-1
G1 X2 E5 ; E99
T255
; CHANGE_LAYER
M73 L3
G1 X1 E5
T0
G3 X1 E20
; filament used [g] = 40.00, 2.00, 0.00
"""
check("grams by layer", m.layer_grams(GC, [40.0, 2.0, 0.0]), {"1": [0.0, 9.5, 20.0, 40.0], "2": [0.0, 0.0, 1.0, 2.0]})
check("grams by layer from the comments", m.layer_grams(GC.replace(b"M73 L", b"; M73 L"), [40.0, 2.0])["1"], [0.0, 9.5, 20.0, 40.0])
check("absolute extrusion isn't split", m.layer_grams(b"M82\n" + GC, [40.0, 2.0]), {})
check("no layers, no split", m.layer_grams(b"T0\nG1 X1 E5\n", [5.0]), {})

cap.spools = [dict(s) for s in spools]
api.update = StubApi.update.__get__(api)
api.deduct = StubApi.deduct.__get__(api)
real_state = cap._state_safe
cap._state_safe = lambda: {"slots": slots[:2], "printer_name": H2C, "printer_code": "H2C"}
gc_path = os.path.join(store, "plate.gcode")
with open(gc_path, "wb") as f:
    f.write(GC)
cap._on_gcode(types.SimpleNamespace(msg=gc_path))
cap.resolve_links(refresh=False)
cap.job_deduct(manual=True)
job = mo._read_json("print_jobs.json", [])[-1]
check("print left for 3DFP AMS Sync", (job["id"] == cap.history()[-1]["id"], job["printer"], job["layers"],
                                       [(x["code"], x["took"], x["after"], x["used"]) for x in job["spools"]]),
      (True, "H2C", 3, [("K2", 40.0, 460.0, [0.0, 9.5, 20.0, 40.0]), ("Y1", 2.0, 498.0, [0.0, 0.0, 1.0, 2.0])]))
cap.job_undo(job["id"])
check("undone print is marked for 3DFP AMS Sync", mo._read_json("print_jobs.json", [])[-1].get("undone"), True)
swap = {"id": "swap-1", "kind": "swap", "source": "AMS Sync", "printer": "H2C", "note": "K2 was replaced at layer 2 of 3",
        "when": "2099-01-01 10:00:00", "items": [
            {"code": "K3", "name": "n", "grams": 25.0, "after": 475, "location": None, "location_code": None},
            {"code": "K2", "name": "n", "grams": -25.0, "after": 485, "location": None, "location_code": None}]}
mo._write_json("spool_swaps.json", [swap])
check("spool change shows in the history", cap.history()[-1]["id"], "swap-1")
check("spool change can be undone", (cap.last_undoable() or {}).get("id"), "swap-1")
now_g = {x["short_code"]: x["remaining_grams"] for x in cap.spools}
cap.job_undo("swap-1")
check("undo reverses the spool change", {i["short_code"]: i["remaining_grams"] - now_g[i["short_code"]] for i in api.sent[-1][1]},
      {"K3": 25, "K2": -25})
check("spool change kept once, and undone", [e.get("undone") for e in cap.history() if e.get("id") == "swap-1"], [True])
cap._state_safe = real_state
os.remove(os.path.join(storage, "ams_sync.json"))
n_jobs = len(mo._read_json("print_jobs.json", []))
cap._on_gcode(types.SimpleNamespace(msg=gc_path))
check("without AMS Sync the G-code isn't split", "layers_thread" in cap.last_slice, False)
mo._write_json("ams_sync.json", {"service": "3DFP AMS Sync", "mode": "live"})
cap.spools = [dict(s) for s in spools]

# 429: sixty requests a minute isn't the monthly quota
import email.message, io, urllib.error, urllib.request
def http_429(retry):
    h = email.message.Message()
    if retry:
        h["Retry-After"] = retry
    def opener(*a, **k):
        raise urllib.error.HTTPError("u", 429, "x", h, io.BytesIO(b'{"error":{"code":"rate_limited","message":"m"}}'))
    real, urllib.request.urlopen = urllib.request.urlopen, opener
    try:
        m.Client("k").spools()
    except m.ApiError as e:
        return e.friendly()
    finally:
        urllib.request.urlopen = real
check("429 per minute", http_429("20"), "Too many 3DFP requests in one minute. Try again in 20 seconds.")
check("429 monthly quota", http_429(None).startswith("Monthly 3DFP API quota used up"), True)

# Fill slots from 3DFP: every slot gets a preset with its spool's own name, loaded into OrcaSlicer once
class ProfileApi(StubApi):
    def spool_profile(self, code, printer="ANY", nozzle="0.4", pressure_advance=False):
        asked.append(code)
        s = next(x for x in cap.spools if x["short_code"] == code)
        if code == bad.get("code"):
            raise mo.ApiError(500, "server", "3DFP is down")
        base = "Generic %s @BBL H2C 0.4 nozzle" % s["material"]  # 3DFP bases every preset on a Generic one
        return {"inherits": base, "preset": {"type": "filament", "name": "%s (3DFP %s) @H2C" % (s["material"], code), "inherits": base,
                "version": "1.8.0.0", "filament_type": [s["material"]], "nozzle_temperature": ["230"], "filament_notes": [code]}}


class StubTx:
    def set(self, k, v):
        staged.append((k, v))

    def commit(self):
        return types.SimpleNamespace(keys=[])


bad, selected, staged, reloads, asked = {}, [], [], [], []
bundles = types.SimpleNamespace(reload_local=lambda bid: reloads.append(bid))
orca.host.preset = types.SimpleNamespace(bundles=bundles, filament=types.SimpleNamespace(
    begin_update=lambda slot, preset_name="": (selected.append((slot, preset_name)), StubTx())[1], update=lambda *a: None))
orca.host.preset_bundle = lambda: None
udir = tempfile.mkdtemp()
api = cap.client = ProfileApi()
cap.api = lambda: api
h2c = {"Generic %s @BBL H2C 0.4 nozzle" % x: {"type": x, "system": True} for x in ("PLA", "PETG")}
h2c["Bambu PETG Basic @BBL H2C 0.4 nozzle"] = {"type": "PETG", "system": True}
h2c["SUNLU PETG @System"] = {"type": "PETG", "system": True}
here = [("Y1", "Bambu Lab", "PETG", "Basic", "Yellow (30402)"), ("K2", "SUNLU", "PETG", "High Speed Matte", "Grey"),
        ("K3", "SUNLU", "PLA", "Meta", "Chocolate")]
cap.spools = [{"short_code": c, "brand": br, "material": ma, "material_type": ty, "color": co, "rgb": "#112233", "remaining_grams": 500,
               "location": "Printer: H2C, AMS: A-%d" % n} for n, (c, br, ma, ty, co) in enumerate(here, 1)]
fill_st = {"slots": [dict(s, id=s["preset"]) for s in slots[:3]], "printer_name": H2C, "printer_code": "H2C", "nozzle": "0.4", "catalog": h2c,
           "parents": h2c, "all_filaments": list(h2c), "user_dir": udir, "app_version": "2.5.4"}
cap.set_setting("save_preset", False)
cap.set_setting("slot_spools", {"1": "OLD", "4": "OLD4"})
cap.job_load_ams(fill_st)
pre = "_local/%s/" % mo.bundle_id(H2C)
check("fill: real names in AMS order", selected, [(1, pre + "\u200bBambu Lab PETG Basic Yellow"), (2, pre + "SUNLU PETG High Speed Matte Grey"),
                                                  (3, pre + "SUNLU PLA Meta Chocolate")])
check("fill: presets loaded once, nothing left as an unsaved edit", (len(reloads), staged), (1, []))
check("fill: built on the brand's preset, else 3DFP's base", sorted((mo.bare_preset(n), d["inherits"]) for n, d in mo.read_bundle(udir, mo.bundle_id(H2C)).items()),
      [("Bambu Lab PETG Basic Yellow", "Bambu PETG Basic @BBL H2C 0.4 nozzle"), ("SUNLU PETG High Speed Matte Grey", "Generic PETG @BBL H2C 0.4 nozzle"),
       ("SUNLU PLA Meta Chocolate", "Generic PLA @BBL H2C 0.4 nozzle")])
check("fill: clears manual links it replaced", cap.settings()["slot_spools"], {"4": "OLD4"})
check("fill: result has no invisible character", "\u200b" in " ".join(notes[-1][3]), False)
check("fill: result names the filaments", notes[-1][3][1], "Slot 2: AMS: A-2, SUNLU PETG High Speed Matte Grey (K2)")
# a spool's profile is fetched once; Use in slot, another nozzle, another filament or an old copy fetch it again
check("fill: first time fetches every profile", asked, ["Y1", "K2", "K3"])
def fetched(**st):
    asked.clear()
    cap.job_load_ams(dict(fill_st, **st))
    return list(asked)
check("fill: second time reuses them", (fetched(), "1 request: " in " ".join(notes[-1][4])), ([], True))
check("fill: another nozzle fetches its own", (fetched(nozzle="0.6"), fetched(nozzle="0.6"), fetched()), (["Y1", "K2", "K3"], [], []))
cap.spools[1]["filament_id"] = 77
check("fill: a spool with another filament", (fetched(), fetched()), (["K2"], []))
asked.clear()
cap.fetch_profile("spool", "K3", fill_st, cap.settings())
check("a single spool is always fetched", asked, ["K3"])
old = mo._read_json("profiles.json", {})
for k in old:
    if k.startswith("Y1|"):
        old[k]["at"] -= cap.PROFILES_MAX_AGE
mo._write_json("profiles.json", old)
check("fill: an old profile is fetched again", (fetched(), fetched()), (["Y1"], []))
mo._write_json("profiles.json", [])
check("fill: a damaged file is ignored", fetched(), ["Y1", "K2", "K3"])
mo._write_json("profiles.json", {})
cap.set_setting("slot_spools", {"4": "OLD4"})
selected.clear()
bad["code"] = "K2"
cap.job_load_ams(dict(fill_st, slots=fill_st["slots"][:2]))
check("fill: one spool fails, the others are placed", ([x[0] for x in selected], notes[-1][1], "3DFP is down" in notes[-1][3][1]), ([1], False, True))
check("fill: tells how many slots to add", "add 1 filament" in " ".join(notes[-1][3]), True)
bad.clear()
# OrcaSlicer refuses the bundle, or has none: the closest preset of the brand, with 3DFP's values as an edit
before = sorted(mo.read_bundle(udir, mo.bundle_id(H2C)))
def refuse(bid):
    raise RuntimeError("Local bundle contains an invalid preset")
for what, preset_api in (("refused", types.SimpleNamespace(reload_local=refuse)), ("missing", None)):
    selected.clear()
    staged.clear()
    orca.host.preset.bundles = preset_api
    cap.job_load_ams(dict(fill_st, slots=fill_st["slots"][:3]))
    check("bundle %s: closest preset" % what, selected, [(1, "Bambu PETG Basic @BBL H2C 0.4 nozzle"), (2, "SUNLU PETG @System"),
                                                         (3, "Generic PLA @BBL H2C 0.4 nozzle")])
    check("bundle %s: 3DFP's values applied" % what, ("nozzle_temperature", "230") in staged, True)
    check("bundle %s: files as before" % what, sorted(mo.read_bundle(udir, mo.bundle_id(H2C))), before)
orca.host.preset.bundles = bundles
# Use in slot goes the same way, and links the slot to the spool
selected.clear()
ok, title, _ln, _more = cap.use_profile("use", "spool", "K2", 3, fill_st, cap.settings())
check("use in slot: real name", (ok, title, selected), (True, "SUNLU PETG High Speed Matte Grey", [(3, pre + "SUNLU PETG High Speed Matte Grey")]))
check("use in slot: linked", cap.settings()["slot_spools"].get("3"), "K2")
check("auto-link reads the new name", m.name_score({"preset": title, "type": "PETG"}, cap.spools[1]), 4)
# the slot colours are still the old ones: the preset's name decides, not the colour
red = [dict(cap.spools[1], short_code="R9", brand="Bambu Lab", material_type="Basic", color="Red (30200)", rgb="#C12E1F",
            location="Printer: H2C, AMS: A-4")] + cap.spools
check("auto-link: own preset beats colour", m.link_slots([{"preset": "SUNLU PETG High Speed Matte Grey", "color": "#C12E1F", "type": "PETG"}],
      [5.0], red, H2C, "H2C")[0]["1"]["code"], "K2")
check("auto-link: other presets still go by colour", m.link_slots([{"preset": "Generic PETG @BBL H2C", "color": "#C12E1F", "type": "PETG"}],
      [5.0], red, H2C, "H2C")[0]["1"]["code"], "R9")
twins = [dict(cap.spools[1], short_code=c, location="Printer: H2C, AMS: A-%d" % n) for n, c in enumerate(("T1", "T2"), 1)]
check("auto-link: the code in the name picks the twin", m.link_slots([{"preset": "SUNLU PETG High Speed Matte Grey (T2)", "color": "#112233",
      "type": "PETG"}], [5.0], twins, H2C, "H2C")[0]["1"]["code"], "T2")
host_state = cap.host_state
# 1.3.1's presets with the logo go once no slot has them; when OrcaSlicer refuses, they stay
bid, old = mo.bundle_id(H2C), {"name": "Bambu Lab PETG Basic Yellow"}
def bundle_now():
    return "Bambu Lab PETG Basic Yellow" in mo.bundle_names(udir, bid)
mo.write_bundle(udir, bid, {"Bambu Lab PETG Basic Yellow": old})
cap.host_state = lambda: {"slots": [{"id": pre + "Bambu Lab PETG Basic Yellow", "color": ""}]}
cap.tidy_bundle(fill_st)
check("old preset still in a slot is kept", bundle_now(), True)
cap.host_state = lambda: {"slots": []}
cap.tidy_bundle(fill_st)
check("old preset kept when the slots can't be read", bundle_now(), True)
cap.host_state = lambda: {"slots": [{"id": pre + "\u200bBambu Lab PETG Basic Yellow", "color": ""}]}
orca.host.preset.bundles = types.SimpleNamespace(reload_local=refuse)
cap.tidy_bundle(fill_st)
check("old preset put back when OrcaSlicer refuses", bundle_now(), True)
orca.host.preset.bundles = bundles
cap.tidy_bundle(fill_st)
check("old preset removed", (bundle_now(), mo.bundle_name("Bambu Lab PETG Basic Yellow") in mo.bundle_names(udir, bid)), (False, True))
cap.host_state = lambda: {"slots": [{"color": "#112233"}, {"color": "#F4EE2A"}, {"color": "#112233"}]}
cap.job_load_ams(fill_st)
check("fill: says which colours to change", [x for x in notes[-1][3] if "old colours" in x][0].endswith(": slot 2 #112233."), True)
check("fill: says to sync with Overwriting", any("choose Overwriting" in x for x in notes[-1][3]), True)
# OrcaSlicer doesn't take a preset the first time: tried again, and reported when it still doesn't; a slot without a spool is named
shown_ids = {}
def begin(slot, preset_name="", stubborn=()):
    selected.append((slot, preset_name))
    if slot not in stubborn and [x[0] for x in selected].count(slot) >= (2 if slot == 2 else 1):
        shown_ids[slot] = preset_name
    return StubTx()
real_begin, orca.host.preset.filament.begin_update = orca.host.preset.filament.begin_update, begin
def fill_with_gone(problem="", at="AMS: A-4"):   # slot 4's position is empty
    g = type(cap).job_load_ams.__globals__   # the module the panel runs in
    real_plan, real_add = g["ams_load_plan"], cap.add_to_bundle
    g["ams_load_plan"] = lambda *a: real_plan(*a[:4])[:3] + ([], [(4, at, "empty")])
    if problem:
        cap.add_to_bundle = lambda gots, *a: ([None] * len(gots), problem)
    try:
        selected.clear()
        cap.job_load_ams(dict(fill_st, slots=fill_st["slots"][:3] + [dict(fill_st["slots"][0], color="#26A69A")]))
    finally:
        g["ams_load_plan"], cap.add_to_bundle = real_plan, real_add
    return next((n for s, n in selected if s == 4), None), [x for x in notes[-1][3] if x.startswith("Slot 4")]
_host_state = cap.host_state
cap.host_state = lambda: {"slots": []}
check("fill: an empty position", fill_with_gone(), ("_local/%s/Empty" % m.bundle_id(fill_st["printer_name"]),
      ["Slot 4: AMS: A-4 is empty, so the slot is now “Empty”"]))
check("fill: an empty HT unit needs no slot", fill_with_gone(at="AMS: HT-A-1")[1],
      ["Slot 4: AMS: HT-A-1 is empty, so the slot is now “Empty”. You can delete the slot in OrcaSlicer's list"])
got = fill_with_gone(at="")[1][0]
check("fill: a slot too many", ("has no AMS position left for it" in got, got.endswith("You can delete the slot in OrcaSlicer's list")), (True, True))
got = fill_with_gone("refused")
check("fill: an Empty that can't be added leaves the slot", (got[0], "refused" in got[1][0]), (None, True))
cap.host_state = _host_state
cap.host_state = lambda: {"slots": [{"id": shown_ids.get(i, "old"), "color": "#112233"} for i in (1, 2, 3, 4)]}
four = dict(fill_st, slots=fill_st["slots"][:3] + [dict(fill_st["slots"][0], color="#26A69A")])
selected.clear()
cap.job_load_ams(four)
check("fill: a slot OrcaSlicer skipped is done again", ([x[0] for x in selected], notes[-1][1]), ([1, 2, 3, 2], True))
check("fill: names the slot without a spool", notes[-1][3][0],
      "Slot 4 not filled: 3DFP has no spool in AMS: A-4. Set the spool's location in 3DFP, then press Fill slots from 3DFP again.")
selected.clear()
shown_ids.clear()
orca.host.preset.filament.begin_update = lambda slot, preset_name="": begin(slot, preset_name, (3,))
cap.job_load_ams(four)
check("fill: a slot OrcaSlicer won't change is reported", (notes[-1][1], [x for x in notes[-1][3] if "kept the filament" in x][0][:7]),
      (False, "Slot 3:"))
orca.host.preset.filament.begin_update = real_begin
cap.host_state = host_state
# reading OrcaSlicer's presets: hidden ones can be a parent but not a choice, and slots show the name without the bundle
def fake_preset(name, visible, ok=True):
    return types.SimpleNamespace(name=name, is_visible=visible, is_compatible=ok, is_system=True, is_user=False, config_value=lambda k: ["PLA"])
coll = [fake_preset("P1", True), fake_preset("P2", False), fake_preset("P3", True, False)]
got = cap._catalog(types.SimpleNamespace(filaments=types.SimpleNamespace(size=lambda: 3, preset=lambda i: coll[i])))
check("catalog and parents", (sorted(got[0]), sorted(got[1])), (["P1"], ["P1", "P2"]))
cap.spools = [dict(s) for s in spools]

# slice check runs from the cached list and notifies
cap.spools_at = time.time()
cap.set_setting("slot_spools", {})
cap.last_slice = {"grams": [600.0], "slots": slots[:1], "printer_name": H2C, "printer_code": "H2C", "deducted": False}
def reloads_list(hours, left, at=0):
    n, real = [], cap.job_spools
    keep = mo._read_json("quota.json", None)
    cap.job_spools, cap.spools_at = (lambda: n.append(1)), time.time() - hours * 3600
    cap.set_setting("api_key", "k")
    mo._write_json("quota.json", {"limit": 1000, "remaining": left, "at": time.time() - at})
    cap._slice_check_job(cap.last_slice)
    cap.job_spools, cap.spools_at = real, time.time()
    mo._write_json("quota.json", keep)
    return len(n)
key_before = cap.settings().get("api_key", "")
check("slice check reloads an old list only, and not with few requests left", (reloads_list(11, 500), reloads_list(13, 500),
      reloads_list(13, 99), reloads_list(13, 5, 40 * 86400)), (0, 1, 0, 1))
cap.set_setting("api_key", key_before)
notes.clear()
cap._slice_check_job(cap.last_slice)
check("slice check warns about the short spool", [c["kind"] for c in cap.last_slice["checks"]], ["low"])
check("slice check notification", notes and notes[0][0] == 1 and "needs 600 g" in notes[0][1], True)
posted = []
cap.post = posted.append
cap.set_setting("slot_spools", {"1": "K3"})  # relinked in Slots after the slice: the checks follow
cap.push_state()
st_msg = next(p for p in posted if p["type"] == "state")
check("state carries the checks and settings", ([c["text"] for c in st_msg["last_slice"]["checks"]],
                                                st_msg["settings"]["low_stock_g"]), (["Slot 1 (AMS: A-3) needs 600 g, spool K3 has 500 g"], 150))
check("state carries the quota", [p["remaining"] for p in posted if p["type"] == "quota"], [90])
cap.set_setting("slice_checks", False)
cap.push_state()
check("checks cleared when turned off", "checks" in cap.last_slice, False)
# a preset used in several slots no longer copies one spool into all of them while auto-link is on
cap.set_setting("slice_checks", True)
cap.set_setting("slot_spools", {})
cap.set_setting("preset_spools", {"Bambu PETG Basic @BBL H2C": "K3"})
cap.host_state = lambda: {"printer_name": H2C, "printer_code": "H2C", "nozzle": "0.4", "slots": slots, "catalog": {},
                          "all_filaments": [], "user_dir": "", "app_version": "", "signed_in": False}
posted.clear()
cap.push_state()
check("no preset relink with auto-link", cap.settings()["slot_spools"], {})
st_msg = next(p for p in posted if p["type"] == "state")
check("state names the slots", {k: v["name"] for k, v in st_msg["slot_pos"].items()},
      {"1": "AMS: A-2", "2": "AMS: A-1", "3": "AMS: B-4", "4": "AMS: A-3"})  # slot 5 is ABS: no ABS loaded
cap.set_setting("auto_link", False)
cap.push_state()
check("preset relink without auto-link", cap.settings()["slot_spools"], {"1": "K3", "2": "K3", "4": "K3"})
cap.set_setting("auto_link", True)
cap.on_message({"type": "clear_links"})
check("clear links", (cap.settings()["slot_spools"], cap.settings()["preset_spools"]), ({}, {}))
check("slice-check defaults", (m.DEFAULTS["slice_checks"], m.DEFAULTS["low_margin_g"], m.DEFAULTS["low_stock_g"]), (True, 10, 150))

print("\npanel script written to", js_path)
print("FAILURES:", fails)
sys.exit(1 if fails else 0)

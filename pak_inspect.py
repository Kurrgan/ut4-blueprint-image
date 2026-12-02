"""Read-only inspector for a UT4 (4.15, build 3525360) mod pak. Static analysis only; nothing is installed or run.

Usage:
  python -B -I pak_inspect.py <mod.pak> --editor <EDITOR_ROOT> --out <NEW_OR_EMPTY_DIR> [--bytecode]

  --editor   editor root (or set UT4_EDITOR_ROOT). Needed for UnrealPak, and used to check which native
             /Script modules a package imports really exist in the stock build (a missing one means the pak
             depends on some other plugin).
  --out      folder to extract into. Must not exist or be empty (the pak is untrusted data).
  --bytecode also print, per function, the exact decoded bytecode (needs kismet_decode.py, which is not included here); heuristic
             constants and imported-function order are added only where the exact decode fails.

What it reports: pak file list, version.txt, registry strings, and for each .uasset: parent class, export
classes/functions/variables, saved CDO defaults (simple types), imported classes/functions, native module
check, and optionally the decoded bytecode (exact token decode; still static evidence, not a run).
Best effort. The package reader (class Pkg) follows the UE4 version gates of the header, export table and
property tags, so it also reads the older stock packages of the editor install (UE4 versions 352..510,
legacy file versions -3..-7; checked 2026-11-25 by parsing every .uasset in the editor's Content folder).
"""
import argparse
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

TAG = 0x9E2A83C1
ENGINE_MODULES = {"CoreUObject", "Engine", "UnrealTournament"}  # always present; others are checked against dlls


# UE4 object versions that change the package header, export table or property tags (EUnrealEngineObjectUE4Version).
# Values agree with this editor's own files: 511 packages (64-bit export sizes, template index) parse with the
# 104-byte entry, and the version gates below make the older stock packages (352..510) parse to exact table ends.
VER_LOAD_FOR_EDITOR_GAME = 365          # export: bNotAlwaysLoadedForEditorGame
VER_STRUCT_GUID_IN_PROPERTY_TAG = 441   # property tag: StructGuid after StructName
VER_SERIALIZE_TEXT_IN_PACKAGES = 459    # summary: GatherableTextDataCount/Offset
VER_COOKED_ASSETS_IN_EDITOR = 485       # export: bIsAsset
VER_PROPERTY_GUID_IN_PROPERTY_TAG = 503 # property tag: HasPropertyGuid (+ guid)
VER_NAME_HASHES_SERIALIZED = 504        # name table: two uint16 hashes per entry
VER_PRELOAD_DEPENDENCIES = 507          # export: FirstExportDependency + 4 dependency counts
VER_TEMPLATE_INDEX = 508                # export: TemplateIndex
VER_64BIT_EXPORT_SIZES = 511            # export: SerialSize/SerialOffset are int64


class Pkg:
    """Package header, name/import/export tables of an uncooked or cooked UE4 package (UE4 versions 352..511).
    exports: (name, class_ref, outer_ref, size, offset); imports: (package, class, outer, name)."""

    def __init__(self, data):
        self.d = data
        self.o = 0
        if self.u32() != TAG:
            raise ValueError("not a uasset")
        self.legacy = legacy = self.i32()
        if legacy != -4:
            self.i32()  # LegacyUE3Version
        self.ue4 = self.i32()
        self.licensee = self.i32()
        self.unversioned = self.ue4 == 0
        if self.unversioned:
            # Cooked packages may be saved unversioned (version 0 = "current engine"); this build is 511.
            self.ue4 = VER_64BIT_EXPORT_SIZES
        if legacy <= -2:
            ncv = self.i32()
            if legacy == -2:          # enum-keyed custom versions
                self.o += ncv * 8
            elif legacy >= -5:        # guid + version + friendly name
                for _ in range(ncv):
                    self.o += 20
                    self.fstr()
            else:                     # optimized: guid + version
                self.o += ncv * 20
        self.total_header = self.i32()
        self.fstr()  # folder name
        self.pkg_flags = self.u32()
        nc, no = self.i32(), self.i32()
        if self.ue4 >= VER_SERIALIZE_TEXT_IN_PACKAGES:
            self.i32(); self.i32()
        ec, eo = self.i32(), self.i32()
        self.export_count, self.export_table_off = ec, eo  # bp_organize.py patches entries of this table
        ic, io = self.i32(), self.i32()
        if not (0 <= no <= len(data) and 0 <= eo <= len(data) and 0 <= io <= len(data)):
            raise ValueError(f"package summary not understood (ue4={self.ue4}, legacy={legacy})")
        self.o = no
        self.names = []
        for _ in range(nc):
            self.names.append(self.fstr())
            if self.ue4 >= VER_NAME_HASHES_SERIALIZED:
                self.o += 4
        self.imports = []  # (package, class, outer, name)
        for k in range(ic):
            cp, _, cn, _, outer, on, _ = struct.unpack_from("<iiiiiii", data, io + k * 28)
            self.imports.append((self.names[cp], self.names[cn], outer, self.names[on]))
        self.exports = []  # (name, class_ref, outer_ref, size, offset)
        self.o = eo
        v = self.ue4
        for _ in range(ec):
            cls = self.i32()
            self.i32()  # super
            if v >= VER_TEMPLATE_INDEX:
                self.i32()
            outer, ni, nn = self.i32(), self.i32(), self.i32()
            self.u32()  # object flags
            if v >= VER_64BIT_EXPORT_SIZES:
                size, off = struct.unpack_from("<qq", data, self.o); self.o += 16
            else:
                size, off = struct.unpack_from("<ii", data, self.o); self.o += 8
            self.o += 12 + 16 + 4  # forced/not-for-client/not-for-server, package guid, package flags
            if v >= VER_LOAD_FOR_EDITOR_GAME:
                self.o += 4
            if v >= VER_COOKED_ASSETS_IN_EDITOR:
                self.o += 4
            if v >= VER_PRELOAD_DEPENDENCIES:
                self.o += 20
            if not 0 <= ni < nc or off < 0 or off + size > len(data):
                raise ValueError(f"export table not understood (ue4={v}, legacy={legacy})")
            self.exports.append((self.names[ni] + (f"_{nn - 1}" if nn else ""), cls, outer, size, off))

    def u32(self):
        v = struct.unpack_from("<I", self.d, self.o)[0]; self.o += 4; return v

    def i32(self):
        v = struct.unpack_from("<i", self.d, self.o)[0]; self.o += 4; return v

    def fstr_at(self, p):
        save = self.o; self.o = p; s = self.fstr(); end = self.o; self.o = save; return s, end

    def fstr(self):
        n = self.i32()
        if n == 0:
            return ""
        if n > 0:
            s = self.d[self.o:self.o + n - 1].decode("latin-1"); self.o += n
        else:
            s = self.d[self.o:self.o - 2 * n - 2].decode("utf-16le"); self.o += -2 * n
        return s

    def imp_path(self, i):
        pkg, _, outer, name = self.imports[i]
        return (self.imp_path(-outer - 1) + "." if outer < 0 else "") + name

    def ref(self, idx):
        if idx == 0:
            return "<PACKAGE>"
        if idx > 0:
            return self.exports[idx - 1][0]
        return self.imp_path(-idx - 1)

    def cname(self, idx):
        return self.ref(idx).split(".")[-1]

    def fname(self, p):
        return self.names[struct.unpack_from("<i", self.d, p)[0]]

    def cdo_props(self, off, size):
        """Parse the tagged property list of one export. Simple types decoded; others shown as size only."""
        d, p, end, out = self.d, off, off + size, []
        while p + 8 <= end:
            n = self.fname(p)
            if n == "None":
                break
            t = self.fname(p + 8)
            sz, ai = struct.unpack_from("<ii", d, p + 16)
            q = p + 24
            note = ""
            if t == "StructProperty":
                note = "struct " + self.fname(q); q += 8
                if self.ue4 >= VER_STRUCT_GUID_IN_PROPERTY_TAG:
                    q += 16
            elif t in ("ArrayProperty", "SetProperty"):
                note = "of " + self.fname(q); q += 8
            elif t in ("ByteProperty", "EnumProperty"):
                note = "enum " + self.fname(q); q += 8
            elif t == "MapProperty":
                note = f"map {self.fname(q)}->{self.fname(q + 8)}"; q += 16
            boolval = None
            if t == "BoolProperty":
                boolval = d[q]; q += 1
            if self.ue4 >= VER_PROPERTY_GUID_IN_PROPERTY_TAG:
                q += 1 + (16 if d[q] else 0)  # has-guid flag (+ guid)
            raw = d[q:q + sz]
            if t == "FloatProperty":
                v = f"{struct.unpack('<f', raw)[0]:g}"
            elif t == "IntProperty":
                v = str(struct.unpack("<i", raw)[0])
            elif t == "BoolProperty":
                v = str(bool(boolval))
            elif t == "NameProperty":
                v = self.names[struct.unpack_from("<i", raw)[0]]
            elif t == "ObjectProperty":
                v = self.ref(struct.unpack("<i", raw)[0])
            elif t == "StrProperty":
                v = self.fstr_at(q)[0]
            elif t == "TextProperty":
                try:
                    # flags(4) history(1)=0 then namespace, key, source
                    s = q + 5
                    ns, s = self.fstr_at(s); key, s = self.fstr_at(s); src, s = self.fstr_at(s)
                    v = repr(src)
                except Exception:
                    v = f"<{sz} bytes>"
            else:
                v = f"<{sz} bytes>"
            out.append((n, t + (" " + note if note else ""), v))
            p = q + sz
        return out


def consts(blob):
    res = []
    for m in re.finditer(rb"\x1f([\x20-\x7e]{2,}?)\x00", blob):
        res.append((m.start(), "str", repr(m.group(1).decode())))
    for m in re.finditer(rb"\x1e(.{4})", blob, re.S):
        f = struct.unpack("<f", m.group(1))[0]
        if f == f and abs(f) < 1e6 and (f == 0 or abs(f) > 1e-4) and abs(f * 1000 - round(f * 1000)) < 1e-3:
            res.append((m.start(), "float?", f"{f:g}"))
    for m in re.finditer(rb"\x1d(.{4})", blob, re.S):
        v = struct.unpack("<i", m.group(1))[0]
        if 0 < v < 100000:
            res.append((m.start(), "int?", str(v)))
    return sorted(res)


def import_calls(pkg, blob):
    """Imported Function objects referenced in a blob, in position order (packed as a negative index + 0)."""
    fn = {i: pkg.imp_path(i) for i, imp in enumerate(pkg.imports) if imp[1] == "Function"}
    hits = []
    for p in range(0, len(blob) - 7):
        v = struct.unpack_from("<i", blob, p)[0]
        if v < 0 and -v - 1 in fn:
            hits.append((p, fn[-v - 1]))
    return hits


def stock_modules(editor):
    mods = set(ENGINE_MODULES)
    for sub in (Path(editor) / "Engine/Binaries/Win64", Path(editor) / "UnrealTournament/Binaries/Win64"):
        if sub.is_dir():
            for f in sub.glob("UE4Editor-*.dll"):
                mods.add(f.stem[len("UE4Editor-"):])
    plug = Path(editor) / "UnrealTournament/Plugins"
    if plug.is_dir():
        for f in plug.rglob("UE4Editor-*.dll"):
            mods.add(f.stem[len("UE4Editor-"):])
    return mods


def report_asset(path, editor, show_bc):
    pkg = Pkg(path.read_bytes())
    print(f"\n=== {path.name}  (ue4={pkg.ue4}, {len(pkg.names)} names, {len(pkg.exports)} exports, {len(pkg.imports)} imports)")
    # classes
    for n, cls, outer, size, off in pkg.exports:
        if pkg.cname(cls).endswith("GeneratedClass"):
            print(f"class {n}")
    # parent via CDO class of Default__ export
    for n, cls, outer, size, off in pkg.exports:
        if n.startswith("Default__"):
            print(f"default object {n} (class {pkg.ref(cls)})")
    pkgs = [i[3] for i in pkg.imports if i[2] == 0]
    print("imported packages:", ", ".join(pkgs))
    if editor:
        stock = stock_modules(editor)
        for p in pkgs:
            if p.startswith("/Script/") and p[8:] not in stock:
                print(f"  !! native module '{p[8:]}' has no UE4Editor-{p[8:]}.dll in the stock editor: pak depends on another plugin")
    elif any(p.startswith("/Script/") for p in pkgs):
        print("  (pass --editor to check /Script modules against the stock build)")
    others = [p for p in pkgs if p.startswith("/Game")]
    if others:
        print("  imports other content:", ", ".join(others))
    fns = [(n, size, off) for n, cls, _, size, off in pkg.exports if pkg.cname(cls) == "Function"]
    print("functions/events:", ", ".join(n for n, _, _ in fns))
    var_cls = {"BoolProperty", "IntProperty", "FloatProperty", "StrProperty", "ObjectProperty", "ArrayProperty",
               "NameProperty", "TextProperty", "StructProperty", "ByteProperty", "ClassProperty", "DelegateProperty"}
    cls_names = {n for n, c, _, _, _ in pkg.exports if pkg.cname(c).endswith("GeneratedClass")}
    vars_ = [n for n, c, o, _, _ in pkg.exports if pkg.cname(c) in var_cls and pkg.ref(o) in cls_names]
    print("class variables:", ", ".join(vars_) if vars_ else "(none)")
    for n, cls, outer, size, off in pkg.exports:
        if n.startswith("Default__"):
            print(f"saved defaults of {n} (only non-default values are stored):")
            for pn, pt, pv in pkg.cdo_props(off, size):
                print(f"  {pn} [{pt}] = {pv}")
    ext = sorted({pkg.imp_path(i) for i, imp in enumerate(pkg.imports) if imp[1] == "Function"})
    print("imported functions called/referenced:")
    for f in ext:
        print("  ", f)
    if show_bc:
        # Exact decode first (tools/kismet_decode.py: every 4.15 token, verified byte and memory sizes);
        # the heuristic hints below stay as a fallback for functions it cannot decode.
        try:
            here = str(Path(__file__).resolve().parent)  # -I drops the script dir; tools/ is ours
            if here not in sys.path:
                sys.path.insert(0, here)
            from kismet_decode import listing
            lines = listing(pkg)
        except Exception as e:  # keep the report going on any decoder problem
            lines = [f"   !! exact decode unavailable: {e}"]
        print("bytecode (exact decode, tools/kismet_decode.py):")
        for line in lines:
            print("  " + line)
        if not any("!!" in line for line in lines):
            return
        print("bytecode hints (heuristic):")
        for n, size, off in fns:
            blob = pkg.d[off:off + size]
            c = consts(blob)
            calls = import_calls(pkg, blob)
            if not c and not calls:
                continue
            print(f"  -- {n} ({size} bytes)")
            for p, k, v in c:
                print(f"     {p:5} {k:6} {v}")
            if calls:
                print("     imported fn refs in order:", "; ".join(f"{p}:{f.split('.')[-1]}" for p, f in calls))


def registry_strings(path):
    d = path.read_bytes()
    return [m.group().decode() for m in re.finditer(rb"[\x20-\x7e]{4,}", d)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pak")
    ap.add_argument("--editor", default=os.environ.get("UT4_EDITOR_ROOT"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--bytecode", action="store_true")
    a = ap.parse_args()
    if not a.editor:
        sys.exit("need --editor or UT4_EDITOR_ROOT")
    # Absolute paths only: UnrealPak resolves a relative path against its own folder (Engine/Binaries/Win64),
    # so a relative --out used to extract the untrusted files INTO the editor install (fixed 2026-11-25).
    out = Path(a.out).resolve()
    editor = Path(a.editor).resolve()
    if out == editor or editor in out.parents:
        sys.exit("--out must not be inside the editor install")
    if out.exists() and any(out.iterdir()):
        sys.exit("--out must not exist or must be empty")
    out.mkdir(parents=True, exist_ok=True)
    up = editor / "Engine/Binaries/Win64/UnrealPak.exe"
    pak = Path(a.pak).resolve()
    print(f"pak: {pak.name}  {pak.stat().st_size} bytes")
    lst = subprocess.run([str(up), str(pak), "-List"], capture_output=True, text=True)
    print("contents:")
    for line in (lst.stdout + lst.stderr).splitlines():
        if '" offset:' in line:
            print("  ", line.split("Display: ", 1)[-1])
    ex = subprocess.run([str(up), str(pak), "-Extract", str(out)], capture_output=True, text=True)
    files = [p for p in out.rglob("*") if p.is_file()]
    if not files:
        sys.exit("extract produced no files (compressed/encrypted pak?)\n" + ex.stdout[-500:] + ex.stderr[-500:])
    for v in out.glob("*version.txt"):
        print("version:", v.read_text().strip())
    for r in out.glob("*AssetRegistry.bin"):
        print(f"registry strings ({r.name}), excluding redirector noise:")
        for s in registry_strings(r):
            if "RestrictedAssets" not in s and s not in ("None", "ObjectRedirector", "DestinationObject"):
                print("  ", s)
    for u in sorted(out.rglob("*.uasset")):
        try:
            report_asset(u, a.editor, a.bytecode)
        except Exception as e:
            print(f"\n=== {u.name}: could not parse ({e})")


if __name__ == "__main__":
    main()

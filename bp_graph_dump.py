"""Read-only: rebuild the node graphs of an EDITOR-SAVED (uncooked) UT4 4.15 Blueprint .uasset, with full wiring.

Usage:
  python -B -I bp_graph_dump.py <file.uasset> [mode]
    (no mode)   every graph: nodes, pins, pin defaults, and links (LinkedTo)
    --flow      exec walk from every event / function entry, data inputs shown as expressions; then exec
                chains no entry reaches (UNREACHABLE: the compiler skips them). Caveats: a node's exec outputs
                are listed once whatever input fired (multi-input macros such as Gate/DoOnce Reset), and data
                taken from an impure node is shown even if that node never runs (check it has incoming exec)
    --summary   parent class, variables (replicated?), events/RPCs, functions, macros, components,
                /Game dependencies, saved class defaults
    --check     parser self-test: per-node leftover bytes and link symmetry, one line per asset

Why this works: in this engine build (UE4 4.15, package version 511) graph pins are NOT separate UObjects;
each K2Node export stores its pins inline after its tagged properties, including each pin's GUID, type,
default value and LinkedTo list (owner node export index + pin GUID).
Cooked assets have no graphs; this script cannot read them.

The input is untrusted data: run with -I, never import or execute anything from it. Standard library only.
"""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir; tools/ is ours
from pak_inspect import Pkg, VER_PROPERTY_GUID_IN_PROPERTY_TAG, VER_STRUCT_GUID_IN_PROPERTY_TAG  # noqa: E402

VER_PROPERTY_TAG_SET_MAP_SUPPORT = 509  # pin types gain map/set container flags (EUnrealEngineObjectUE4Version)
VER_INNER_ARRAY_TAG_INFO = 500          # arrays of structs gain an inner property tag

BINARY_STRUCTS = {"Guid": 16, "Vector": 12, "Vector2D": 8, "Rotator": 12, "Color": 4, "LinearColor": 16,
                  "IntPoint": 8, "Quat": 16, "Vector4": 16, "Box": 25, "DateTime": 8, "Timespan": 8,
                  "Plane": 16, "IntVector": 12, "Box2D": 17}
# UE4 4.15 EFunctionFlags (ObjectMacros.h). The first five are the RPC kinds (used for event titles).
# Corrected 2026-11-25: 0x400 is Native, 0x2000 Static, 0x800 Event, 0x20000 Public (earlier labels were
# wrong for those three).
FUNC_FLAGS = [(0x40, "Net"), (0x80, "Reliable"), (0x4000, "Multicast"), (0x200000, "Server"),
              (0x1000000, "Client"), (0x4, "AuthorityOnly"), (0x8, "Cosmetic"), (0x200, "Exec"),
              (0x400, "Native"), (0x800, "Event"), (0x2000, "Static"), (0x20000, "Public"),
              (0x40000, "Private"), (0x80000, "Protected"), (0x400000, "HasOutParms"),
              (0x4000000, "BlueprintCallable"), (0x8000000, "BlueprintEvent"),
              (0x10000000, "BlueprintPure"), (0x40000000, "Const")]
CPF_NET, CPF_REPNOTIFY, CPF_EDIT, CPF_CONFIG = 0x20, 0x100000000, 0x1, 0x4000


class ParseError(Exception):
    pass


class Reader:
    def __init__(self, pkg, pos, end):
        self.k, self.d, self.p, self.end = pkg, pkg.d, pos, end

    def need(self, n):
        if self.p < 0 or self.p + n > self.end:
            raise ParseError(f"read past end at {self.p}")

    def i32(self):
        self.need(4); v = struct.unpack_from("<i", self.d, self.p)[0]; self.p += 4; return v

    def u32(self):
        self.need(4); v = struct.unpack_from("<I", self.d, self.p)[0]; self.p += 4; return v

    def u64(self):
        self.need(8); v = struct.unpack_from("<Q", self.d, self.p)[0]; self.p += 8; return v

    def f32(self):
        self.need(4); v = struct.unpack_from("<f", self.d, self.p)[0]; self.p += 4; return v

    def u8(self):
        self.need(1); v = self.d[self.p]; self.p += 1; return v

    def raw(self, n):
        self.need(n); v = self.d[self.p:self.p + n]; self.p += n; return v

    def guid(self):
        return self.raw(16).hex()

    def fname(self):
        i, n = self.i32(), self.i32()
        if not 0 <= i < len(self.k.names):
            raise ParseError(f"bad name index {i}")
        return self.k.names[i] + (f"_{n - 1}" if n else "")

    def fstr(self):
        n = self.i32()
        if n == 0:
            return ""
        if n > 0:
            if n > 1 << 20:
                raise ParseError("string too long")
            return self.raw(n)[:-1].decode("latin-1")
        if -n > 1 << 20:
            raise ParseError("string too long")
        return self.raw(-2 * n)[:-2].decode("utf-16le")

    def obj(self):
        v = self.i32()
        if v > len(self.k.exports) or -v - 1 >= len(self.k.imports):
            raise ParseError(f"bad object index {v}")
        return v

    def text(self):
        self.u32()  # flags
        h = struct.unpack("<b", self.raw(1))[0]
        if h == -1:
            return ""
        if h == 0:
            self.fstr(); self.fstr()  # namespace, key
            return self.fstr()
        if h in (1, 2, 3):  # NamedFormat (map name->value), OrderedFormat (values), ArgumentFormat (name+value)
            fmt = self.text()
            args = []
            for _ in range(self.i32()):
                name = self.fstr() if h != 2 else ""
                args.append((name, self.fmt_value()))
            return f"Format({fmt!r}, {args})"
        raise ParseError(f"FText history {h} not supported")

    def fmt_value(self):
        t = struct.unpack("<b", self.raw(1))[0]
        if t in (0, 1):
            return self.u64()
        if t == 2:
            return self.f32()
        if t == 3:
            return struct.unpack("<d", self.raw(8))[0]
        if t == 4:
            return self.text()
        if t == 5:
            return self.u8()
        raise ParseError(f"format arg type {t}")


def oname(pkg, idx):
    """Short readable name for an object index (import path tail or export name)."""
    if idx == 0:
        return "None"
    return pkg.ref(idx).split(".")[-1]


def opath(pkg, idx):
    return "None" if idx == 0 else pkg.ref(idx)


# ---------------------------------------------------------------- tagged properties
def read_struct_value(r, sname, size_end):
    if sname in BINARY_STRUCTS:
        return r.raw(BINARY_STRUCTS[sname]).hex()
    if sname == "EdGraphPinType":
        # With and without the trailing bIsConst: stock packages up to ue4 452 lack it, 491+ have it.
        # The tag size decides, so no version threshold is guessed.
        start = r.p
        for with_const in (True, False):
            r.p = start
            try:
                t = read_pin_type(r, with_const)
            except ParseError:
                continue
            if r.p == size_end:
                return t
        raise ParseError("EdGraphPinType layout not recognized")
    if sname == "StringAssetReference" or sname == "StringClassReference":
        return r.fstr()
    return read_props(r, size_end)


def read_value(r, ptype, size, extra, end):
    if ptype == "IntProperty":
        return r.i32()
    if ptype == "UInt32Property":
        return r.u32()
    if ptype in ("UInt64Property", "Int64Property"):
        return r.u64()
    if ptype == "FloatProperty":
        return r.f32()
    if ptype == "BoolProperty":
        return bool(extra)
    if ptype == "NameProperty":
        return r.fname()
    if ptype == "StrProperty":
        return r.fstr()
    if ptype == "TextProperty":
        return r.text()
    if ptype in ("ObjectProperty", "ClassProperty", "WeakObjectProperty", "InterfaceProperty"):
        return ("obj", r.obj())
    if ptype in ("AssetObjectProperty", "AssetClassProperty"):
        return r.fstr()
    if ptype in ("ByteProperty", "EnumProperty"):
        if size == 1:
            return r.u8()
        return r.fname()
    if ptype == "DelegateProperty":
        return ("delegate", r.obj(), r.fname())
    if ptype == "StructProperty":
        return read_struct_value(r, extra, end)
    if ptype == "ArrayProperty":
        n = r.i32()
        if extra == "StructProperty":
            if r.k.ue4 < VER_INNER_ARRAY_TAG_INFO:
                # No inner tag before ue4 500: the element struct is not named in the file. Tagged structs
                # are read as property lists; fixed-size native structs are kept as raw chunks.
                start = r.p
                try:
                    vals = [read_props(r, end) for _ in range(n)]
                    if r.p == end:
                        return vals
                except ParseError:
                    pass
                r.p = start
                if n and (end - start) % n == 0:
                    per = (end - start) // n
                    return [r.raw(per).hex() for _ in range(n)]
                raise ParseError("pre-500 struct array layout not recognized")
            r.fname(); r.fname(); r.i32(); r.i32()
            sname = r.fname()
            if r.k.ue4 >= VER_STRUCT_GUID_IN_PROPERTY_TAG:
                r.raw(16)
            if r.k.ue4 >= VER_PROPERTY_GUID_IN_PROPERTY_TAG and r.u8():
                r.raw(16)
            return [read_struct_value(r, sname, end) for _ in range(n)]
        if extra == "BoolProperty":
            return [bool(r.u8()) for _ in range(n)]
        if extra == "ByteProperty":
            per = (size - 4) // n if n else 1
            return [r.u8() if per == 1 else r.fname() for _ in range(n)]
        return [read_value(r, extra, 0, None, end) for _ in range(n)]
    r.raw(size)
    return f"<{ptype} {size} bytes>"


def read_props(r, end=None, spans=None):
    """Tagged property list up to 'None'. Returns dict name -> value (array index appended if >0).
    With a dict as `spans` it also records, per property, (tag start, value start, value size, type) and under
    "None" the position of the terminator (bp_organize.py edits properties in place with these)."""
    out = {}
    while True:
        tag = r.p
        name = r.fname()
        if name == "None":
            if spans is not None:
                spans["None"] = tag
            return out
        ptype = r.fname()
        size, aidx = r.i32(), r.i32()
        extra = None
        if ptype == "StructProperty":
            extra = r.fname()
            if r.k.ue4 >= VER_STRUCT_GUID_IN_PROPERTY_TAG:
                r.raw(16)
        elif ptype == "BoolProperty":
            extra = r.u8()
        elif ptype in ("ByteProperty", "EnumProperty", "ArrayProperty", "SetProperty"):
            extra = r.fname()
        elif ptype == "MapProperty":
            extra = (r.fname(), r.fname())
        if r.k.ue4 >= VER_PROPERTY_GUID_IN_PROPERTY_TAG and r.u8():
            r.raw(16)
        vstart = r.p
        vend = vstart + size
        if size < 0 or vend > r.end:
            raise ParseError(f"property {name} ({ptype}) size {size} runs past its parent")
        try:
            sub = Reader(r.k, vstart, vend)
            val = read_value(sub, ptype, size, extra, vend)
        except ParseError:
            val = f"<unparsed {ptype} {size} bytes>"
        r.p = vend
        out[name if aidx == 0 else f"{name}[{aidx}]"] = val
        if spans is not None:
            spans[name if aidx == 0 else f"{name}[{aidx}]"] = (tag, vstart, size, ptype)


# ---------------------------------------------------------------- pins
def read_pin_type(r, with_const=True):
    t = {"cat": r.fstr(), "sub": r.fstr(), "subobj": r.obj(), "map": 0, "set": 0, "const": 0}
    if r.k.ue4 >= VER_PROPERTY_TAG_SET_MAP_SUPPORT:
        t["map"] = r.u32()  # 4.15 container flags: map, (map value type), set, array
        if t["map"]:
            # map value terminal type: category, subcategory, subcategory object, bIsConst, bIsWeakPointer
            # (fitted on the only map pin in a test library; that node parses to its exact export end)
            t["value"] = (r.fstr(), r.fstr(), r.obj(), r.u32(), r.u32())
        t["set"] = r.u32()
    # Older packages (stock 505 and below) have no map/set flags: array follows the subcategory object
    # (fitted 2026-11-25 on Mutator_LetsBounce, ue4 505; every node then parses to its exact export end).
    t["array"], t["ref"], t["weak"] = r.u32(), r.u32(), r.u32()
    t["mparent"], t["mname"], t["mguid"] = r.obj(), r.fname(), r.guid()
    if with_const:  # absent in stock packages up to ue4 452 (seen 2026-11-25 in their EdGraphPin exports)
        t["const"] = r.u32()
    return t


def read_pin_ref(r):
    if r.i32():  # bNullPtr
        return None
    return (r.obj(), r.guid())


def read_pin(r):
    if r.i32():
        return None
    r.obj(); r.guid()  # owner + id (also repeated inside the pin body)
    pin = {"owner": r.obj(), "id": r.guid(), "name": r.fstr(), "friendly": r.text(), "tooltip": r.fstr(),
           "dir": r.u8(), "type": read_pin_type(r), "default": r.fstr(), "autodefault": r.fstr(),
           "defobj": r.obj(), "deftext": r.text()}
    pin["links"] = [x for x in (read_pin_ref(r) for _ in range(r.i32())) if x]
    pin["subpins"] = [x for x in (read_pin_ref(r) for _ in range(r.i32())) if x]
    pin["parent"] = read_pin_ref(r)
    pin["passthru"] = read_pin_ref(r)
    pin["pguid"] = r.guid()
    pin["bits"] = r.u32()
    return pin


def read_user_pins(r, end):
    """UserDefinedPins: count, then per pin either the 4.15 layout (name, pin type, direction uint8, default)
    or the older one seen in stock 434 packages (name, bIsArray u32, bIsReference u32, category, subcategory,
    subcategory object, default; no direction). The layout that ends exactly at the export end wins."""
    start = r.p

    def new(rr):
        return (rr.fstr(), read_pin_type(rr), rr.u8(), rr.fstr())

    def old(rr):
        name = rr.fstr()
        arr, ref = rr.u32(), rr.u32()
        t = {"cat": rr.fstr(), "sub": rr.fstr(), "subobj": rr.obj(), "map": 0, "set": 0, "array": arr,
             "ref": ref, "weak": 0, "mparent": 0, "mname": "None", "mguid": "", "const": 0}
        return (name, t, None, rr.fstr())
    last = None
    for fmt in (new, old):
        rr = Reader(r.k, start, end)
        try:
            pins = [fmt(rr) for _ in range(rr.i32())]
        except ParseError as e:
            last = e
            continue
        if rr.p == end:
            r.p = end
            return pins
    if last:
        raise last
    raise ParseError("user-defined pins: no known layout ends at the export end")


def is_node_class(c):
    return c.startswith("K2Node_") or c.startswith("EdGraphNode_") or c.startswith("AnimGraphNode_")


class Graphs:
    def __init__(self, path):
        self.path = Path(path)
        self.k = Pkg(self.path.read_bytes())
        self.nodes = {}     # export index (1-based) -> node dict
        self.errors = []
        for i, (name, cls, outer, size, off) in enumerate(self.k.exports, 1):
            c = self.k.cname(cls)
            if not is_node_class(c):
                continue
            r = Reader(self.k, off, off + size)
            node = {"idx": i, "name": name, "cls": c, "outer": outer, "props": {}, "pins": [], "spans": {}}
            try:
                node["props"] = read_props(r, spans=node["spans"])
                r.i32()  # object guid flag (0)
                old_pins = node["props"].get("Pins")
                if isinstance(old_pins, list):
                    # Packages saved before pins moved into the node (stock UE4 504 and older): the node's
                    # tagged property Pins lists separate EdGraphPin exports, each with tagged properties.
                    node["pins"] = [p for p in (self.old_pin(i, x[1]) for x in old_pins
                                                if isinstance(x, tuple) and x[1] > 0) if p]
                elif self.k.ue4 <= 504 and r.p >= off + size:
                    node["pins"] = []  # old layout, node without pins (e.g. a comment box)
                else:
                    node["pins"] = [p for p in (read_pin(r) for _ in range(r.i32())) if p]
                if r.p < off + size:
                    # UserDefinedPins (editable-pin nodes: events, entries, tunnels, macros; empty count otherwise)
                    node["userpins"] = read_user_pins(r, off + size)
                left = off + size - r.p
                if left:
                    self.errors.append(f"N{i} {name}: {left} leftover bytes")
            except ParseError as e:
                self.errors.append(f"N{i} {name}: {e}")
            self.nodes[i] = node
        self.pin_by_id = {}
        for n in self.nodes.values():
            for p in n["pins"]:
                self.pin_by_id[(n["idx"], p["id"])] = (n, p)

    def old_pin(self, node_idx, pin_idx):
        """Read a separate EdGraphPin export (pre-505 packages) into the same dict shape as an inline pin.
        Pin ids are synthesized as 'E<export index>'; a link points at (owning node of the target pin, id)."""
        if not 0 < pin_idx <= len(self.k.exports):
            raise ParseError(f"bad pin export {pin_idx}")
        name, cls, outer, size, off = self.k.exports[pin_idx - 1]
        pr = read_props(Reader(self.k, off, off + size))

        def ref(v):
            if not (isinstance(v, tuple) and v[0] == "obj" and v[1] > 0):
                return None
            return (self.k.exports[v[1] - 1][2], f"E{v[1]}")

        t = pr.get("PinType")
        if not isinstance(t, dict):
            t = {"cat": "?", "sub": "", "subobj": 0, "map": 0, "set": 0, "array": 0, "ref": 0, "weak": 0,
                 "mparent": 0, "mname": "None", "mguid": "", "const": 0}
        d = pr.get("DefaultObject")
        lt = pr.get("LinkedTo") if isinstance(pr.get("LinkedTo"), list) else []
        sp = pr.get("SubPins") if isinstance(pr.get("SubPins"), list) else []
        return {"owner": node_idx, "id": f"E{pin_idx}", "name": pr.get("PinName", name),
                "friendly": pr.get("PinFriendlyName", ""), "tooltip": pr.get("PinToolTip", ""),
                "dir": 1 if pr.get("Direction") == "EGPD_Output" else 0, "type": t,
                "default": pr.get("DefaultValue", ""), "autodefault": pr.get("AutogeneratedDefaultValue", ""),
                "defobj": d[1] if isinstance(d, tuple) else 0, "deftext": pr.get("DefaultTextValue", ""),
                "links": [x for x in (ref(v) for v in lt) if x], "subpins": [x for x in (ref(v) for v in sp) if x],
                "parent": ref(pr.get("ParentPin")), "passthru": None, "pguid": pr.get("PersistentGuid", ""),
                "bits": 1 if pr.get("bHidden") else 0}

    # ---------- naming
    def graph_name(self, outer):
        return self.k.ref(outer)

    def title(self, n):
        pr, c, k = n["props"], n["cls"], self.k

        def mref(key):
            m = pr.get(key)
            if isinstance(m, dict):
                nm = m.get("MemberName", "?")
                par = m.get("MemberParent")
                if isinstance(par, tuple) and par[1]:
                    return f"{oname(k, par[1])}::{nm}"
                return nm
            return "?"
        if c in ("K2Node_CallFunction", "K2Node_CallArrayFunction", "K2Node_CallParentFunction",
                 "K2Node_CommutativeAssociativeBinaryOperator", "K2Node_CallFunctionOnMember",
                 "K2Node_CallDataTableFunction", "K2Node_CallMaterialParameterCollectionFunction"):
            t = mref("FunctionReference")
            return ("Parent: " if c == "K2Node_CallParentFunction" else "") + t
        if c in ("K2Node_VariableGet", "K2Node_VariableSet"):
            return ("Get " if c.endswith("Get") else "Set ") + mref("VariableReference")
        if c == "K2Node_MacroInstance":
            g = pr.get("MacroGraphReference", {})
            mg = g.get("MacroGraph") if isinstance(g, dict) else None
            return "Macro " + (oname(k, mg[1]) if isinstance(mg, tuple) else "?")
        if c == "K2Node_ComponentBoundEvent":
            return f"BoundEvent {pr.get('ComponentPropertyName', '?')}.{pr.get('DelegatePropertyName', '?')}"
        if c == "K2Node_AsyncAction" or c == "K2Node_BaseAsyncTask":
            pc = pr.get("ProxyFactoryClass")
            return f"Async {oname(k, pc[1]) if isinstance(pc, tuple) else '?'}::{pr.get('ProxyFactoryFunctionName', '?')}"
        if c == "K2Node_Event":
            er = pr.get("EventReference")
            nm = er.get("MemberName") if isinstance(er, dict) else pr.get("EventSignatureName", "?")
            return f"Event {nm}"
        if c == "K2Node_CustomEvent":
            fl = pr.get("FunctionFlags", 0)
            rpc = ",".join(s for b, s in FUNC_FLAGS[:5] if fl & b)
            return f"CustomEvent {pr.get('CustomFunctionName', '?')}" + (f" [{rpc}]" if rpc else "")
        if c == "K2Node_FunctionEntry":
            sig = pr.get("SignatureName") or self.graph_name(n["outer"]).split(".")[-1]
            return f"Entry {sig}"
        if c == "K2Node_FunctionResult":
            return "Return"
        if c in ("K2Node_DynamicCast", "K2Node_ClassDynamicCast"):
            tt = pr.get("TargetType")
            return "Cast To " + (oname(k, tt[1]) if isinstance(tt, tuple) else "?")
        if c == "K2Node_Composite":
            bg = pr.get("BoundGraph")
            return "Collapsed " + (oname(k, bg[1]) if isinstance(bg, tuple) else "?")
        if c == "EdGraphNode_Comment":
            return "Comment: " + str(pr.get("NodeComment", ""))[:100]
        if c in ("K2Node_Literal",):
            o = pr.get("ObjectRef")
            return "Literal " + (oname(k, o[1]) if isinstance(o, tuple) else "?")
        if c == "K2Node_GetSubsystem":
            return c
        if c in ("K2Node_MakeStruct", "K2Node_BreakStruct", "K2Node_SetFieldsInStruct"):
            s = pr.get("StructType")
            if not isinstance(s, tuple):  # fall back to the struct pin's type
                sp = [p for p in n["pins"] if p["type"]["cat"] == "struct" and p["type"]["subobj"]]
                s = ("obj", sp[0]["type"]["subobj"]) if sp else None
            return c[7:] + " " + (oname(k, s[1]) if isinstance(s, tuple) else "?")
        if c in ("K2Node_SwitchEnum", "K2Node_GetEnumeratorName", "K2Node_EnumEquality", "K2Node_ForEachElementInEnum",
                 "K2Node_CastByteToEnum"):
            e = pr.get("Enum")
            return c[7:] + " " + (oname(k, e[1]) if isinstance(e, tuple) else "")
        if c == "K2Node_AddDelegate" or c == "K2Node_RemoveDelegate" or c == "K2Node_CallDelegate" \
                or c == "K2Node_AssignDelegate" or c == "K2Node_ClearDelegate":
            return c[7:] + " " + mref("DelegateReference")
        if c == "K2Node_CreateDelegate":
            return f"CreateDelegate {pr.get('SelectedFunctionName', '?')}"
        if c == "K2Node_InputAction":
            return f"InputAction {pr.get('InputActionName', '?')}"
        if c == "K2Node_InputKey":
            return f"InputKey {pr.get('InputKey', '?')}"
        if c == "K2Node_Tunnel":
            return "Tunnel " + ("in" if pr.get("bCanHaveOutputs") else "out")
        return c[7:] if c.startswith("K2Node_") else c

    def nid(self, n):
        return f"N{n['idx']}"

    def pin_type_str(self, t):
        s = t["cat"]
        if t["sub"]:
            s += ":" + t["sub"]
        if t["subobj"]:
            s += ":" + oname(self.k, t["subobj"])
        if t["array"]:
            s += "[]"
        if t["map"]:
            s += "{map}"
        if t["ref"]:
            s += "&"
        return s

    def default_str(self, p):
        if p["defobj"]:
            return opath(self.k, p["defobj"])
        if p["deftext"]:
            return repr(p["deftext"])
        if p["default"] != "":
            return repr(p["default"])
        return None

    def link_target(self, ref):
        nidx, pid = ref
        hit = self.pin_by_id.get((nidx, pid))
        if not hit:
            return f"N{nidx}.<pin?>"
        n, p = hit
        return f"{self.nid(n)}.{p['name']}"

    # ---------- output: full dump
    def dump(self):
        by_graph = {}
        for n in self.nodes.values():
            by_graph.setdefault(n["outer"], []).append(n)
        for g in sorted(by_graph, key=lambda x: self.graph_name(x)):
            print(f"\n## graph {self.graph_name(g)}  ({len(by_graph[g])} nodes)")
            for n in sorted(by_graph[g], key=lambda n: (n["props"].get("NodePosY", 0), n["props"].get("NodePosX", 0))):
                pr = n["props"]
                print(f"[{self.nid(n)}] {self.title(n)}   ({n['cls']} @{pr.get('NodePosX', 0)},{pr.get('NodePosY', 0)})")
                if pr.get("NodeComment") and n["cls"] != "EdGraphNode_Comment":
                    print(f"     // {pr['NodeComment']}")
                for p in n["pins"]:
                    if p["bits"] & 1 and not p["links"] and p["default"] == "" and not p["defobj"]:
                        continue  # hidden, unused
                    arrow = "<" if p["dir"] == 0 else ">"
                    line = f"   {arrow} {p['name']} ({self.pin_type_str(p['type'])})"
                    dv = self.default_str(p)
                    if dv is not None and not p["links"]:
                        line += f" = {dv}"
                    if p["links"]:
                        line += " -- " + ", ".join(self.link_target(l) for l in p["links"])
                    print(line)

    # ---------- output: exec flow
    def source_expr(self, p, depth=0, seen=None):
        """Expression for a data input pin: default value, or the producing node (pure nodes expanded)."""
        if not p["links"]:
            dv = self.default_str(p)
            return dv if dv is not None else "(unset)"
        parts = []
        for ref in p["links"]:
            hit = self.pin_by_id.get(ref)
            if not hit:
                parts.append("?")
                continue
            n, sp = hit
            if n["cls"] == "K2Node_Knot":  # reroute: follow its input
                ins = [x for x in n["pins"] if x["dir"] == 0]
                parts.append(self.source_expr(ins[0], depth, seen) if ins else "knot?")
                continue
            pure = not any(x["type"]["cat"] == "exec" for x in n["pins"])
            t = self.title(n)
            if pure and depth < 4:
                seen = seen or set()
                if n["idx"] in seen:
                    parts.append(f"{t}(...)")
                    continue
                seen = seen | {n["idx"]}
                args = []
                for x in n["pins"]:
                    if x["dir"] == 0 and x["type"]["cat"] != "exec" and not (x["bits"] & 1 and not x["links"]):
                        e = self.source_expr(x, depth + 1, seen)
                        if e not in ("(unset)",):
                            args.append(f"{x['name']}={e}")
                s = f"{t}({', '.join(args)})"
                outs = [x for x in n["pins"] if x["dir"] == 1]
                if len(outs) > 1:
                    s += "." + sp["name"]
                parts.append(s)
            else:
                parts.append(f"[{self.nid(n)} {t}].{sp['name']}")
        return " | ".join(parts)

    def flow(self):
        entries = [n for n in self.nodes.values()
                   if n["cls"] in ("K2Node_Event", "K2Node_CustomEvent", "K2Node_FunctionEntry", "K2Node_InputAction",
                                   "K2Node_InputKey", "K2Node_ComponentBoundEvent", "K2Node_ActorBoundEvent")
                   or (n["cls"] == "K2Node_Tunnel" and any(p["dir"] == 1 and p["type"]["cat"] == "exec" for p in n["pins"]))]
        entries.sort(key=lambda n: (self.graph_name(n["outer"]), self.title(n)))
        reached = set()
        for e in entries:
            print(f"\n### {self.graph_name(e['outer'])} :: [{self.nid(e)}] {self.title(e)}")
            outs = [p for p in e["pins"] if p["dir"] == 1 and p["type"]["cat"] != "exec" and not p["bits"] & 1 and p["name"] != "OutputDelegate"]
            if outs:
                print("    params: " + ", ".join(f"{p['name']}:{self.pin_type_str(p['type'])}" for p in outs))
            visited = set()
            self._walk(e, 1, visited)
            reached.update(visited)
        # exec chains that no event/entry reaches: the Blueprint compiler skips these (dead code)
        heads = [n for n in self.nodes.values() if n["idx"] not in reached and n not in entries
                 and any(p["dir"] == 0 and p["type"]["cat"] == "exec" for p in n["pins"])
                 and not any(p["dir"] == 0 and p["type"]["cat"] == "exec" and p["links"] for p in n["pins"])
                 and any(p["dir"] == 1 and p["type"]["cat"] == "exec" and p["links"] for p in n["pins"])]
        for h in sorted(heads, key=lambda n: (self.graph_name(n["outer"]), n["idx"])):
            print(f"\n### UNREACHABLE (not compiled) {self.graph_name(h['outer'])} :: chain starting at [{self.nid(h)} {self.title(h)}]")
            self._walk(h, 1, set(reached))

    def _walk(self, n, depth, visited):
        execs = [p for p in n["pins"] if p["dir"] == 1 and p["type"]["cat"] == "exec"]
        multi = len(execs) > 1
        for p in execs:
            if not p["links"]:
                if multi:
                    print("    " * depth + f"({p['name']}) -> (nothing)")
                continue
            for ref in p["links"]:
                hit = self.pin_by_id.get(ref)
                if not hit:
                    print("    " * depth + "-> ?")
                    continue
                m, mp = hit
                while m["cls"] == "K2Node_Knot":
                    nxt = [x for x in m["pins"] if x["dir"] == 1 and x["links"]]
                    if not nxt or not self.pin_by_id.get(nxt[0]["links"][0]):
                        break
                    m, mp = self.pin_by_id[nxt[0]["links"][0]]
                lab = f"({p['name']}) " if multi else ""
                entry_pin = f" via {mp['name']}" if mp["name"] not in ("execute", "exec", "Exec") else ""
                if m["idx"] in visited:
                    print("    " * depth + f"{lab}-> [{self.nid(m)} {self.title(m)}]{entry_pin}  (already shown)")
                    continue
                visited.add(m["idx"])
                args = []
                for x in m["pins"]:
                    if x["dir"] == 0 and x["type"]["cat"] != "exec" and not (x["bits"] & 1 and not x["links"]):
                        ex = self.source_expr(x)
                        if ex != "(unset)":
                            args.append(f"{x['name']}={ex}")
                print("    " * depth + f"{lab}-> [{self.nid(m)} {self.title(m)}]{entry_pin}" + (f"  {{{'; '.join(args)}}}" if args else ""))
                if depth < 60:
                    self._walk(m, depth + 1, visited)

    # ---------- output: summary
    def summary(self):
        k = self.k
        print(f"# {self.path.name}  (ue4={k.ue4}, {len(k.exports)} exports, {len(self.nodes)} graph nodes)")
        bp = None
        for i, (name, cls, outer, size, off) in enumerate(k.exports, 1):
            c = k.cname(cls)
            if outer == 0 and c.endswith("Blueprint") and not c.endswith("GeneratedClass"):
                bp = (i, name, c, size, off)
        if bp:
            i, name, c, size, off = bp
            props = read_props(Reader(k, off, off + size))
            pc = props.get("ParentClass")
            print(f"asset type: {c}; parent class: {opath(k, pc[1]) if isinstance(pc, tuple) else '?'}")
            if props.get("BlueprintDescription"):
                print("description:", props["BlueprintDescription"])
            vs = props.get("NewVariables", [])
            if vs:
                print("variables:")
            for v in vs if isinstance(vs, list) else []:
                if not isinstance(v, dict):
                    continue
                fl = v.get("PropertyFlags", 0) or 0
                tags = []
                if fl & CPF_NET:
                    tags.append("Replicated")
                if fl & CPF_REPNOTIFY or (v.get("RepNotifyFunc") not in (None, "None", "")):
                    tags.append(f"RepNotify={v.get('RepNotifyFunc')}")
                if fl & CPF_CONFIG:
                    tags.append("Config")
                if fl & CPF_EDIT:
                    tags.append("Editable")
                vt = v.get("VarType")
                ts = self.pin_type_str(vt) if isinstance(vt, dict) else "?"
                dv = v.get("DefaultValue", "")
                print(f"  {v.get('VarName')}: {ts}" + (f"  [{', '.join(tags)}]" if tags else "")
                      + (f"  default={dv!r}" if dv not in ("", None) else ""))
        evs = [n for n in self.nodes.values() if n["cls"] in ("K2Node_Event", "K2Node_CustomEvent")]
        if evs:
            print("events:", "; ".join(sorted(self.title(n) for n in evs)))
        graphs = sorted({self.graph_name(n["outer"]) for n in self.nodes.values()})
        print("graphs:", ", ".join(g.split(".")[-1] for g in graphs))
        fentries = [n for n in self.nodes.values() if n["cls"] == "K2Node_FunctionEntry"]
        for n in fentries:
            fl = n["props"].get("ExtraFlags", 0) or 0
            fs = ",".join(s for b, s in FUNC_FLAGS if fl & b)
            print(f"  function {self.graph_name(n['outer']).split('.')[-1]}" + (f" [{fs}]" if fs else ""))
        macros = sorted({self.title(n) for n in self.nodes.values() if n["cls"] == "K2Node_MacroInstance"})
        if macros:
            print("macros used:", ", ".join(m[6:] for m in macros))
        calls = {}
        for n in self.nodes.values():
            if "FunctionReference" in n["props"]:
                t = self.title(n)
                calls[t] = calls.get(t, 0) + 1
        if calls:
            print("calls:", ", ".join(f"{t}x{c}" if c > 1 else t for t, c in sorted(calls.items())))
        casts = sorted({self.title(n)[8:] for n in self.nodes.values() if n["cls"] == "K2Node_DynamicCast"})
        if casts:
            print("casts to:", ", ".join(casts))
        comps = [(name, k.cname(cls)) for name, cls, o, s, f in k.exports if k.cname(cls) == "SCS_Node"]
        for i, (name, cls, outer, size, off) in enumerate(k.exports, 1):
            if k.cname(cls) == "SCS_Node":
                pr = read_props(Reader(k, off, off + size))
                cc = pr.get("ComponentClass")
                print(f"  component {pr.get('InternalVariableName', name)}: {oname(k, cc[1]) if isinstance(cc, tuple) else '?'}")
        deps = sorted({k.imports[j][3] for j in range(len(k.imports)) if k.imports[j][2] == 0})
        print("imported packages:", ", ".join(deps))
        comments = [n["props"].get("NodeComment") for n in self.nodes.values() if n["cls"] == "EdGraphNode_Comment"]
        if comments:
            print("comment boxes:", " | ".join(str(c).replace("\n", " ")[:80] for c in comments if c))
        for name, cls, outer, size, off in k.exports:
            if name.startswith("Default__"):
                try:
                    pr = read_props(Reader(k, off, off + size))
                except ParseError as e:
                    print(f"class defaults: unparsed ({e})")
                    continue
                print(f"class defaults ({name}, only non-default values are saved):")
                for pn, pv in pr.items():
                    if isinstance(pv, tuple) and pv[0] == "obj":
                        pv = opath(k, pv[1])
                    print(f"  {pn} = {pv!r}"[:300])

    # ---------- self-test
    def check(self):
        asym = 0
        total = 0
        for n in self.nodes.values():
            for p in n["pins"]:
                for ref in p["links"]:
                    total += 1
                    hit = self.pin_by_id.get(ref)
                    if not hit or not any(l == (n["idx"], p["id"]) for l in hit[1]["links"]):
                        asym += 1
        print(f"{self.path.name}: nodes={len(self.nodes)} parse_errors={len(self.errors)} links={total} asymmetric={asym}")
        for e in self.errors[:10]:
            print("   ", e)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    g = Graphs(sys.argv[1])
    mode = sys.argv[2] if len(sys.argv) > 2 else ""
    if mode == "--flow":
        g.flow()
    elif mode == "--summary":
        g.summary()
    elif mode == "--check":
        g.check()
    else:
        g.dump()
    if g.errors and mode != "--check":
        print(f"\n!! {len(g.errors)} node(s) not fully parsed (first: {g.errors[0]})", file=sys.stderr)


if __name__ == "__main__":
    main()

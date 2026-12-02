"""Shared node layout for UT4 Blueprint graphs: ONE arrangement used by the picture and by the saved Blueprint.

  bp_graph_image.py  draws the result as an SVG.
  bp_organize.py     writes the same positions into the Blueprint file (NodePosX / NodePosY).

So an organized Blueprint opened in the editor and the image of the same Blueprint show the same arrangement.
Pure functions over the parsed graph (bp_graph_dump.Graphs); this module never writes anything. Standard library only.

Arrangement, per graph:
  - one group per event or function entry: execution runs left to right, data nodes sit left of and below the node
    that uses them; the groups are stacked top to bottom in the order of the saved NodePosY of their entries;
  - then a group for connected nodes that no entry reaches, then one shelf of nodes with no connection at all;
  - comment boxes are parked below everything (they no longer surround their nodes) and a warning says so.
Every position is a multiple of GRID (the editor's snap grid), so a second run changes nothing.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir; the script folder is ours
from bp_graph_dump import oname  # noqa: E402

ENTRY = ("K2Node_Event", "K2Node_CustomEvent", "K2Node_FunctionEntry", "K2Node_InputAction", "K2Node_InputKey",
         "K2Node_ComponentBoundEvent", "K2Node_ActorBoundEvent")
OPERATORS = {"Concat_StrStr": "Append", "BooleanAND": "AND", "BooleanOR": "OR", "Not_PreBool": "NOT"}
SYMBOLS = (("EqualEqual_", "=="), ("NotEqual_", "!="), ("GreaterEqual_", ">="), ("LessEqual_", "<="),
           ("Greater_", ">"), ("Less_", "<"), ("Add_", "+"), ("Subtract_", "-"), ("Multiply_", "*"),
           ("Divide_", "/"))

# Node geometry in editor units. Calibrated 2026-12-01 against a screenshot of HudTest in the UT4 editor (the scale came
# from two nodes of known saved position: 256 units = 347 px). Estimates, not the editor's real layout code.
TITLE_H, SUB_H, ROW_H, GAP_X, GAP_Y, MARGIN = 26, 17, 26, 70, 32, 40
PAD_W = 28                   # width the editor adds around the pin labels of a normal node
EXTRA_ROW = 22               # an unconnected Vector / class / enum input draws its editor on a second line
BIG_H, BIG_BASE, BIG_CHAR = 73, 85, 29  # compact nodes (LEN, GET, ==): height; width = base + per title character
PILL_W = 130                 # a variable-get "pill" (Words, Rest) is at least this wide
WIDGET_W = {"struct": 150, "class": 200, "enum": 200}  # width of those second-line editors
TWO_LINE_STRUCTS = ("Vector", "Vector2D", "Rotator", "Quat")
# Functions the editor draws as a compact node with a big title. Seen in the screenshot: Len, Array_Length, Array_Get
# (K2Node_GetArrayItem), BooleanAND and the comparison symbols. The rest of this list is from memory of the UE4
# sources and not confirmed here; a missing entry only makes the box a little too wide, never overlapping.
COMPACT_TITLES = {"Len": "LEN", "Array_Length": "LENGTH", "Array_Get": "GET", "BooleanAND": "AND",
                  "BooleanOR": "OR", "Not_PreBool": "NOT", "BooleanXOR": "XOR"}
GRID = 16                   # the editor snaps node positions to this grid
GROUP_HEAD, GROUP_GAP = 48, 96  # space for a group's label; space between two groups (the next label fits in it)
SHELF_WIDTH = 1920           # the row of unconnected nodes wraps at this width
COMMENT_CLASS = "EdGraphNode_Comment"


def text_width(s, size=12):
    return int(len(s) * size * 0.56) + 1


def clip(s, n=46):
    s = s.replace("\r", " ").replace("\n", " ")
    return s if len(s) <= n else s[:n - 3] + "..."


def snap(v):
    return int(v // GRID + (1 if v % GRID >= GRID / 2 else 0)) * GRID


def snap_up(v):
    return -(-int(v) // GRID) * GRID


class Box:
    """Drawable form of one node: titles, colour, visible pins and size."""

    def __init__(self, g, n):
        self.n, self.idx = n, n["idx"]
        c = n["cls"]
        full = g.title(n)
        sub = ""
        if "::" in full:
            owner, full = full.split("::", 1)
            sub = owner[7:] if owner.startswith("Parent: ") else owner
            if owner.startswith("Parent: "):
                full = "Parent: " + full
            elif c.startswith("K2Node_Call") and c != "K2Node_CallParentFunction":
                # the editor shows no subtitle on a static library function, "Target is <Class>" on a member call
                sub = "" if owner.endswith("Library") else f"Target is {owner}"
        elif c == "K2Node_CallParentFunction":
            sub = "parent class"
        symbol = next((s for p, s in SYMBOLS if full.startswith(p)), None)
        title = OPERATORS.get(full) or symbol or full
        big = COMPACT_TITLES.get(full) or symbol or ("GET" if c == "K2Node_GetArrayItem" else None)
        if c == "K2Node_IfThenElse":
            title = "Branch"
        if c == "K2Node_MacroInstance":
            title, sub = full.replace("Macro ", ""), "macro"
        self.exec_node = any(p["type"]["cat"] == "exec" for p in n["pins"])
        knot = c == "K2Node_Knot"  # reroute point: a small connector with no text
        self.compact = knot or c in ("K2Node_VariableGet", "K2Node_Self")
        if knot:
            title = sub = ""
        if c in ("K2Node_VariableGet", "K2Node_VariableSet") and sub.startswith(("Get ", "Set ")):
            verb, sub = sub.split(" ", 1)  # member variable: "Set UTGameMode::bIsInstagib" was split at "::"
            title = f"{verb} {title}"
        self.big = bool(big) and not self.compact and c not in ENTRY  # compact node with a big title in the middle
        if self.big:
            title, sub = big, ""
        self.title, self.sub = title, sub
        if c in ENTRY:
            self.color = "#8c1c1c"
        elif c in ("K2Node_VariableGet", "K2Node_VariableSet", "K2Node_Self"):
            self.color = "#2f4f4f"
        elif c in ("K2Node_IfThenElse", "K2Node_MacroInstance", "K2Node_DynamicCast"):
            self.color = "#55585e" if c != "K2Node_DynamicCast" else "#0f6a6e"
        elif c == "K2Node_CallParentFunction":
            self.color = "#9a5a14"
        else:
            self.color = "#1f5f99" if self.exec_node else "#3f6e32"

        self.ins, self.outs, self.kinds = [], [], {}
        for p in n["pins"]:
            linked = bool(p["links"])
            if p["bits"] & 1 and not linked:
                continue
            if p["name"] == "OutputDelegate" and not linked:
                continue
            label = p["name"]
            if p["type"]["cat"] == "exec":
                label = {"execute": "", "then": "True" if c == "K2Node_IfThenElse" else "",
                         "else": "False", "Exec": ""}.get(label, label)
            elif label == "self":
                label = "" if self.compact else "Target"
            elif label == "Output_Get":
                label = ""
            elif label == "ReturnValue":
                label = "Return Value"
            if knot or self.big or (self.compact and p["dir"] == 1):
                label = ""
            value = None
            if p["dir"] == 0 and not linked and p["type"]["cat"] != "exec":
                if p["defobj"]:
                    value = oname(g.k, p["defobj"])
                elif p["deftext"]:
                    value = str(p["deftext"])
                elif p["default"] != "":
                    value = p["default"]
                if value is not None:
                    value = "'" + clip(value, 40) + "'" if p["type"]["cat"] in ("string", "text") else clip(value)
            kind = None  # an unconnected input whose editor sits on a second line adds EXTRA_ROW
            if p["dir"] == 0 and not linked:
                t = p["type"]
                if t["cat"] == "struct" and oname(g.k, t["subobj"]) in TWO_LINE_STRUCTS:
                    kind = "struct"
                elif t["cat"] == "class":
                    kind = "class"
                elif t["cat"] == "byte" and t["subobj"]:
                    kind = "enum"
            (self.ins if p["dir"] == 0 else self.outs).append((p, label, value))
            self.kinds[p["id"]] = kind

        # the two sides are separate stacks (inputs left, outputs right); each pin's top offset inside its stack
        self.off, stack, left_w, right_w = {}, [0, 0], 0, 0
        for side, pins in ((0, self.ins), (1, self.outs)):
            for p, label, value in pins:
                kind = self.kinds[p["id"]]
                self.off[p["id"]] = stack[side]
                stack[side] += ROW_H + (EXTRA_ROW if kind else 0)
                w = text_width(label, 11) + (text_width(value, 11) + 14 if value and not kind else 0) + 18
                if kind:
                    w = max(w, WIDGET_W[kind] + 18)
                if side == 0:
                    left_w = max(left_w, w)
                else:
                    right_w = max(right_w, w)
        self.stack = max(stack[0], stack[1], ROW_H)
        self.side_stack = stack
        row_w = left_w + right_w + 16
        self.head = TITLE_H + (SUB_H if self.sub else 0)
        if self.compact:
            self.head = 0
            self.w = max(text_width(self.title) + (52 if self.ins else 34), row_w, 90, PILL_W)
            self.h = self.stack + 8
            if knot:
                self.w = 20  # both pins sit on the centre: drawn as one dot
        elif self.big:
            self.head = 0
            self.w = max(BIG_BASE + BIG_CHAR * len(self.title), row_w)
            self.h = max(BIG_H, self.stack + 8)
        else:
            self.w = max(text_width(self.title, 13) + 24, text_width(self.sub, 10) + 24, row_w + PAD_W, 110)
            self.h = self.head + self.stack + 8
        self.x = self.y = 0

    def anchor(self, pin_id):
        for side, pins in ((0, self.ins), (1, self.outs)):
            for p, _, _ in pins:
                if p["id"] == pin_id:
                    top = self.head + 4 + self.off[pin_id]
                    if self.big:  # a compact node centres each pin stack
                        top = (self.h - self.side_stack[side]) / 2 + self.off[pin_id]
                    return (self.x + (10 if side == 0 else self.w - 10), self.y + top + ROW_H / 2)
        return None


def edges(boxes):
    """(source box, source pin, target box, target pin) for every link inside this set, output to input."""
    for b in boxes.values():
        for p, _, _ in b.outs:
            for node_idx, pin_id in p["links"]:
                t = boxes.get(node_idx)
                if t:
                    q = next((x for x, _, _ in t.ins if x["id"] == pin_id), None)
                    if q:
                        yield b, p, t, q


def members(g, entry, taken):
    """Node indexes for one group: everything execution reaches from the entry, plus the data nodes feeding it."""
    found, todo = [], [entry["idx"]]
    while todo:
        i = todo.pop(0)
        if i in found or i in taken:
            continue
        found.append(i)
        for p in g.nodes[i]["pins"]:
            if p["dir"] == 1 and p["type"]["cat"] == "exec":
                todo += [ref[0] for ref in p["links"] if ref[0] in g.nodes]
    todo = list(found)
    while todo:
        i = todo.pop(0)
        for p in g.nodes[i]["pins"]:
            if p["dir"] == 0 and p["type"]["cat"] != "exec":
                for node_idx, _ in p["links"]:
                    n = g.nodes.get(node_idx)
                    pure = n and not any(x["type"]["cat"] == "exec" for x in n["pins"])
                    # an event wired in by a delegate (Bind Event) keeps its own group and its own chain
                    entry = n and n["cls"] in ENTRY and p["type"]["cat"] != "delegate"
                    if (pure or entry) and node_idx not in found and node_idx not in taken:
                        found.append(node_idx)
                        todo.append(node_idx)
    return found


def auto_layout(boxes):
    """Layered layout: column = longest path from a source; data nodes move right next to their first consumer."""
    es = list(edges(boxes))
    preds, succs = {i: [] for i in boxes}, {i: [] for i in boxes}
    for s, p, t, _ in es:
        preds[t.idx].append((s.idx, p["type"]["cat"] == "exec"))
        succs[s.idx].append(t.idx)
    col = {i: 0 for i in boxes}
    for _ in range(len(boxes)):  # bounded relaxation, so a cycle cannot hang it
        changed = False
        for s, _, t, _ in es:
            if col[t.idx] < col[s.idx] + 1 <= len(boxes):
                col[t.idx] = col[s.idx] + 1
                changed = True
        if not changed:
            break
    for i in sorted(boxes, key=lambda i: -col[i]):
        if not boxes[i].exec_node and succs[i]:
            col[i] = max(col[i], min(col[j] for j in succs[i]) - 1)

    columns = sorted(set(col.values()))
    x = MARGIN
    for c in columns:
        group = [b for i, b in boxes.items() if col[i] == c]
        width = max(b.w for b in group)
        for b in group:
            b.x = x + width - b.w if not b.exec_node else x
        x += width + GAP_X

    placed = []

    def settle(b, want):
        b.y = want
        while True:
            hit = [o for o in placed if o.x < b.x + b.w + 20 and b.x < o.x + o.w + 20
                   and o.y < b.y + b.h + GAP_Y and b.y < o.y + o.h + GAP_Y]
            if not hit:
                break
            b.y = max(o.y + o.h for o in hit) + GAP_Y
        placed.append(b)

    for i in sorted((i for i in boxes if boxes[i].exec_node), key=lambda i: (col[i], i)):
        up = [boxes[s].y for s, is_exec in preds[i] if is_exec]
        settle(boxes[i], min(up) if up else 0)
    for i in sorted((i for i in boxes if not boxes[i].exec_node), key=lambda i: (-col[i], i)):
        down = [boxes[j] for j in succs[i] if boxes[j] in placed]
        settle(boxes[i], min(o.y + (o.h + GAP_Y if o.exec_node else 0) for o in down) if down else 0)


def _place(boxes, left, top):
    """Move a laid-out group so that its top-left corner is (left, top), every node on the grid. Returns its height."""
    x0, y0 = min(b.x for b in boxes.values()), min(b.y for b in boxes.values())
    for b in boxes.values():
        b.x, b.y = snap(left + b.x - x0), snap(top + b.y - y0)
    return max(b.y + b.h for b in boxes.values()) - top


def organize(g):
    """The arrangement of every node of the file.

    Returns {"graphs": [{"name", "groups": [(title, {node idx: Box})], "comments": [(x, y, w, h, text)]}],
             "positions": {node idx: (x, y)}, "comment_positions": {node idx: (x, y)}, "warnings": [str]}.
    Every node (comment boxes included) of every graph gets a position. Each Box carries its final x, y."""
    out = {"graphs": [], "positions": {}, "comment_positions": {}, "warnings": []}
    for outer in sorted({n["outer"] for n in g.nodes.values()}, key=g.graph_name):
        short = g.graph_name(outer).split(".")[-1]
        nodes = {i: n for i, n in g.nodes.items() if n["outer"] == outer}
        comments = [n for n in nodes.values() if n["cls"] == COMMENT_CLASS]
        nodes = {i: n for i, n in nodes.items() if n["cls"] != COMMENT_CLASS}
        linked = {i for i, n in nodes.items() if any(p["links"] for p in n["pins"])}
        groups, taken, top = [], set(), GROUP_HEAD

        def add(title, ids):
            nonlocal top
            boxes = {i: Box(g, g.nodes[i]) for i in ids}
            auto_layout(boxes)
            top += snap_up(_place(boxes, 0, top)) + GROUP_GAP
            groups.append((title, boxes))

        entries = sorted((n for n in nodes.values() if n["cls"] in ENTRY or n["cls"] == "K2Node_Tunnel"),
                         key=lambda n: (n["props"].get("NodePosY", 0), n["props"].get("NodePosX", 0), n["idx"]))
        for e in entries:
            if not any(p["dir"] == 1 and p["type"]["cat"] == "exec" and p["links"] for p in e["pins"]):
                continue
            found = [i for i in members(g, e, taken) if i in nodes]
            if not found:  # an earlier group already took this entry as a data source
                continue
            taken.update(found)
            add(f"{short}  /  {g.title(e)}", found)
        rest = sorted(i for i in linked if i not in taken)
        if rest:
            taken.update(rest)
            add(f"{short}  /  Connected nodes that no entry reaches", rest)
        alone = sorted(i for i in nodes if i not in taken)
        if alone:  # a shelf: rows of boxes that wrap at SHELF_WIDTH
            boxes, x, y, row_h = {}, 0, top, 0
            for i in alone:
                b = Box(g, nodes[i])
                if x and x + b.w > SHELF_WIDTH:
                    x, y, row_h = 0, y + row_h + GAP_Y, 0
                b.x, b.y = snap(x), snap(y)
                x, row_h = b.x + b.w + GAP_X, max(row_h, b.h)
                boxes[i] = b
            top = snap_up(y + row_h) + GROUP_GAP
            groups.append((f"{short}  /  Nodes with no connection", boxes))
        parked = []
        if comments:
            x = 0
            for c in comments:  # comment boxes keep their size; they no longer surround anything
                pr = c["props"]
                w, h = pr.get("NodeWidth", 400), pr.get("NodeHeight", 100)
                parked.append((snap(x), top, w, h, str(pr.get("NodeComment", ""))))
                out["comment_positions"][c["idx"]] = (snap(x), top)
                x += w + GAP_X
            out["warnings"].append(f"{short}: {len(comments)} comment box(es) moved below the nodes "
                                   f"(they no longer surround the nodes they described)")
        for _, boxes in groups:
            out["positions"].update({i: (b.x, b.y) for i, b in boxes.items()})
        out["graphs"].append({"name": short, "groups": groups, "comments": parked})
    return out

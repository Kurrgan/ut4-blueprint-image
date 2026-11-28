"""Read-only: draw the node graphs of an editor-saved UT4 Blueprint .uasset as an SVG image, without the editor.

Usage:
  python -B -I bp_graph_image.py <file.uasset> <out.svg> [--saved-layout]

One panel per entry (event or function entry) that has something connected to it. By default nodes are arranged
automatically (execution left to right, data nodes left of and below their consumers), because graphs generated
from code are saved on a plain grid. --saved-layout uses the positions stored in the file instead (one panel per
graph, comment boxes included), for graphs that were laid out by hand in the editor.

The drawing resembles the editor but is not a screenshot of it. Parsing comes from bp_graph_dump.py, so the same
limits apply (cooked assets have no graphs). The input is untrusted data: run with -I. Standard library only.
"""
import sys
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir; tools/ is ours
from bp_graph_dump import Graphs, oname  # noqa: E402

ENTRY = ("K2Node_Event", "K2Node_CustomEvent", "K2Node_FunctionEntry", "K2Node_InputAction", "K2Node_InputKey",
         "K2Node_ComponentBoundEvent", "K2Node_ActorBoundEvent")
PIN_COLOR = {"exec": "#ffffff", "bool": "#a01818", "int": "#1ee0a8", "float": "#9be83c", "string": "#f315d0",
             "text": "#e87ca0", "name": "#c08cf0", "object": "#20a0f0", "class": "#6a30c0", "struct": "#1e5ac8",
             "byte": "#106e66", "delegate": "#ff5050"}
OPERATORS = {"Concat_StrStr": "Append", "BooleanAND": "AND", "BooleanOR": "OR", "Not_PreBool": "NOT"}
SYMBOLS = (("EqualEqual_", "=="), ("NotEqual_", "!="), ("GreaterEqual_", ">="), ("LessEqual_", "<="),
           ("Greater_", ">"), ("Less_", "<"), ("Add_", "+"), ("Subtract_", "-"), ("Multiply_", "*"),
           ("Divide_", "/"))
TITLE_H, SUB_H, ROW_H, GAP_X, GAP_Y, MARGIN = 24, 15, 20, 70, 26, 40


def text_width(s, size=12):
    return int(len(s) * size * 0.56) + 1


def clip(s, n=46):
    s = s.replace("\r", " ").replace("\n", " ")
    return s if len(s) <= n else s[:n - 3] + "..."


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
        elif c == "K2Node_CallParentFunction":
            sub = "parent class"
        title = OPERATORS.get(full) or next((s for p, s in SYMBOLS if full.startswith(p)), full)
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

        self.ins, self.outs = [], []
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
                label = "Return"
            if knot or (self.compact and p["dir"] == 1):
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
            (self.ins if p["dir"] == 0 else self.outs).append((p, label, value))

        rows = max(len(self.ins), len(self.outs), 1)
        row_w = 0
        for i in range(rows):
            left = right = 0
            if i < len(self.ins):
                _, label, value = self.ins[i]
                left = text_width(label, 11) + (text_width(value, 11) + 14 if value else 0) + 18
            if i < len(self.outs):
                right = text_width(self.outs[i][1], 11) + 18
            row_w = max(row_w, left + right + 16)
        self.head = TITLE_H + (SUB_H if self.sub else 0)
        if self.compact:
            self.head = 0
            self.w = max(text_width(self.title) + (52 if self.ins else 34), row_w, 90)
            self.h = rows * ROW_H + 8
            if knot:
                self.w = 20  # both pins sit on the centre: drawn as one dot
        else:
            self.w = max(text_width(self.title, 13) + 24, text_width(self.sub, 10) + 24, row_w, 110)
            self.h = self.head + rows * ROW_H + 8
        self.x = self.y = 0

    def anchor(self, pin_id):
        for side, pins in ((0, self.ins), (1, self.outs)):
            for i, (p, _, _) in enumerate(pins):
                if p["id"] == pin_id:
                    return (self.x + (10 if side == 0 else self.w - 10),
                            self.y + self.head + 4 + i * ROW_H + ROW_H / 2)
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
    """Node indexes for one panel: everything execution reaches from the entry, plus the data nodes feeding it."""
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
                    if (pure or (n and n["cls"] in ENTRY)) and node_idx not in found and node_idx not in taken:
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


def draw_panel(g, boxes, comments, title):
    items = list(boxes.values())
    xs = [b.x for b in items] + [c[0] for c in comments]
    ys = [b.y for b in items] + [c[1] for c in comments]
    x0, y0 = min(xs), min(ys)
    for b in items:
        b.x, b.y = b.x - x0 + MARGIN, b.y - y0 + 56
    comments = [(x - x0 + MARGIN, y - y0 + 56, w, h, t) for x, y, w, h, t in comments]
    width = max([b.x + b.w for b in items] + [c[0] + c[2] for c in comments]) + MARGIN
    height = max([b.y + b.h for b in items] + [c[1] + c[3] for c in comments]) + MARGIN
    width = max(width, text_width(title, 20) + 2 * MARGIN)
    out = [f'<text x="{MARGIN}" y="34" class="panel">{escape(title)}</text>']
    for x, y, w, h, t in comments:
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#ffffff" fill-opacity="0.06" '
                   f'stroke="#888"/><text x="{x + 8}" y="{y + 18}" class="title">{escape(clip(t, 90))}</text>')
    wires = []
    for s, p, t, q in edges(boxes):
        a, b = s.anchor(p["id"]), t.anchor(q["id"])
        bend = max(30, abs(b[0] - a[0]) * 0.4)
        cat = p["type"]["cat"]
        wires.append(f'<path d="M{a[0]},{a[1]} C{a[0] + bend},{a[1]} {b[0] - bend},{b[1]} {b[0]},{b[1]}" '
                     f'fill="none" stroke="{PIN_COLOR.get(cat, "#999999")}" '
                     f'stroke-width="{3 if cat == "exec" else 1.7}" stroke-opacity="0.85"/>')
    out += wires
    for b in items:
        if b.n["cls"] == "K2Node_Knot":
            pins = b.ins or b.outs
            if pins:
                px, py = b.anchor(pins[0][0]["id"])
                colour = PIN_COLOR.get(pins[0][0]["type"]["cat"], "#999999")
                out.append(f'<circle cx="{px}" cy="{py}" r="5" fill="{colour}">'
                           f'<title>N{b.idx} reroute</title></circle>')
            continue
        out.append(f'<g><title>N{b.idx} {escape(g.title(b.n))}</title>'
                   f'<rect x="{b.x}" y="{b.y}" width="{b.w}" height="{b.h}" rx="7" fill="#16181b" '
                   f'fill-opacity="0.93" stroke="#000"/>')
        if b.compact:
            left = b.x + (24 if b.ins else 10)  # keep the label clear of a target pin
            out.append(f'<text x="{left}" y="{b.y + b.h / 2 + 4}" class="pin">{escape(b.title)}</text>')
        else:
            out.append(f'<path d="M{b.x},{b.y + b.head} v{-b.head + 7} q0,-7 7,-7 h{b.w - 14} q7,0 7,7 '
                       f'v{b.head - 7} z" fill="{b.color}"/>'
                       f'<text x="{b.x + 10}" y="{b.y + 17}" class="title">{escape(b.title)}</text>')
            if b.sub:
                out.append(f'<text x="{b.x + 10}" y="{b.y + 31}" class="sub">{escape(b.sub)}</text>')
        for side, pins in ((0, b.ins), (1, b.outs)):
            for p, label, value in pins:
                px, py = b.anchor(p["id"])
                cat = p["type"]["cat"]
                colour = PIN_COLOR.get(cat, "#999999")
                fill = colour if p["links"] else "none"
                if cat == "exec":
                    out.append(f'<path d="M{px - 5},{py - 6} h5 l6,6 l-6,6 h-5 z" fill="{fill}" stroke="{colour}"/>')
                elif p["type"]["array"]:
                    out.append(f'<rect x="{px - 4.5}" y="{py - 4.5}" width="9" height="9" fill="{fill}" '
                               f'stroke="{colour}" stroke-width="1.5"/>')
                else:
                    out.append(f'<circle cx="{px}" cy="{py}" r="4.5" fill="{fill}" stroke="{colour}" '
                               f'stroke-width="1.5"/>')
                if side == 0:
                    out.append(f'<text x="{px + 10}" y="{py + 4}" class="pin">{escape(label)}</text>')
                    if value is not None:
                        vx = px + 10 + (text_width(label, 11) + 6 if label else 0)
                        out.append(f'<rect x="{vx}" y="{py - 8}" width="{text_width(value, 11) + 8}" height="16" '
                                   f'rx="3" fill="#2c3036"/><text x="{vx + 4}" y="{py + 4}" class="value">'
                                   f'{escape(value)}</text>')
                elif label:
                    out.append(f'<text x="{px - 10}" y="{py + 4}" class="pin" text-anchor="end">'
                               f'{escape(label)}</text>')
        out.append("</g>")
    return out, width, height


def panels(g, saved):
    by_title = lambda n: (g.graph_name(n["outer"]), n["props"].get("NodePosY", 0), n["idx"])
    if saved:
        for graph in sorted({n["outer"] for n in g.nodes.values()}, key=g.graph_name):
            nodes = [n for n in g.nodes.values() if n["outer"] == graph]
            boxes, comments = {}, []
            for n in nodes:
                pr = n["props"]
                if n["cls"] == "EdGraphNode_Comment":
                    comments.append((pr.get("NodePosX", 0), pr.get("NodePosY", 0), pr.get("NodeWidth", 400),
                                     pr.get("NodeHeight", 100), str(pr.get("NodeComment", ""))))
                    continue
                b = Box(g, n)
                b.x, b.y = pr.get("NodePosX", 0), pr.get("NodePosY", 0)
                boxes[n["idx"]] = b
            if any(b.exec_node and any(p["links"] for p, _, _ in b.ins + b.outs) for b in boxes.values()):
                yield g.graph_name(graph).split(".")[-1], boxes, comments
        return
    taken = set()
    for e in sorted((n for n in g.nodes.values() if n["cls"] in ENTRY or n["cls"] == "K2Node_Tunnel"), key=by_title):
        if not any(p["dir"] == 1 and p["type"]["cat"] == "exec" and p["links"] for p in e["pins"]):
            continue
        found = members(g, e, taken)
        taken.update(found)
        boxes = {i: Box(g, g.nodes[i]) for i in found}
        auto_layout(boxes)
        yield f"{g.graph_name(e['outer']).split('.')[-1]}  /  {g.title(e)}", boxes, []
    left = [i for i, n in g.nodes.items() if i not in taken and n["cls"] != "EdGraphNode_Comment"
            and any(p["links"] for p in n["pins"])]
    if left:
        boxes = {i: Box(g, g.nodes[i]) for i in left}
        auto_layout(boxes)
        yield "Connected nodes that no entry reaches", boxes, []


def main():
    args = [a for a in sys.argv[1:] if a != "--saved-layout"]
    if len(args) != 2:
        sys.exit(__doc__)
    src, dst = Path(args[0]), Path(args[1])
    if dst.suffix.lower() != ".svg":
        sys.exit("output must be an .svg file")
    g = Graphs(src)
    body, y, width, drawn = [], 70, 0, 0
    for title, boxes, comments in panels(g, "--saved-layout" in sys.argv):
        part, w, h = draw_panel(g, boxes, comments, title)
        body.append(f'<g transform="translate(0,{y})"><rect x="12" y="0" width="{{W}}" height="{h}" rx="10" '
                    f'fill="#262a30"/>' + "".join(part) + "</g>")
        y += h + 24
        width = max(width, w)
        drawn += len(boxes)
    if not body:
        sys.exit("nothing to draw (no connected graph nodes)")
    width += 24
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{y}" viewBox="0 0 {width} {y}">',
           "<style>text{font-family:Segoe UI,Arial,sans-serif;fill:#e8e8e8}.head{font-size:28px;font-weight:600}"
           ".panel{font-size:20px;font-weight:600}.title{font-size:13px;font-weight:600}"
           ".sub{font-size:10px;fill:#c9d2da}.pin{font-size:11px}.value{font-size:11px;fill:#ffd98a}</style>",
           f'<rect width="{width}" height="{y}" fill="#1b1e22"/>',
           f'<text x="24" y="44" class="head">{escape(src.stem)}</text>']
    svg += [b.replace('width="{W}"', f'width="{width - 24}"', 1) for b in body]
    svg.append("</svg>")
    dst.write_text("\n".join(svg), encoding="utf-8")
    print(f"{dst}: {width}x{y}, {len(body)} panel(s), {drawn} of {len(g.nodes)} nodes drawn")
    if g.errors:
        print(f"!! {len(g.errors)} node(s) not fully parsed (first: {g.errors[0]})", file=sys.stderr)


if __name__ == "__main__":
    main()

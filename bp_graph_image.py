"""Read-only: draw the node graphs of an editor-saved UT4 Blueprint .uasset as an SVG image, without the editor.

Usage:
  python -B -I bp_graph_image.py <file.uasset> <out.svg> [--saved-layout]

One panel per graph. By default the nodes are arranged by bp_layout.py (execution left to right, data nodes left of
and below their consumers, one labelled group per event or function entry), because graphs generated from code are
saved on a plain grid. bp_organize.py writes that same arrangement into the Blueprint, so the editor and this image
then agree. --saved-layout draws the positions stored in the file instead (comment boxes included), for graphs that
were laid out by hand in the editor.

The drawing resembles the editor but is not a screenshot of it. Parsing comes from bp_graph_dump.py, so the same
limits apply (cooked assets have no graphs). The input is untrusted data: run with -I. Standard library only.
"""
import sys
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir; the script folder is ours
from bp_graph_dump import Graphs  # noqa: E402
from bp_layout import COMMENT_CLASS, MARGIN, Box, clip, edges, organize, text_width  # noqa: E402

PIN_COLOR = {"exec": "#ffffff", "bool": "#a01818", "int": "#1ee0a8", "float": "#9be83c", "string": "#f315d0",
             "text": "#e87ca0", "name": "#c08cf0", "object": "#20a0f0", "class": "#6a30c0", "struct": "#1e5ac8",
             "byte": "#106e66", "delegate": "#ff5050"}


def draw_panel(g, boxes, comments, title, labels=()):
    items = list(boxes.values())
    xs = [b.x for b in items] + [c[0] for c in comments] + [lab[0] for lab in labels]
    ys = [b.y for b in items] + [c[1] for c in comments] + [lab[1] - 26 for lab in labels]
    x0, y0 = min(xs), min(ys)
    for b in items:
        b.x, b.y = b.x - x0 + MARGIN, b.y - y0 + 56
    comments = [(x - x0 + MARGIN, y - y0 + 56, w, h, t) for x, y, w, h, t in comments]
    labels = [(x - x0 + MARGIN, y - y0 + 56, t) for x, y, t in labels]
    width = max([b.x + b.w for b in items] + [c[0] + c[2] for c in comments]
                + [lab[0] + text_width(lab[2], 15) for lab in labels]) + MARGIN
    height = max([b.y + b.h for b in items] + [c[1] + c[3] for c in comments]) + MARGIN
    width = max(width, text_width(title, 20) + 2 * MARGIN)
    out = [f'<text x="{MARGIN}" y="34" class="panel">{escape(title)}</text>']
    for x, y, t in labels:
        out.append(f'<text x="{x}" y="{y - 10}" class="group">{escape(t)}</text>'
                   f'<path d="M{x},{y - 4} h{max(60, text_width(t, 15))}" stroke="#4a5360"/>')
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
        elif b.big:  # compact node: the title is big and faint in the middle, as in the editor
            out.append(f'<text x="{b.x + b.w / 2}" y="{b.y + b.h / 2 + 11}" class="big" text-anchor="middle">'
                       f'{escape(b.title)}</text>')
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
    """(title, boxes, comments, group labels) per graph: the saved positions, or the bp_layout arrangement."""
    if saved:
        for graph in sorted({n["outer"] for n in g.nodes.values()}, key=g.graph_name):
            nodes = [n for n in g.nodes.values() if n["outer"] == graph]
            boxes, comments = {}, []
            for n in nodes:
                pr = n["props"]
                if n["cls"] == COMMENT_CLASS:
                    comments.append((pr.get("NodePosX", 0), pr.get("NodePosY", 0), pr.get("NodeWidth", 400),
                                     pr.get("NodeHeight", 100), str(pr.get("NodeComment", ""))))
                    continue
                b = Box(g, n)
                b.x, b.y = pr.get("NodePosX", 0), pr.get("NodePosY", 0)
                boxes[n["idx"]] = b
            if any(b.exec_node and any(p["links"] for p, _, _ in b.ins + b.outs) for b in boxes.values()):
                yield g.graph_name(graph).split(".")[-1], boxes, comments, []
        return
    for graph in organize(g)["graphs"]:
        boxes, labels = {}, []
        for title, group in graph["groups"]:
            boxes.update(group)
            labels.append((min(b.x for b in group.values()), min(b.y for b in group.values()),
                           title.split("  /  ", 1)[-1]))
        if any(b.exec_node and any(p["links"] for p, _, _ in b.ins + b.outs) for b in boxes.values()):
            yield graph["name"], boxes, graph["comments"], labels


def main():
    args = [a for a in sys.argv[1:] if a != "--saved-layout"]
    if len(args) != 2:
        sys.exit(__doc__)
    src, dst = Path(args[0]), Path(args[1])
    if dst.suffix.lower() != ".svg":
        sys.exit("output must be an .svg file")
    g = Graphs(src)
    body, y, width, drawn = [], 70, 0, 0
    for title, boxes, comments, labels in panels(g, "--saved-layout" in sys.argv):
        part, w, h = draw_panel(g, boxes, comments, title, labels)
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
           ".group{font-size:15px;font-weight:600;fill:#9fb4c8}.big{font-size:30px;font-weight:700;fill-opacity:.35}"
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

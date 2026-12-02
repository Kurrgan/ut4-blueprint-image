"""Tidy the node layout of an EDITOR-SAVED UT4 4.15 Blueprint .uasset: write the bp_layout arrangement into the file.

Usage:
  python -B -I bp_organize.py <file.uasset>                          dry run: what would move (writes nothing)
  python -B -I bp_organize.py <file.uasset> --check                  exit 0 if the file is already organized
  python -B -I bp_organize.py <file.uasset> --write --backup-dir D   organize the file (editor must be closed)

Why offline: the editor bridge can paste new nodes but cannot move or delete existing ones, so a re-import would
duplicate the graph. This tool changes only the editor-only properties NodePosX and NodePosY of each node (a missing
one is added; the editor leaves out a value of 0). Pins, links, GUIDs, logic and every other export stay byte for
byte the same. The export table, the BulkDataStartOffset and nothing else in the header are patched for the few
bytes that were added.

Safety: --write needs --backup-dir (the original is copied there first), refuses while UE4Editor.exe runs, builds the
new file in the backup folder, and only copies it over the original after a read-back check passed: same nodes,
pins, links and properties (except the two position values), every node at its planned position, the header
different only in the patched fields, and a second organize run planning no further move. 

The input is data that we only rewrite in two int fields: run with -I. Standard library only.
"""
import argparse
import shutil
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir; the script folder is ours
from bp_graph_dump import Graphs  # noqa: E402
from bp_layout import organize  # noqa: E402
from pak_inspect import VER_PROPERTY_GUID_IN_PROPERTY_TAG  # noqa: E402

POS_KEYS = ("NodePosX", "NodePosY")
EXPORT_ENTRY = 104  # bytes per export table entry in package version 511
SIZE_AT, OFFSET_AT = 28, 36  # int64 SerialSize and SerialOffset inside an export table entry


class Refused(Exception):
    pass


def targets(g):
    """node export index -> planned (x, y), comment boxes included."""
    plan = organize(g)
    return {**plan["positions"], **plan["comment_positions"]}, plan


def saved(g):
    return {i: (n["props"].get("NodePosX", 0), n["props"].get("NodePosY", 0)) for i, n in g.nodes.items()}


def overlaps(plan):
    """Pairs of nodes in one graph whose estimated boxes overlap (a hint only: node sizes are estimates)."""
    pairs = 0
    for graph in plan["graphs"]:
        boxes = [b for _, group in graph["groups"] for b in group.values()]
        for k, a in enumerate(boxes):
            for b in boxes[k + 1:]:
                if a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h:
                    pairs += 1
    return pairs


def summary_positions(d):
    """Positions of the summary fields we rely on, for a 4.15 package (version 511, legacy -7)."""
    def i32(o):
        return struct.unpack_from("<i", d, o)[0]

    def fstr_end(o):
        n = i32(o)
        return o + 4 + (n if n >= 0 else -2 * n)
    if i32(4) != -7 or i32(12) != 511:
        raise Refused("only 4.15 packages (legacy -7, version 511) are supported")
    o = 24 + i32(20) * 20  # custom versions: guid + version each
    total_header = i32(o)
    o = fstr_end(o + 4) + 4  # folder name, package flags
    o += 8 + 8 + 8 + 8       # names, gatherable text, exports, imports (count, offset)
    o += 4 + 8 + 4           # depends offset, string asset references, searchable names offset
    thumbnails = i32(o)
    o += 4 + 16              # thumbnail table offset, package guid
    o += 4 + i32(o) * 8      # generations
    o = fstr_end(o + 10)     # engine version, branch
    o = fstr_end(o + 10)     # compatible engine version, branch
    o += 4                   # compression flags
    if i32(o):
        raise Refused("package has compressed chunks")
    o += 4 + 4               # chunk count, package source
    for _ in range(i32(o)):  # additional packages to cook: o ends 4 before the next field, the +4 below fixes that
        o = fstr_end(o + 4) - 4
    o += 4
    registry, bulk, tiles = i32(o), i32(o + 4), i32(o + 8)
    if thumbnails or tiles or registry >= total_header:
        raise Refused("package has data after the exports (thumbnails, world tile info)")
    return {"bulk": o + 4, "total_header": total_header, "registry": registry}


def tag(pkg, key, value):
    """A new IntProperty tag (29 bytes): name, type, size 4, array index 0, no guid, value."""
    for need in (key, "IntProperty"):
        if need not in pkg.names:
            raise Refused(f"the name table has no '{need}' (would need a header rewrite)")
    if pkg.ue4 < VER_PROPERTY_GUID_IN_PROPERTY_TAG:
        raise Refused("old property tag layout")
    name, kind = pkg.names.index(key), pkg.names.index("IntProperty")
    # name (index, number), type (index, number), size, array index, has-guid byte, value = 29 bytes
    return struct.pack("<iiiiiiBi", name, 0, kind, 0, 4, 0, 0, value)


def edits(g, plan_pos):
    """(in-place patches [(position, value)], insertions [(position, bytes)], moved node count)."""
    patches, inserts, moved = [], [], 0
    cur = saved(g)
    for idx, want in sorted(plan_pos.items()):
        if cur[idx] == want:
            continue
        moved += 1
        node = g.nodes[idx]
        for key, old, new in zip(POS_KEYS, cur[idx], want):
            if old == new:
                continue
            if not -(1 << 31) <= new < 1 << 31:
                raise Refused(f"position {new} does not fit an int32")
            span = node["spans"].get(key)
            if span:
                _, vstart, size, kind = span
                if kind != "IntProperty" or size != 4:
                    raise Refused(f"N{idx} {key} is not a 4-byte IntProperty")
                patches.append((vstart, new))
            else:
                if "None" not in node["spans"]:
                    raise Refused(f"N{idx}: property list end not found")
                inserts.append((node["spans"]["None"], tag(g.k, key, new)))
    return patches, inserts, moved


def build(g, patches, inserts):
    """The new file bytes."""
    k, d = g.k, bytearray(g.k.d)
    fields = summary_positions(k.d)
    end = max(off + size for _, _, _, size, off in k.exports)
    bulk = struct.unpack_from("<i", d, fields["bulk"])[0]
    if bulk != end or len(d) != end + 4:
        raise Refused("unexpected data after the last export")
    for pos, value in patches:
        struct.pack_into("<i", d, pos, value)
    inserts = sorted(inserts, key=lambda x: x[0])
    out, last = bytearray(), 0
    for pos, blob in inserts:
        out += d[last:pos]
        out += blob
        last = pos
    out += d[last:]
    for n, (_, _, _, size, off) in enumerate(k.exports):
        at = k.export_table_off + n * EXPORT_ENTRY
        if struct.unpack_from("<qq", d, at + SIZE_AT) != (size, off):
            raise Refused("export table entry layout not as expected")
        grow = sum(len(b) for p, b in inserts if off <= p < off + size)
        shift = sum(len(b) for p, b in inserts if p < off)
        struct.pack_into("<qq", out, at + SIZE_AT, size + grow, off + shift)
    struct.pack_into("<i", out, fields["bulk"], bulk + sum(len(b) for _, b in inserts))
    return bytes(out)


def verify(old, new_path, plan_pos):
    """Read the new file back; raise Refused unless it differs from the old one only in the planned way."""
    new = Graphs(new_path)
    if new.errors != old.errors:
        raise Refused(f"parse errors changed: {new.errors[:3]}")
    if new.k.names != old.k.names or len(new.k.exports) != len(old.k.exports) or new.k.imports != old.k.imports:
        raise Refused("names, imports or export count changed")
    if set(new.nodes) != set(old.nodes):
        raise Refused("the set of nodes changed")
    for idx, a in old.nodes.items():
        b = new.nodes[idx]
        for field in ("name", "cls", "outer", "pins", "userpins"):
            if a.get(field) != b.get(field):
                raise Refused(f"N{idx} {field} changed")
        if {k: v for k, v in a["props"].items() if k not in POS_KEYS} != \
                {k: v for k, v in b["props"].items() if k not in POS_KEYS}:
            raise Refused(f"N{idx} properties changed")
    for (n1, c1, o1, _, _), (n2, c2, o2, _, _) in zip(old.k.exports, new.k.exports):
        if (n1, c1, o1) != (n2, c2, o2):
            raise Refused("an export changed its name, class or outer")
    now = saved(new)
    for idx, want in plan_pos.items():
        if now[idx] != want:
            raise Refused(f"N{idx} is at {now[idx]}, planned {want}")
    again, _ = targets(new)
    if again != plan_pos or edits(new, again)[2]:
        raise Refused("a second organize run would still move nodes")
    # every export that did not get new bytes must be identical; the header may differ only in patched fields
    before = saved(old)
    changed = {i for i in plan_pos if before[i] != plan_pos[i]}
    for i, (a, b) in enumerate(zip(old.k.exports, new.k.exports), 1):
        if i not in changed and old.k.d[a[4]:a[4] + a[3]] != new.k.d[b[4]:b[4] + b[3]]:
            raise Refused(f"export {i} changed although it was not touched")
    fields = summary_positions(old.k.d)
    allowed = set(range(fields["bulk"], fields["bulk"] + 4))
    for n in range(len(old.k.exports)):
        at = old.k.export_table_off + n * EXPORT_ENTRY
        allowed |= set(range(at + SIZE_AT, at + SIZE_AT + 16))
    head = fields["total_header"]
    bad = [p for p in range(head) if old.k.d[p] != new.k.d[p] and p not in allowed]
    if bad:
        raise Refused(f"the header changed outside the patched fields (first byte {bad[0]})")
    return new


def running_editor():
    try:
        out = subprocess.run(["tasklist"], capture_output=True, text=True, timeout=30).stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return None
    return "ue4editor" in out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("asset", type=Path)
    ap.add_argument("--write", action="store_true", help="rewrite the file (needs --backup-dir, editor closed)")
    ap.add_argument("--backup-dir", type=Path)
    ap.add_argument("--check", action="store_true", help="exit 0 only if nothing would move")
    args = ap.parse_args()

    g = Graphs(args.asset)
    if g.errors:
        sys.exit(f"refused: {len(g.errors)} node(s) not fully parsed (first: {g.errors[0]})")
    plan_pos, plan = targets(g)
    patches, inserts, moved = edits(g, plan_pos)
    total = len(plan_pos)
    for graph in plan["graphs"]:
        print(f"  {graph['name']}: " + "; ".join(f"{t.split('  /  ', 1)[-1]} ({len(b)})" for t, b in graph["groups"]))
    for w in plan["warnings"]:
        print("  warning:", w)
    print(f"{args.asset.name}: {moved} of {total} nodes would move ({len(patches)} values changed in place, "
          f"{len(inserts)} added, +{sum(len(b) for _, b in inserts)} bytes); estimated box overlaps: {overlaps(plan)}")

    if args.check:
        sys.exit(0 if not moved else 1)
    if not args.write:
        return
    if not args.backup_dir:
        sys.exit("refused: --write needs --backup-dir")
    if not moved:
        print("nothing to do")
        return
    if running_editor() is not False:
        sys.exit("refused: UE4Editor is running (or the process list could not be read); close it first")
    data = build(g, patches, inserts)
    args.backup_dir.mkdir(parents=True, exist_ok=True)
    work = args.backup_dir / (args.asset.name + ".new")
    work.write_bytes(data)
    verify(g, work, plan_pos)
    original = args.backup_dir / args.asset.name
    if original.exists():
        sys.exit(f"refused: {original} already exists; use a new backup folder")
    shutil.copyfile(args.asset, original)
    try:
        shutil.copyfile(work, args.asset)
        if args.asset.read_bytes() != data:
            raise OSError("the copied file differs from the verified file")
    except OSError:
        shutil.copyfile(original, args.asset)
        sys.exit("failed while copying; the original was restored from the backup")
    print(f"written and verified; original saved as {original}")


if __name__ == "__main__":
    try:
        main()
    except Refused as e:
        sys.exit(f"refused: {e}")

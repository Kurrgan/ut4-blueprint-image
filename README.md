# UT4 Blueprint graph image tool

This tool reads a UT4 Blueprint file (`.uasset`) and draws its node graphs as an SVG image. You do not need Unreal Editor.

It can also tidy the node positions inside the file, so that the nodes look neat when you open the Blueprint in the editor.

## Example

![Graph of a Blueprint game mode drawn by this tool](images/example-comboarena.png)

## Requirements

You need Python 3 (tested with 3.12) and no extra packages. Keep these five scripts in the same folder:

| File | Purpose |
|---|---|
| `bp_graph_image.py` | Draws the image. This is the script that you run for images. |
| `bp_organize.py` | Writes a tidy node layout into a Blueprint file. |
| `bp_layout.py` | Decides where each node goes. The image script and the organize script both use it. |
| `bp_graph_dump.py` | Reads the graphs. It can also print them as text. |
| `pak_inspect.py` | Reads the asset file format. |

## Draw an image

1. Run this command in the folder that contains the scripts:

        python -B -I bp_graph_image.py "MyMutator.uasset" "MyMutator.svg"

2. Open `MyMutator.svg` in a web browser.
3. Zoom in to read the nodes.

## Layout options

By default, the tool arranges the nodes automatically and draws one panel for each graph. Each event or function gets a labelled group. Use this layout for graphs that code generated, or for graphs with an untidy layout.

For graphs that a person arranged by hand, add `--saved-layout`. The tool then uses the node positions that the editor saved, and it draws the comment boxes.

    python -B -I bp_graph_image.py "MyMutator.uasset" "MyMutator.svg" --saved-layout

## Organize a Blueprint

The picture shows a tidy layout, but the editor still shows the old node positions. `bp_organize.py` writes the tidy layout into the Blueprint file. After that, the editor and the picture show the same arrangement. The picture has extra group labels that the editor does not have.

The tool changes only the node positions. It does not change any pin, wire, or setting.

1. Close Unreal Editor. If it asks to save, choose No.
2. Make a dry run. This changes nothing. It shows how many nodes would move:

        python -B -I bp_organize.py "MyMutator.uasset"

3. Write the layout. Use a new, empty backup folder each time. The tool copies the original file there first:

        python -B -I bp_organize.py "MyMutator.uasset" --write --backup-dir backup1

4. To check a file later, add `--check`. The exit code is 0 when the file is already tidy:

        python -B -I bp_organize.py "MyMutator.uasset" --check

Before the tool replaces your file, it reads the new file back. It stops and keeps your original if anything differs, apart from the node positions. It refuses to run while `UE4Editor.exe` is running.

Things to know:

- Run the tool after your last save in the editor. A later graph import puts new nodes back on a plain grid.
- Comment boxes move to a row below the nodes. They no longer surround the nodes they described. The tool prints a warning.
- A very long chain of nodes stays on one row, so the graph can be very wide.
- Weapon Blueprints from UT4 need an extra repair step after any editor save. This repository does not include that step.

## Text output

To print a list of the variables, events, and function calls, use `--summary`:

    python -B -I bp_graph_dump.py "MyMutator.uasset" --summary

To print the order in which each event runs its nodes, use `--flow`:

    python -B -I bp_graph_dump.py "MyMutator.uasset" --flow

## Limits

- The tool reads files that the editor saved, such as files in the `Content` folder of a project.
- It cannot draw cooked files (files converted for the game), such as the files inside a `.pak`.
- It supports only UT4 (engine 4.15).
- The image looks similar to the Blueprint editor, but it is not an exact copy.
- The default layout does not show events that have no connections.
- The tool is new and was tested on only a few Blueprints. Some nodes or labels can overlap.
- The node sizes in `bp_layout.py` are estimates. We tuned them on screenshots of one Blueprint in the editor. Other nodes can be a little too wide or too tall. The layout leaves some gap, so overlaps are rare.
- `bp_organize.py` works only on files that the editor saved. It supports only UT4 (engine 4.15).
- The `--bytecode` option of `pak_inspect.py` does not work, because the script that it needs is not included.

## Privacy

The image shows the values that are typed into nodes. Before you share an image, make sure that it shows no IDs, passwords, or addresses.

## License

MIT. See [LICENSE](LICENSE).

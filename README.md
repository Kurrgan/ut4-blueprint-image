# UT4 Blueprint graph image tool

This tool reads a UT4 Blueprint file (`.uasset`) and draws its node graphs as an SVG image. You do not need Unreal Editor.

## Example

![Graph of a Blueprint game mode drawn by this tool](images/example-comboarena.png)

## Requirements

You need Python 3 (tested with 3.12) and no extra packages. Keep these three scripts in the same folder:

| File | Purpose |
|---|---|
| `bp_graph_image.py` | Draws the image. This is the script that you run for images. |
| `bp_graph_dump.py` | Reads the graphs. It can also print them as text. |
| `pak_inspect.py` | Reads the asset file format. |

## Draw an image

1. Run this command in the folder that contains the scripts:

        python -B -I bp_graph_image.py "MyMutator.uasset" "MyMutator.svg"

2. Open `MyMutator.svg` in a web browser.
3. Zoom in to read the nodes.

## Layout options

By default, the tool arranges the nodes automatically and draws one panel for each event. Use this layout for graphs that code generated, or for graphs with an untidy layout.

For graphs that a person arranged by hand, add `--saved-layout`. The tool then uses the node positions that the editor saved, and it draws the comment boxes.

    python -B -I bp_graph_image.py "MyMutator.uasset" "MyMutator.svg" --saved-layout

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
- The `--bytecode` option of `pak_inspect.py` does not work, because the script that it needs is not included.

## Privacy

The image shows the values that are typed into nodes. Before you share an image, make sure that it shows no IDs, passwords, or addresses.

## License

MIT. See [LICENSE](LICENSE).

![ROSE FORMAT](header.png)

# Rose Format

**Open self-contained file container formats: `rosedoc` and `roseimg` run; `rosesheet` is planned.**

A Rose format project by Dani and Grok · ALICE_BOX ([alicebox.io](https://alicebox.io), [dani@alicebox.io](mailto:dani@alicebox.io)), shared as part of [me & grok](https://github.com/meandgrok).

## What the Rose formats are

A Rose container is a folder that keeps one piece of work together with everything that belongs to it: its text or picture, its fields, tags, links, notes, and time stamps. Every part is plain text (YAML or Markdown) plus the content itself, so a container can be read, searched, and compared with ordinary tools. Each container has a stable **crate id** (`crate.` plus 16 hex characters), so links follow the crate rather than its name or path.

| Format | Container | Holds | Status |
|---|---|---|---|
| `rosedoc` | `<name>.rosedoc/` | a document: page, cabinet fields, tags and threads, notes | runs |
| `roseimg` | `<name>.roseimg/` | a picture (still) with its title, caption, and cabinet files | runs |
| `rosesheet` | `<name>.rosesheet/` (planned) | a spreadsheet with its notes | planned |

## `rosedoc/` — runs

| File | What it is |
|---|---|
| [`rosedoc/SPEC.md`](rosedoc/SPEC.md) | the `.rosedoc` format specification |
| [`rosedoc/rosedoc_cabs.py`](rosedoc/rosedoc_cabs.py) | the shared cabinet library, with `notechips.py`, `chipstore.py`, `connections.py`, and `find.py` |
| [`rosedoc/rosedoc.py`](rosedoc/rosedoc.py) | command-line reader, search, and writer for a deck of `.rosedoc` cards: `ls`, `show`, `search`, `links`, `check`, `new`, `note`, `link` ([ROSEDOC-CLI.md](rosedoc/ROSEDOC-CLI.md)) |
| [`rosedoc/rosewrite.py`](rosedoc/rosewrite.py) | command-line writer that only adds notes, threads, fields, and pins ([ROSEWRITE.md](rosedoc/ROSEWRITE.md)) |
| [`rosedoc/examples/`](rosedoc/examples/) | two example cards; the second is the target of the links on the first |
| `rosedoc/test_rosewrite.py`, `rosedoc/test_rosedoc_cli.py` | tests (11 and 13) |

## `roseimg/` — runs

| File | What it is |
|---|---|
| [`roseimg/SPEC.md`](roseimg/SPEC.md) | the `.roseimg` format specification |
| [`roseimg/pictures.py`](roseimg/pictures.py) | the picture library: pack, find, resolve, catalog cache, thumbnails, title and caption edits |
| [`roseimg/PICTURES-API.md`](roseimg/PICTURES-API.md) | the library's API notes |
| `roseimg/test_pictures.py` | tests (37) |
| [`roseimg/examples/example-still.roseimg/`](roseimg/examples/example-still.roseimg/) | a generated pixel landscape packed by `pictures.pack` |

## `rosesheet/` — planned

[`rosesheet/SPEC.md`](rosesheet/SPEC.md) is a short note on the planned `.rosesheet` container. Today a sheet is saved as a plain `.csv` with a companion `.md` notes file.

## Quick start

Python 3.9 or newer. The tools use the vendored pure-Python PyYAML in each folder, so nothing needs to be installed. Thumbnails in `pictures.py` use Pillow if it is installed.

Read and search the example deck with `rosedoc.py`:

```
cd rosedoc
python rosedoc.py -d examples ls
python rosedoc.py -d examples show "Example link target"
python rosedoc.py -d examples search example
python rosedoc.py -d examples links
python rosedoc.py -d examples check
```

Create a card and add to it with `rosewrite.py` (every write takes `--dry-run` to preview the change):

```
cd rosedoc
python rosewrite.py new ../scratch/my-card.rosedoc --title "My card"
python rosewrite.py field ../scratch/my-card.rosedoc --cab IO kind "a card"
python rosewrite.py pin ../scratch/my-card.rosedoc example
python rosewrite.py thread ../scratch/my-card.rosedoc "draft" "leads to" "final"
python rosewrite.py show ../scratch/my-card.rosedoc
```

`new`, `note`, and `link` in `rosedoc.py` write to a deck too; point `-d` at a copy of a deck to try them.

Pack a picture and inspect the example still with `pictures.py`:

```
cd roseimg
python -c "import pictures as P; from pathlib import Path; w = Path('words.yaml'); w.write_text('kinds:\n  still: roseimg\n  sketch: rosesketch\n'); print(P.pack(Path('photo.png'), words=w))"
python -c "import pictures as P; from pathlib import Path; print(P.face(Path('examples/example-still.roseimg'), Path('words.yaml')))"
```

Run the test suite from the repository root:

```
python -m pytest -q rosedoc roseimg
```

or with the standard library only:

```
cd rosedoc && python test_rosewrite.py && python test_rosedoc_cli.py
cd ../roseimg && python test_pictures.py
```

## Notes

- The tools run on their own. When no shared-folder configuration (`mypi.yaml`) is found, note masters go to `~/.rose-notes/blotters`, and backups go to `~/.rose-backups` unless `CAB_BACKUP_DIR` or `ROSEWRITE_BACKUP_DIR` points elsewhere.
- `rosewrite` only adds; it never edits or removes anything, and it backs up a rosedoc before changing it.

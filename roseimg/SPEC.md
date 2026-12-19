# roseimg: a picture as a self-contained crate

**Status: runs.** This specification describes the `.roseimg` still container and the `pictures.py` library that packs, finds, and resolves picture packages. It is derived from `pictures.py` and [PICTURES-API.md](PICTURES-API.md). The HTTP routes described in `PICTURES-API.md` belong to the applications that serve pictures; this folder ships the library, not a server.

## 1. Overview

A **still** is one picture packed into a folder of its own, in the place where the picture sat. The folder carries the picture file together with the same cabinet files a rosedoc uses, so the picture has a stable identity, a title, a caption, fields, tags, and notes.

The identity of a still is its **crate id**. Titles and paths are only names. A card or a cover stores a crate id and nothing else, so the picture can be renamed or moved and still be found.

## 2. Kinds and folder words

The word on each kind of picture folder comes from the `kinds:` block of a words file (`names.yaml` in the shared folder):

```yaml
kinds:
  still: roseimg      # leaf-study.roseimg/
  sketch: rosesketch  # moth.rosesketch/
```

The library never hard-codes the folder word. A word must match `[a-z0-9][a-z0-9-]{0,23}`. If the words file has no `kinds: still:` word, packing fails with an error. When no words file argument is given, the library looks for `names.yaml` in the shared folder found through `mypi.yaml` (or `MYPI_ROOT`). Every function that reads the words accepts an explicit `words` path, which is how the examples and tests in this repository pass their own words file.

| Kind | What it is | `packed` | `crate` |
|---|---|---|---|
| `still` | `name.<still word>/` holding the picture and `rosedoc.yaml` | true | yes |
| `sketch` | `name.<sketch word>/`; shows its preview (`preview:`, then `picture:`, else the first picture inside) | true | yes |
| `plain` | a loose picture file that is not packed yet | false | empty |

A folder counts as a picture package only when its name ends with a configured kind word and it contains `rosedoc.yaml`.

Picture files are files with one of these extensions: `.png .jpg .jpeg .gif .webp .svg .bmp .avif`.

## 3. The package: `<name>.roseimg/`

```
example-still.roseimg/
  example-still.png    the picture
  rosedoc.yaml         crate, kind, title, picture, caption, dates
  meta.yaml            cabinet fields by house and tps stamps
  cu-tags.yaml         CU pins and threads
  cabinet.notes        notes on this picture
```

### 3.1 `rosedoc.yaml`

`pack` writes these keys:

```yaml
rosedoc: 1
crate: crate.F4A1AE3A4963CE8D
kind: still
title: "Example still"
picture: "example-still.png"
caption: "A generated pixel landscape, packed as a still."
created: 1797552000
updated: 1797552000
```

- `crate:` is `crate.` followed by 16 random hex characters. Crate matching accepts `crate.HEX` or the bare 16 hex characters, in any letter case, and normalizes to upper case.
- `kind:` is `still` for a packed picture.
- `title:` starts as the file name without its extension, with underscores turned into spaces. If a face has no title, the folder name without its suffix is shown.
- `picture:` names the picture file inside the folder. The picture shown is the file named by `preview:`, then `picture:`, else the first picture file in the folder.
- `caption:` starts empty.
- `created:` and `updated:` are Unix seconds.
- If `pack` is called with an `sku`, an `sku:` line is added.

### 3.2 Cabinet files

`pack` writes the cabinet files in the same shape as a rosedoc:

- `meta.yaml`: empty `fields:` lists for `io`, `ab`, and `dx`, and a `tps.stamps` list with one `created` stamp (`grain: day`).
- `cu-tags.yaml`: `next: 1` and an empty `thoughts:` list.
- `cabinet.notes`: empty.

See [../rosedoc/SPEC.md](../rosedoc/SPEC.md) for these files.

## 4. Packing

`pack(path, sku="", words=None)` turns a plain picture into a still in the same place:

1. The destination folder is the picture's folder plus `<stem>.<still word>`.
2. It refuses a file that is not a picture, a picture already inside a package, and a destination that already exists.
3. It creates the folder, writes `rosedoc.yaml` and the cabinet files, and copies the picture in.
4. It checks the copy by size and SHA-256, and only then removes the original.
5. On any failure, the half-built folder is removed and the original stays where it was.

It returns `{ok, folder, crate, title, picture, word}`, or `{ok: False, error}`.

## 5. Finding and resolving

```python
import pictures, connections
rows = connections.rows()                  # the shared connections list, or your own rows

pictures.find(q="", rows=rows, connections_on=None, kinds_on=None,
              limit=200, offset=0, spares=False, fresh=False)
pictures.resolve(crate, rows)
pictures.thumb(path, w=256, roots=None)
pictures.pack(path, sku)
pictures.note_packed(cid, rel, rows)
pictures.refresh(rows); pictures.refresh_soon(rows); pictures.forget()
```

A **connection** is a named home folder. The library walks the folders in the connections list, or in any list of rows `{id, name, path}` passed as `rows`. If no rows are passed, it reads the shared connections list.

The walk never enters a package of any kind (any folder that contains `rosedoc.yaml`, including a `.rosedoc`), and it skips folders whose names start with `.`, `__pycache__`, and `node_modules`. Copies in `_trash` or a backup folder are marked as spares.

**`find`** returns `{ok, total, offset, at, words: {still, sketch}, faces: [...]}`.

- `q`: words that must all appear in the title or file name, in any letter case. A crate-looking query (`crate.HEX`, or a hex prefix of 6 or more characters that contains a digit) matches crates only, never titles.
- `connections_on`: connection ids to search; the default is all of them.
- `kinds_on`: any of `still`, `sketch`, `plain`.
- `spares`: spares are left out unless this is true.
- Order: packed first, then by title.

A **face** is `{crate, kind, packed, title, caption, connection, connection_name, rel, picture, name, spare}`. `rel` is the package folder or the loose file, relative to its connection. `picture` is the file to show, relative to its connection, and is empty for a sketch with no preview yet.

**`resolve(crate)`** returns `{ok, crate, kind, connection, rel, picture, title, caption, showable}`, or `None` when no picture package has that crate. A missing crate is never guessed from a title. `showable: false` means a sketch with no preview yet. If a crate exists only as a spare copy, it still resolves, but only when no other copy has that crate.

## 6. The catalog and the cache

- One walk over the connections builds a catalog of every picture package and loose picture. It is kept in memory and in `catalog-<key>.json` in the cache folder.
- The cache key covers the connection roots and the kind words, so a changed connections list or a renamed word never reuses an old catalog.
- Every hit is checked on disk (the folder's kind and crate) before it is answered. If the item moved, the library walks again once.
- On a catalog younger than 60 seconds (`FRESH_S`), a miss answers at once. On an older catalog, a miss still answers at once and a background walk refreshes it. After `forget()`, the next miss walks before answering.
- `note_packed(cid, rel, rows)` tells the catalog about a newly packed still, so the catalog and its cache file update without a new walk.
- The cache folder is `MYPI_PICTURES_CACHE` if set, else `%LOCALAPPDATA%\mypi\pictures` on Windows, or `$XDG_CACHE_HOME/mypi/pictures` / `~/.cache/mypi/pictures` elsewhere. It must sit outside every connection and outside the shared folder's parent. If it does not, the catalog is kept in memory only and no thumbnails are written.

## 7. Thumbnails

`thumb(path, w=256)` makes thumbnails on demand with Pillow: WebP, with the longest side snapped up to 64, 128, 192, 256, 384, 512, 768, or 1024. A thumbnail is keyed by the file's path, size, and modification time, so an edited picture gets a new one. Thumbnails are written only to `<cache>/thumbs/`, never beside the picture. About 4000 are kept, and the oldest are dropped first. SVG files, unreadable files, and machines without Pillow get no thumbnail (`None`).

## 8. Editing the title and caption

`set_face(folder, title=None, caption=None, expect=None, words=None)` changes only the `title:` and `caption:` lines of a still's `rosedoc.yaml`. Every other line, the line endings, and a byte-order mark stay byte for byte, and the folder is not renamed.

- A value is one line; line breaks and control characters become spaces.
- A title must be 1 to 120 characters. A caption can be up to 280 characters.
- A missing caption line is added after the picture line.
- The write takes the cabinet lock, writes a temporary file, replaces the file once, and re-reads the result before it lands.
- `face_sig(folder)` returns the first 16 hex characters of the SHA-1 of `rosedoc.yaml`. Passing it back as `expect` refuses a save based on an older version.
- It returns `{ok, changed, face, sig}`, or `{ok: False, error}` (with `stale: True` for a stale save).

## 9. Files in this folder

| File | What it is |
|---|---|
| `pictures.py` | the picture library |
| `PICTURES-API.md` | the library's API notes, including the HTTP routes of the applications that serve pictures |
| `connections.py`, `find.py`, `rosedoc_cabs.py`, `notechips.py`, `chipstore.py` | the shared modules the library imports (connections list, shared-folder lookup, cabinet lock) |
| `vendor/yaml/` | vendored pure-Python PyYAML (MIT license; see `vendor/yaml/LICENSE`) |
| `test_pictures.py` | the test suite (37 tests), using scratch folders only |
| `examples/example-still.roseimg/` | a generated pixel landscape packed by `pictures.pack` |

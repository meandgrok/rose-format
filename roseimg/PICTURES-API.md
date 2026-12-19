# The image library (`pictures.py`)

One shared library for pictures, in `.mypi/libs/cabs/` next to `connections.py`, `find.py` and `rosedoc_cabs`. File Cabinet serves the bytes. Every other rom asks in crates, and nobody stores a path or a port.

**Words.** The word on each kind of folder comes from `.mypi/names.yaml`:

```yaml
kinds:
  still: roseimg      # leaf.roseimg/
  sketch: rosesketch  # moth.rosesketch/
```

Change the right side and every rom follows. The library never hard-codes a word or a path.

**What counts as a picture**

| kind | what it is | `packed` | `crate` |
|---|---|---|---|
| `still` | `name.<still word>/` holding the picture and `rosedoc.yaml` | true | yes |
| `sketch` | `name.<sketch word>/`; shows its preview (`preview:`, then `picture:`, else the first picture inside) | true | yes |
| `plain` | a loose `.png .jpg .jpeg .gif .webp .svg .bmp .avif` that is not packed yet | false | "" |

The library never walks inside a package of any kind, including a `.rosedoc`. Copies in `_trash` or a backup folder (spares) are left out of `find` unless you ask for them. They still resolve, but only when nothing else has that crate.

## Python (any rom)

```python
import pictures, connections
rows = connections.rows()                        # the one connections list

pictures.find(q="", rows=rows, connections_on=None, kinds_on=None,
              limit=200, offset=0, spares=False, fresh=False)
# -> {ok, total, offset, at, words: {still, sketch}, faces: [face...]}

pictures.resolve(crate, rows)                    # -> answer or None
pictures.thumb(path, w=256, roots=None)          # -> (cached file, "image/webp") or None
pictures.pack(path, sku)                         # plain picture -> still, in place
pictures.note_packed(cid, rel, rows)             # tell the catalog about a new package
pictures.refresh(rows) / refresh_soon(rows) / forget()
```

**`find` arguments**
- **`q`:** words that must all appear in the title or the file name (any case). A crate-looking query (`crate.HEX`, or a hex prefix of 6+ characters with a digit) matches crates only, never titles.
- **`connections_on`:** connection ids to search. Default: all of them.
- **`kinds_on`:** any of `still`, `sketch`, `plain`.
- **Order:** packed first, then by title.

**A face:** `{crate, kind, packed, title, caption, connection, connection_name, rel, picture, name, spare}`.
- `rel` is the package folder, or the loose file.
- `picture` is the file to show, as a connection-relative path (`""` for a sketch with no preview yet).

**A resolve answer:** `{ok, crate, kind, connection, rel, picture, title, caption, showable}`.
- `None` means no picture package has that crate. A missing crate is never guessed from a title.
- `showable: false` is a sketch with no preview yet.

## How it stays fast

- **The catalog.** One walk over the connections makes a catalog of every package and loose picture. It lives in memory and in `catalog-<key>.json` in the cache folder, so a second rom reads that file instead of walking.
- **Keys.** The key covers the connection roots and her words, so a changed list or a renamed word never reuses an old catalog.
- **Every hit is checked on disk** (the folder's kind and crate) before it is answered. If the thing moved, the library walks again once.
- **Misses.**
  - On a catalog younger than 60 s (`FRESH_S`), a miss answers at once.
  - On an older catalog, a miss still answers at once, and a background walk refreshes it.
  - After `forget()`, the next miss walks before answering.
- **Packs.** A pack through File Cabinet calls `note_packed`. The catalog and its cache file update immediately, and other roms see the new still without walking.
- **Startup.** File Cabinet warms the catalog in the background.

**The cache folder** is `MYPI_PICTURES_CACHE`, else `%LOCALAPPDATA%\mypi\pictures` (or `~/.cache/mypi/pictures`).
- It must sit outside every connection and outside the pocket root. If it doesn't, the library keeps the catalog in memory only and writes no thumbnails.
- It holds only the catalog and thumbnails. Delete it any time; it rebuilds.

**Thumbnails** are made on demand with Pillow: WebP, longest side snapped up to 64/128/192/256/384/512/768/1024. They are keyed by the file's path, size and time, so an edited picture gets a new thumbnail. They are written only to `<cache>/thumbs/`, never beside the picture. About 4000 are kept, and the oldest are dropped first. SVG, unreadable files, and machines without Pillow get no thumbnail; the HTTP door then sends the picture itself.

## HTTP (File Cabinet, `http://127.0.0.1:43179`)

All `GET`. Pages on other loopback origins (`127.0.0.1`, `localhost`, `[::1]`, any port) may read these with `fetch`; File Cabinet answers them with `Access-Control-Allow-Origin`. The same LAN gate as the rest of File Cabinet applies. The hooks in answers (`raw`, `thumb`) are relative to File Cabinet, so prefix them with its base URL (or the Surface `/rom/` path) when calling from another rom.

| path | gives |
|---|---|
| `api/pictures/find?q=&c=id,id&kind=still,sketch,plain&limit=200&offset=0&spares=1&fresh=1` | the `find` answer, each face plus `raw` and `thumb` hooks |
| `api/pictures/resolve?crate=crate.HEX` | 200 with the resolve answer plus hooks, or 404 `{ok:false}` |
| `api/pictures/raw?crate=crate.HEX` | the picture's bytes, or 404. Also takes `?c=&p=` |
| `api/pictures/thumb?crate=crate.HEX&w=256` (or `?c=&p=&w=`) | a WebP thumbnail, or the picture itself when there is none |
| `api/raw?c=&p=` | the existing raw door (a still's folder serves its picture) |
| `PUT api/pictures/face?c=&p=` body `{title?, caption?, sig?}` | change a still's title and/or caption: 200 `{ok, changed, face, sig}`, 409 if `sig` is stale, 400 otherwise |
| `api/pictures/plate?c=&p=` | everything the metadata plate shows for one still package, in one read: `title`, `caption`, `sig`, `tags`, `houses`, `stamps`, `created`, `relations`, `notes`, `facts` (`format`, `width`, `height`, `bytes`), `used_on` (`{n, cards: [{crate, title, deck, path}]}` from DATBOX's backlinks, `null` when DATBOX is not running) and `dbx_url` (where a card chip opens when the desk door is not there). Read only: 400 when `p` is not a picture package |

**Example:**
`fetch(TFC + "/api/pictures/find?q=leaf&kind=still")`, then use `<img src=TFC + "/" + face.thumb>` for the grid and `![caption](face.crate)` for the card.

**DATBOX.** DATBOX's own `api/picture?crate=` uses `resolve`, then gets the bytes from `api/raw`. That is why a card stores only `![caption](crate.HEX)`.

**Editing the face (STEP 4a).** `set_face(folder, title=None, caption=None, expect=None)` changes only the `title:` and `caption:` lines of a still's `rosedoc.yaml` (the crate, kind, picture, created, updated lines, the line endings and any BOM stay byte for byte; the folder is not renamed). A value is one line (title 1 to 120 characters, caption up to 280). It takes the cabinet lock, writes through a temp file and one replace, and re-reads the result before it lands. `face_sig(folder)` is a short fingerprint to send back as `expect` so a stale save is refused. The HTTP door also tells the catalog (`note_packed`), so a find by the new title works at once. Everything else about a picture (facts, tags, relations, notes) goes through the cabinet files with `rosedoc_cabs`, which now accepts a still: `rosedoc_cabs.package_of(path, suffixes=(".roseimg",))` (the suffix comes from her names.yaml, never hard-coded; with no suffixes it is the old `.rosedoc`-only check).

**The plate and DATBOX (STEP 4c, 4d).** The plate lists the cards a picture is used on and the cards it is related to; each title is a button that opens the card in DATBOX. Inside the desk it calls `window.pywebview.api.open_rom("cc.dbx", crate)` (the desk opens the rom, then posts `{desk: "cc.srf", t: "open-path", path: crate}` to it). Outside the desk it opens `<dbx_url>/?crate=crate.HEX` in a new tab. DATBOX opens a card from `?crate=crate.HEX`, `#crate=crate.HEX` or that `open-path` message (a picture crate there is ignored; the message must come from the desk's origin). TFC takes the same three for a picture: `?crate=crate.HEX` opens its plate.

DATBOX also answers `GET api/picture-look?crate=crate.HEX` (loopback only, read only): `{ok, crate, kind, title, caption, tags, facts, c, p, tfc_url, live}`. The title and caption come from the shared catalog; for a still File Cabinet's plate adds `tags` and `facts` (`live: true`). If File Cabinet is closed it answers with the catalog's title and caption only, and does not ask again for 15 seconds. DATBOX shows this as a quiet label when you click a picture on a card, with "Open in File Cabinet" going to the plate (`open_rom("cc.tfc", crate)`, or `<tfc_url>/?crate=` in a tab). 404 when the crate is not a picture in your connections.

**Not yet** (later steps): the puller UI, `move`, MED and mira wiring, and skin-specific renders for sketches.

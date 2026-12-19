# rosedoc: one crate, one folder

**Status: runs.** This is the technical specification of the `.rosedoc` container. The reference library and command-line tools that read and write it are in this folder.

## 1. Overview

A **rosedoc** is a folder that holds one document (a "crate") together with everything that belongs to it: the page text, the cabinet fields of each house, its tags and threads, and its notes. It behaves like a bundle. Every part is plain text (YAML or Markdown), so a rosedoc can be read, searched, and compared with ordinary tools, and moving or renaming the folder moves or renames the whole document.

A document's identity is its **crate id**, not its folder name or title. The crate id is written once, when the rosedoc is created, and never changes, so links to the document survive renames.

### Houses

Cabinet data is grouped by **house**. Files store the short house names:

| House | Role | Holds |
|---|---|---|
| `io` | Librarian | catalog fields |
| `cu` | Gamemaker | pins (thoughts), word threads, and crate-link threads |
| `ab` | Detective | fields and clue notes |
| `dx` | Developer | fields and build notes |
| `tps` | Stamps | time stamps |

## 2. The package: `<slug>.rosedoc/`

```
example-page.rosedoc/
  rosedoc.yaml       marker, format version, and identity
  file.md            the page (Markdown body with light front matter)
  meta.yaml          cabinet fields by house (io / cu / ab / dx) and tps stamps
  cu-tags.yaml       the CU pins and threads for this crate
  cabinet.notes      every note on this crate, in one file
  notes/             optional: carbon copies of this page's note chips
  .cabinet.lock      the lock file that writers take while saving
```

A reader recognizes a rosedoc by the folder suffix `.rosedoc` together with the presence of `rosedoc.yaml`.

**The notes file name is fixed.** `cabinet.notes` has the same name in every rosedoc. Because the name is fixed, `**/*.rosedoc/cabinet.notes` finds every notes file, renaming a crate never has to rename the file, and an index can locate it without reading `rosedoc.yaml` first. The folder name already identifies the crate.

### 2.1 `rosedoc.yaml`

```yaml
rosedoc: 1                      # format version
crate: crate.78B05B188E112656   # identity; never re-minted, survives renames
title: "Example card · every piece filled in"
created: 1795105954
```

- `rosedoc:` is the format version (currently `1`).
- `crate:` is `crate.` followed by 16 random hexadecimal characters, minted when the rosedoc is made.
- `title:` is the display title. The folder name is usually a slug of the title, but the stored title is what is displayed.
- `created:` and, when present, `updated:` are Unix seconds.
- Applications may add their own keys, such as a page id, an order number, or an application id. Readers ignore keys they do not know.
- An optional `source:` key for a rosedoc that wraps an outside file has been discussed but not defined.

### 2.2 `file.md`

The page body, written in Markdown. Its front matter keeps only what belongs to the page itself, such as `title:`, `house:`, and `tags:`. The crate id is **not** repeated here; it lives in `rosedoc.yaml`. An `environment:` key is never written into any part of a rosedoc, including note front matter.

Links between documents can appear in the body in these forms:

- a cite by crate id: `^crate.14E0BACF70950F2B`
- a chip by crate id: `[[crate.14E0BACF70950F2B]]`
- a chip by exact title: `[[Example link target]]`
- a chip with an alias: `[[crate.14E0BACF70950F2B|the target card]]`

Body hashtags such as `#example` become tags and CU pins.

### 2.3 `meta.yaml`: cabinet fields, one section per house

```yaml
io:
  fields:
    - type: input
      label: kind
      value: example card
    - type: textbox
      label: summary
      value: |
        A textbox field holds several lines.
    - type: bool
      label: is-example
      value: true
    - type: time
      label: written
      value: 1795104000
cu:
  fields:
    - type: input
      label: aka
      value: "the every-piece card, the sample"
ab:
  fields: []
dx:
  fields: []
tps:
  stamps:
    - { id: created-1795105954, title: created, at: 1795105954, grain: day }
```

- Section keys are the house names, so `grep -n "^ab:"` finds a house directly.
- A field has `type`, `label`, and `value`. The field types are `input` (one line), `textbox` (several lines), `bool`, and `time` (Unix seconds).
- `tps.stamps` is a list of stamps. Each stamp has an `id`, a `title`, an `at` time in Unix seconds, and a `grain` (for example `day`).
- The file has no `house:` or path key, because the folder is the identity.

### 2.4 `cu-tags.yaml`: pins and threads

```yaml
next: 4
thoughts:
  - id: example
    at: 1795105955
    leaf: example
threads:
  - id: "example*shows>every-piece"
    at: 1795105957
    from: example
    rel: shows
    to: every-piece
  - id: "crate.78B05B188E112656*related to>crate.14E0BACF70950F2B"
    at: 1795105957
    from: crate.78B05B188E112656
    rel: related to
    to: crate.14E0BACF70950F2B
```

- `thoughts:` holds the CU pins. A pin is its word: `id`, `at` (Unix seconds), and `leaf` (the word shown).
- `threads:` holds relations. A thread id is `from*rel>to` written out; it is not a hash. A thread can join two words, or two crates by crate id. A crate-link thread makes the target document list the source among its backlinks.
- `next:` is a counter kept by the writer.
- A CU thought carries only `id`, `at`, and `leaf`. Older, always-empty bins (`tags`, `namespaces`, `times`, `cites`) are not written.

### 2.5 `cabinet.notes`: notes

One plain-text file holds all of the crate's notes. Each note is a Markdown front matter block fenced by `---`, followed by its body. Notes are separated by a line that is exactly `=====` (five `=`, and nothing else on the line).

```
---
note_id: n-io.45CAC5FCEFCFDA2F
house: io
title: "A fact (IO, Librarian)"
classification: fact
date: 1795105957
---
IO notes hold facts about the card's subject.
=====
---
note_id: n-ab.0FB253CBE62094E1
house: ab
title: "A clue (AB, Detective)"
classification: lead
date: 1795105958
---
AB notes hold clues, leads and suspects.
```

| Key | Required | Meaning |
|---|---|---|
| `note_id` | yes | `n-<house>.<HEX>` with 16 random hex characters; unique and stable. Cites and `spawned` links point at it. It is not a hash. |
| `house` | yes | the house that wrote the note: `io`, `cu`, `ab`, `dx`, or `tps` |
| `title` | yes | the note's title |
| `classification` | no | a general label whose meaning depends on the house that wrote the note |
| `date` | yes | Unix seconds |
| `spawned` | no | list of crate ids or tags that this note led to |

A note has no `source_crate:`, `edges:`, `from:`, or `crate:` key, because the owning crate is the folder. The `house:` key is easy to grep (`grep -n "^house: ab" **/cabinet.notes`).

**Parsing rule.** Split the file on lines that are exactly `=====`, then parse each chunk as front matter plus body. Blank lines around a chunk are trimmed, and an empty chunk is skipped.

**Escaping rule.** A body line that is exactly `=====` would split a note in two, so it is saved as `\=====`. On read and display, a body line that is exactly `\=====` means a literal `=====` line. That is the whole rule; there is no double-backslash form. Front matter values never contain a bare `=====` line, because YAML values are on one line or quoted.

**Writes.** Adding, editing, or deleting a note rewrites the whole `cabinet.notes` atomically: a temporary file is written and then renamed, under the per-crate lock. Notes stay in creation order, and new notes are appended.

### 2.6 Note chips

When a rosedoc sits inside a cabinet (a connected folder), new notes can be stored as **note chips** instead: one `.chip` file (YAML) per note, kept as two copies that always match.

- The master copy lives in the shared notes home, under `<bank>.rosebin/`. The bank follows the house: `ab` goes to detective, `io` to librarian, `dx` to developer, `cu` to gamemaker, and `tps` to stamps.
- The carbon copy lives in the rosedoc's own `notes/` folder.

A chip carries a random 8-hex `id`, its `crate`, `house`, `title`, and `rev`, and a `hash:` tamper seal: `sha1:` followed by the SHA-1 of the note's content written as JSON with sorted keys. `rosewrite show` and `rosewrite explain-hash` print these values, and [ROSEWRITE.md](ROSEWRITE.md) describes the hash exactly. When a rosedoc is not inside any cabinet, notes go to `cabinet.notes`.

### 2.7 Tag pages

A tag page is itself a rosedoc, with its own `file.md` (the tag's main page), `meta.yaml`, `cu-tags.yaml`, and `cabinet.notes`. Cabinet data about a tag lives only in that tag's own rosedoc.

- A page records the tags it carries in **its own** `cu-tags.yaml`, and in hashtags in its body or notes. That is the only place the link is written.
- Tag backlinks ("pages that use this tag") come from a disposable index built from the rosedocs. They are never copied into the tag's rosedoc.
- A tag rosedoc is created when the tag is first used, or by hand. Deleting the index never loses a tag's own fields or notes.

### 2.8 Sealed export

`<slug>.rosedoc.zip` is simply the folder zipped. It is read-only on import and adds no other format.

## 3. The index

Rosedocs are the source of truth. An application can build one shared, disposable index from every `*.rosedoc/` it finds:

- `rosedoc.yaml` gives crate to folder;
- `meta.yaml` gives the cabinet field rows;
- `cu-tags.yaml` gives the pins and the thread weave;
- `cabinet.notes` gives every note with its `note_id`, `house`, title, date, and `spawned` links, plus hashtags found in note bodies.

The index can stay in memory, with an optional cache file, and deleting it means rebuilding it. A file that has not changed (same modification time and size) does not need to be parsed again.

## 4. Writes

Every rosedoc write follows one pattern: take the per-crate lock (`.cabinet.lock`), write a temporary file in the same folder, and replace the target in one step. Files are UTF-8 without a byte-order mark and keep their own line endings. Writers that track `meta_sig` and `cu_sig` (short fingerprints of `meta.yaml` and `cu-tags.yaml`) refuse to save over a file that another writer changed in the meantime.

| What changes | Where it is written |
|---|---|
| Cabinet fields (IO / CU / AB / DX) | `meta.yaml`, under `io:` / `cu:` / `ab:` / `dx:` `fields:` |
| Time stamps | `meta.yaml`, under `tps:` `stamps:` |
| Pins and threads | `cu-tags.yaml` |
| Notes | `cabinet.notes`, or note chips when the rosedoc is in a cabinet |
| Page body | `file.md` |
| Crate id | `rosedoc.yaml` `crate:`, written once at creation |

## 5. Reference tools in this folder

| File | What it is |
|---|---|
| `rosedoc_cabs.py` | the shared cabinet library: reads and writes `meta.yaml`, `cu-tags.yaml`, and `cabinet.notes`, and handles locks and crate lookup |
| `notechips.py`, `chipstore.py` | note chips and the chip store |
| `connections.py`, `find.py` | the shared connections list, and the shared-folder lookup the library uses when one is configured |
| `vendor/yaml/` | vendored pure-Python PyYAML (MIT license; see `vendor/yaml/LICENSE`) |
| `rosedoc.py` | command-line reader, search, and writer for a deck of `.rosedoc` cards: `ls`, `show`, `search`, `links`, `check`, `new`, `note`, `link` |
| `rosewrite.py` | command-line writer that only adds notes, threads, fields, and pins |
| `examples/` | two example cards; the second is the target of the links on the first |

The tools run on their own. When no shared-folder configuration is found, they do not need one: note masters fall back to `~/.rose-notes/blotters`, and library backups fall back to `~/.rose-backups` unless `CAB_BACKUP_DIR` or `ROSEWRITE_BACKUP_DIR` points elsewhere.

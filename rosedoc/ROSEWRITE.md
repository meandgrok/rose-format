# rosewrite: notes, threads and what gets hashed

`rosewrite` adds things to a rosedoc from the command line. It uses the same
cabinet library (the modules beside `rosewrite.py`), so the
ids, hashes and file layout are exactly what those apps write. It only adds.
It never edits or removes anything.

## The short version: what is hashed and what isn't

| Thing | What it looks like | Where the value comes from |
|---|---|---|
| note **id** | `894c755c` | 8 **random** hex characters (`secrets.token_hex(4)`), minted once and never changed. Not a hash. |
| note **hash** | `sha1:ddc5a11f…` (full 40 hex) | SHA-1 of the note's own content (see below). It's a tamper seal, not a name. |
| old-style **note_id** (`cabinet.notes`) | `n-ab.9F3C…` (16 hex) | `n-<cab>.` + 16 random hex. Not a hash. |
| **thread** id | `misery*sounds like>oasis` | Just `from*rel>to` spelled out. Not a hash. |
| **pin** | `janus` | The word itself, lowercased (`tag_slug`). |
| **meta_sig** / **cu_sig** | `3f9a0c1d22b7e410` | First 16 hex of SHA-1 of the whole `meta.yaml` / `cu-tags.yaml` file bytes (BOM ignored). |
| **notes_sig** | 16 hex | First 16 hex of SHA-1 of every note's `id:rev`, sorted and joined by commas. |
| **crate** | `crate.2E6DAD472E14A573` | 16 random hex, minted when the rosedoc is made. |

There's no salt and no secret. The only time in a hash is the note's `created`.

### The note hash, exactly

1. Take the note as plain values: `id, note_id, crate, house, author,
   classification, title, on, rel, created (epoch seconds), body, pins, threads`.
2. Leave out `rev`, `updated`, `hash` and `doc`. Those can change without the
   note changing.
3. Write it as JSON with the keys sorted (`json.dumps(sort_keys=True, ensure_ascii=False)`).
4. Take the SHA-1 of those UTF-8 bytes, write all 40 hex, and put `sha1:` in front.

Worked example: an "A factual note" (IO) chip. Its hash input is

```
{"author": "", "body": "Example of a note card", "classification": "", "crate": "crate.2E6DAD472E14A573", "created": 1794509791, "house": "io", "id": "894c755c", "note_id": "", "on": "", "pins": [], "rel": "", "threads": [], "title": "A factual note"}
```

and `sha1` of that is `ddc5a11f7fe4b38f0b5afd4e524caf70836e5b12`, which matches the
`hash:` line in the chip.

### Minted once, or does it follow the text?

- The **id** is minted once and stays put. Editing the note never changes its id
  or its file name tail.
- The **hash** follows the content. Each time an app saves an edit, it bumps `rev`
  and re-stamps the hash. So the hash always says what the note looked like
  when an app last saved it.

### What if a hash is wrong or missing?

Nothing is rejected. On the next read, the library compares the stored hash
with the recomputed one:

- **Matches:** the note is untouched.
- **Differs, or there's no hash:** someone edited the file by hand. That copy wins.
  It gets `rev + 1` and a fresh hash, and is copied over its twin.
- **Both copies (master and carbon) edited by hand:** the master is kept and the
  other copy is saved as `<name>.conflict-<rev>.chip` for you to resolve. Nothing
  gets deleted.
- **Unreadable chip:** it's left alone, or kept as a `.conflict-0.chip` if its twin
  can rebuild it. A warning shows in the app.

Similarly, `meta_sig` and `cu_sig` aren't checks on the content. They're "did
anyone save since I opened this?" stamps. If an app saves with an old sig, the
save is refused and kept as `notes\_stale-<time>.json` so you can recover it.

## Where things live

```
my-page.rosedoc\
  rosedoc.yaml      title, crate (random id), created
  file.md           the page itself
  meta.yaml         IO / CU / AB / DX fields, TPS stamps
  cu-tags.yaml      CU pins (thoughts) and threads
  cabinet.notes     old-style notes (read-only once a page is in a cabinet)
  notes\            carbon copies of this page's note chips
    ab-look-up-thorn-candles-4d0f6755.chip
<notes home>\detective.rosebin\ab-look-up-thorn-candles-4d0f6755.chip   <- master
```

Each cabinet has a bank: AB goes to detective, IO to librarian, DX to developer,
CU to gamemaker, and TPS to stamps.

A minimal note chip looks like this. The master and the carbon copy are identical:

```yaml
chip: cc.tfc.note.v1
id: '4d0f6755'
crate: crate.2E6DAD472E14A573
doc: ~hosts/some/page.rosedoc
house: ab
title: Look up thorn candles
created: '2026-11-12T14:40:00-05:00'
updated: '2026-11-12T14:40:00-05:00'
rev: 1
hash: sha1:<40 hex>
body: |-
  folklore about thorn candles
pins: []
threads: []
```

A minimal thread, in `cu-tags.yaml`:

```yaml
threads:
  - id: "misery*sounds like>oasis"
    at: 1794512345
    from: misery
    rel: sounds like
    to: oasis
```

A note is a card with a title and body that sits in one cabinet. A thread is a
single line, `word › relation › word`, and it always lives in CU. A field is a
`label: value` pair. A pin is a `#tag`.

## Using it

Run it as `python rosewrite.py` from this folder.

```
rosewrite new   "concepts/bramblewick.rosedoc" --title "Bramblewick"
rosewrite note  "concepts/bramblewick.rosedoc" --cab AB --title "Look up thorn candles" --body "folklore about thorn candles"
rosewrite thread "concepts/bramblewick.rosedoc" "misery" "sounds like" "oasis"
rosewrite field "concepts/bramblewick.rosedoc" --cab IO means "a candle made of thorns"
rosewrite pin   "concepts/bramblewick.rosedoc" janus
rosewrite show  "concepts/bramblewick.rosedoc"
rosewrite explain-hash "concepts/bramblewick.rosedoc" 4d0f6755
```

- Add `--dry-run` to any write to see the diff without writing anything.
- `note` also takes `--body-file`, `--classification`, `--author`, `--pins a,b`,
  and `--on <parent id> --rel insight` to hang a note under another note.
- `field` takes `--type input|textbox|bool|time`.
- If the page isn't inside any cabinet (connector), notes go to
  `cabinet.notes` the old way (random `n-ab.…` id, no hash), the same as the apps.
  Pass `--root <cabinet folder>` to choose the cabinet yourself.

## Safety rules it keeps

- **Only adds.** A field label that already exists is refused rather than
  replaced. A repeated thread or pin does nothing.
- **Takes the same `.cabinet.lock` the apps take.** If another app is saving, it
  waits about 10 seconds and then gives up without writing.
- **Re-checks `meta_sig` / `cu_sig` before writing.** If another app saved in
  between, it refuses, and you just run it again.
- **Writes are atomic** (a temp file, then a replace). Files are UTF-8 with no BOM
  and keep their own line endings.
- **Backs up first.** Before changing a rosedoc, it zips the folder to
  `~/.rose-backups/ROSEWRITE_<page>_pre_<cmd>_<time>.zip` (or `CAB_BACKUP_DIR` if set).
- **Leaves protected files alone.** It won't touch anything under a `bible` or
  `stephen-king` path unless you pass `--i-mean-it`.
- **`show` and `explain-hash` only read.** They never repair or re-stamp anything.
- **Trailing spaces are trimmed** from note bodies before hashing, because chip
  files can't keep them and the hash would otherwise look hand-edited.

Testing settings: `--blotters DIR` (or `ROSEWRITE_BLOTTERS`) sends note masters
to a scratch folder, `ROSEWRITE_BACKUP_DIR` moves the backups, and
`ROSEWRITE_NO_BACKUP=1` skips them. Tests: `python test_rosewrite.py`. They use
scratch folders only and clean up after themselves.

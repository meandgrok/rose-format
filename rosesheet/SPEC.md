# rosesheet: self-contained spreadsheet container (planned)

**Status: planned.** There is no `.rosesheet` container yet, and no code in this repository reads or writes one.

## Intent

`.rosesheet` is planned as the spreadsheet companion to `.rosedoc` (documents) and `.roseimg` (pictures): one self-contained folder that keeps a spreadsheet together with everything that belongs to it, instead of spreading it across separate files.

## Current behavior

Today the spreadsheet app saves a sheet as a plain `.csv` file, with a companion `.md` notes file beside it. The sheet data and its notes are therefore two separate files that have to be kept together by hand.

## Planned direction

- One folder per sheet, named `<name>.rosesheet/`, holding the sheet data and its notes together.
- The same identity model as the other Rose formats: a `rosedoc.yaml` marker with a stable `crate:` id, so a sheet can be linked and found by crate.
- Plain-text parts, so a sheet stays readable, greppable, and diffable.

The exact file layout, field names, and migration from `.csv` plus `.md` are not decided yet. This note will be replaced by a full specification when the container is built.

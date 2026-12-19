---
title: "Example card · every piece filled in"
house: io
tags: example, how-to
---

**EXAMPLE CARD. Not real data.** It shows every piece of a DATBOX card filled in. Open the files in this `.rosedoc` folder to see how each piece is stored.

## The page (file.md)

This text is the page body, written in markdown. The header above it holds `title:`, `house: io` (which colors this card's link chips) and `tags:`. DATBOX writes `tags:` for you from the hashtags in the body, like #example and #how-to. Each hashtag also becomes a CU pin.

## Crate links in the text

- A cite by crate id: ^crate.14E0BACF70950F2B
- A chip by crate id: [[crate.14E0BACF70950F2B]]
- A chip by exact title: [[Example link target]]
- A chip with an alias: [[crate.14E0BACF70950F2B|the target card]]

The target card lists this one under **Linked from**. Check it with `python dbx.py backlinks "Example link target"`.

## The cabinet (strip at the bottom)

- **IO fields** (meta.yaml) use all four types: input, textbox, bool and time.
- **CU** has a field, pins (cu-tags.yaml `thoughts`), a word thread and a crate-link thread.
- **AB and DX** have one field each.
- **TPS** has the `created` stamp plus one more.
- **Notes** are in cabinet.notes, one per house. This deck sits outside every File Cabinet connector. Cards in a deck that sits inside a File Cabinet connector keep their notes as chips instead.

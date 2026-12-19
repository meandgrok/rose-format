# rosedoc CLI: one-screen reader, search, and writer

`rosedoc.py` is the command-line tool for inspecting, searching, validating, and adding to a deck of `.rosedoc` cards — built so humans and AI agents can look inside a deck in one screen without manually parsing YAML and Markdown files.

It uses the vendored pure-Python PyYAML beside it, so no extra packages are required.

## Choosing a deck

Pass `-d <folder>` (or `--deck <folder>`), set `$ROSEDOC_DECK`, or run it from inside a deck folder (it checks the current directory first, then `$ROSEDOC_DECK`, then walks up to the nearest deck folder).

```bash
python rosedoc.py -d examples ls
```

## Reading & lookup commands

### `ls` (alias `list`)
One line per card, grouped by subfolder (`bin`).

```bash
python rosedoc.py -d examples ls
python rosedoc.py -d examples ls --tag example --flat
```

Options:
- `--nudge` — only cards with `nudge: true`
- `--firmness FIRMNESS` — filter by firmness (e.g. `settled`)
- `--bin BIN` — filter by subfolder (`.` for deck root)
- `--tag TAG` — filter by tag
- `--flat` — omit bin group headers

### `show <query>`
One-screen card view. Matches by title, filename, or crate id.

```bash
python rosedoc.py -d examples show "Example link target"
python rosedoc.py -d examples show "Example link target" --only body,notes --full
```

Options:
- `--only SEGMENTS` — comma-separated list from `body`, `meta`, `links`, `notes`
- `--compact` — ultra-short summary
- `--full` — print full note bodies

### `search <query>`
Search across segments in every card in the deck.

```bash
python rosedoc.py -d examples search example
python rosedoc.py -d examples search example --in notes --all-hits
```

Options:
- `--in {all,body,meta,links,notes}` — restrict search to one segment (default `all`)
- `--all-hits` — show every matching segment per card

### `links [query]`
Print resolved relationships for one card (if `query` is given) or the whole deck.

```bash
python rosedoc.py -d examples links
python rosedoc.py -d examples links "Example link target"
```

### `check`
Validate the deck structure, index, crate ids, links, and cabinet files.

```bash
python rosedoc.py -d examples check
```

## Writing commands

### `new <title>`
Create a new `.rosedoc` card in the deck.

```bash
python rosedoc.py -d ../scratch new "Project notes" --bin projects --tags planning,draft
```

Options:
- `--mode {cabinet,frontmatter}` — card layout mode
- `--bin BIN` — subfolder (e.g. `projects`)
- `--firmness FIRMNESS` — firmness level
- `--nudge` — set `nudge: true`
- `--body BODY` — initial body markdown
- `--tags TAGS` — comma-separated tags
- `--house HOUSE` — house code
- `--by BY` — learned-by author label
- `--said-on YYYY-MM-DD` — source date

### `note <card> <text>`
Append a dated note to a card.

```bash
python rosedoc.py -d ../scratch note "Project notes" "Confirmed the container layout." --kind decision
```

Options:
- `--title TITLE` — note title (defaults to the opening of `text`)
- `--kind KIND` — classification (`note`, `decision`, `fact`, `open question`)
- `--house HOUSE` — note house (defaults to the card's house)

### `link <from> <rel> <to>`
Add a named relationship between two cards in the deck.

```bash
python rosedoc.py -d ../scratch link "Project notes" "references" "Example link target"
```

## `rosedoc.py` vs `rosewrite.py`

- Use **`rosedoc.py`** when you want to browse, look up, search, check, or quickly add cards, notes, and links across a deck.
- Use **[`rosewrite.py`](ROSEWRITE.md)** when you want strict append-only cabinet writes (notes, threads, fields, pins) with `--dry-run` previews and automatic backups before every write.

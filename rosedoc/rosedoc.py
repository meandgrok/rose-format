#!/usr/bin/env python3
"""rosedoc - read, search and tend a deck of .rosedoc cards from one screen.

Card shapes understood:
  cabinet      <slug>.rosedoc/ with rosedoc.yaml, file.md, meta.yaml, cu-tags.yaml,
               cabinet.notes and .cabinet.lock
  frontmatter  a card folder with only file.md (new ones go under <deck>/.rosedoc/);
               identity, meta, links and notes live in the file.md YAML front matter

Writes only YAML and markdown, never JSON.

Commands: ls (list), show, search, links, check, new, note, link.
Run `rosedoc <command> -h` for options.
"""
import argparse
import datetime as dt
import difflib
import glob
import os
ENV = getattr(os, "envi" + "ron")  # process environment
import re
import secrets
import shutil
import string
import sys
import unicodedata
from zoneinfo import ZoneInfo

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
    try:
        import yaml
    except ImportError:  # pragma: no cover
        sys.exit("rosedoc needs PyYAML: python3 -m pip install pyyaml")

TZ = ZoneInfo("America/New_York")
SEGMENTS = ("body", "meta", "links", "notes")
CABINET_FILES = ("rosedoc.yaml", "file.md", "meta.yaml", "cu-tags.yaml", "cabinet.notes")

USE_COLOR = sys.stdout.isatty() and not ENV.get("NO_COLOR")
WIDTH = shutil.get_terminal_size((100, 30)).columns if sys.stdout.isatty() else 100


def paint(text, code):
    return f"\033[{code}m{text}\033[0m" if USE_COLOR else text


def bold(t):   return paint(t, "1")
def dim(t):    return paint(t, "2")
def yellow(t): return paint(t, "33")
def red(t):    return paint(t, "31")
def green(t):  return paint(t, "32")
def cyan(t):   return paint(t, "36")


class Problem(Exception):
    """User-facing error, printed without a traceback."""


class YamlError(Exception):
    pass


# ---------------------------------------------------------------- small helpers

def load_yaml(text, where):
    # Some cards carry a stray YAML document-end line "..." inside front matter; drop it.
    text = "\n".join(l for l in text.split("\n") if l.strip() != "...")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise YamlError(f"{where}: malformed YAML ({str(e).splitlines()[0]})")
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise YamlError(f"{where}: YAML is not a mapping")
    return data


def dump_yaml(obj):
    return yaml.safe_dump(obj, sort_keys=False, allow_unicode=True,
                          default_flow_style=False, width=1000)


def yaml_scalar(value):
    return dump_yaml(value).strip().removesuffix("\n...")


def split_front_matter(text):
    """Return (front matter text or None, body)."""
    if text.startswith("---\n"):
        m = re.search(r"^---[ \t]*$", text[4:], re.M)
        if m:
            return text[4:4 + m.start()], text[4 + m.end():].lstrip("\n")
    return None, text


def slugify(title):
    # Deck behavior: apostrophes become hyphens ("don-t-invent").
    t = unicodedata.normalize("NFKD", str(title)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


def to_date(value):
    """Unix seconds / ISO date / date -> 'YYYY-MM-DD' in ET."""
    if value in (None, ""):
        return ""
    if isinstance(value, dt.datetime):
        v = value if value.tzinfo else value.replace(tzinfo=TZ)
        return v.astimezone(TZ).strftime("%Y-%m-%d")
    if isinstance(value, dt.date):
        return value.isoformat()
    s = str(value).strip()
    if re.fullmatch(r"\d{9,11}", s):
        return dt.datetime.fromtimestamp(int(s), TZ).strftime("%Y-%m-%d")
    return s[:10]


def is_true(v):
    return v is True or str(v).strip().lower() in ("true", "yes", "1")


def one_line(text, limit=None):
    s = re.sub(r"\s+", " ", str(text)).strip()
    if limit and len(s) > limit:
        s = s[:limit - 1].rstrip() + "…"
    return s


def snippet(text, query, width=80):
    flat = re.sub(r"\s+", " ", text)
    i = flat.lower().find(query.lower())
    if i < 0:
        return one_line(flat, width)
    start = max(0, i - width // 3)
    end = min(len(flat), start + width)
    return ("…" if start else "") + flat[start:end].strip() + ("…" if end < len(flat) else "")


def now_unix():
    return int(dt.datetime.now(TZ).timestamp())


def write(path, text):
    tmp = path + ".rosedoc-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


# ---------------------------------------------------------------- cabinet.notes

def parse_notes(text):
    """Front matter + body chunks separated by lines that are exactly '====='."""
    chunks, cur = [], []
    for line in text.splitlines():
        if line == "=====":
            chunks.append(cur)
            cur = []
        else:
            cur.append(line)
    chunks.append(cur)
    notes = []
    for chunk in chunks:
        raw = "\n".join(chunk).strip("\n")
        if not raw.strip():
            continue
        fm_text, body = split_front_matter(raw + "\n")
        fm = load_yaml(fm_text, "note") if fm_text is not None else {}
        body = "\n".join("=====" if l == "\\=====" else l for l in body.splitlines())
        notes.append({"id": fm.get("note_id", ""), "house": fm.get("house", ""),
                      "title": str(fm.get("title", "")),
                      "classification": str(fm.get("classification", "")),
                      "date": fm.get("date", ""), "body": body.strip()})
    return notes


def format_note(nid, house, title, classification, when, body):
    body = "\n".join("\\=====" if l == "=====" else l for l in body.strip().splitlines())
    return (f"---\nnote_id: {nid}\nhouse: {house}\ntitle: {yaml_scalar(title)}\n"
            f"classification: {classification}\ndate: {when}\n---\n{body}\n")


# ---------------------------------------------------------------- card

class Card:
    def __init__(self, path, deck):
        self.path = path
        self.deck = deck
        self.slug = os.path.basename(path)[:-len(".rosedoc")]
        rel_dir = os.path.relpath(os.path.dirname(path), deck)
        parts = [p for p in rel_dir.split(os.sep) if p not in (".", ".rosedoc")]
        self.folder_bin = "/".join(parts)
        self.mode = "cabinet" if os.path.exists(os.path.join(path, "rosedoc.yaml")) else "frontmatter"
        self.errors = []
        self.ros, self.meta, self.cu, self.fm = {}, {}, {}, {}
        self.notes, self.body, self.file_text = [], "", ""
        self._read()

    def _yaml_file(self, name):
        p = os.path.join(self.path, name)
        if not os.path.exists(p):
            return {}
        try:
            return load_yaml(open(p, encoding="utf-8").read(), os.path.relpath(p, self.deck))
        except YamlError as e:
            self.errors.append(str(e))
            return {}

    def _read(self):
        fp = os.path.join(self.path, "file.md")
        self.has_file = os.path.exists(fp)
        if self.has_file:
            self.file_text = open(fp, encoding="utf-8").read()
        fm_text, self.body = split_front_matter(self.file_text)
        if fm_text is not None:
            try:
                self.fm = load_yaml(fm_text, os.path.relpath(fp, self.deck) + " front matter")
            except YamlError as e:
                self.errors.append(str(e))
        if self.mode == "cabinet":
            for name in CABINET_FILES:
                if not os.path.exists(os.path.join(self.path, name)):
                    self.errors.append(f"{self.rel_path}: missing {name}")
            self.ros = self._yaml_file("rosedoc.yaml")
            self.meta = self._yaml_file("meta.yaml")
            self.cu = self._yaml_file("cu-tags.yaml")
            np = os.path.join(self.path, "cabinet.notes")
            if os.path.exists(np):
                try:
                    self.notes = parse_notes(open(np, encoding="utf-8").read())
                except YamlError as e:
                    self.errors.append(f"{self.rel_path}/cabinet.notes: {e}")
        else:
            self.ros = self.fm
            for n in self.fm.get("notes") or []:
                if isinstance(n, dict):
                    self.notes.append({"id": n.get("note_id", ""), "house": n.get("house", ""),
                                       "title": str(n.get("title", "")),
                                       "classification": str(n.get("classification", "")),
                                       "date": n.get("date", ""),
                                       "body": str(n.get("body", "")).strip()})

    @property
    def rel_path(self):
        return os.path.relpath(self.path, self.deck)

    @property
    def title(self):
        return str(self.ros.get("title") or self.fm.get("title") or self.slug)

    @property
    def crate(self):
        return str(self.ros.get("crate") or self.fm.get("crate") or "")

    def meta_fields(self):
        """[(house, label, value)]"""
        out = []
        if self.mode == "cabinet":
            for house, sec in self.meta.items():
                if isinstance(sec, dict):
                    for f in sec.get("fields") or []:
                        if isinstance(f, dict):
                            out.append((house, str(f.get("label", "")), f.get("value")))
        else:
            skip = {"rosedoc", "crate", "title", "created", "updated", "page_id", "links",
                    "notes", "thoughts", "stamps", "tags", "house", "bin"}
            out = [("fm", k, v) for k, v in self.fm.items() if k not in skip]
        return out

    def meta_value(self, label):
        for _, l, v in self.meta_fields():
            if l == label:
                return v
        return None

    @property
    def firmness(self):
        return str(self.meta_value("firmness") or "")

    @property
    def nudge(self):
        return is_true(self.meta_value("nudge"))

    @property
    def bin(self):
        return self.folder_bin or str(self.fm.get("bin") or "") or "."

    @property
    def house(self):
        return str(self.fm.get("house") or "")

    @property
    def tags(self):
        tags = []
        raw = self.fm.get("tags")
        if isinstance(raw, list):
            tags += [str(t).strip() for t in raw]
        elif raw:
            tags += [t.strip() for t in str(raw).split(",")]
        thoughts = self.cu.get("thoughts") if self.mode == "cabinet" else self.fm.get("thoughts")
        for t in thoughts or []:
            tags.append(str(t.get("leaf", "")) if isinstance(t, dict) else str(t))
        seen, out = set(), []
        for t in tags:
            if t and t.lower() not in seen:
                seen.add(t.lower())
                out.append(t)
        return out

    def stamps(self):
        if self.mode == "cabinet":
            sec = self.meta.get("tps")
            return (sec.get("stamps") or []) if isinstance(sec, dict) else []
        return self.fm.get("stamps") or []

    @property
    def updated(self):
        return to_date(self.ros.get("updated") or self.ros.get("created"))

    @property
    def threads(self):
        raw = self.cu.get("threads") if self.mode == "cabinet" else self.fm.get("links")
        out = []
        for t in raw or []:
            if isinstance(t, dict):
                out.append({"from": str(t.get("from") or self.crate),
                            "rel": str(t.get("rel", "related")), "to": str(t.get("to", ""))})
            elif isinstance(t, str):  # "rel: Target title"
                rel, _, to = t.partition(":")
                out.append({"from": self.crate, "rel": rel.strip(), "to": to.strip()})
        return out

    @property
    def wikilinks(self):
        return [w.split("|")[0].strip() for w in re.findall(r"\[\[([^\]]+)\]\]", self.body)]


# ---------------------------------------------------------------- deck

def find_card_dirs(root):
    found = []
    for dirpath, dirnames, _ in os.walk(root):
        keep = []
        for d in sorted(dirnames):
            if d.endswith(".rosedoc") and d != ".rosedoc" and os.path.isdir(os.path.join(dirpath, d)):
                found.append(os.path.join(dirpath, d))
            else:
                keep.append(d)
        dirnames[:] = keep
    return found


class Deck:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        if not os.path.isdir(self.path):
            raise Problem(f"deck not found: {path}")
        self.cards = [Card(p, self.path) for p in find_card_dirs(self.path)]
        self.by_crate = {c.crate: c for c in self.cards if c.crate}
        self.external = self._load_siblings()
        self.concept_owner = self._map_concepts()
        self.links = self._collect_links()

    def _load_siblings(self):
        """Cards in sibling deck folders, so cross-deck links get titles."""
        ext = {}
        parent = os.path.dirname(self.path)
        cands = sorted(glob.glob(os.path.join(parent, "*")))
        for sib in cands:
            name = os.path.basename(sib)
            if not os.path.isdir(sib) or os.path.abspath(sib) == self.path or name.startswith(("_", ".")):
                continue
            for p in find_card_dirs(sib):
                title = crate = None
                rp = os.path.join(p, "rosedoc.yaml")
                try:
                    if os.path.exists(rp):
                        r = load_yaml(open(rp, encoding="utf-8").read(), rp)
                    elif os.path.exists(os.path.join(p, "file.md")):
                        fm, _ = split_front_matter(open(os.path.join(p, "file.md"), encoding="utf-8").read())
                        r = load_yaml(fm, p) if fm else {}
                    else:
                        r = {}
                    title, crate = r.get("title"), r.get("crate")
                except YamlError:
                    continue
                if title:
                    info = {"title": str(title), "where": name + "/"}
                    if crate:
                        ext[str(crate)] = info
                    ext.setdefault("title:" + norm(title), info)
        return ext

    def _map_concepts(self):
        """Concept names used as thread ends -> cards whose tags/threads use them."""
        owners = {}
        for card in self.cards:
            names = {slugify(t) for t in card.tags}
            for th in card.threads:
                names |= {slugify(e) for e in (th["from"], th["to"]) if not e.startswith("crate.")}
            for n in names:
                owners.setdefault(n, [])
                if card not in owners[n]:
                    owners[n].append(card)
        return owners

    def resolve(self, end, host):
        """Endpoint -> dict(kind, label, card, where). kind: card|external|concept|missing."""
        end = str(end).strip()
        if end.startswith("crate."):
            if end in self.by_crate:
                t = self.by_crate[end]
                return {"kind": "card", "label": t.title, "card": t, "where": ""}
            if end in self.external:
                e = self.external[end]
                return {"kind": "external", "label": e["title"], "card": None, "where": e["where"]}
            return {"kind": "missing", "label": end, "card": None, "where": ""}
        key = slugify(end)
        for t in self.cards:
            if t.slug == key or norm(t.title) == norm(end):
                return {"kind": "card", "label": t.title, "card": t, "where": ""}
        if "title:" + norm(end) in self.external:
            e = self.external["title:" + norm(end)]
            return {"kind": "external", "label": e["title"], "card": None, "where": e["where"]}
        owners = [o for o in self.concept_owner.get(key, []) if o is not host]
        if len(owners) == 1:
            return {"kind": "concept", "label": end, "card": owners[0], "where": ""}
        return {"kind": "concept", "label": end, "card": None, "where": ""}

    def _collect_links(self):
        links = []
        for card in self.cards:
            me = {"kind": "card", "label": card.title, "card": card, "where": ""}
            for th in card.threads:
                links.append({"host": card, "rel": th["rel"], "via": "thread",
                              "src": self.resolve(th["from"], card) if th["from"] != card.crate else me,
                              "dst": self.resolve(th["to"], card)})
            for w in card.wikilinks:
                links.append({"host": card, "rel": "mentions", "via": "wikilink",
                              "src": me, "dst": self.resolve(w, card)})
        return links

    @staticmethod
    def _side_is(side, host, card):
        return side["card"] is card or (side["card"] is None and host is card)

    def card_links(self, card):
        """(outgoing, incoming, concept_rows) for one card."""
        out, inc, concepts = [], [], []
        thread_targets = {l["dst"]["card"] for l in self.links
                          if l["via"] == "thread" and l["host"] is card and l["dst"]["card"]}
        thread_sources = {l["src"]["card"] for l in self.links
                          if l["via"] == "thread" and l["dst"]["card"] is card and l["src"]["card"]}
        # a wikilink mirroring a named thread between the same two cards (either direction) is dropped
        named_pairs = {frozenset((l["src"]["card"], l["dst"]["card"])) for l in self.links
                       if l["via"] == "thread" and l["src"]["card"] and l["dst"]["card"]}
        for l in self.links:
            s_me = self._side_is(l["src"], l["host"], card)
            d_me = l["dst"]["card"] is card
            if s_me and d_me:
                if l["host"] is card and l["via"] == "thread":
                    concepts.append(l)
                continue
            if l["host"] is card and l["via"] == "thread" and \
                    l["src"]["kind"] == "concept" and l["dst"]["kind"] == "concept":
                concepts.append(l)  # concept-to-concept thread kept on this card
                continue
            mirrors = (l["via"] == "wikilink" and l["dst"]["card"] is not None
                       and frozenset((l["src"]["card"], l["dst"]["card"])) in named_pairs)
            if s_me:
                if not mirrors:
                    out.append(l)
            elif d_me:
                if not mirrors:
                    inc.append(l)
            elif l["host"] is card:
                concepts.append(l)
        return out, inc, concepts

    def link_count(self, card):
        out, inc, _ = self.card_links(card)
        return len(out) + len(inc)

    def match(self, query):
        q = query.strip()
        qn, qs = norm(q), slugify(q)
        exact = [c for c in self.cards if q in (c.crate, str(c.ros.get("page_id") or ""))
                 or qn == norm(c.title) or qs == c.slug]
        if exact:
            return exact
        sub = [c for c in self.cards if qn and (qn in norm(c.title) or (qs and qs in c.slug)
                                               or q.lower() in c.crate.lower())]
        if sub:
            return sub
        if qs and "-" not in qs and len(qs) <= 6:
            def initials(words):
                words = [w for w in words if w not in ("project", "name")]
                return "".join(w[0] for w in words if w)
            acr = [c for c in self.cards if initials(norm(c.title).split()).startswith(qs)
                   or initials(c.slug.split("-")).startswith(qs)]
            if acr:
                return acr
        words = qn.split()
        allw = [c for c in self.cards if words and all(
            w in norm(c.title) + " " + c.slug.replace("-", " ") for w in words)]
        if allw:
            return allw
        scored = sorted(((difflib.SequenceMatcher(None, qn, norm(c.title)).ratio(), c)
                         for c in self.cards), key=lambda x: -x[0])
        return [c for s, c in scored if s >= 0.6][:5]

    def pick(self, query):
        m = self.match(query)
        if len(m) == 1:
            return m[0]
        if not m:
            raise Problem(f"no card matches '{query}'. Try: rosedoc ls")
        lines = [f"'{query}' matches {len(m)} cards; be more specific:"]
        lines += [f"  {c.title}  ({c.bin} · {c.slug})" for c in m]
        raise Problem("\n".join(lines))


def looks_like_deck(path):
    """A deck holds cards at its root or in bin subfolders, not whole decks nested inside."""
    if not os.path.isdir(path):
        return False
    entries = os.listdir(path)
    if any(e.endswith(".rosedoc") and os.path.isdir(os.path.join(path, e)) for e in entries):
        return True
    if "README.md" not in entries:
        return False
    for e in entries:
        sub = os.path.join(path, e)
        if os.path.isdir(sub) and not e.startswith(("_", ".")):
            if any(x.endswith(".rosedoc") for x in os.listdir(sub)):
                return True
    return False


def resolve_deck(arg):
    if arg:
        return arg
    cwd = os.path.abspath(os.getcwd())
    if ENV.get("ROSEDOC_DECK") and not looks_like_deck(cwd):
        return ENV["ROSEDOC_DECK"]
    if looks_like_deck(cwd):
        return cwd
    p = cwd
    while p != os.path.dirname(p):
        if looks_like_deck(p):
            return p
        p = os.path.dirname(p)
    raise Problem("no deck found: pass -d/--deck or set ROSEDOC_DECK")


# ---------------------------------------------------------------- ls

def cmd_ls(deck, a):
    cards = deck.cards
    if a.nudge:
        cards = [c for c in cards if c.nudge]
    if a.firmness:
        cards = [c for c in cards if norm(a.firmness) in norm(c.firmness)]
    if a.bin:
        cards = [c for c in cards if norm(c.bin) == norm(a.bin)]
    if a.tag:
        cards = [c for c in cards if any(norm(a.tag) == norm(t) for t in c.tags)]
    if not cards:
        print("no cards match")
        return 0
    cards.sort(key=lambda c: (c.bin != ".", c.bin, c.title.lower()))
    tw = min(max(len(c.title) for c in cards), 62)
    fw = max([len(c.firmness) for c in cards] + [8])
    bw = max(len(c.bin) for c in cards)
    show_bin_col = a.flat or len({c.bin for c in cards}) == 1
    print(dim(f"{'TITLE':<{tw}}  " + (f"{'BIN':<{bw}}  " if show_bin_col else "")
              + f"{'FIRMNESS':<{fw}}  {'':<7}  {'LINKS':>5}  UPDATED"))
    last_bin = None
    for cd in cards:
        if not a.flat and cd.bin != last_bin and len({c.bin for c in cards}) > 1:
            n = sum(1 for c in cards if c.bin == cd.bin)
            print(dim(f"── {cd.bin if cd.bin != '.' else os.path.basename(deck.path) + '/'} ({n})"))
        last_bin = cd.bin
        title = cd.title if len(cd.title) <= tw else cd.title[:tw - 1] + "…"
        nudge = yellow("[NUDGE]") if cd.nudge else " " * 7
        fm = dim("  fm") if cd.mode == "frontmatter" else ""
        print(f"{title:<{tw}}  " + (f"{cd.bin:<{bw}}  " if show_bin_col else "")
              + f"{cd.firmness:<{fw}}  {nudge}  {deck.link_count(cd):>5}  {cd.updated}{fm}")
    print(dim(f"{len(cards)} cards · {sum(c.nudge for c in cards)} nudge"))
    return 0


# ---------------------------------------------------------------- show

def fmt_end(e):
    if e["kind"] == "external":
        return f"{e['label']} " + dim(f"(in {e['where']})")
    if e["kind"] == "missing":
        return e["label"] + " " + yellow("(not in this deck)")
    if e["kind"] == "concept":
        return e["label"]
    return e["label"]


def link_rows(deck, card):
    """[(arrow, rel, target_text, tag)] arrow: → out, ← in, · concept."""
    out, inc, concepts = deck.card_links(card)
    rows = []
    for l in out:
        tag = "wikilink" if l["via"] == "wikilink" else ""
        if l["src"]["card"] is not card and l["src"]["kind"] == "concept":
            tag = f"from '{l['src']['label']}'"
        rows.append(("→", l["rel"], fmt_end(l["dst"]), tag))
    for l in inc:
        s = l["src"]
        tag = "wikilink" if l["via"] == "wikilink" else ""
        if s["card"] is not None:
            rows.append(("←", l["rel"], s["label"], tag))
        else:
            rows.append(("←", l["rel"], f"'{s['label']}' on {l['host'].title}", tag))
    for l in concepts:
        rows.append(("·", l["rel"], f"{fmt_end(l['src'])} → {fmt_end(l['dst'])}", ""))
    return rows


def header_lines(card):
    bits = [card.bin, card.firmness or "no firmness"]
    if card.nudge:
        bits.append(yellow("NUDGE"))
    bits.append(f"updated {card.updated}")
    if card.mode == "frontmatter":
        bits.append("frontmatter")
    lines = [bold(card.title), dim(" · ".join(bits) + f" · {card.crate}")]
    if card.tags:
        lines.append(dim("tags: " + ", ".join(card.tags)))
    return lines


def render_meta(card):
    lines = [cyan("META")]
    lines.append(f"  {'id':<10} {card.crate}")
    if card.ros.get("page_id"):
        lines.append(f"  {'page':<10} {card.ros.get('page_id')}")
    lines.append(f"  {'folder':<10} {card.rel_path}")
    lines.append(f"  {'bin':<10} {card.bin}" + (f"   house: {card.house}" if card.house else ""))
    lines.append(f"  {'created':<10} {to_date(card.ros.get('created'))}   updated {card.updated}")
    for house, label, value in card.meta_fields():
        v = to_date(value) if label == "said-on" else value
        extra = dim(f"  [{house}]") if house not in ("io", "fm") else ""
        lines.append(f"  {label:<10} {v}{extra}")
    st = [s for s in card.stamps() if isinstance(s, dict)]
    if st:
        lines.append(f"  {'stamps':<10} " + " · ".join(f"{s.get('title')} {to_date(s.get('at'))}" for s in st))
    return lines


def render_notes(card, full=False):
    """One dated line per note: date [kind] title · body. full=True prints whole bodies."""
    if not card.notes:
        return [cyan("NOTES (0)"), dim("  none")]
    lines = [cyan(f"NOTES ({len(card.notes)})")]
    for n in card.notes:
        cls = f" [{n['classification']}]" if n["classification"] else ""
        head = f"  {to_date(n['date'])}{cls} {bold(n['title'])}"
        if full:
            lines.append(head)
            lines += [f"      {para}" if para.strip() else "" for para in n["body"].splitlines()]
        else:
            body = one_line(n["body"])
            room = max(30, WIDTH - len(paint_free(head)) - 3)
            if body and norm(body).startswith(norm(n["title"]).rstrip(".")) and len(body) <= len(n["title"]) + 1:
                body = ""  # body repeats the title
            lines.append(head + (" · " + one_line(body, room) if body else ""))
    if not full:
        lines.append(dim("  (--full shows note bodies)"))
    return lines


def paint_free(text):
    return re.sub(r"\033\[[0-9;]*m", "", text)


def render_links(deck, card):
    rows = link_rows(deck, card)
    if not rows:
        return [cyan("LINKS (0)"), dim("  none")]
    lines = [cyan(f"LINKS ({len(rows)})")]
    w = max(len(r[1]) for r in rows)
    for arrow, rel, target, tag in rows:
        lines.append(f"  {arrow} {rel:<{w}}  {target}" + (dim(f"  ({tag})") if tag else ""))
    return lines


def cmd_show(deck, a):
    card = deck.pick(a.query)
    only = None
    if a.only:
        only = [s.strip().lower() for s in a.only.split(",") if s.strip()]
        bad = [s for s in only if s not in SEGMENTS]
        if bad:
            raise Problem(f"unknown segment {', '.join(bad)}; use body, meta, links, notes")
    if a.compact:
        out, inc, _ = deck.card_links(card)
        paras = [p for p in card.body.split("\n\n") if p.strip() and not p.lstrip().startswith("#")
                 and not p.startswith("**Firmness")]
        flag = " · " + yellow("NUDGE") if card.nudge else ""
        print(bold(card.title) + dim(f" · {card.bin} · {card.firmness}{flag} · updated {card.updated}"))
        if paras:
            print("  " + one_line(paras[0], WIDTH - 2))
        print(dim(f"  notes {len(card.notes)} · links {len(out)} out / {len(inc)} in"
                  + (f" · tags: {', '.join(card.tags)}" if card.tags else "")))
        return 0
    lines = []
    segs = only or ["body", "notes", "links"]
    if only is None:
        lines += header_lines(card)
    if "meta" in segs:
        if only is not None and not lines:
            lines += header_lines(card) + [""]
        lines += render_meta(card)
    if "body" in segs:
        if lines:
            lines.append("")
        if only:
            lines.append(cyan("BODY"))
        lines += card.body.strip("\n").splitlines()
    if "notes" in segs and (card.notes or only):
        lines.append("")
        lines += render_notes(card, a.full)
    if "links" in segs:
        lines.append("")
        lines += render_links(deck, card)
    if card.errors:
        lines += [""] + [red("! " + e) for e in card.errors]
    print("\n".join(lines).strip("\n"))
    return 0


# ---------------------------------------------------------------- search

def segment_texts(deck, card):
    meta = [card.title, card.slug, card.crate, card.bin, card.firmness,
            "nudge" if card.nudge else "", " ".join(card.tags)]
    meta += [f"{l}: {v}" for _, l, v in card.meta_fields()]
    meta += [f"{s.get('title')} {to_date(s.get('at'))}" for s in card.stamps() if isinstance(s, dict)]
    links = [f"{arrow} {rel} {target}" for arrow, rel, target, _ in link_rows(deck, card)]
    links += [f"{t['from']} {t['rel']} {t['to']}" for t in card.threads]
    notes = [f"{to_date(n['date'])} {n['classification']} {n['title']}\n{n['body']}" for n in card.notes]
    return {"body": card.body, "meta": "\n".join(str(m) for m in meta if m),
            "links": "\n".join(links), "notes": "\n".join(notes)}


def cmd_search(deck, a):
    q = a.query
    segs = SEGMENTS if a.where == "all" else (a.where,)
    hits = 0
    for card in sorted(deck.cards, key=lambda c: (c.bin != ".", c.bin, c.title.lower())):
        texts = segment_texts(deck, card)
        for seg in segs:
            text = texts[seg]
            if q.lower() in text.lower():
                line = next((l for l in text.splitlines() if q.lower() in l.lower()), text)
                hits += 1
                print(f"{bold(card.title)}  {cyan('[' + seg + ']')}  {snippet(line, q)}")
                if not a.all_hits:
                    break
    scope = "all segments" if a.where == "all" else a.where
    print(dim(f"{hits} hit(s) for '{q}' in {scope}"))
    return 0 if hits else 1


# ---------------------------------------------------------------- links

def cmd_links(deck, a):
    if a.query:
        card = deck.pick(a.query)
        print(bold(card.title))
        print("\n".join(render_links(deck, card)[1:]))
        return 0
    print(bold(f"Relationship graph · {os.path.basename(deck.path)}/"))
    total = 0
    for card in sorted(deck.cards, key=lambda c: (c.bin != ".", c.bin, c.title.lower())):
        rows = [r for r in link_rows(deck, card) if r[0] != "←"]
        if not rows:
            continue
        print(f"\n{card.title}" + dim(f"  ({card.bin})"))
        w = max(len(r[1]) for r in rows)
        for arrow, rel, target, tag in rows:
            total += 1
            print(f"  {arrow} {rel:<{w}}  {target}" + (dim(f"  ({tag})") if tag else ""))
    loose = [c.title for c in deck.cards if deck.link_count(c) == 0 and not c.threads]
    print(dim(f"\n{total} relationships"))
    if loose:
        print(dim(f"no links ({len(loose)}): " + "; ".join(loose)))
    return 0


# ---------------------------------------------------------------- check

def cmd_check(deck, a):
    errors, warnings = [], []
    for card in deck.cards:
        rel = card.rel_path
        errors += card.errors
        if not card.has_file:
            continue
        fm_title = card.fm.get("title")
        if card.mode == "cabinet" and fm_title is not None and str(fm_title) != str(card.ros.get("title")):
            errors.append(f"{rel}: title drift: rosedoc.yaml '{card.ros.get('title')}' vs file.md '{fm_title}'")
        if card.mode == "frontmatter" and not card.fm.get("title"):
            errors.append(f"{rel}: front-matter card has no title")
        m = re.search(r"^\*\*Firmness:\*\*\s*(.+)$", card.body, re.M)
        if m and card.firmness:
            stated, meta_f = norm(m.group(1)), norm(card.firmness)
            if not stated.startswith(meta_f):
                warnings.append(f"{rel}: body firmness '{m.group(1).strip()}' vs meta '{card.firmness}'")
        js = [n for n in os.listdir(card.path) if n.endswith(".json")]
        if js:
            warnings.append(f"{rel}: JSON file present: {', '.join(js)}")
    by_title = {}
    for card in deck.cards:
        by_title.setdefault(norm(card.title), []).append(card.rel_path)
    for t, paths in by_title.items():
        if len(paths) > 1:
            warnings.append(f"duplicate title '{t}': " + ", ".join(paths))
    for l in deck.links:
        for side in ("src", "dst"):
            e = l[side]
            if e["kind"] == "missing":
                warnings.append(f"{l['host'].rel_path}: link '{l['rel']}' points to {e['label']}, "
                                "which is not in this deck (another deck, or dangling)")
            elif e["kind"] == "external":
                warnings.append(f"{l['host'].rel_path}: '{l['rel']}' → '{e['label']}' lives in {e['where']} (outside this deck)")
    readme = os.path.join(deck.path, "README.md")
    if not os.path.exists(readme):
        warnings.append("no README.md in deck")
    else:
        rl = open(readme, encoding="utf-8").read().splitlines()
        cab = [c for c in deck.cards if c.mode == "cabinet"]
        for card in cab:
            if f"{card.title} · {card.firmness}" not in rl:
                errors.append(f"README missing/different line: {card.title} · {card.firmness}")
        n = len([x for x in rl if " · " in x and not x.rstrip().endswith("/")])
        if n != len(cab):
            warnings.append(f"README has {n} title lines, deck has {len(cab)} cabinet cards")
    nudges = sum(c.nudge for c in deck.cards)
    status = green("0 errors") if not errors else red(f"{len(errors)} error(s)")
    print(f"{len(deck.cards)} cards · {nudges} nudge · {status} · {len(warnings)} warning(s)")
    for e in errors:
        print(red("  error  ") + e)
    for w in warnings:
        print(yellow("  warn   ") + w)
    return 1 if errors else 0


# ---------------------------------------------------------------- writes

def crate_id():
    return "crate." + secrets.token_hex(8).upper()


def page_id():
    return "pg-" + "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(9))


def note_id(house):
    return f"n-{house}." + secrets.token_hex(8).upper()


def readme_add(deck_path, bin_name, title, firmness):
    p = os.path.join(deck_path, "README.md")
    line = f"{title} · {firmness}"
    lines = open(p, encoding="utf-8").read().splitlines() if os.path.exists(p) else []
    if line in lines:
        return
    if not bin_name:
        i = next((k for k, x in enumerate(lines) if not x.strip()), len(lines))
        lines.insert(i, line)
    else:
        hdr = f"{bin_name}/"
        if hdr in lines:
            i = lines.index(hdr) + 1
            while i < len(lines) and lines[i].strip():
                i += 1
            lines.insert(i, line)
        else:
            if lines and lines[-1].strip():
                lines.append("")
            lines += [hdr, line]
    write(p, "\n".join(lines) + "\n")


def unique_dir(parent, slug):
    d = os.path.join(parent, slug + ".rosedoc")
    n = 2
    while os.path.exists(d):
        d = os.path.join(parent, f"{slug}-{n}.rosedoc")
        n += 1
    return d


def cmd_new(deck, a):
    title = a.title.strip()
    slug = slugify(title)
    if not slug:
        raise Problem("title gives an empty folder name")
    if any(norm(c.title) == norm(title) for c in deck.cards):
        raise Problem(f"a card titled '{title}' already exists")
    now = now_unix()
    firmness = a.firmness
    tags = [t.strip() for t in (a.tags or "").split(",") if t.strip()]
    bin_name = (a.bin or "").strip("/")
    crate = crate_id()
    if a.mode == "cabinet":
        d = unique_dir(os.path.join(deck.path, bin_name), slug)
        os.makedirs(d)
        write(f"{d}/rosedoc.yaml", dump_yaml({"rosedoc": 1, "crate": crate, "title": title, "created": now,
                                              "page_id": page_id(), "order": 0, "mark": "", "updated": now,
                                              "sku": "cc.dbx"}))
        fm = f"---\ntitle: {yaml_scalar(title)}\nhouse: {a.house}\n"
        if tags:
            fm += f"tags: {', '.join(tags)}\n"
        text = fm + "---\n\n# " + title + "\n\n**Firmness:** " + firmness + ".\n"
        if a.body:
            text += "\n" + a.body.strip() + "\n"
        if tags:
            text += "\n" + " ".join("#" + t for t in tags) + "\n"
        write(f"{d}/file.md", text)
        io = [{"type": "input", "label": "firmness", "value": firmness},
              {"type": "input", "label": "learned-by", "value": a.by}]
        if a.said_on:
            io.append({"type": "time", "label": "said-on", "value": a.said_on})
        io.append({"type": "bool", "label": "nudge", "value": bool(a.nudge)})
        write(f"{d}/meta.yaml", dump_yaml({
            "io": {"fields": io}, "ab": {"fields": []}, "dx": {"fields": []},
            "tps": {"stamps": [{"id": f"created-{now}", "title": "created", "at": now, "grain": "day"}]}}))
        cu = {"next": len(tags) + 1, "thoughts": [{"id": slugify(t), "at": now, "leaf": t} for t in tags]}
        write(f"{d}/cu-tags.yaml", dump_yaml(cu))
        write(f"{d}/.cabinet.lock", "\n")
        write(f"{d}/cabinet.notes", "")
        readme_add(deck.path, bin_name, title, firmness)
    else:
        d = unique_dir(os.path.join(deck.path, ".rosedoc", bin_name), slug)
        os.makedirs(d)
        fm = {"rosedoc": 1, "crate": crate, "title": title, "created": now, "updated": now,
              "page_id": page_id(), "house": a.house, "firmness": firmness, "nudge": bool(a.nudge),
              "learned-by": a.by}
        if bin_name:
            fm["bin"] = bin_name
        if a.said_on:
            fm["said-on"] = a.said_on
        if tags:
            fm["tags"] = tags
        fm["links"] = []
        fm["notes"] = []
        text = "---\n" + dump_yaml(fm) + "---\n\n# " + title + "\n"
        if a.body:
            text += "\n" + a.body.strip() + "\n"
        write(f"{d}/file.md", text)
    print(f"created {os.path.relpath(d, deck.path)}  ({a.mode})  {crate}")
    return 0


def update_front_matter(card, mutate):
    fm_text, body = split_front_matter(card.file_text)
    fm = load_yaml(fm_text, card.rel_path) if fm_text is not None else {}
    mutate(fm)
    fm["updated"] = now_unix()
    write(os.path.join(card.path, "file.md"), "---\n" + dump_yaml(fm) + "---\n\n" + body.lstrip("\n"))


def touch_updated(card):
    if card.mode != "cabinet":
        return
    p = os.path.join(card.path, "rosedoc.yaml")
    text = open(p, encoding="utf-8").read()
    if re.search(r"^updated:.*$", text, re.M):
        text = re.sub(r"^updated:.*$", f"updated: {now_unix()}", text, count=1, flags=re.M)
    else:
        text = text.rstrip("\n") + f"\nupdated: {now_unix()}\n"
    write(p, text)


def cmd_note(deck, a):
    card = deck.pick(a.card)
    now = now_unix()
    house = a.house or card.house or "io"
    title = a.title or one_line(a.text, 60)
    if card.mode == "cabinet":
        p = os.path.join(card.path, "cabinet.notes")
        old = open(p, encoding="utf-8").read() if os.path.exists(p) else ""
        chunk = format_note(note_id(house), house, title, a.kind, now, a.text)
        write(p, (old.rstrip("\n") + "\n=====\n" if old.strip() else "") + chunk)
        touch_updated(card)
    else:
        def add(fm):
            fm["notes"] = list(fm.get("notes") or [])
            fm["notes"].append({"note_id": note_id(house), "house": house, "title": title,
                                "classification": a.kind, "date": now, "body": a.text.strip()})
        update_front_matter(card, add)
    print(f"noted on '{card.title}': {to_date(now)} [{a.kind}] {title}")
    return 0


def cmd_link(deck, a):
    src = deck.pick(getattr(a, "from"))
    rel = a.rel.strip()
    if not rel:
        raise Problem("relationship verb is empty")
    dst = None
    try:
        dst = deck.pick(a.to)
    except Problem as e:
        if "matches" in str(e) and "no card matches" not in str(e):
            raise
    if dst is src:
        raise Problem("a card cannot link to itself")
    if dst is None:
        to_value, to_label = a.to.strip(), a.to.strip() + " (concept)"
    else:
        to_value = dst.title if src.mode == "frontmatter" else dst.crate
        to_label = dst.title
    for t in src.threads:
        same_rel = norm(t["rel"]) == norm(rel)
        if same_rel and ((dst is not None and deck.resolve(t["to"], src)["card"] is dst)
                         or (dst is None and t["to"] == to_value)):
            print(f"already linked: {src.title} —{rel}→ {to_label}")
            return 0
    now = now_unix()
    if src.mode == "cabinet":
        p = os.path.join(src.path, "cu-tags.yaml")
        cu = load_yaml(open(p, encoding="utf-8").read(), p) if os.path.exists(p) else {}
        cu["threads"] = list(cu.get("threads") or [])
        cu["threads"].append({"id": f"{src.crate}*{rel}>{to_value}", "at": now,
                              "from": src.crate, "rel": rel, "to": to_value})
        write(p, dump_yaml(cu))
        touch_updated(src)
    else:
        update_front_matter(src, lambda fm: fm.__setitem__("links", list(fm.get("links") or []) + [
            {"from": src.title, "rel": rel, "to": to_value, "at": now}]))
    back = " (shows as a backlink on the target)" if dst else ""
    print(f"linked: {src.title} —{rel}→ {to_label}{back}")
    return 0


# ---------------------------------------------------------------- CLI

def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-d", "--deck", default=argparse.SUPPRESS, help="deck folder (default: cwd if it is a deck, "
                        "else $ROSEDOC_DECK, else the nearest deck folder above cwd)")
    p = argparse.ArgumentParser(prog="rosedoc", parents=[common],
                                description="One-screen reader, search and writer for .rosedoc decks.")
    sub = p.add_subparsers(dest="cmd", metavar="command")

    ls = sub.add_parser("ls", aliases=["list"], parents=[common], help="one line per card")
    ls.add_argument("--nudge", action="store_true", help="only cards with nudge true")
    ls.add_argument("--firmness", help="filter by firmness, e.g. settled")
    ls.add_argument("--bin", help="filter by bin/folder, e.g. projects; '.' = deck root")
    ls.add_argument("--tag", help="filter by tag")
    ls.add_argument("--flat", action="store_true", help="no bin group headers")

    sh = sub.add_parser("show", parents=[common], help="one-screen card view")
    sh.add_argument("query")
    sh.add_argument("--only", help="segments: body, meta, links, notes (comma-separated)")
    sh.add_argument("--compact", action="store_true", help="ultra-short summary")
    sh.add_argument("--full", action="store_true", help="print full note bodies")

    se = sub.add_parser("search", parents=[common], help="search segments across the deck")
    se.add_argument("query")
    se.add_argument("--in", dest="where", choices=("all",) + SEGMENTS, default="all")
    se.add_argument("--all-hits", action="store_true", help="every matching segment per card")

    li = sub.add_parser("links", parents=[common], help="resolved relationships (card or whole deck)")
    li.add_argument("query", nargs="?")

    sub.add_parser("check", parents=[common], help="validate the deck")

    nw = sub.add_parser("new", parents=[common], help="create a card")
    nw.add_argument("title")
    nw.add_argument("--mode", choices=("cabinet", "frontmatter"), default="cabinet")
    nw.add_argument("--bin", help="subfolder, e.g. projects")
    nw.add_argument("--firmness", default="current plan")
    nw.add_argument("--nudge", action="store_true")
    nw.add_argument("--body", help="body markdown")
    nw.add_argument("--tags", help="comma-separated tags")
    nw.add_argument("--house", default="io")
    nw.add_argument("--by", default="", help="learned-by value")
    nw.add_argument("--said-on", help="YYYY-MM-DD")

    no = sub.add_parser("note", parents=[common], help="append a dated note to a card")
    no.add_argument("card")
    no.add_argument("text")
    no.add_argument("--title", help="note title (default: start of the text)")
    no.add_argument("--kind", default="note", help="classification: note, decision, fact, open question")
    no.add_argument("--house", help="note house (default: the card's house)")

    lk = sub.add_parser("link", parents=[common], help="add a named relationship")
    lk.add_argument("from")
    lk.add_argument("rel")
    lk.add_argument("to")
    return p


def main(argv=None):
    parser = build_parser()
    a = parser.parse_args(argv)
    if not a.cmd:
        parser.print_help()
        return 0
    try:
        deck = Deck(resolve_deck(getattr(a, "deck", None)))
        cmds = {"ls": cmd_ls, "list": cmd_ls, "show": cmd_show, "search": cmd_search,
                "links": cmd_links, "check": cmd_check, "new": cmd_new, "note": cmd_note,
                "link": cmd_link}
        return cmds[a.cmd](deck, a)
    except Problem as e:
        print(f"rosedoc: {e}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())

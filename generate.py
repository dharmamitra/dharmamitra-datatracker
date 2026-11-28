#!/usr/bin/env python3
"""Build the Dharmamitra data-update log (index.html + data/updates.json) from the git history of the
DharmaNexus data repositories. Activity is bundled per ISO week (Monday-Sunday, UTC).

usage: generate.py [--repos-dir DIR] [--no-fetch] [--full]
  DIR holds clones named dharmanexus-<lang> (default: ~/data); blobless clones are enough. Each is fetched first unless
  --no-fetch. By default the weeks already stored in data/updates.json are kept and only the latest stored week and
  newer ones are recomputed (--full recomputes everything).
Hand-written notes for a week go in notes/<YYYY-Www>.html (an HTML fragment shown at the top of that week).
"""
import argparse, datetime as dt, html, json, os, re, subprocess, collections

HERE = os.path.dirname(os.path.abspath(__file__))
REPOS = [  # (repo, language code, catalog prefix, language name, public)
    ("dharmanexus-sanskrit", "sa", "SA", "Sanskrit", True),
    ("dharmanexus-tibetan", "bo", "BO", "Tibetan", False),
    ("dharmanexus-chinese", "zh", "ZH", "Chinese", True),
    ("dharmanexus-pali", "pa", "PA", "Pali", True),
]
GH = "https://github.com/dharmamitra"
DB = "https://dharmamitra.org/nexus/db"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
BIG = 40          # a week with more changed texts than this gets an automatic summary by category
LIST_MAX = 200    # longest list printed per section
JSON_MAX = 200    # items stored per list in data/updates.json (full counts and counts by category are always stored)
IDS_MAX = 30      # text ids stored per metadata group
FORMAT = 2
FIELD_GROUPS = [
    ("titles", {"displayName", "uniformtitle", "title"}),
    ("authors and attributions", {"author", "authors", "author_id"}),
    ("dates", {"not_before", "not_after", "dating_confidence"}),
    ("descriptions and provenance notes", {"raw_metadata", "raw_metadata_confidence", "notes", "source"}),
    ("classification", {"category", "collection", "filenr"}),
]


def git(repo, *args, binary=False):
    out = subprocess.run(["git", "-C", repo, *args], capture_output=True, check=True).stdout
    return out if binary else out.decode("utf-8", "replace")


def default_branch(repo):
    try: return git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip()
    except subprocess.CalledProcessError:
        for b in ("origin/master", "origin/main"):
            if subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "-q", b], capture_output=True).returncode == 0: return b
        raise


def catalog(repo, rev, prefix):
    if rev == EMPTY_TREE: return {}
    try: raw = git(repo, "show", f"{rev}:{prefix}_files.json", binary=True)
    except subprocess.CalledProcessError: return {}
    try: d = json.loads(raw)
    except ValueError: return {}
    items = d if isinstance(d, list) else list(d.values())
    return {(x.get("filename") or x.get("textname")): x for x in items if isinstance(x, dict) and (x.get("filename") or x.get("textname"))}


def categories(repo, rev, prefix):
    try: d = json.loads(git(repo, "show", f"{rev}:{prefix}_category-names.json", binary=True))
    except Exception: return {}
    return {x.get("category"): x.get("displayName") for x in d if isinstance(x, dict)} if isinstance(d, list) else {}


PROVENANCE = re.compile(r"(?i)\s*[;(,.]?\s*(?:provided by|photocopy|kindly supplied|supplied by|e-?text\b|input\b|input and|"
                        r"proof-?read|digiti[sz]ed|revised and converted|converted|an e-book|download|gretil|dsbc|titus|"
                        r"nagarjuna institute|per gretil|standard (?:sanskrit )?(?:critical )?ed|note\b|nb\b|%|\{|bold\b|underline\b|"
                        r"\(for details|typed by|keyed|ocr\b|scan|pdf|courtesy|obtained|source\b|archive)")
URL = re.compile(r"\[([^\]]*)\]\([^)]*\)|https?://\S+")


def edition(entry):
    """The edition a text is based on (only the bibliographic 'Edition' line of the catalog, never scan/source notes)."""
    m = re.search(r"^\*\*Edition:\*\*\s*(.+)$", entry.get("raw_metadata") or "", re.M)
    if not m: return None
    e = URL.sub(lambda k: k.group(1) or "", m.group(1)).replace("*", "")
    e = re.sub(r"^\s*(OCR|e-?text|scan|digiti[sz]ed copy)\s+of\s+", "", e, flags=re.I)
    e = PROVENANCE.split(e)[0]                      # bibliographic citation only: no provenance, input or scan notes
    e = re.sub(r"\s+", " ", e).strip(" .;,:-–(")
    if len(e) > 260: e = e[:260].rsplit(" ", 1)[0] + " …"
    return e or None


def title(entry, tid):
    t = (entry or {}).get("displayName") or (entry or {}).get("uniformtitle") or tid
    return re.sub(r"\s+", " ", str(t)).strip()


def week_of(ts):
    d = dt.datetime.fromtimestamp(int(ts), dt.timezone.utc).date()
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def week_range(wk):
    y, w = map(int, wk.split("-W"))
    mon = dt.date.fromisocalendar(y, w, 1)
    return mon, mon + dt.timedelta(days=6)


def diff(repo, a, b):
    out = git(repo, "diff", "-z", "--name-status", "--no-renames", a, b, "--", "segments", "translations", "metadata")
    parts = out.split("\0")
    res = []
    for i in range(0, len(parts) - 1, 2):
        res.append((parts[i], parts[i + 1]))
    return res


def stem(path): return os.path.splitext(os.path.basename(path))[0]


def pack_list(items):
    return items[:JSON_MAX]


def analyse(name, lang, prefix, lname, public, repo, stored=None):
    """Weekly records for one repository. `stored`: weeks kept from an earlier run; everything from the latest stored
    week on is recomputed, earlier weeks are reused as they are."""
    br = default_branch(repo)
    log = [l.split(" ", 1) for l in git(repo, "log", "--first-parent", "--format=%H %ct", br).splitlines()]
    weeks = collections.OrderedDict()
    for sha, ts in reversed(log): weeks.setdefault(week_of(ts), []).append(sha)
    out, base = {}, EMPTY_TREE
    if stored:
        on_branch = {sha for sha, _ in log}
        keep = sorted(stored)[:-1]                     # the latest stored week may have grown: recompute it
        if keep and all(stored[w]["commit"] in on_branch for w in keep):
            out = {w: stored[w] for w in keep}; base = stored[keep[-1]]["commit"]
            weeks = collections.OrderedDict((w, v) for w, v in weeks.items() if w > keep[-1])
    for wk, shas in weeks.items():
        head = shas[-1]
        files = diff(repo, base, head)
        seg = {"A": set(), "D": set(), "M": set()}
        trans = collections.Counter(); meta_files = set()
        for st, p in files:
            k = st[0] if st[0] in "ADM" else "M"
            if p.startswith("segments/") and p.endswith(".json"): seg[k].add(stem(p))
            elif p.startswith("translations/") and p.endswith(".json"): trans[k] += 1
            elif p.startswith("metadata/"): meta_files.add(re.sub(r"-metadata$", "", stem(p)))
        c0, c1 = catalog(repo, base, prefix), catalog(repo, head, prefix)
        cats = categories(repo, head, prefix)
        added = seg["A"] - seg["D"]; removed = seg["D"] - seg["A"]; revised = seg["M"] | (seg["A"] & seg["D"])
        fields = collections.defaultdict(set)
        for tid in set(c0) & set(c1):
            if c0[tid] == c1[tid] or tid in added: continue
            ks = {k for k in set(c0[tid]) | set(c1[tid]) if c0[tid].get(k) != c1[tid].get(k)}
            for g, fs in FIELD_GROUPS:
                if ks & fs: fields[g].add(tid); ks -= fs
            if ks: fields["other catalog fields"].add(tid)
        cat_added = {t for t in set(c1) - set(c0) if t not in added}
        cat_removed = {t for t in set(c0) - set(c1) if t not in removed}
        meta_only = (meta_files - added - removed - set().union(*fields.values()) if fields else meta_files - added - removed)
        if meta_only: fields["descriptions and provenance notes"] |= {t for t in meta_only}

        def item(tid, cat):
            e = cat.get(tid) or {}
            d = {"id": tid, "title": title(e, tid), "category": cats.get(e.get("category"), e.get("category"))}
            ed = edition(e)
            if ed: d["edition"] = ed
            if public and cat is c1: d["file"] = f"{GH}/{name}/blob/{head}/segments/{tid}.json"
            if cat is c1: d["db"] = f"{DB}/{lang}/{tid}/text"
            return d
        lists = {"added": [item(t, c1) for t in sorted(added)], "removed": [item(t, c0) for t in sorted(removed)],
                 "revised": [item(t, c1) for t in sorted(revised)]}
        meta_all = set().union(*fields.values()) if fields else set()
        out[wk] = {
            "commit": head, "commits": len(shas), "first": base == EMPTY_TREE,
            "n": {**{k: len(v) for k, v in lists.items()}, "metadata_texts": len(meta_all),
                  "catalog_added": len(cat_added), "catalog_removed": len(cat_removed)},
            "by_category": {k: dict(collections.Counter(i.get("category") or "uncategorised" for i in v)) for k, v in lists.items() if v},
            **{k: pack_list(v) for k, v in lists.items()},
            "metadata": {g: {"count": len(v), "ids": sorted(v)[:IDS_MAX]} for g, v in fields.items()},
            "translations": dict(trans),
        }
        base = head
    return out


# ---------------------------------------------------------------- activity chart
KINDS = [("added", "Texts added", "--series-1"), ("revised", "Texts revised or removed", "--series-2"),
         ("metadata", "Catalogue / metadata updates", "--series-3"), ("translations", "Machine-translation files", "--series-4")]


def counts(w):
    n = w["n"]
    return {"added": n["added"], "revised": n["revised"] + n["removed"], "metadata": n["metadata_texts"],
            "translations": sum(w["translations"].values())}


def damp(n):
    """Bar height per kind: logarithmic, so a bulk pass over thousands of files reads as 'big' without flattening
    everything else (1 -> 1, 10 -> 2, 100 -> 3, 10,000 -> 5)."""
    import math
    return 0 if n <= 0 else 1 + math.log10(n)


def svg_bars(periods, title, label_every):
    W, H, PAD_L, PAD_B, TOP = 900, 190, 8, 34, 10
    n = len(periods); bw = (W - PAD_L * 2) / max(n, 1)
    vmax = max([sum(damp(c[k]) for k, *_ in KINDS) for _, c in periods] + [1])
    sy = (H - PAD_B - TOP) / vmax
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{esc(title)}" class="pulse">']
    for i, (lab, c) in enumerate(periods):
        x = PAD_L + i * bw; y = H - PAD_B
        tip = f"{lab}: " + "; ".join(f"{c[k]:,} {nm.lower()}" for k, nm, _ in KINDS if c[k]) if any(c.values()) else f"{lab}: no changes"
        out.append(f'<g><title>{esc(tip)}</title><rect x="{x:.1f}" y="{TOP}" width="{bw:.1f}" height="{H - PAD_B - TOP}" fill="transparent"/>')
        for k, nm, var in KINDS:
            h = damp(c[k]) * sy
            if h <= 0: continue
            y -= h
            out.append(f'<rect x="{x + 1:.1f}" y="{y:.1f}" width="{max(bw - 2, 1):.1f}" height="{max(h - 2, 1):.1f}" fill="var({var})"/>')
        out.append("</g>")
        if i % label_every == 0:
            out.append(f'<text x="{x + bw / 2:.1f}" y="{H - PAD_B + 14}" text-anchor="middle" class="tick">{esc(lab)}</text>')
    out.append(f'<line x1="{PAD_L}" x2="{W - PAD_L}" y1="{H - PAD_B}" y2="{H - PAD_B}" class="base"/></svg>')
    return "".join(out)


def activity_charts(data):
    wk = collections.defaultdict(lambda: dict.fromkeys([k for k, *_ in KINDS], 0))
    for ws in data.values():
        for w, x in ws.items():
            if x["first"]: continue
            for k, v in counts(x).items(): wk[w][k] += v
    today = dt.datetime.now(dt.timezone.utc).date()
    # weekly: the last 52 calendar weeks, empty weeks included
    weeks = []
    for i in range(51, -1, -1):
        d = today - dt.timedelta(weeks=i); y, w, _ = d.isocalendar(); key = f"{y}-W{w:02d}"
        weeks.append((key, wk.get(key, dict.fromkeys([k for k, *_ in KINDS], 0))))
    weeks_l = [(f"{week_range(k)[0]:%-d %b %y}", c) for k, c in weeks]
    # monthly: from the first activity to now (a week counts in the month of its Monday)
    mo = collections.defaultdict(lambda: dict.fromkeys([k for k, *_ in KINDS], 0))
    for w, c in wk.items():
        m = week_range(w)[0].strftime("%Y-%m")
        for k, v in c.items(): mo[m][k] += v
    first = min(mo) if mo else today.strftime("%Y-%m")
    months, (y, m) = [], map(int, first.split("-"))
    while (y, m) <= (today.year, today.month):
        key = f"{y}-{m:02d}"; months.append((dt.date(y, m, 1).strftime("%b %y"), mo.get(key, dict.fromkeys([k for k, *_ in KINDS], 0))))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    legend = "".join(f'<span class="key"><i style="background:var({v})"></i>{esc(nm)}</span>' for _, nm, v in KINDS)
    rows = "".join(f"<tr><td>{esc(l)}</td>" + "".join(f"<td>{c[k]:,}</td>" for k, *_ in KINDS) + "</tr>" for l, c in months[::-1])
    table = ("<details><summary class=\"small\">Monthly numbers as a table</summary><table><tr><th>Month</th>" +
             "".join(f"<th>{esc(nm)}</th>" for _, nm, _ in KINDS) + "</tr>" + rows + "</table></details>")
    return f"""<div class="viz-root"><h2 style="border:0">Activity</h2>
<p class="small">Each bar stacks the kinds of change in a period. Heights are logarithmic per kind (1, 10, 100, 1,000 …
changed items add 1, 2, 3, 4 … units), so a bulk catalogue pass over thousands of files shows as a large bar
without dwarfing a week in which a few new editions were added. Hover a bar for exact numbers. The initial publication
of each corpus is left out.</p>
<div class="legend">{legend}</div>
<h3>Weekly, last 52 weeks</h3>{svg_bars(weeks_l, "Weekly activity, last 52 weeks", 4)}
<h3>Monthly, since {esc(months[0][0]) if months else ""}</h3>{svg_bars(months, "Monthly activity", 2)}
{table}</div>"""


# ---------------------------------------------------------------- rendering
CSS = """body{font-family:Georgia,serif;max-width:60rem;margin:2rem auto;padding:0 1rem;line-height:1.45;color:#222}
h1{font-size:1.6rem}h2{border-top:1px solid #ccc;padding-top:1rem;font-size:1.25rem}h3{font-size:1.05rem;margin-bottom:.3rem}
ul{margin-top:.2rem}li{margin:.15rem 0}.ed{color:#555}.small{font-size:.9rem;color:#555}details{margin:.3rem 0}
summary{cursor:pointer}
.viz-root{--surface-1:#fcfcfb;--text-secondary:#52514e;--grid:#d9d8d4;--series-1:#2a78d6;--series-2:#eb6834;--series-3:#1baf7a;--series-4:#eda100}
@media (prefers-color-scheme: dark){body{background:#1a1a19;color:#f0efec}a{color:#7fb0ef}.note{background:#262624}
.viz-root{--surface-1:#1a1a19;--text-secondary:#c3c2b7;--grid:#3a3a38;--series-1:#3987e5;--series-2:#d95926;--series-3:#199e70;--series-4:#c98500}}
.pulse{width:100%;height:auto;display:block}.pulse .tick{font-size:11px;fill:var(--text-secondary);font-family:sans-serif}
.pulse .base{stroke:var(--grid);stroke-width:1}.pulse g:hover rect[fill^="var"]{opacity:.8}
.legend{font-size:.9rem;color:var(--text-secondary)}.key{margin-right:1.2rem;white-space:nowrap}
.key i{display:inline-block;width:.8rem;height:.8rem;border-radius:2px;margin-right:.35rem;vertical-align:-1px}
table{border-collapse:collapse;font-size:.85rem}td,th{padding:.15rem .6rem;text-align:right;border-bottom:1px solid var(--grid)}td:first-child,th:first-child{text-align:left}.note{background:#f6f6f0;border-left:3px solid #bba;padding:.4rem .8rem}a{color:#1a4f8b}"""


def esc(s): return html.escape(str(s), quote=True)


def links(d):
    l = []
    if d.get("db"): l.append(f'<a href="{esc(d["db"])}">read in DharmaNexus</a>')
    if d.get("file"): l.append(f'<a href="{esc(d["file"])}">file</a>')
    return (" — " + " · ".join(l)) if l else ""


def li_text(d, verb=None):
    ed = f' <span class="ed">({esc(d["edition"])})</span>' if d.get("edition") else ""
    return f'<li>{esc(d["title"])} <span class="small">[{esc(d["id"])}]</span>{ed}{links(d)}</li>'


def section(label, items, fmt, n):
    if not n: return ""
    body = "\n".join(fmt(x) for x in items[:LIST_MAX])
    more = f'<li class="small">… and {n - min(len(items), LIST_MAX):,} more</li>' if n > min(len(items), LIST_MAX) else ""
    if n <= 12: return f"<p>{label} ({n}):</p><ul>{body}{more}</ul>"
    return f"<details><summary>{label} ({n})</summary><ul>{body}{more}</ul></details>"


def pl(n): return "text" if n == 1 else "texts"


def by_category(bc):
    c = collections.Counter(bc or {})
    return ", ".join(f"{esc(k)}: {v}" for k, v in c.most_common(12)) + (", …" if len(c) > 12 else "")


def render_lang(lname, w):
    parts = []
    a, r, v = w["added"], w["removed"], w["revised"]
    n, bc = w["n"], w.get("by_category", {})
    if w["first"]:
        parts.append(f"<p>Initial publication of the {esc(lname)} corpus: {n['added']:,} texts.</p>")
        if n["added"]: parts.append(f'<p class="small">By category: {by_category(bc.get("added"))}</p>')
        return "\n".join(parts)
    if n["added"] + n["removed"] + n["revised"] > BIG:
        s = []
        if n["added"]: s.append(f"{n['added']:,} {pl(n['added'])} added ({by_category(bc.get('added'))})")
        if n["revised"]: s.append(f"{n['revised']:,} {pl(n['revised'])} revised ({by_category(bc.get('revised'))})")
        if n["removed"]: s.append(f"{n['removed']:,} {pl(n['removed'])} removed")
        parts.append(f'<p class="small">Summary: {"; ".join(s)}.</p>')
    parts.append(section("Editions added", a, li_text, n["added"]))
    parts.append(section("Texts revised (text or segmentation changed)", v, li_text, n["revised"]))
    parts.append(section("Texts removed", r, lambda d: f'<li>{esc(d["title"])} <span class="small">[{esc(d["id"])}]</span></li>', n["removed"]))
    md = w["metadata"]
    if md:
        rows = []
        for g, m in sorted(md.items(), key=lambda kv: -kv[1]["count"]):
            sample = ", ".join(esc(i) for i in m["ids"]) + (f", … ({m['count'] - len(m['ids']):,} more)" if m["count"] > len(m["ids"]) else "")
            rows.append(f"<li>{esc(g)}: {m['count']:,} {pl(m['count'])} <details><summary class=\"small\">which</summary><span class=\"small\">{sample}</span></details></li>")
        parts.append("<p>Catalogue / metadata updates:</p><ul>" + "".join(rows) + "</ul>")
    if n["catalog_added"] or n["catalog_removed"]:
        parts.append(f'<p class="small">Catalogue entries added without text: {n["catalog_added"]:,}; removed: {n["catalog_removed"]:,}.</p>')
    t = w["translations"]
    if t:
        parts.append(f'<p>Machine translations: {t.get("A", 0)} files added, {t.get("M", 0)} updated, {t.get("D", 0)} removed.</p>')
    body = "\n".join(p for p in parts if p)
    return body or '<p class="small">Maintenance only (no change to texts or catalogue).</p>'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos-dir", default=os.path.expanduser("~/data"))
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--full", action="store_true")
    args = ap.parse_args()
    path = os.path.join(HERE, "data", "updates.json")
    old = {}
    if not args.full and os.path.exists(path):
        try:
            old = json.load(open(path))
            if old.get("format") != FORMAT: old = {}
        except ValueError: old = {}
    data = {}
    for name, lang, prefix, lname, public in REPOS:
        repo = os.path.join(args.repos_dir, name)
        if not args.no_fetch: subprocess.run(["git", "-C", repo, "fetch", "-q", "origin"], check=True)
        data[name] = analyse(name, lang, prefix, lname, public, repo, old.get("repos", {}).get(name))
        print(name, len(data[name]), "weeks", flush=True)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    today = dt.datetime.now(dt.timezone.utc).date()
    json.dump({"format": FORMAT, "generated_week": f"{today.isocalendar()[0]}-W{today.isocalendar()[1]:02d}",
               "heads": {name: max(ws.items())[1]["commit"] for name, ws in data.items() if ws}, "repos": data},
              open(path, "w"), ensure_ascii=False, separators=(",", ":"))

    weeks = sorted({w for d in data.values() for w in d}, reverse=True)
    pulse = activity_charts(data)
    today = dt.datetime.now(dt.timezone.utc).date(); cur = f"{today.isocalendar()[0]}-W{today.isocalendar()[1]:02d}"
    sec = []
    for wk in weeks:
        mon, sun = week_range(wk)
        when = f"{mon:%-d %B %Y} – {sun:%-d %B %Y}" + (" (in progress)" if wk == cur else "")
        h = [f'<h2 id="{wk}">Week {wk[-2:]}, {mon.year}: {when}</h2>']
        note = os.path.join(HERE, "notes", f"{wk}.html")
        if os.path.exists(note): h.append(f'<div class="note">{open(note).read()}</div>')
        for name, lang, prefix, lname, public in REPOS:
            w = data[name].get(wk)
            if not w: continue
            repo_ref = f'<a href="{GH}/{name}/tree/{w["commit"]}">{esc(name)}</a>' if public else f"{esc(name)}, links lead to DharmaNexus"
            h.append(f'<h3>{esc(lname)} <span class="small">({repo_ref})</span></h3>')
            h.append(render_lang(lname, w))
        sec.append("\n".join(h))
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Dharmamitra data updates</title><style>{CSS}</style></head><body>
<h1>Dharmamitra data updates</h1>
<p>Changes to the text corpora behind <a href="https://dharmamitra.org/nexus">DharmaNexus</a> and Dharmamitra:
Sanskrit, Tibetan, Chinese and Pali. Activity is bundled by week (Monday to Sunday, UTC), newest first.
For each week we list editions added, texts whose wording or segmentation was revised, texts removed,
catalogue and metadata updates, and machine-translation updates. Links lead to the text in DharmaNexus and to the
data file in the public repositories (<a href="{GH}/dharmanexus-sanskrit">Sanskrit</a>,
<a href="{GH}/dharmanexus-chinese">Chinese</a>, <a href="{GH}/dharmanexus-pali">Pali</a>).</p>
{pulse}
<p class="small">Generated {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M} UTC from the repository histories.
Machine-readable: <a href="data/updates.json">data/updates.json</a>.
Source of this page: <a href="{GH}/dharmamitra-datatracker">dharmamitra-datatracker</a>.</p>
{chr(10).join(sec)}
</body></html>
"""
    open(os.path.join(HERE, "index.html"), "w").write(page)
    print("weeks", len(weeks))


if __name__ == "__main__":
    main()

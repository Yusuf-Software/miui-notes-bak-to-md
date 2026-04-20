#!/usr/bin/env python3
"""
MIUI Notes (.bak) → Markdown export — all-in-one.

Handles:
  • text notes   (type="common")    → Markdown, preserving folder structure
  • mind maps    (type="mind")      → Mermaid + outline Markdown
  • voice memos  (<sound fileid>)   → playable [🎙 Voice memo](...) links
  • images                          → correct extension lookup by hash
  • locked notes ("Locked" in title) → bucketed into Locked/ folder
  • timestamps                      → creation date in body, modified date on fs

Output tree:
  <output>/
    <folder>/<title>.md
    Locked/<title>.md
    Miscellaneous/          (notes with no folder assignment)
    Mind Map/               (mindmaps land next to text notes in the user folder)
    .attachments/<hash>.<ext>

Usage:
  python miui_export.py <BAK_FILE> [--output Notes] [--keep-html]
"""
from __future__ import annotations
import argparse, datetime, json, os, pathlib, re, shutil, \
       sys, tarfile, tempfile, warnings

from markdownify import markdownify as md
from bs4 import MarkupResemblesLocatorWarning

# Binary .bak parser (varint, protobuf field markers, header stripping).
# Vendored from cacciapesca/miui-notes-exporter with small patches — see
# miui_parser.py. We keep their parser as-is and swap out the output stages.
import miui_parser as exp

# ---------------------------------------------------------------------------
# Binary → structured records
# ---------------------------------------------------------------------------
AUDIO_EXTS = {"mp3", "mpeg", "wav", "m4a", "aac", "ogg"}
MIME_MIMIND = b"<MiMind Prdfix>"

def parse_bak(bak_path: pathlib.Path) -> tuple[pathlib.Path, list[dict]]:
    """Extract .bak, walk the notes database, return (attachments_dir, notes)."""
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="miui_"))
    exp.strip_bak_header(bak_path, tmp / "x.tar")
    with tarfile.open(tmp / "x.tar") as t:
        t.extractall(tmp)
    raw = (tmp / "apps/com.miui.notes/miui_bak/_tmp_bak").read_bytes()
    att_src = tmp / "apps/com.miui.notes/miui_att"

    pos = exp.expect_byte(raw, 0, exp.MARKER_FILE_START)
    database_len, pos = exp.varint_decode(raw, pos)
    _, pos = exp.parse_groups(raw, pos)

    notes = []
    while pos < database_len and raw[pos] == exp.MARKER_NOTE_START:
        pos += 1
        _, pos = exp.varint_decode(raw, pos)

        pos = exp.expect_byte(raw, pos, exp.MARKER_NOTE_ID); nid, pos = exp.read_utf8_field(raw, pos)
        pos = exp.expect_byte(raw, pos, exp.MARKER_NOTE_ALARM); _, pos = exp.varint_decode(raw, pos)
        pos = exp.expect_byte(raw, pos, exp.MARKER_NOTE_UNKNOWN_1); pos = exp.skip_length_prefixed_data(raw, pos)
        pos = exp.expect_byte(raw, pos, exp.MARKER_NOTE_CREATION_TIME); ct, pos = exp.varint_decode(raw, pos)
        pos = exp.expect_byte(raw, pos, exp.MARKER_NOTE_LAST_MOD_TIME); mt, pos = exp.varint_decode(raw, pos)
        pos = exp.expect_byte(raw, pos, exp.MARKER_NOTE_UNKNOWN_2); pos = exp.skip_length_prefixed_data(raw, pos)
        pos = exp.expect_byte(raw, pos, exp.MARKER_NOTE_CONTENT); body, pos = exp.read_length_prefixed_data(raw, pos)
        pos = exp.expect_byte(raw, pos, exp.MARKER_NOTE_LEN_TO_FOOTER); _, pos = exp.read_length_prefixed_data(raw, pos)

        footers = []
        while raw[pos] == exp.MARKER_IMAGE_FOOTER:
            img, pos = exp.parse_image(raw, pos)
            footers.append((str(img.filename), img.extension))

        group = ""
        if raw[pos] == exp.MARKER_NOTE_GROUP:
            pos += 1; group, pos = exp.read_utf8_field(raw, pos)
        pos = exp.expect_byte(raw, pos, exp.MARKER_NOTE_UNKNOWN_3); pos = exp.skip_length_prefixed_data(raw, pos)
        pos = exp.expect_byte(raw, pos, exp.MARKER_NOTE_BACKGROUND_ID); _, pos = exp.varint_decode(raw, pos)
        pos = exp.expect_byte(raw, pos, exp.MARKER_NOTE_TITLE); tr, pos = exp.read_length_prefixed_data(raw, pos)
        title = tr.decode("utf-8", errors="replace") if tr else f"Note {nid}"
        pos = exp.expect_byte(raw, pos, exp.MARKER_NOTE_TYPE); nt, pos = exp.read_utf8_field(raw, pos)
        pos = exp.expect_bytes(raw, pos, exp.MARKER_NOTE_MINDMAP_CODE_1); mm1, pos = exp.read_length_prefixed_data(raw, pos)
        pos = exp.expect_bytes(raw, pos, exp.MARKER_NOTE_MINDMAP_CODE_2); _,   pos = exp.read_length_prefixed_data(raw, pos)

        notes.append({
            "id": nid, "title": title, "type": nt, "group": group,
            "body": body, "footers": footers, "mm1": mm1,
            "created": ct, "modified": mt,
        })
    return att_src, notes, tmp

# ---------------------------------------------------------------------------
# Attachments
# ---------------------------------------------------------------------------
def copy_attachments(att_src: pathlib.Path, att_dst: pathlib.Path,
                     hash_to_ext: dict[str, str]) -> int:
    """Copy attachments from the extracted miui_att/ into <output>/.attachments/,
    applying the correct extension discovered in each note's image-footer.
    Avoids double extensions when tar entries already include a suffix."""
    att_dst.mkdir(parents=True, exist_ok=True)
    copied = 0
    for src in att_src.iterdir():
        if not src.is_file(): continue
        stem = src.name.split(".", 1)[0]              # drop whatever tar suffix is there
        ext = hash_to_ext.get(stem, "")                # authoritative extension from protobuf
        if not ext and "." in src.name:
            ext = "." + src.name.split(".", 1)[1]      # fallback: trust tar's suffix
        dest = att_dst / (stem + ext)
        if dest.exists(): continue
        shutil.copy2(src, dest)
        copied += 1
    return copied

# ---------------------------------------------------------------------------
# Text-note rendering
# ---------------------------------------------------------------------------
INLINE_IMG_RE = re.compile(r"\u263a (?P<hash>[a-f0-9]{40})<0/></>")
SOUND_RE      = re.compile(r'<sound\s+fileid="(?P<fid>[^"]+)"[^>]*/>', re.IGNORECASE)

def _header(note: dict) -> str:
    c = datetime.datetime.fromtimestamp(note["created"]  // 1000)
    m = datetime.datetime.fromtimestamp(note["modified"] // 1000)
    title = note["title"].replace("\n", " ").strip() or "Untitled"
    return f"# {title}\n\nNote created on: {c}\nLast modified on: {m}\n\n"

def render_text_note(note: dict, keep_html: bool) -> str:
    """Convert a type=common note body to Markdown, fixing inline images and
    turning <sound> tags into playable audio links before markdownify runs."""
    hash_ext = {fname: ext for fname, ext in note["footers"] if "." not in fname}
    body = note["body"].decode("utf-8", errors="replace")

    body = INLINE_IMG_RE.sub(
        lambda m: f"<img src='../.attachments/{m['hash']}{hash_ext.get(m['hash'], '')}'>",
        body,
    )
    body = SOUND_RE.sub(
        lambda m: f"\n\n🎙 [Voice memo](../.attachments/{m['fid']})\n\n",
        body,
    )

    header = _header(note)
    if keep_html:
        return header + body + "\n"
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=MarkupResemblesLocatorWarning)
        return header + md(body) + "\n"

# ---------------------------------------------------------------------------
# Mind-map rendering
# ---------------------------------------------------------------------------
def _lenient_json_loads(s: str):
    return json.loads(re.sub(r"\\(?![\"\\/bfnrtu])", "", s))

def _label(node) -> str:
    s = node.get("label") or ""
    # MiMind double-escapes newlines/tabs inside labels
    s = s.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", " ")
    return s.replace("\r", "").strip()

def _render_mermaid(root) -> str:
    lines = ["```mermaid", "mindmap"]
    counter = [0]
    def clean(s): return s.replace('"', "'").replace("\n", " ").strip() or "·"
    def emit(node, depth):
        counter[0] += 1
        indent = "  " * (depth + 1)
        lab = clean(_label(node))
        lines.append(f'{indent}root(("{lab}"))' if depth == 0 else f'{indent}n{counter[0]}["{lab}"]')
        for c in node.get("children") or []:
            emit(c, depth + 1)
    emit(root, 0)
    lines.append("```")
    return "\n".join(lines)

def _render_outline(root) -> str:
    lines = []
    def emit(node, depth):
        lab = _label(node).replace("\n", " ").strip() or "·"
        lines.append(f"{'  '*depth}- {lab}")
        for c in node.get("children") or []:
            emit(c, depth + 1)
    emit(root, 0)
    return "\n".join(lines)

def _count_nodes(root) -> int:
    return 1 + sum(_count_nodes(c) for c in (root.get("children") or []))

def render_mindmap(note: dict) -> str | None:
    mm = note["mm1"]
    if not mm.startswith(MIME_MIMIND):
        return None
    try:
        outer = json.loads(mm[len(MIME_MIMIND):].decode("utf-8"))
        tree = _lenient_json_loads(outer["content"])["data"]
    except Exception as e:
        print(f"  ! mindmap parse failed for {note['title']!r}: {e}")
        return None

    n = _count_nodes(tree)
    return (
        f"{_header(note)}"
        f"*Mind map · {n} nodes*\n\n"
        f"{_render_mermaid(tree)}\n\n"
        f"### Outline\n\n"
        f"{_render_outline(tree)}\n"
    )

# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def target_folder(note: dict, out_dir: pathlib.Path) -> pathlib.Path:
    if "Locked" in note["title"]:
        return out_dir / "Locked"
    if note["group"]:
        return out_dir / note["group"]
    return out_dir / "Miscellaneous"

def write_note(note: dict, out_dir: pathlib.Path, keep_html: bool) -> pathlib.Path | None:
    if note["type"] == "common":
        doc = render_text_note(note, keep_html)
        suffix = ""
    elif note["type"] == "mind":
        doc = render_mindmap(note)
        if doc is None: return None
        suffix = " (mindmap)"
    else:
        print(f"  ! unsupported note type {note['type']!r}, skipping {note['title']!r}")
        return None

    ext = ".html" if (keep_html and note["type"] == "common") else ".md"
    folder = target_folder(note, out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    base = exp.sanitize_filename_windows(note["title"]) + suffix
    target = folder / (base + ext)
    if target.exists():
        target = folder / f"{base} (id {note['id']}){ext}"
    target.write_text(doc, encoding="utf-8")
    mt = note["modified"] / 1000
    os.utime(target, (mt, mt))
    return target

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("bak", type=pathlib.Path, help="Path to Notes(com.miui.notes).bak")
    ap.add_argument("--output", "-o", type=pathlib.Path, default=pathlib.Path("Notes"),
                    help="Output directory (default: Notes/)")
    ap.add_argument("--keep-html", action="store_true",
                    help="Emit raw HTML for text notes instead of Markdown")
    args = ap.parse_args()

    bak = args.bak.resolve()
    out = args.output.resolve()
    if not bak.is_file():
        sys.exit(f"error: file not found: {bak}")

    print(f"Extracting {bak.name} …")
    att_src, notes, tmp = parse_bak(bak)
    try:
        print(f"  parsed {len(notes)} note(s)")

        # Collect authoritative hash→extension map from all footers.
        hash_to_ext: dict[str, str] = {}
        for n in notes:
            for fname, ext in n["footers"]:
                stem = fname.split(".", 1)[0]
                hash_to_ext.setdefault(stem, ext)

        print("Copying attachments …")
        copied = copy_attachments(att_src, out / ".attachments", hash_to_ext)
        print(f"  {copied} attachment(s) copied")

        print("Writing notes …")
        stats = {"common": 0, "mind": 0, "locked": 0, "skipped": 0, "audio": 0, "images": 0}
        for n in notes:
            path = write_note(n, out, args.keep_html)
            if path is None: stats["skipped"] += 1; continue
            if "Locked" in n["title"]:       stats["locked"] += 1
            if n["type"] == "common":        stats["common"] += 1
            elif n["type"] == "mind":        stats["mind"]   += 1
            # footer tallies
            for _, ext in n["footers"]:
                if ext.lstrip(".").lower() in AUDIO_EXTS: stats["audio"]  += 1
                else:                                      stats["images"] += 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\nDone.")
    print(f"  {stats['common']:>4} text notes (including {stats['locked']} locked)")
    print(f"  {stats['mind']:>4} mind maps")
    print(f"  {stats['skipped']:>4} skipped (unsupported type)")
    print(f"  {stats['images']:>4} image footers · {stats['audio']} audio footers")
    print(f"  → {out.relative_to(pathlib.Path.cwd()) if out.is_relative_to(pathlib.Path.cwd()) else out}/")


if __name__ == "__main__":
    main()

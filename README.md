# miui-notes-bak-to-md

Convert a MIUI / Xiaomi Notes `.bak` file into a clean folder of Markdown files — with folders, timestamps, images, **mind maps** (as Mermaid + outline), **voice memos** (as playable audio links), and **locked notes** all preserved.

Works offline. No Mi Cloud, no ADB, no phone needed at export time. Just the `.bak`.

## Features

- 📁 **Folder structure preserved** — each note lands in its original folder
- 📝 **Text notes** → Markdown (bold, italic, strikethrough, lists, headers, blockquotes, checkboxes)
- 🧠 **Mind maps** → [Mermaid `mindmap` diagram](https://mermaid.js.org/syntax/mindmap.html) + a nested Markdown outline (renders in GitHub, Obsidian, VS Code)
- 🎙 **Voice memos** → `[🎙 Voice memo](…)` links at the exact spot they appear in the note
- 🖼️ **Images** → extracted to `.attachments/` and linked with the correct extension (hash-keyed, not positional)
- 🔒 **Locked notes** → any note with `"Locked"` in the title is bucketed into `Locked/`
- 🕓 **Both timestamps** — `Note created on:` and `Last modified on:` in the file, plus the filesystem `mtime` matches the last-edit time

## Getting your backup file

On your Xiaomi phone:

1. **Settings → About phone → Back up and restore → Mobile device**
2. Enter your PIN.
3. Under **Other system app data**, tick **Notes** (and nothing else — keeps the backup small).
4. *(Optional)* If you want locked/private notes included, enable **"Include private notes"** first.
5. Tap **Back up**.

The file is saved to `MIUI/Backup/AllBackup/<YYYYMMDD_HHMMSS>/Notes(com.miui.notes).bak`. Copy it off the phone however you like (USB, Mi Drop, etc.).

## Install

Requires Python 3.10+.

```bash
git clone https://github.com/<you>/miui-notes-bak-to-md.git
cd miui-notes-bak-to-md
pip install -r requirements.txt
```

## Usage

```bash
python miui_export.py 'Notes(com.miui.notes).bak'
```

That's it. Output goes to `Notes/` by default.

### Options

| Flag | Description |
|---|---|
| `--output DIR`, `-o DIR` | Output directory (default: `Notes/`) |
| `--keep-html` | Emit raw HTML for text notes instead of converting to Markdown |

### Example run

```
$ python miui_export.py 'Notes(com.miui.notes).bak'
Extracting Notes(com.miui.notes).bak …
  parsed 250 note(s)
Copying attachments …
  40 attachment(s) copied
Writing notes …

Done.
   240 text notes (including 5 locked)
    10 mind maps
     0 skipped (unsupported type)
    42 image footers · 3 audio footers
  → Notes/
```

## Output layout

```
Notes/
├── Work/
│   ├── Standup Agenda.md
│   ├── Sprint Goals.md
│   └── …
├── Mind Map/
│   ├── Project Plan (mindmap).md     ← Mermaid + outline
│   └── …
├── Locked/                            ← any title containing "Locked"
│   ├── Locked_ Accounts.md
│   └── …
├── Miscellaneous/                     ← notes with no folder assignment
│   └── …
└── .attachments/
    ├── <hash>.jpeg
    ├── <hash>.png
    └── <hash>.mp3
```

Every `.md` starts with:

```
# <title>

Note created on: 2022-10-13 11:56:13
Last modified on: 2024-02-18 00:43:14

<body>
```

## What's in a mind-map file

Each mind-map note becomes one `.md` file with both a Mermaid diagram (for visual rendering) and a nested Markdown list (so the text is always readable even if Mermaid fails on special characters):

````markdown
# Project Plan

Note created on: 2024-01-15 09:00:00
Last modified on: 2024-03-02 18:45:12

*Mind map · 9 nodes*

```mermaid
mindmap
  root(("Project Plan"))
    n2["Research"]
      n3["Users"]
      n4["Competitors"]
    n5["Design"]
      n6["Wireframes"]
      n7["Mockups"]
    n8["Build"]
    n9["Launch"]
```

### Outline

- Project Plan
  - Research
    - Users
    - Competitors
  - Design
    - Wireframes
    - Mockups
  - Build
  - Launch
````

## Limitations

- **Mind-map visual styling** — node colors, positions, custom themes, and the `collapsed` state are dropped. Only the label tree is kept.
- **Mind-map node shapes** — Mermaid's `mindmap` syntax is fragile with a few edge cases (embedded quotes, unbalanced brackets). The outline list is always present as a fallback.
- **Unsupported note subtypes** — anything that isn't `common` or `mind` is skipped with a warning. In practice that covers everything I've seen, but if yours crashes, open an issue.
- **Timestamps are local time** — stored as ms-since-epoch in the backup; rendered as the exporter's local timezone.

## How it works (briefly)

The `.bak` is a tar archive with a 64-byte non-standard header. Inside is `miui_bak/_tmp_bak` — a custom protobuf-like binary with reverse-engineered field tags — plus `miui_att/<sha1>` for every attachment. Notes bodies are an XML-in-text markup that includes `<sound fileid="…" />` for voice memos and a `☺ + hash` sentinel for inline images. Mind-map notes have an extra `<MiMind Prdfix>`-prefixed JSON payload holding the node tree. This project parses all of that and writes out plain Markdown.

## Credits

This project wraps the binary `.bak` parser from [cacciapesca/miui-notes-exporter](https://github.com/cacciapesca/miui-notes-exporter) ([GPL-3.0](https://www.gnu.org/licenses/gpl-3.0.html)). That parser did the hardest piece — reverse-engineering the protobuf field layout. This repo adds:

- Mind-map rendering (Mermaid + outline) from MiMind JSON
- Voice-memo support (`<sound>` tag preservation + `.mp3.mp3` fix)
- Hash-keyed inline-image extension lookup (fixes a mis-assignment bug)
- Locked-note bucketing
- Second timestamp (`Last modified on:`) in each file header
- A one-command runner for the whole pipeline

Two small patches to the upstream parser are marked in [miui_parser.py](miui_parser.py).

## License

[GPL-3.0](LICENSE) — inherited from the upstream parser.

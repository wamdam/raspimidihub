# RaspiMIDIHub User Manual — Source

This directory contains the source for the RaspiMIDIHub User Manual.
Each chapter lives in its own Markdown file. The whole set is rendered
by `make manual` to `raspimidihub-manual.pdf` **and**
`raspimidihub-manual.html` with pandoc (the HTML build is what
`make manual-web` publishes under `website/manual/<major>/`).

**Documented release:** auto-derived at build time. `make manual`
reads the Makefile's `VERSION` and the top-most date entry in
`CHANGELOG.txt`, then stamps both onto the cover page via the
generated `templates/version.tex` (gitignored). Do not hand-edit
versions in `metadata.yaml` or `templates/header.tex` — the build
overrides them.

## Layout

Files are ordered by filename prefix. Lowercase numeric prefixes mark
the body chapters; uppercase letters mark the appendices.

```
metadata.yaml                                  pandoc title block
00-frontmatter.md                              copyright, conventions
01-introduction.md                             product, pillars, how to read
02-hardware-and-connectors.md
03-interacting-with-the-web-ui.md              connection, tabs, controls
04-quick-start.md
05-routing-matrix.md
06-filters-and-mappings.md
07-plugins.md
08-controllers.md
09-play-surfaces.md
10-bluetooth-midi.md
11-saving-and-exporting-configs.md             save/load/export + backups
12-settings.md
13-connectivity-and-updates.md
14-appliance-reliability.md
15-setup-examples.md
16-troubleshooting.md
17-technical-reference.md                      architecture, schema, specs
18-credits-and-contact.md
A-appendix-plugin-reference.md
B-appendix-controller-reference.md
C-appendix-midi-mapping-reference.md
D-appendix-keyboard-shortcuts.md
E-appendix-rest-and-sse-api.md
```

Each chapter file starts with a `# N. Title` heading and is currently
a brief overview of the topics it will cover. Subsections will be
filled in chapter-by-chapter in subsequent passes.

## Building the manual (PDF and HTML)

```bash
make manual
```

builds **both** artifacts from the same sources:

- `raspimidihub-manual.pdf` — pandoc + xelatex (needs the toolchain
  from `make manual-deps`),
- `raspimidihub-manual.html` — a second pandoc run, needs only
  pandoc, so it builds even without the LaTeX toolchain. Open it
  straight from `docs/manual/` (a `screenshots` symlink is created
  for local preview) or publish it for the web with
  `make manual-web`.

Both artifacts are gitignored build outputs; never edit them.
`make manual-clean` removes them.

### The HTML manual on the web

`make manual-web` publishes the HTML manual into
`website/manual/<major>/` (index.html + manual.css + manual.js +
screenshots + fonts, where `<major>` is the first component of the
Makefile's `VERSION`, currently `6`) and writes a
`website/manual/index.html` redirect so `raspimidihub.com/manual/`
always lands on the newest manual. `deploy-website` runs it
automatically before the rsync.

**Deep links.** Heading anchors are pandoc's slugs of the heading
text — e.g. `raspimidihub.com/manual/6/#the-routing-matrix` or
`.../6/#reading-the-grid`. Section numbers are added by `manual.js`
in the browser only (the sources stay unnumbered, so the PDF and the
HTML agree without duplicating the numbers in the Markdown).
Consequences for authors:

- **Keep existing heading text stable.** The slug *is* the link;
  rewording a heading breaks every deep link that pointed at it.
  If a heading must change, keep the slug alive by pinning it:
  `# New title {#old-slug}`.
- New headings get new slugs — nothing to do.
- Screenshot images carry no anchors (link to the enclosing section
  instead).

**Versioning.** Only **major** versions get new directories.
Minor/patch releases rebuild `manual/6/` in place. When `VERSION`
crosses a major boundary, `make manual-web` publishes `manual/7/` and
the old directory stays in the repo and on the server, so deep links
posted for the old version keep working. Never delete or rename an
older `website/manual/<major>/` directory; commit the new one when
the release goes out.

## Screenshots

The chapters re-use the existing UI screenshots under
`docs/screenshots/`. Chapters that need a screenshot the project does
not have yet flag it in a **Screenshots needed** subsection at the
bottom of the file, with the proposed filename and what the shot
should show. New screenshots are captured with `make screenshots`
(see `pyproject.toml` for the playwright dependency) and committed
into `docs/screenshots/`.

## Conventions

Conventions used throughout the manual (key/control formatting,
admonitions, etc.) live in `00-frontmatter.md` so the front matter
serves as the single source of truth for the typographic rules.

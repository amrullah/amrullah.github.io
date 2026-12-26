# Amrullah Zunzunia — notes and website

This repository contains my [Logseq](https://logseq.com) knowledge graph and the
Hugo site published from it at <https://amrullah.github.io>.

The public website includes an interactive Graph page generated from resolved
public-note links. [Portals](pages/Portals.md) remains a guided entry point to
the source graph. The public website is built from the pages marked
`public:: true`; everything else stays out of the site, its search index and
its sitemap.
- ## How publishing works
  
  1. Edit notes in Logseq as usual and commit the changes to `main`.
  2. GitHub Actions runs `tools/generate_site.py`, which reads the Logseq Markdown
   files and creates a temporary Hugo content tree from public pages only.
  3. Hugo builds the site with the pinned PaperMod theme.
  4. `tools/validate_site.py` checks the output. The workflow deploys only after
   all checks pass.
  
  There is no manual export step and no generated Hugo content in Git. Logseq
  remains the source of truth.
  
  The workflow uses the latest successful build from `main` for production.
  Pushes to other branches and pull requests run the same build and validation,
  but only upload a downloadable preview artifact. The production site can be
  deployed manually from the Actions tab with **Run workflow** on `main`.
- ## Publish or hide a page
- Include `public:: true` in the page properties to publish it. A capitalised
  `True` is treated the same way, as it is in Logseq.
- Remove the property or set it to `public:: false` to exclude the page.
- Only assets referenced by public pages are copied to the website.
- A `public:: true` page that only links to a non-public page renders that link
  as plain text rather than linking to unavailable content.
- The GitHub repository itself is public. The `public` property controls the
  generated website, not access to the source files.
  
  The generated page URL is based on the page name. Logseq hierarchy separators
  become URL path segments; for example,
  `AI From Scratch___Phase 1` becomes
  `/pages/ai-from-scratch/phase-1/`.
- ## Local preview
  
  Prerequisites:
- Python 3.11 or newer (the generator uses only the standard library).
- Hugo Extended **0.173.1**, the version pinned in the workflow.
- Git with the PaperMod submodule checked out.
  
  ```bash
  git submodule update --init --recursive
  HUGO_BIN=/path/to/hugo ./scripts/preview.sh
  ```
  
  Open <http://127.0.0.1:1313>. The preview regenerates content from the graph
  when the script starts. Stop it and run it again after changing a page.
  
  Run the same checks as CI with:
  
  ```bash
  HUGO_BIN=/path/to/hugo ./scripts/check.sh
  ```
  
  If Hugo is already on your `PATH` and is version 0.173.1, omit `HUGO_BIN`.
  
  Local checks and previews write generated Markdown under
  `site/content/pages`. That folder is ignored by Git, but Logseq watches the
  repository and can show these generated pages alongside the graph.
  
  After stopping a preview, remove all generated local output safely with:
  
  ```bash
  python3 tools/clean_generated.py            # show what would be removed
  python3 tools/clean_generated.py --delete   # remove only the allowlisted build output
  ```
  
  The cleanup only removes ignored, untracked build output: generated pages,
  copied assets, Hugo caches and the site build. It never removes `pages/`,
  `assets/`, tracked theme files or other source content. Reload the Logseq graph
  if it still displays cached pages.
  
  The theme is a Git submodule under `site/themes/PaperMod`, pinned in the
  repository. Clone this repository with `--recurse-submodules`, or run the
  update command above after cloning.
- ## What the generator handles
- Logseq outlines, headings, block properties and page properties
- Page links and aliases; links to non-public pages become plain text
- Block references, including references to blocks owned by non-public pages
  (only the referenced block is expanded)
- Inline highlights, code blocks, math, raw HTML and Logseq admonitions
- Images, PDF links, YouTube embeds and the draw.io diagrams used by public
  pages
- Supported Logseq query blocks, including the book query on public pages, as
  generated static lists. Other dynamic query forms are not implemented and
  fail the build with an explicit error rather than silently dropping content.
- **Linked References** grouped by source page, showing the referencing block
  or property line from body links and page properties such as
  `type:: [[Book]]`, when both pages are public
- A **Hierarchy** section linking each public page to its immediate public
  parent and direct public child pages, when those pages exist
- Existing `/#/page/…` Logseq links: a small script on the home page redirects
  known public page names and aliases to their Hugo URLs
- A hiring-focused homepage layout using `site/data/home.json`: availability,
  CTA hierarchy, featured projects, Topmate testimonials and knowledge-base
  entry points
- Latest two YouTube videos, refreshed from the channel's public RSS feed on
  each generator run, with a checked-in fallback if the feed is unavailable
  
  The site's Graph page provides a read-only, page-level view rebuilt from those
  public links on every deployment. Flashcard review and live editing remain in
  Logseq.
- ## Repository layout
  
  | Path | Purpose |
  | --- | --- |
  | `pages/`, `journals/`, `assets/`, `logseq/` | Logseq graph and its settings |
  | `site/hugo.yaml`, `site/layouts`, `site/assets` | Hugo configuration and site customisations |
  | `site/data/home.json` | Curated homepage projects, testimonials and profile copy |
  | `site/content/graph.md`, `site/layouts/graph.html`, `site/assets/js/knowledge-graph.js`, `site/assets/css/extended/graph.css` | Static Graph page and its locally hosted renderer |
  | `site/themes/PaperMod` | Pinned PaperMod theme submodule |
  | `tools/generate_site.py` | Logseq Markdown → Hugo content, graph data and redirects |
  | `tools/validate_site.py` | Publication-scope, link, search, sitemap and asset checks |
  | `scripts/preview.sh`, `scripts/check.sh` | Local preview and CI-equivalent checks |
  | `site/content/search.md`, `site/content/archives.md` | Fixed site pages |
  
  Generated paths inside `site/` are ignored by Git. Do not edit them by hand;
  change the converter or the Logseq source instead.
- ## Dates and redirects
  
  Logseq pages do not currently store dates. The generator uses the first and
  most recent Git commit times for `date` and `lastmod`. CI checks out full Git
  history for this reason.
  
  Old links such as `https://amrullah.github.io/#/page/Amrullah%20Zunzunia` are
  redirected in the browser because URL fragments are never sent to a web
  server. Page names, filename-style names and aliases are included when they
  identify a public page.
- ## Rollback
  
  GitHub Pages was previously deployed from the `gh-pages` branch. That branch
  is retained as the rollback snapshot. If the Hugo deployment is unsuitable,
  change **Settings → Pages → Source** to **Deploy from a branch**, select
  `gh-pages` and `/ (root)`. The Hugo deployment can later be restored by
  choosing **GitHub Actions** as the source and rerunning the successful workflow.
  
  The previous Logseq workflow remains available in Git history.
- ## Acknowledgements
  
  This setup follows ideas from
  [Logseq-Hugo-Template](https://github.com/charliie-dev/Logseq-Hugo-Template)
  and was informed by the conversion approach in
  [logseq-schrodinger](https://github.com/sawhney17/logseq-schrodinger). The site
  uses [PaperMod](https://github.com/adityatelange/hugo-PaperMod).

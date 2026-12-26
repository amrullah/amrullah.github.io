#!/usr/bin/env python3
"""Generate the Hugo content tree from the public Logseq pages.

The Logseq graph is the source of truth.  This script intentionally uses only
the Python standard library so the same conversion runs locally and in CI.
Generated files live under ignored directories inside ``site``.
"""

from __future__ import annotations

import html
import hashlib
import json
import re
import shutil
import ssl
import subprocess
import sys
import textwrap
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable


ROOT = Path(__file__).resolve().parents[1]
PAGES_DIR = ROOT / "pages"
ASSETS_DIR = ROOT / "assets"
SITE_DIR = ROOT / "site"
CONTENT_DIR = SITE_DIR / "content"
GENERATED_PAGES_DIR = CONTENT_DIR / "pages"
GENERATED_ASSETS_DIR = SITE_DIR / "static" / "assets"
GENERATED_DIR = SITE_DIR / ".generated"
GRAPH_DATA = SITE_DIR / "static" / "graph.json"
LEGACY_SCRIPT = SITE_DIR / "static" / "legacy-redirect.js"
YOUTUBE_DATA = SITE_DIR / "data" / "youtube.json"
YOUTUBE_FALLBACK = SITE_DIR / "data" / "youtube-fallback.json"
YOUTUBE_FEED_URL = (
    "https://www.youtube.com/feeds/videos.xml?channel_id=UCTQy-X0ou_mgZsCWDZzygEA"
)
YOUTUBE_VIDEO_COUNT = 2

SOURCE_REPO_URL = "https://github.com/amrullah/amrullah.github.io"
SECTION_URL_PREFIX = "/pages/"

TOP_PROPERTY_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*)::(.*)$")
BLOCK_PROPERTY_RE = re.compile(r"^[ \t]+(?:[A-Za-z][\w-]*|logseq\.[\w.-]*)::(?:[ \t].*)?$")
BLOCK_START_RE = re.compile(r"^([ ]*)-(?:[ \t]+(.*))?$")
BLOCK_ID_RE = re.compile(r"^[ \t]+id::[ \t]+([0-9a-f-]{36})[ \t]*$")
BLOCK_REF_RE = re.compile(r"\(\(([0-9a-f-]{36})\)\)")
WIKI_TAG_RE = re.compile(r"#\[\[([^\]]+)\]\]")
WIKI_LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
HIGHLIGHT_RE = re.compile(r"\^\^([^\n]+?)\^\^")
DRAWIO_RE = re.compile(r"\{\{renderer\s+:drawio,\s*([^\s}]+)\}\}")
VIDEO_RE = re.compile(r"\{\{video\s+([^}]+)\}\}")
EVAL_RE = re.compile(r"\{\{(?:evalpage|evalparent)\}\}")
QUERY_RE = re.compile(r"\{\{query\s+(.+?)\}\}")
MD_LINK_RE = re.compile(r"(!?)\[([^\]\n]*)\]\(([^)\n]+)\)([ \t]*\{[^}\n]+\})?")
ADMONITION_RE = re.compile(r"#\+BEGIN_([A-Z]+)")
ADMONITION_END_RE = re.compile(r"#\+END_([A-Z]+)")
INLINE_CODE_RE = re.compile(r"(`+)([^`\n]*?)\1")


def load_home_page_name() -> str:
    config = (ROOT / "logseq" / "config.edn").read_text(encoding="utf-8")
    for line in config.splitlines():
        if line.lstrip().startswith(";"):
            continue
        match = re.search(r':default-home\s+\{:page\s+"([^"]+)"', line)
        if match:
            return match.group(1)
    return "Amrullah Zunzunia"


def load_home_seo() -> dict[str, object]:
    """Load the homepage's search-title and sharing-card metadata."""
    data = json.loads((SITE_DIR / "data" / "home.json").read_text(encoding="utf-8"))
    seo = data.get("seo", {})
    if not isinstance(seo, dict):
        raise ValueError("site/data/home.json: seo must be an object")
    return seo


def parse_page(raw: str) -> tuple[dict[str, str], str]:
    """Split leading Logseq page properties from the Markdown body."""
    lines = raw.splitlines()
    properties: dict[str, str] = {}
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        match = TOP_PROPERTY_RE.match(line)
        if not match:
            break
        properties[match.group(1).lower()] = match.group(2).strip()
        index += 1
    return properties, "\n".join(lines[index:])


def decode_page_name(path: Path) -> str:
    return urllib.parse.unquote(path.stem).replace("___", "/")


def slugify_part(value: str) -> str:
    original = value
    value = unicodedata.normalize("NFKD", value)
    value = value.encode("ascii", "ignore").decode("ascii").lower()
    value = value.replace("&", " and ")
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    if not value:
        value = "page-" + hashlib.sha1(original.encode("utf-8")).hexdigest()[:8]
    return value


def split_values(value: str) -> list[str]:
    """Parse the comma-separated values Logseq stores in page properties."""
    values: list[str] = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if part.startswith("[[") and part.endswith("]]"):
            part = part[2:-2].strip()
        part = part.strip("#").strip()
        if part:
            values.append(part)
    return values


def clean_markdown_text(value: str) -> str:
    value = re.sub(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", lambda m: m.group(2) or m.group(1), value)
    value = re.sub(r"\*\*([^*]+)\*\*", r"\1", value)
    value = re.sub(r"\*([^*]+)\*", r"\1", value)
    value = re.sub(r"`([^`]+)`", r"\1", value)
    return " ".join(value.split())


def wiki_link_text(value: str) -> str:
    return clean_markdown_text(value)


@dataclass
class Page:
    path: Path
    raw: str
    properties: dict[str, str]
    body: str
    name: str
    public: bool
    title: str
    url: str = ""
    slug_path: str = ""
    date: str = ""
    lastmod: str = ""
    tags: list[str] = field(default_factory=list)
    description: str = ""
    converted_body: str = ""
    math: bool = False
    linked_references: list[dict[str, object]] = field(default_factory=list)
    reference_contexts: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    hierarchy_parent: dict[str, str] | None = None
    hierarchy_children: list[dict[str, str]] = field(default_factory=list)

    @property
    def source_rel(self) -> str:
        return self.path.relative_to(ROOT).as_posix()


def load_pages() -> list[Page]:
    pages: list[Page] = []
    for path in sorted(PAGES_DIR.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        properties, body = parse_page(raw)
        name = decode_page_name(path)
        public = properties.get("public", "").lower() == "true"
        title = properties.get("title", "").strip() or name.replace("/", " / ")
        page = Page(
            path=path,
            raw=raw,
            properties=properties,
            body=body,
            name=name,
            public=public,
            title=title,
        )
        page.tags = split_values(properties.get("tags", ""))
        page.description = clean_markdown_text(properties.get("description", ""))
        pages.append(page)
    return pages


def assign_urls(pages: list[Page], home_name: str) -> None:
    public = sorted((p for p in pages if p.public), key=lambda p: p.name.casefold())
    used: dict[str, Page] = {}
    for page in public:
        if page.name == home_name:
            page.url = "/"
            page.slug_path = ""
            continue
        components = [slugify_part(part) for part in page.name.split("/") if part.strip()]
        if not components:
            raise ValueError(f"Cannot derive a URL for {page.name!r}")
        relative = "/".join(components)
        if relative in used:
            raise ValueError(
                f"URL slug collision between {used[relative].name!r} and {page.name!r}: {relative}"
            )
        used[relative] = page
        page.slug_path = relative
        page.url = SECTION_URL_PREFIX + relative + "/"
    home_pages = [page for page in public if page.name == home_name]
    if len(home_pages) != 1:
        raise ValueError(f"Expected one public home page named {home_name!r}, found {len(home_pages)}")


def load_git_dates(pages: list[Page]) -> None:
    """Use commit dates as Hugo dates without adding metadata to the graph."""
    dates: dict[str, tuple[str, str]] = {}
    try:
        history = subprocess.check_output(
            [
                "git",
                "-C",
                str(ROOT),
                "log",
                "--format=@@%cI",
                "--name-only",
                "--",
                "pages",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        latest: dict[str, str] = {}
        earliest: dict[str, str] = {}
        current = ""
        for line in history.splitlines():
            if line.startswith("@@"):
                current = line[2:].strip()
            elif line.strip():
                name = line.strip()
                latest.setdefault(name, current)
                earliest[name] = current
        for page in pages:
            dates[page.source_rel] = (
                earliest.get(page.source_rel, ""),
                latest.get(page.source_rel, ""),
            )
    except (OSError, subprocess.CalledProcessError):
        pass

    import datetime

    fallback = "1970-01-01T00:00:00Z"
    for page in pages:
        created, modified = dates.get(page.source_rel, (fallback, fallback))
        if not created:
            created = datetime.datetime.fromtimestamp(
                page.path.stat().st_mtime, datetime.timezone.utc
            ).isoformat()
        if not modified:
            modified = created
        page.date = page.properties.get("date", "").strip() or created
        page.lastmod = page.properties.get("lastmod", "").strip() or modified


@dataclass
class Block:
    page: Page
    start: int
    indent: int
    content: str


def code_protection(lines: list[str]) -> list[bool]:
    """Return which lines belong to a fenced code block, including fences."""
    protected = [False] * len(lines)
    fence: str | None = None
    for index, line in enumerate(lines):
        match = re.match(r"^\s*(?:-\s+)?(`{3,}|~{3,})", line)
        if fence is None:
            if match:
                fence = match.group(1)
                protected[index] = True
        else:
            protected[index] = True
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence):
                # The closing fence normally has no list marker.
                if not re.match(r"^\s*-\s+", line):
                    fence = None
    return protected


def math_protection(lines: list[str], code_lines: list[bool]) -> list[bool]:
    protected = [False] * len(lines)
    in_math = False
    for index, line in enumerate(lines):
        if code_lines[index]:
            continue
        content = re.sub(r"^\s*-\s?", "", line).strip()
        if content == "$$":
            protected[index] = True
            in_math = not in_math
        elif in_math:
            protected[index] = True
    return protected


def find_blocks(page: Page, body: str | None = None) -> list[Block]:
    lines = (page.body if body is None else body).splitlines()
    protected = code_protection(lines)
    blocks: list[Block] = []
    for index, line in enumerate(lines):
        if protected[index]:
            continue
        match = BLOCK_START_RE.match(line)
        if match:
            blocks.append(
                Block(page=page, start=index, indent=len(match.group(1)), content=match.group(2) or "")
            )
    return blocks


def context_blocks(body: str) -> list[str]:
    """Return the Markdown of each logical Logseq block in converted content.

    Unlike ``find_blocks``, this includes a child block whose first line opens
    a fenced code block, so it also marks the boundary where the parent's own
    content ends.
    """
    lines = body.splitlines()
    protected = code_protection(lines)
    starts: list[int] = []
    for index, line in enumerate(lines):
        if not BLOCK_START_RE.match(line):
            continue
        if protected[index] and index > 0 and protected[index - 1]:
            continue
        starts.append(index)
    snippets: list[str] = []
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(lines)
        first = BLOCK_START_RE.match(lines[start]).group(2) or ""
        rest = textwrap.dedent("\n".join(lines[start + 1 : end])).strip("\n")
        snippet = first.strip()
        if rest.strip():
            snippet = snippet + ("\n" if snippet else "") + rest
        if snippet.strip():
            snippets.append(snippet.strip())
    return snippets


def block_own_text(page: Page, block: Block, lines: list[str], protected: list[bool]) -> str:
    content = [block.content]
    for index in range(block.start + 1, len(lines)):
        line = lines[index]
        if BLOCK_START_RE.match(line) and not protected[index]:
            break
        if BLOCK_PROPERTY_RE.match(line):
            continue
        if protected[index]:
            # Code is rare inside a referenced block.  Preserve it if present.
            content.append(re.sub(r"^[ ]{0,%d}" % (block.indent + 4), "", line))
        elif line.strip():
            content.append(re.sub(r"^[ ]{0,%d}" % (block.indent + 8), "", line))
    return "\n".join(part for part in content if part is not None).strip()


def build_block_index(pages: list[Page]) -> dict[str, tuple[Page, str]]:
    index: dict[str, tuple[Page, str]] = {}
    for page in pages:
        lines = page.body.splitlines()
        protected = code_protection(lines)
        blocks = find_blocks(page)
        for line_index, line in enumerate(lines):
            if protected[line_index]:
                continue
            match = BLOCK_ID_RE.match(line)
            if not match:
                continue
            block_id = match.group(1)
            id_indent = len(line) - len(line.lstrip(" "))
            candidates = [b for b in blocks if b.start < line_index and b.indent < id_indent]
            if not candidates:
                raise ValueError(f"Could not find block for id {block_id} in {page.path.name}")
            block = candidates[-1]
            index[block_id] = (page, block_own_text(page, block, lines, protected))
    return index


class AssetRegistry:
    def __init__(self) -> None:
        self.used: dict[str, Path] = {}
        self.directory_urls: dict[str, str] = {}

    def _source_path(self, target: str, source: Page) -> tuple[Path, str] | None:
        target = target.strip()
        if not target or target.startswith(("#", "http:", "https:", "mailto:", "data:")):
            return None
        if target.startswith("<") and ">" in target:
            target = target[1 : target.index(">")]
        target = re.sub(r"\s+[\"'][^\"']*[\"']\s*$", "", target)
        target = urllib.parse.unquote(target)
        target = target.replace("\\", "/")
        while target.startswith("./"):
            target = target[2:]
        if target.startswith("../assets/"):
            relative = target[len("../assets/") :]
        elif target.startswith("..assets/"):
            relative = target[len("..assets/") :]
        elif target.startswith("/assets/"):
            relative = target[len("/assets/") :]
        elif target.startswith("assets/"):
            relative = target[len("assets/") :]
        else:
            return None
        source_path = (ASSETS_DIR / relative).resolve()
        try:
            source_path.relative_to(ASSETS_DIR.resolve())
        except ValueError as error:
            raise ValueError(f"{source.source_rel}: asset escapes assets directory: {target}") from error
        if not source_path.exists():
            raise FileNotFoundError(f"{source.source_rel}: missing asset {target!r} ({source_path})")
        return source_path, source_path.relative_to(ASSETS_DIR.resolve()).as_posix()

    def register(self, target: str, source: Page) -> tuple[str, str] | None:
        resolved = self._source_path(target, source)
        if resolved is None:
            return None
        source_path, relative = resolved
        if source_path.is_dir():
            for child in sorted(source_path.rglob("*")):
                if child.is_file():
                    child_rel = child.relative_to(ASSETS_DIR.resolve()).as_posix()
                    self.used[child_rel] = child
            self.directory_urls.setdefault(
                relative, f"{SOURCE_REPO_URL}/tree/main/assets/{urllib.parse.quote(relative, safe='/')}"
            )
            return f"{SOURCE_REPO_URL}/tree/main/assets/{urllib.parse.quote(relative, safe='/')}", relative
        self.used[relative] = source_path
        return "/assets/" + urllib.parse.quote(relative, safe="/"), relative

    def register_exact(self, relative: str, source: Page) -> str:
        source_path = (ASSETS_DIR / relative).resolve()
        if not source_path.is_file():
            raise FileNotFoundError(f"{source.source_rel}: missing referenced asset assets/{relative}")
        self.used[relative] = source_path
        return "/assets/" + urllib.parse.quote(relative, safe="/")

    def copy(self) -> None:
        if GENERATED_ASSETS_DIR.exists():
            shutil.rmtree(GENERATED_ASSETS_DIR)
        for relative, source_path in sorted(self.used.items()):
            destination = GENERATED_ASSETS_DIR / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, destination)


def split_inline_code(line: str) -> tuple[str, dict[str, str]]:
    tokens: dict[str, str] = {}

    def replace(match: re.Match[str]) -> str:
        token = f"\x00LOGSEQINLINE{len(tokens)}\x00"
        tokens[token] = match.group(0)
        return token

    return INLINE_CODE_RE.sub(replace, line), tokens


def restore_inline_code(line: str, tokens: dict[str, str]) -> str:
    for token, original in tokens.items():
        line = line.replace(token, original)
    return line


class Converter:
    def __init__(self, pages: list[Page], home_name: str) -> None:
        self.all_pages = pages
        self.home_name = home_name
        self.public_pages = [p for p in pages if p.public]
        self.by_name = {p.name.casefold(): p for p in pages}
        self.by_url = {p.url: p for p in self.public_pages}
        self.aliases: dict[str, Page] = {}
        for page in pages:
            for alias in split_values(page.properties.get("alias", "")):
                key = alias.casefold()
                if key in self.aliases and self.aliases[key] is not page:
                    raise ValueError(f"Alias {alias!r} points to both {self.aliases[key].name!r} and {page.name!r}")
                self.aliases[key] = page
        self.blocks = build_block_index(pages)
        self.assets = AssetRegistry()
        self.unresolved_links: list[dict[str, str]] = []
        self.used_block_refs: set[str] = set()
        self.missing_block_refs: set[str] = set()
        self.current: Page | None = None

    def resolve(self, target: str) -> Page | None:
        key = target.strip().casefold()
        return self.by_name.get(key) or self.aliases.get(key)

    def resolve_block(self, block_id: str, stack: tuple[str, ...] = ()) -> str:
        if block_id in stack:
            return "(cyclic block reference)"
        item = self.blocks.get(block_id)
        if item is None:
            self.missing_block_refs.add(block_id)
            return "(unresolved block reference)"
        self.used_block_refs.add(block_id)
        page, text = item
        # Expand references contained in the referenced block itself.
        text = BLOCK_REF_RE.sub(
            lambda match: self.resolve_block(match.group(1), stack + (block_id,)),
            text,
        )
        return " ".join(text.split())

    def page_anchor(self, target: Page, label: str, css_class: str) -> str:
        assert self.current is not None
        href = html.escape(target.url, quote=True)
        return f'<a class="{css_class}" href="{href}">{html.escape(label)}</a>'

    def transform_fragment(self, text: str) -> str:
        assert self.current is not None

        def block_ref(match: re.Match[str]) -> str:
            return self.resolve_block(match.group(1))

        def wiki_tag(match: re.Match[str]) -> str:
            label = match.group(1).split("|", 1)[0].strip()
            target = self.resolve(label)
            if target and target.public:
                return self.page_anchor(target, "#" + label, "logseq-tag")
            return "#" + html.escape(label)

        def wiki_link(match: re.Match[str]) -> str:
            raw = match.group(1)
            if "|" in raw:
                target_label, label = raw.split("|", 1)
            else:
                target_label = raw
                label = raw
            target_label = target_label.strip()
            label = label.strip()
            target = self.resolve(target_label)
            if target:
                if target.public:
                    return self.page_anchor(target, label, "logseq-page-link")
                return html.escape(label)
            self.unresolved_links.append(
                {"source": self.current.source_rel, "target": target_label}
            )
            return html.escape(label)

        def drawio(match: re.Match[str]) -> str:
            relative = "storages/logseq-drawio-plugin/" + match.group(1).strip()
            url = self.assets.register_exact(relative, self.current)
            return f"![Diagram]({url})"

        def video(match: re.Match[str]) -> str:
            url = match.group(1).strip()
            parsed = urllib.parse.urlparse(url)
            video_id = ""
            if parsed.netloc in {"youtu.be", "www.youtu.be"}:
                video_id = parsed.path.lstrip("/").split("/")[0]
            elif parsed.netloc in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
                video_id = urllib.parse.parse_qs(parsed.query).get("v", [""])[0]
            if video_id:
                return "{{< youtube " + video_id + " >}}"
            return f"[Video]({html.escape(url, quote=True)})"

        def markdown_link(match: re.Match[str]) -> str:
            is_image = bool(match.group(1))
            label = match.group(2)
            target = match.group(3).strip()
            attrs = match.group(4) or ""
            if target.startswith(("http://", "https://", "mailto:", "data:", "#")):
                return match.group(0)
            registered = self.assets.register(target, self.current)
            if registered is None:
                return match.group(0)
            url, relative = registered
            if is_image and relative.lower().endswith(".pdf"):
                return f'<a class="logseq-pdf-link" href="{html.escape(url, quote=True)}">PDF: {html.escape(label)}</a>'
            prefix = "!" if is_image else ""
            return f"{prefix}[{label}]({url}){attrs}"

        text = BLOCK_REF_RE.sub(block_ref, text)
        text = WIKI_TAG_RE.sub(wiki_tag, text)
        text = WIKI_LINK_RE.sub(wiki_link, text)
        text = DRAWIO_RE.sub(drawio, text)
        text = VIDEO_RE.sub(video, text)
        text = EVAL_RE.sub("", text)
        text = HIGHLIGHT_RE.sub(r"<mark>\1</mark>", text)
        text = MD_LINK_RE.sub(markdown_link, text)
        text = ADMONITION_RE.sub(
            lambda match: '{{< logseq-admonition type="' + match.group(1).lower() + '" >}}',
            text,
        )
        text = ADMONITION_END_RE.sub("{{< /logseq-admonition >}}", text)
        return text

    def convert_fragment_lines(self, text: str) -> str:
        converted, tokens = split_inline_code(text)
        converted = self.transform_fragment(converted)
        return restore_inline_code(converted, tokens)

    def render_query(self, expression: str) -> list[str]:
        if "property :type [[Book]]" not in expression:
            raise ValueError(
                f"Unsupported public Logseq query on {self.current.name}: {expression}"
            )
        books = []
        for page in self.public_pages:
            book_type = clean_markdown_text(page.properties.get("type", ""))
            if book_type.casefold() == "book" and page.name.casefold() != "templates":
                books.append(page)
        books.sort(key=lambda page: page.title.casefold())
        lines: list[str] = []
        for book in books:
            label = self.page_anchor(book, book.title, "logseq-page-link")
            detail: list[str] = []
            subtitle = clean_markdown_text(book.properties.get("subtitle", ""))
            if subtitle:
                detail.append("— " + subtitle)
            author = wiki_link_text(book.properties.get("author", ""))
            if author:
                detail.append("— " + author)
            lines.append(label + (" " + " ".join(detail) if detail else ""))
        return lines

    def convert_page(self, page: Page) -> str:
        self.current = page
        raw_lines = page.body.splitlines()
        code_lines = code_protection(raw_lines)
        math_lines = math_protection(raw_lines, code_lines)
        output: list[str] = []
        index = 0
        while index < len(raw_lines):
            line = raw_lines[index]
            if code_lines[index]:
                output.append(line)
                index += 1
                continue
            if math_lines[index]:
                output.append(line)
                page.math = True
                index += 1
                continue
            if BLOCK_PROPERTY_RE.match(line):
                index += 1
                continue
            bullet = re.match(r"^(\s*)-\s*(.*)$", line)
            if bullet and QUERY_RE.fullmatch(bullet.group(2).strip()):
                expression = QUERY_RE.fullmatch(bullet.group(2).strip()).group(1)
                for query_line in self.render_query(expression):
                    output.append(f"{bullet.group(1)}- {query_line}")
                index += 1
                continue
            if QUERY_RE.search(line):
                raise ValueError(f"Query is embedded inside a bullet on {page.name}: {line}")
            transformed = self.convert_fragment_lines(line)
            output.append(transformed)
            index += 1

        # Remove empty leaf bullets left behind by stripped Logseq metadata and
        # control macros, while retaining empty parents that still have children.
        changed = True
        while changed:
            changed = False
            next_output: list[str] = []
            for index, line in enumerate(output):
                match = re.match(r"^(\s*)-\s*$", line)
                if match:
                    indent = len(match.group(1))
                    following = next((l for l in output[index + 1 :] if l.strip()), "")
                    if not following or len(following) - len(following.lstrip(" ")) <= indent:
                        changed = True
                        continue
                next_output.append(line)
            output = next_output
        return "\n".join(output).strip() + "\n"

    def convert_all(self) -> None:
        for page in self.public_pages:
            page.converted_body = self.convert_page(page)
            if page.name == self.home_name:
                page.url = "/"

        grouped: dict[str, list[dict[str, object]]] = {}
        for source in self.public_pages:
            self.collect_reference_contexts(source)
            for target_name, contexts in source.reference_contexts.items():
                grouped.setdefault(target_name, []).append(
                    {"title": source.title, "url": source.url, "contexts": contexts}
                )
        for page in self.public_pages:
            page.linked_references = sorted(
                grouped.get(page.name, []),
                key=lambda group: (str(group["title"]).casefold(), str(group["url"])),
            )
        self.build_hierarchy()

    def targets_in_markdown(self, markdown: str) -> list[Page]:
        """Find public pages linked by generated page/tag anchors."""
        targets: list[Page] = []
        seen: set[str] = set()
        for match in re.finditer(
            r'<a class="(?:logseq-page-link|logseq-tag)" href="([^"]+)">', markdown
        ):
            href = html.unescape(match.group(1))
            target = self.by_url.get(urllib.parse.urlsplit(href).path)
            if target and target.public and target is not self.current and target.name not in seen:
                targets.append(target)
                seen.add(target.name)
        return targets

    def add_reference_context(
        self,
        contexts: dict[str, list[dict[str, str]]],
        target: Page,
        markdown: str,
        kind: str,
    ) -> None:
        contexts.setdefault(target.name, []).append({"kind": kind, "markdown": markdown})

    def collect_reference_contexts(self, page: Page) -> None:
        """Capture the blocks/properties that mention each public target page."""
        self.current = page
        contexts: dict[str, list[dict[str, str]]] = {}

        # Page properties come first, in source order.
        for key, value in page.properties.items():
            if key in {"alias", "public", "filters"} or "[[" not in value:
                continue
            rendered = self.convert_fragment_lines(value).strip()
            targets = self.targets_in_markdown(rendered)
            if not targets:
                continue
            snippet = f"**{html.escape(key)}:** {rendered}"
            for target in targets:
                self.add_reference_context(contexts, target, snippet, "property")

        # Block properties are not rendered in the page body, but Logseq still
        # includes them as Linked References.
        raw_lines = page.body.splitlines()
        raw_protected = code_protection(raw_lines)
        for index, line in enumerate(raw_lines):
            if raw_protected[index] or not BLOCK_PROPERTY_RE.match(line) or "::" not in line:
                continue
            raw_key, value = line.split("::", 1)
            key = raw_key.strip().split(".")[-1].lower()
            if key in {"alias", "public", "filters"} or "[[" not in value:
                continue
            rendered = self.convert_fragment_lines(value.strip()).strip()
            targets = self.targets_in_markdown(rendered)
            if not targets:
                continue
            snippet = f"**{html.escape(key)}:** {rendered}"
            for target in targets:
                self.add_reference_context(contexts, target, snippet, "property")

        # Body snippets use the already-converted block text.  Capturing only
        # the block that contains the link avoids repeating the whole page.
        for snippet in context_blocks(page.converted_body):
            snippet = re.sub(r"^#{1,6}[ \t]+", "", snippet, count=1)
            targets = self.targets_in_markdown(snippet)
            for target in targets:
                self.add_reference_context(contexts, target, snippet, "block")

        page.reference_contexts = contexts

    def build_hierarchy(self) -> None:
        """Link each public page to its immediate public parent and children."""
        by_name = {page.name: page for page in self.public_pages}
        for page in self.public_pages:
            page.hierarchy_parent = None
            page.hierarchy_children = []
        for child in self.public_pages:
            if "/" not in child.name:
                continue
            parent_name, label = child.name.rsplit("/", 1)
            parent = by_name.get(parent_name)
            if parent is None:
                continue
            parent.hierarchy_children.append({"title": label, "url": child.url})
            child.hierarchy_parent = {
                "title": parent.name.rsplit("/", 1)[-1],
                "url": parent.url,
            }
        for page in self.public_pages:
            page.hierarchy_children.sort(
                key=lambda child: [
                    int(part) if part.isdigit() else part.casefold()
                    for part in re.split(r"(\d+)", child["title"])
                ]
            )

    def build_graph(self) -> dict[str, object]:
        """Build the page-level graph from references already resolved for the site."""
        by_name = {page.name: page for page in self.public_pages}
        outgoing = {page.name: 0 for page in self.public_pages}
        incoming = {page.name: 0 for page in self.public_pages}
        edges: list[dict[str, object]] = []

        for source in self.public_pages:
            for target_name, contexts in source.reference_contexts.items():
                target = by_name.get(target_name)
                if target is None or not target.public:
                    raise ValueError(
                        f"Graph edge from {source.name!r} targets a non-public page: "
                        f"{target_name!r}"
                    )
                if target is source:
                    continue
                outgoing[source.name] += 1
                incoming[target.name] += 1
                edges.append(
                    {
                        "source": source.url,
                        "target": target.url,
                        "references": len(contexts),
                    }
                )

        edges.sort(key=lambda edge: (str(edge["source"]), str(edge["target"])))
        nodes = [
            {
                "id": page.url,
                "title": page.title,
                "url": page.url,
                "outgoing": outgoing[page.name],
                "incoming": incoming[page.name],
            }
            for page in sorted(
                self.public_pages, key=lambda item: (item.title.casefold(), item.name.casefold())
            )
        ]
        return {"version": 1, "nodes": nodes, "edges": edges}

    def redirect_routes(self) -> dict[str, str]:
        routes: dict[str, str] = {}

        def add(key: str, url: str, page: Page) -> None:
            normalized = " ".join(key.split()).strip().strip("/").casefold()
            if not normalized:
                return
            previous = routes.get(normalized)
            if previous and previous != url:
                raise ValueError(
                    f"Legacy URL mapping collision for {key!r}: {previous} vs {url} ({page.name})"
                )
            routes[normalized] = url

        for page in self.public_pages:
            add(page.name, page.url, page)
            add(page.path.stem, page.url, page)
            add(page.name.replace("/", "___"), page.url, page)
            for alias in split_values(page.properties.get("alias", "")):
                add(alias, page.url, page)
        return routes

    def write(self, home_seo: dict[str, object] | None = None) -> None:
        if GENERATED_PAGES_DIR.exists():
            shutil.rmtree(GENERATED_PAGES_DIR)
        GENERATED_PAGES_DIR.mkdir(parents=True)
        GENERATED_DIR.mkdir(parents=True, exist_ok=True)
        home_name = self.home_name
        (GENERATED_PAGES_DIR / "_index.md").write_text(
            self._frontmatter(
                {
                    "title": "Notes",
                    "description": "All public notes from the Logseq graph, ordered by date.",
                }
            ),
            encoding="utf-8",
        )

        for page in self.public_pages:
            front_matter: dict[str, object] = {
                "title": page.title,
                "date": page.date,
                "lastmod": page.lastmod,
                "url": page.url,
                "logseq_name": page.name,
                "logseq_source": page.source_rel,
                "logseq_properties": {
                    key: value
                    for key, value in page.properties.items()
                    if key not in {"public", "filters", "alias"}
                    and value.strip()
                },
            }
            if page.name == home_name and home_seo:
                if home_seo.get("title"):
                    front_matter["title"] = str(home_seo["title"])
                if home_seo.get("share_image"):
                    front_matter["images"] = [str(home_seo["share_image"])]
            if page.description:
                front_matter["description"] = page.description
            if page.tags:
                front_matter["tags"] = page.tags
            if page.linked_references:
                front_matter["linked_references"] = page.linked_references
            if page.hierarchy_parent:
                front_matter["hierarchy_parent"] = page.hierarchy_parent
            if page.hierarchy_children:
                front_matter["hierarchy_children"] = page.hierarchy_children
            if page.math:
                front_matter["math"] = True
            content = self._frontmatter(front_matter) + page.converted_body
            if page.name == home_name:
                target = CONTENT_DIR / "_index.md"
            else:
                filename = page.slug_path.replace("/", "--") + ".md"
                target = GENERATED_PAGES_DIR / filename
            target.write_text(content, encoding="utf-8")

        routes = self.redirect_routes()
        self._write_legacy_redirect(routes)
        self.assets.copy()

        manifest = {
            "base_url": "https://amrullah.github.io/",
            "home_page": home_name,
            "public_page_count": len(self.public_pages),
            "public_pages": [
                {
                    "name": page.name,
                    "title": page.title,
                    "url": page.url,
                    "source": page.source_rel,
                    "date": page.date,
                    "lastmod": page.lastmod,
                    "hierarchy_parent": page.hierarchy_parent,
                    "hierarchy_children": page.hierarchy_children,
                    "linked_references": page.linked_references,
                }
                for page in sorted(self.public_pages, key=lambda p: p.name.casefold())
            ],
            "legacy_routes": routes,
            "assets": sorted(self.assets.used),
            "block_references_resolved": len(self.used_block_refs),
            "block_reference_ids_resolved": sorted(self.used_block_refs),
            "missing_block_references": sorted(self.missing_block_refs),
            "unresolved_wiki_links": self.unresolved_links,
        }
        (GENERATED_DIR / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        GRAPH_DATA.parent.mkdir(parents=True, exist_ok=True)
        GRAPH_DATA.write_text(
            json.dumps(self.build_graph(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    @staticmethod
    def _frontmatter(values: dict[str, object]) -> str:
        return json.dumps(values, ensure_ascii=False, indent=2) + "\n\n"

    @staticmethod
    def _write_legacy_redirect(routes: dict[str, str]) -> None:
        routes_json = json.dumps(routes, ensure_ascii=False, indent=2)
        script = f"""// Generated by tools/generate_site.py. Redirects legacy Logseq hash URLs.
(function () {{
  "use strict";
  var routes = {routes_json};
  function redirectLegacyHash() {{
    var hash = window.location.hash;
    if (hash.indexOf("#/page/") !== 0) return;
    var encoded = hash.slice("#/page/".length).split("?")[0].split("#")[0];
    var name;
    try {{
      name = decodeURIComponent(encoded);
    }} catch (error) {{
      return;
    }}
    var key = name.replace(/\\s+/g, " ").trim().replace(/\\/+$/, "").toLocaleLowerCase();
    if (Object.prototype.hasOwnProperty.call(routes, key)) {{
      window.location.replace(routes[key]);
    }}
  }}
  window.addEventListener("hashchange", redirectLegacyHash);
  redirectLegacyHash();
}})();
"""
        LEGACY_SCRIPT.parent.mkdir(parents=True, exist_ok=True)
        LEGACY_SCRIPT.write_text(script, encoding="utf-8")


YOUTUBE_NAMESPACES = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}


def youtube_ssl_context() -> ssl.SSLContext:
    """Use an available system CA bundle when this Python has no defaults."""
    context = ssl.create_default_context()
    if context.cert_store_stats()["x509_ca"]:
        return context
    for candidate in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if Path(candidate).is_file():
            return ssl.create_default_context(cafile=candidate)
    return context


def youtube_video(entry: ET.Element) -> dict[str, str]:
    """Read one YouTube Atom entry into the small shape the homepage needs."""
    video_id = (entry.findtext("yt:videoId", namespaces=YOUTUBE_NAMESPACES) or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError(f"invalid YouTube video id: {video_id!r}")
    title = (entry.findtext("atom:title", namespaces=YOUTUBE_NAMESPACES) or "").strip()
    published = (entry.findtext("atom:published", namespaces=YOUTUBE_NAMESPACES) or "").strip()
    if not title or not published:
        raise ValueError(f"incomplete YouTube entry for {video_id}")
    return {
        "id": video_id,
        "title": title,
        "published": published,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "thumbnail": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
    }


def update_youtube_data() -> str:
    """Refresh the two latest videos for each build, falling back safely."""
    try:
        request = urllib.request.Request(
            YOUTUBE_FEED_URL,
            headers={"User-Agent": "amrullah.github.io homepage builder"},
        )
        with urllib.request.urlopen(
            request, timeout=15, context=youtube_ssl_context()
        ) as response:
            feed = response.read()
        root = ET.fromstring(feed)
        videos = [
            youtube_video(entry)
            for entry in root.findall("atom:entry", YOUTUBE_NAMESPACES)
        ]
        if not videos:
            raise ValueError("YouTube feed contains no videos")
        videos.sort(key=lambda video: video["published"], reverse=True)
        data = {
            "channel_title": (
                root.findtext("atom:title", namespaces=YOUTUBE_NAMESPACES)
                or "Sultanate of OOP"
            ).strip(),
            "channel_url": "https://www.youtube.com/@sultan_of_oop",
            "videos": videos[:YOUTUBE_VIDEO_COUNT],
            "source": "youtube-rss",
        }
        source = "refreshed from YouTube RSS"
    except Exception as error:  # network, XML and malformed-feed failures all fall back
        data = json.loads(YOUTUBE_FALLBACK.read_text(encoding="utf-8"))
        data["source"] = "checked-in fallback"
        source = f"checked-in fallback ({error})"
        print(
            f"Could not refresh the YouTube feed; using checked-in fallback: {error}",
            file=sys.stderr,
        )

    YOUTUBE_DATA.parent.mkdir(parents=True, exist_ok=True)
    YOUTUBE_DATA.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return source


def main() -> int:
    pages = load_pages()
    home_name = load_home_page_name()
    assign_urls(pages, home_name)
    load_git_dates(pages)
    converter = Converter(pages, home_name)
    converter.convert_all()
    converter.write(home_seo=load_home_seo())
    youtube_source = update_youtube_data()
    graph = json.loads(GRAPH_DATA.read_text(encoding="utf-8"))
    print(
        f"Generated {len(converter.public_pages)} public pages; "
        f"{len(converter.assets.used)} assets copied; "
        f"{len(converter.used_block_refs)} block references resolved; "
        f"{len(converter.unresolved_links)} unresolved wiki-link occurrences became text."
    )
    print(
        f"Graph data: {len(graph['nodes'])} public page nodes and "
        f"{len(graph['edges'])} page-to-page links."
    )
    print(f"Latest YouTube videos: {youtube_source}.")
    if converter.missing_block_refs:
        print(
            "Missing block references: " + ", ".join(sorted(converter.missing_block_refs)),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Validate the generated Hugo site and its publication boundary."""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
import struct
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

import generate_site


ROOT = Path(__file__).resolve().parents[1]
SITE_DIR = ROOT / "site"
PUBLIC_DIR = SITE_DIR / "public"
MANIFEST = SITE_DIR / ".generated" / "manifest.json"
GRAPH_DATA = SITE_DIR / "static" / "graph.json"
BASE = "https://amrullah.github.io"
HOST = "amrullah.github.io"
SKIP_SCHEMES = {"mailto", "tel", "data", "javascript"}


class Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[str, str, str]] = []
        self.ids: set[str] = set()
        self.canonicals: list[str] = []
        self.article_classes: list[dict[str, str]] = []
        self.has_search_input = False
        self.has_mathjax = False
        self.hierarchy_sections = 0
        self.hierarchy_links: list[str] = []
        self.hierarchy_parent_links: list[str] = []
        self.hierarchy_child_links: list[str] = []
        self.hierarchy_headings: list[str] = []
        self._aside_stack: list[bool] = []
        self._hierarchy_heading_parts: list[str] | None = None
        self.linked_reference_sections = 0
        self.linked_reference_groups: list[dict[str, object]] = []
        self.linked_reference_headings: list[str] = []
        self._linked_reference_stack: list[bool] = []
        self._linked_reference_heading_parts: list[str] | None = None
        self._linked_group: dict[str, object] | None = None
        self._linked_group_title_parts: list[str] | None = None
        self._linked_group_title_url: str | None = None
        self._linked_context: dict[str, object] | None = None
        self._linked_context_depth = 0
        self.menu_items: list[tuple[str, str]] = []
        self._menu_depth = 0
        self._menu_href: str | None = None
        self._menu_label_parts: list[str] | None = None
        self.all_text: list[str] = []
        self.section_ids: set[str] = set()
        self.home_hero_links: list[str] = []
        self.home_hero_buttons: list[tuple[str, str]] = []
        self._home_hero_depth = 0
        self.meta_tags: list[dict[str, str]] = []
        self.json_ld_blocks: list[str] = []
        self._json_ld_parts: list[str] | None = None
        self.preloaded_images: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): value or "" for key, value in attrs}
        classes = values.get("class", "").split()
        if tag == "meta":
            self.meta_tags.append(values)
        if tag == "script" and values.get("type", "").lower() == "application/ld+json":
            self._json_ld_parts = []
        if (
            tag == "link"
            and "preload" in values.get("rel", "").split()
            and values.get("as") == "image"
            and values.get("href")
        ):
            self.preloaded_images.add(values["href"])
        if values.get("id"):
            self.ids.add(values["id"])
        if tag == "section" and values.get("id"):
            self.section_ids.add(values["id"])
        if tag == "article":
            self.article_classes.append(values)
        if tag == "link" and "canonical" in values.get("rel", "").split():
            if values.get("href"):
                self.canonicals.append(values["href"])
        if tag == "input" and values.get("id") == "searchInput":
            self.has_search_input = True
        if tag == "script" and "mathjax" in values.get("src", "").lower():
            self.has_mathjax = True
        if tag == "aside":
            is_hierarchy = "post-hierarchy" in values.get("class", "").split()
            is_linked_references = "post-backlinks" in values.get("class", "").split()
            self._aside_stack.append(is_hierarchy)
            self._linked_reference_stack.append(is_linked_references)
            if is_hierarchy:
                self.hierarchy_sections += 1
            if is_linked_references:
                self.linked_reference_sections += 1
        if any(self._aside_stack) and tag == "a" and values.get("href"):
            self.hierarchy_links.append(values["href"])
            if "post-hierarchy__parent-link" in classes:
                self.hierarchy_parent_links.append(values["href"])
            if "post-hierarchy__child-link" in classes:
                self.hierarchy_child_links.append(values["href"])
        if any(self._aside_stack) and tag == "h2":
            self._hierarchy_heading_parts = []
        if (
            any(self._linked_reference_stack)
            and self._linked_group is None
            and tag == "h2"
        ):
            self._linked_reference_heading_parts = []
        if (
            any(self._linked_reference_stack)
            and tag == "section"
            and "linked-reference" in values.get("class", "").split()
        ):
            self._linked_group = {"title": "", "url": "", "contexts": []}
        if self._linked_group is not None and self._linked_context is None and tag == "h3":
            self._linked_group_title_parts = []
            self._linked_group_title_url = None
        if self._linked_group_title_parts is not None and tag == "a" and values.get("href"):
            self._linked_group_title_url = values["href"]
        if (
            self._linked_group is not None
            and tag == "li"
            and "linked-reference__context" in values.get("class", "").split()
        ):
            self._linked_context = {"text": [], "links": []}
            self._linked_context_depth = 0
        if self._linked_context is not None:
            if tag == "li":
                self._linked_context_depth += 1
            if tag == "a" and values.get("href"):
                self._linked_context["links"].append(values["href"])
        if tag == "ul" and values.get("id") == "menu":
            self._menu_depth = 1
        elif tag == "ul" and self._menu_depth:
            self._menu_depth += 1
        if tag == "section":
            if "home-hero" in classes:
                self._home_hero_depth = 1
            elif self._home_hero_depth:
                self._home_hero_depth += 1
        if self._home_hero_depth and tag == "a" and values.get("href"):
            self.home_hero_links.append(values["href"])
            if "home-button" in classes:
                self.home_hero_buttons.append(
                    (values["href"], values.get("class", ""))
                )
        if self._menu_depth and tag == "a":
            self._menu_href = values.get("href")
            self._menu_label_parts = []
        for attr in ("href", "src"):
            if values.get(attr):
                self.refs.append((tag, attr, values[attr]))

    def handle_data(self, data: str) -> None:
        self.all_text.append(data)
        if self._json_ld_parts is not None:
            self._json_ld_parts.append(data)
        if self._hierarchy_heading_parts is not None:
            self._hierarchy_heading_parts.append(data)
        if self._linked_reference_heading_parts is not None:
            self._linked_reference_heading_parts.append(data)
        if self._linked_group_title_parts is not None:
            self._linked_group_title_parts.append(data)
        if self._linked_context is not None:
            self._linked_context["text"].append(data)
        if self._menu_label_parts is not None:
            self._menu_label_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._json_ld_parts is not None:
            self.json_ld_blocks.append("".join(self._json_ld_parts))
            self._json_ld_parts = None
        if tag == "h2" and self._hierarchy_heading_parts is not None:
            self.hierarchy_headings.append(
                " ".join("".join(self._hierarchy_heading_parts).split())
            )
            self._hierarchy_heading_parts = None
        if tag == "h2" and self._linked_reference_heading_parts is not None:
            self.linked_reference_headings.append(
                " ".join("".join(self._linked_reference_heading_parts).split())
            )
            self._linked_reference_heading_parts = None
        if tag == "h3" and self._linked_group_title_parts is not None:
            assert self._linked_group is not None
            self._linked_group["title"] = " ".join(
                "".join(self._linked_group_title_parts).split()
            )
            self._linked_group["url"] = self._linked_group_title_url or ""
            self._linked_group_title_parts = None
            self._linked_group_title_url = None
        if tag == "li" and self._linked_context is not None:
            self._linked_context_depth -= 1
            if self._linked_context_depth == 0:
                assert self._linked_group is not None
                contexts = self._linked_group["contexts"]
                assert isinstance(contexts, list)
                contexts.append(
                    {
                        "text": " ".join("".join(self._linked_context["text"]).split()),
                        "links": list(self._linked_context["links"]),
                    }
                )
                self._linked_context = None
        if tag == "section" and self._linked_group is not None and self._linked_context is None:
            self.linked_reference_groups.append(self._linked_group)
            self._linked_group = None
        if tag == "aside" and self._aside_stack:
            self._aside_stack.pop()
        if tag == "aside" and self._linked_reference_stack:
            self._linked_reference_stack.pop()
        if tag == "a" and self._menu_label_parts is not None:
            self.menu_items.append(
                (
                    " ".join("".join(self._menu_label_parts).split()),
                    self._menu_href or "",
                )
            )
            self._menu_href = None
            self._menu_label_parts = None
        if tag == "ul" and self._menu_depth:
            self._menu_depth -= 1
        if tag == "section" and self._home_hero_depth:
            self._home_hero_depth -= 1


def url_path_for_file(path: Path) -> str:
    relative = path.relative_to(PUBLIC_DIR).as_posix()
    if relative == "index.html":
        return "/"
    if relative.endswith("/index.html"):
        return "/" + relative[: -len("index.html")]
    return "/" + relative


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def png_dimensions(path: Path) -> tuple[int, int] | None:
    header = path.read_bytes()[:24]
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", header[16:24])


def main() -> int:
    failures: list[str] = []
    checks: list[str] = []

    def check(condition: bool, message: str) -> None:
        if condition:
            checks.append(message)
        else:
            failures.append(message)

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    public_pages = manifest["public_pages"]
    public_urls = {page["url"] for page in public_pages}
    non_home_urls = public_urls - {"/"}

    # The graph is a derived, public-only artifact. Its nodes, edges and counts
    # must agree with the manifest that drives the rest of the published site.
    graph_payload = json.loads(GRAPH_DATA.read_text(encoding="utf-8"))
    graph_nodes = graph_payload.get("nodes", [])
    graph_edges = graph_payload.get("edges", [])
    graph_nodes_by_url = {
        node.get("id"): node for node in graph_nodes if isinstance(node, dict)
    }
    expected_edges: dict[tuple[str, str], int] = {}
    for target in public_pages:
        for group in target.get("linked_references", []):
            expected_edges[(group["url"], target["url"])] = len(group["contexts"])

    check(graph_payload.get("version") == 1, "graph data has a supported version")
    check(
        len(graph_nodes) == len(graph_nodes_by_url) == len(public_urls)
        and set(graph_nodes_by_url) == public_urls,
        "graph nodes equal the public page set",
    )
    public_by_url = {page["url"]: page for page in public_pages}
    node_mismatches = []
    for url, node in graph_nodes_by_url.items():
        if (
            node.get("id") != url
            or node.get("url") != url
            or node.get("title") != public_by_url[url]["title"]
            or not str(url).startswith("/")
            or str(url).startswith("//")
        ):
            node_mismatches.append(url)
    check(not node_mismatches, f"graph node identity and titles are valid: {node_mismatches[:10]}")

    actual_edges: dict[tuple[str, str], int] = {}
    duplicate_edges = []
    for edge in graph_edges:
        key = (edge.get("source"), edge.get("target"))
        if key in actual_edges:
            duplicate_edges.append(key)
        actual_edges[key] = edge.get("references")
    check(not duplicate_edges, f"graph has no duplicate page-reference edges: {duplicate_edges[:5]}")
    check(
        actual_edges == expected_edges,
        "graph links and reference counts equal the manifest's public references: "
        f"missing={sorted(set(expected_edges) - set(actual_edges))[:5]} "
        f"extra={sorted(set(actual_edges) - set(expected_edges))[:5]}",
    )
    outgoing_counts = {url: 0 for url in public_urls}
    incoming_counts = {url: 0 for url in public_urls}
    for source, target in actual_edges:
        if source in outgoing_counts and target in incoming_counts:
            outgoing_counts[source] += 1
            incoming_counts[target] += 1
    degree_mismatches = [
        url
        for url, node in graph_nodes_by_url.items()
        if node.get("outgoing") != outgoing_counts[url]
        or node.get("incoming") != incoming_counts[url]
    ]
    check(
        not degree_mismatches,
        f"graph node link counts agree with its edges: {degree_mismatches[:10]}",
    )
    check(
        (PUBLIC_DIR / "graph.json").is_file()
        and sha256(PUBLIC_DIR / "graph.json") == sha256(GRAPH_DATA),
        "generated graph data is copied unchanged into the published site",
    )

    # Every source page in the generated manifest exists in the built site and
    # carries the canonical URL assigned to it.
    for page in public_pages:
        relative = page["url"].strip("/")
        output = PUBLIC_DIR / (relative + "/index.html" if relative else "index.html")
        check(output.is_file(), f"public page output missing: {page['url']}")
    check(len(public_pages) == len(public_urls), "manifest has duplicate page URLs")
    check(manifest["public_page_count"] == len(public_pages), "manifest page count mismatch")

    # Parse every HTML file once, for canonical validation and link checking.
    parsed: dict[Path, Collector] = {}
    for path in sorted(PUBLIC_DIR.rglob("*.html")):
        collector = Collector()
        collector.feed(path.read_text(encoding="utf-8", errors="replace"))
        collector.close()
        parsed[path] = collector

    graph_page_path = PUBLIC_DIR / "graph" / "index.html"
    check(graph_page_path.is_file(), "Graph page exists at /graph/")
    graph_page = parsed.get(graph_page_path)
    if graph_page is not None:
        required_graph_ids = {
            "knowledge-graph",
            "graph-canvas",
            "graph-search",
            "graph-page-list",
            "graph-open-note",
        }
        check(
            required_graph_ids <= graph_page.ids,
            f"Graph page contains its required controls: {sorted(required_graph_ids - graph_page.ids)}",
        )
        check(
            any(canonical.rstrip("/") == BASE + "/graph" for canonical in graph_page.canonicals),
            "Graph page has the canonical /graph/ URL",
        )
        check(
            not any(
                "post-single" in classes.get("class", "").split()
                for classes in graph_page.article_classes
            ),
            "Graph page is not included as a generated public note",
        )
        graph_refs = [value for _, _, value in graph_page.refs]
        check(
            re.search(
                r"""data-graph-src=(?:"|')?/graph\.json""",
                graph_page_path.read_text(encoding="utf-8"),
            )
            is not None,
            "Graph page loads its generated page data",
        )
        check(
            any("knowledge-graph." in value and value.endswith(".js") for value in graph_refs)
            and any("cytoscape" in value and value.endswith(".js") for value in graph_refs),
            "Graph page loads the locally hosted renderer",
        )
        check(
            not any(value.startswith(("http://", "https://")) for value in graph_refs if value.endswith(".js")),
            "Graph page uses no third-party JavaScript CDN",
        )

    declared_content_urls: set[str] = set()
    html_ids = {url_path_for_file(path): collector.ids for path, collector in parsed.items()}
    for path, collector in parsed.items():
        for classes in collector.article_classes:
            if "post-single" not in classes.get("class", "").split():
                continue
            for canonical in collector.canonicals:
                url_path = urllib.parse.urlsplit(canonical).path
                if url_path:
                    declared_content_urls.add(url_path)
    check(
        declared_content_urls == non_home_urls,
        f"rendered single-page canonical URLs differ from public pages: "
        f"missing={sorted(non_home_urls - declared_content_urls)} "
        f"extra={sorted(declared_content_urls - non_home_urls)}",
    )

    # Internal links and resources exist, including anchors on the target page.
    broken: list[str] = []
    checked_refs = 0
    external_refs = 0
    fragment_refs = 0
    for source, collector in parsed.items():
        source_url = url_path_for_file(source)
        for tag, attribute, value in collector.refs:
            split = urllib.parse.urlsplit(value)
            if split.scheme.lower() in SKIP_SCHEMES:
                continue
            if split.netloc and split.netloc.lower() != HOST:
                external_refs += 1
                continue
            if split.scheme and split.scheme.lower() not in {"http", "https"}:
                continue
            if not split.path and not split.fragment:
                continue
            path = split.path
            if split.netloc:
                target_url = path or "/"
            elif path.startswith("/"):
                target_url = path
            else:
                target_url = urllib.parse.urljoin(source_url, path)
            target_url = urllib.parse.unquote(target_url)
            if ".." in target_url.split("/"):
                target_url = posixpath.normpath(target_url)
            target_url = target_url or "/"
            checked_refs += 1
            relative = target_url.lstrip("/")
            target = PUBLIC_DIR / relative
            if target_url.endswith("/"):
                target = target / "index.html"
            elif target.is_dir():
                target = target / "index.html"
            if not target.is_file():
                broken.append(f"{source.relative_to(PUBLIC_DIR)} -> {value} (missing {target_url})")
                continue
            if split.fragment and target.suffix == ".html":
                fragment_refs += 1
                fragment = urllib.parse.unquote(split.fragment)
                target_ids = html_ids.get(url_path_for_file(target), set())
                if fragment not in target_ids and fragment != "top":
                    broken.append(
                        f"{source.relative_to(PUBLIC_DIR)} -> {value} (missing anchor #{fragment})"
                    )
    check(not broken, f"broken internal links/assets: {broken[:20]}")
    check(checked_refs > 500, f"checked {checked_refs} internal references ({external_refs} external)")

    # Search contains every non-home public page exactly once and nothing else.
    search_index_path = PUBLIC_DIR / "index.json"
    check(search_index_path.is_file(), "search index index.json exists")
    search_entries = json.loads(search_index_path.read_text(encoding="utf-8"))
    search_urls = {
        urllib.parse.urlsplit(entry["permalink"]).path for entry in search_entries
    }
    check(search_urls == non_home_urls, "search index equals the non-home public page set")
    check(len(search_entries) == len(non_home_urls), "search index has no duplicate entries")
    search_collector = parsed[PUBLIC_DIR / "search" / "index.html"]
    check(search_collector.has_search_input, "search page renders the search input")

    # Every public page links to its immediate public parent and direct public
    # children in a visible Hierarchy section. Pages without either get no
    # section, and unpublished parents are never exposed.
    by_name = {page["name"]: page for page in public_pages}
    expected_children: dict[str, set[str]] = {}
    expected_parent: dict[str, str] = {}
    for child in public_pages:
        if "/" not in child["name"]:
            continue
        parent = by_name.get(child["name"].rsplit("/", 1)[0])
        if parent:
            expected_children.setdefault(parent["url"], set()).add(child["url"])
            expected_parent[child["url"]] = parent["url"]
    for page in public_pages:
        url = page["url"]
        expected_child_links = expected_children.get(url, set())
        expected_parent_links = {expected_parent[url]} if url in expected_parent else set()
        expected_section = bool(expected_child_links or expected_parent_links)
        relative = url.strip("/")
        path = PUBLIC_DIR / (relative + "/index.html" if relative else "index.html")
        collector = parsed[path]
        check(
            collector.hierarchy_sections == (1 if expected_section else 0),
            f"hierarchy section presence for {url}: expected {expected_section}, "
            f"got {collector.hierarchy_sections}",
        )
        if expected_section:
            check(
                collector.hierarchy_headings == ["Hierarchy"],
                f"hierarchy heading for {url}: {collector.hierarchy_headings}",
            )
        actual_parent = set(collector.hierarchy_parent_links)
        check(
            actual_parent == expected_parent_links
            and len(collector.hierarchy_parent_links) == len(expected_parent_links),
            f"hierarchy parent for {url}: expected {sorted(expected_parent_links) or 'none'}, "
            f"got {collector.hierarchy_parent_links}",
        )
        actual_child = set(collector.hierarchy_child_links)
        check(
            actual_child == expected_child_links
            and len(collector.hierarchy_child_links) == len(expected_child_links),
            f"hierarchy children for {url}: missing={sorted(expected_child_links - actual_child)} "
            f"extra={sorted(actual_child - expected_child_links)}",
        )
        expected_links = expected_parent_links | expected_child_links
        check(
            set(collector.hierarchy_links) == expected_links
            and len(collector.hierarchy_links) == len(expected_links),
            f"unexpected hierarchy links for {url}: {collector.hierarchy_links}",
        )

    # Linked References is grouped by source page. Each group has an H3 source
    # heading and the exact referencing blocks/properties beneath it.
    for page in public_pages:
        url = page["url"]
        expected_groups = page.get("linked_references", [])
        relative = url.strip("/")
        path = PUBLIC_DIR / (relative + "/index.html" if relative else "index.html")
        collector = parsed[path]
        check(
            collector.linked_reference_sections == (1 if expected_groups else 0),
            f"linked references section presence for {url}",
        )
        if expected_groups:
            check(
                collector.linked_reference_headings == ["Linked References"],
                f"linked references heading for {url}: {collector.linked_reference_headings}",
            )
            check(
                len(collector.linked_reference_groups) == len(expected_groups),
                f"linked reference group count for {url}: "
                f"{len(collector.linked_reference_groups)} != {len(expected_groups)}",
            )
            expected_sources = [group["url"] for group in expected_groups]
            actual_sources = [group["url"] for group in collector.linked_reference_groups]
            check(actual_sources == expected_sources, f"linked reference source pages for {url}")
            for expected_group, actual_group in zip(
                expected_groups, collector.linked_reference_groups
            ):
                check(
                    actual_group["title"] == expected_group["title"],
                    f"linked reference H3 title for {url}: "
                    f"{actual_group['title']!r} != {expected_group['title']!r}",
                )
                contexts = actual_group["contexts"]
                assert isinstance(contexts, list)
                check(
                    len(contexts) == len(expected_group["contexts"]),
                    f"linked reference context count for {url} / {expected_group['title']}",
                )
                for context in contexts:
                    assert isinstance(context, dict)
                    check(bool(context["text"]), f"linked reference context text for {url}")
                    linked_paths = {
                        urllib.parse.urlsplit(link).path for link in context["links"]
                    }
                    check(
                        url in linked_paths,
                        f"linked reference context links back to {url}",
                    )
                check(
                    expected_group["url"] in public_urls,
                    f"linked reference source page is public for {url}",
                )

    # Independently verify the property-backed references that Logseq calls
    # Linked References.  Every public ``type:: [[...]]``, ``tags:: [[...]]``,
    # etc. must show its source on the target page.
    source_pages = generate_site.load_pages()
    source_home = generate_site.load_home_page_name()
    generate_site.assign_urls(source_pages, source_home)
    source_public = [page for page in source_pages if page.public]
    source_by_name = {page.name.casefold(): page for page in source_pages}
    source_aliases = {}
    for page in source_pages:
        for alias in generate_site.split_values(page.properties.get("alias", "")):
            source_aliases[alias.casefold()] = page
    expected_property_references: dict[str, set[str]] = {}
    for source in source_public:
        for key, value in source.properties.items():
            if key in {"alias", "public", "filters"}:
                continue
            for match in re.finditer(r"\[\[([^\]]+)\]\]", value):
                name = match.group(1).split("|", 1)[0].strip()
                target = source_by_name.get(name.casefold()) or source_aliases.get(name.casefold())
                if target and target.public and target is not source:
                    expected_property_references.setdefault(target.url, set()).add(source.url)
    for target_url, expected_sources in expected_property_references.items():
        relative = target_url.strip("/")
        path = PUBLIC_DIR / (relative + "/index.html" if relative else "index.html")
        actual_sources = {
            group["url"] for group in parsed[path].linked_reference_groups
        }
        check(
            expected_sources <= actual_sources,
            f"property-backed Linked References for {target_url}: "
            f"missing={sorted(expected_sources - actual_sources)}",
        )

    # Sitemap is limited to generated pages (and taxonomy/list pages), never
    # pages outside the public allowlist.
    sitemap = ET.parse(PUBLIC_DIR / "sitemap.xml").getroot()
    namespace = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = {
        urllib.parse.urlsplit(element.text or "").path
        for element in sitemap.findall("s:url/s:loc", namespace)
    }
    check(public_urls <= locs, "sitemap contains every public page")
    check((PUBLIC_DIR / "robots.txt").is_file(), "robots.txt exists")
    check(PUBLIC_DIR / "404.html" in parsed, "404 page exists")

    # Assets copied from the graph are byte-identical.
    asset_failures = []
    for relative in manifest["assets"]:
        source = ROOT / "assets" / relative
        destination = PUBLIC_DIR / "assets" / relative
        if not destination.is_file() or sha256(source) != sha256(destination):
            asset_failures.append(relative)
    check(not asset_failures, f"manifest assets copied byte-for-byte: {asset_failures[:10]}")

    # Legacy hash redirects cover all public canonical names and map only to
    # public URLs.  The emitted script must contain the same map.
    routes = manifest["legacy_routes"]
    check(
        all(page["name"].casefold() in routes for page in public_pages),
        "legacy redirects cover every public page name",
    )
    check(
        all(target in public_urls for target in routes.values()),
        "legacy redirects only target public pages",
    )
    script = (PUBLIC_DIR / "legacy-redirect.js").read_text(encoding="utf-8")
    check("window.location.replace" in script and "decodeURIComponent" in script, "legacy redirect script exists")
    # The intended homepage is rendered from the profile page and the title
    # paths used for static assets and favicons exist.
    home = parsed[PUBLIC_DIR / "index.html"]
    check(home.canonicals and home.canonicals[0].rstrip("/") == BASE, "homepage canonical is the site root")
    expected_menu = [
        ("Knowledge Acquisitions", "/pages/knowledge-acquisitions/"),
        ("Books", "/pages/books/"),
        ("Graph", "/graph/"),
        ("Tags", "/tags/"),
        ("All Notes", "/pages/"),
        ("Search", "/search/"),
    ]
    actual_menu = [
        (label, urllib.parse.urlsplit(href).path) for label, href in home.menu_items
    ]
    check(actual_menu == expected_menu, f"top navigation order: {actual_menu}")
    for icon in ("favicon.ico", "favicon-16x16.png", "favicon-32x32.png", "apple-touch-icon.png"):
        check((PUBLIC_DIR / icon).is_file(), f"site icon exists: {icon}")

    # The homepage is a purpose-built profile landing page. Keep its content
    # and CTA hierarchy tied to the structured data and generated video feed.
    home_data = json.loads((SITE_DIR / "data" / "home.json").read_text(encoding="utf-8"))
    youtube_data = json.loads((SITE_DIR / "data" / "youtube.json").read_text(encoding="utf-8"))
    home_text = " ".join(" ".join(home.all_text).split())
    home_refs = {value for _, _, value in home.refs}

    check(
        any("home-page" in item.get("class", "").split() for item in home.article_classes),
        "homepage uses the custom profile layout",
    )
    check(
        {"about", "work", "testimonials", "videos", "knowledge-base"}
        <= home.section_ids,
        "homepage has about, work, testimonials, videos and knowledge-base sections",
    )
    check(
        home_data["hero"]["eyebrow"] in home_text,
        "homepage prominently states the hero experience line",
    )
    check(
        all(role in home_text for role in home_data["hero"]["roles"]),
        "homepage lists all target roles",
    )
    expected_ctas = [
        "https://www.linkedin.com/in/amrullah-zunzunia/",
        "https://github.com/amrullah",
        "https://topmate.io/amrullah",
    ]
    expected_profiles = [
        "https://www.linkedin.com/in/amrullah-zunzunia/",
        "https://github.com/amrullah",
        "https://www.youtube.com/@sultan_of_oop",
        "https://stackoverflow.com/users/amrullah-zunzunia",
        "https://topmate.io/amrullah",
    ]
    actual_ctas = [url for url, _ in home.home_hero_buttons]
    check(actual_ctas == expected_ctas, f"homepage CTA order: {actual_ctas}")
    check(
        len(home.home_hero_buttons) == 3
        and all(
            style in home.home_hero_buttons[index][1]
            for index, style in enumerate(
                ("home-button--primary", "home-button--secondary", "home-button--tertiary")
            )
        ),
        "homepage CTA visual hierarchy is LinkedIn, GitHub, then Topmate",
    )
    check(
        "#knowledge-base" in home.home_hero_links,
        "homepage knowledge-base CTA links to the knowledge-base section",
    )
    check(
        all(url in home_refs for url in expected_profiles),
        "homepage renders every configured social link",
    )
    avatar = home_data["hero"]["portrait"]
    check(avatar in home_refs, "homepage references the local hero portrait")
    check(
        (PUBLIC_DIR / avatar.lstrip("/")).is_file(),
        "hero portrait exists in the public output",
    )

    projects = home_data["work"]["projects"]
    check(len(projects) == 3, "homepage features three projects")
    check(
        all(project["url"] in home_refs for project in projects),
        "homepage links all featured repositories",
    )
    check(
        all(name in home_text for name in ("Marketing Automations", "Spec Driven Development Practice", "AI Agents with LangGraph")),
        "homepage names all featured projects",
    )

    testimonials = home_data["testimonials"]["items"]
    check(len(testimonials) == 3, "homepage features three testimonials")
    check(
        all(item["name"] in home_text for item in testimonials),
        "homepage credits testimonial authors",
    )
    check(
        all(item["quote"] in home_text for item in testimonials),
        "homepage renders testimonial quotes",
    )

    videos = youtube_data["videos"]
    check(youtube_data.get("source") in {"youtube-rss", "checked-in fallback"}, "YouTube data has a known source")
    check(len(videos) == 2, "YouTube data contains two latest videos")
    check(
        all(video["url"] in home_refs for video in videos),
        "homepage links the latest YouTube videos",
    )
    check(
        all(video["thumbnail"] in home_refs for video in videos),
        "homepage renders the latest YouTube thumbnails",
    )
    check(
        all(link["url"] in home_refs for link in home_data["knowledge"]["links"]),
        "homepage links the knowledge-base entry points",
    )
    knowledge_links = home_data["knowledge"]["links"]
    check(
        knowledge_links[0]["title"] == "Graph"
        and knowledge_links[0]["url"] == "/graph/",
        "the knowledge-base entry point is Graph and links to /graph/",
    )
    check(
        not any(link["title"] == "Portals" for link in knowledge_links),
        "the knowledge-base section no longer labels an entry point Portals",
    )

    # Search metadata and social previews for the homepage.
    seo = home_data["seo"]
    home_raw = (PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
    title_match = re.search(r"<title>(.*?)</title>", home_raw, re.S)
    home_title = title_match.group(1).strip() if title_match else ""
    check(home_title == seo["title"], f"homepage document title: {home_title!r}")
    metas: dict[str, list[str]] = {}
    for meta in home.meta_tags:
        key = meta.get("property") or meta.get("name")
        if key:
            metas.setdefault(key, []).append(meta.get("content", ""))
    check(
        metas.get("og:title") == [seo["title"]]
        and metas.get("twitter:title") == [seo["title"]],
        "homepage social titles use the SEO title",
    )
    check(
        set(metas.get("robots", [])) == {"index, follow", "max-image-preview:large"},
        "homepage allows indexing and large image previews",
    )
    share_image_url = BASE + seo["share_image"]
    check(metas.get("og:image") == [share_image_url], "homepage has the Open Graph share image")
    check(
        metas.get("twitter:image") == [share_image_url]
        and metas.get("twitter:card") == ["summary_large_image"],
        "homepage has the large Twitter/X share card",
    )
    check(
        metas.get("og:image:type") == ["image/png"]
        and metas.get("og:image:width") == [str(seo["share_image_width"])]
        and metas.get("og:image:height") == [str(seo["share_image_height"])],
        "homepage share image metadata has its type and dimensions",
    )
    check(
        metas.get("og:image:alt") == [seo["share_image_alt"]]
        and metas.get("twitter:image:alt") == [seo["share_image_alt"]],
        "homepage share image has alt text",
    )
    share_image = PUBLIC_DIR / seo["share_image"].lstrip("/")
    check(share_image.is_file(), "homepage share image exists in the public output")
    share_dimensions = png_dimensions(share_image) if share_image.is_file() else None
    check(
        share_dimensions == (seo["share_image_width"], seo["share_image_height"]),
        "homepage share image is a 1200x630 PNG",
    )
    check(avatar in home.preloaded_images, "homepage preloads the hero portrait")

    check(len(home.json_ld_blocks) == 1, "homepage has one structured-data block")
    try:
        schema_doc = json.loads(home.json_ld_blocks[0]) if len(home.json_ld_blocks) == 1 else {}
    except json.JSONDecodeError:
        schema_doc = {}
    graph = schema_doc.get("@graph", [])
    graph_types = {item.get("@type") for item in graph}
    check(
        schema_doc.get("@context") == "https://schema.org"
        and {"WebSite", "ProfilePage", "Person"} <= graph_types
        and "Organization" not in graph_types,
        "homepage structured data is a WebSite/ProfilePage/Person graph",
    )
    by_type = {item.get("@type"): item for item in graph}
    person = by_type.get("Person", {})
    profile = by_type.get("ProfilePage", {})
    check(person.get("name") == "Amrullah Zunzunia", "Person schema has the correct name")
    check(
        person.get("jobTitle") == seo["job_title"]
        and person.get("knowsAbout") == seo["knows_about"],
        "Person schema states the role and areas of expertise",
    )
    check(
        person.get("sameAs") == expected_profiles,
        "Person schema connects every public profile",
    )
    check(
        person.get("image", {}).get("url") == BASE + avatar,
        "Person schema uses the local avatar as its image",
    )
    check(
        profile.get("mainEntity", {}).get("@id") == person.get("@id")
        and profile.get("name") == seo["title"],
        "ProfilePage points to the Person and uses the SEO title",
    )

    # MathJax is loaded only on the page that was flagged as containing math.
    math_pages = [p for p in public_pages if p["url"] == "/pages/the-math-behind-machine-learning-and-neural-networks/"]
    math_html = parsed[PUBLIC_DIR / math_pages[0]["url"].strip("/") / "index.html"] if math_pages else None
    if math_html is not None:
        check(math_html.has_mathjax, "MathJax is loaded for the mathematics page")

    if failures:
        print("VALIDATION FAILED")
        for failure in failures:
            print(" - " + failure)
        return 1
    print(
        f"Validated {len(public_pages)} public pages, {len(search_entries)} search entries, "
        f"{len(manifest['assets'])} assets, {checked_refs} internal references, "
        f"{len(routes)} legacy routes, {len(graph_nodes)} graph nodes and "
        f"{len(graph_edges)} graph links."
    )
    print(f"{len(checks)} checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

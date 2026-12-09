"""Dependency-free entity candidate extraction from archived HTML.

The extractor collects entity candidates from:
- JSON-LD structured data
- Open Graph and Twitter metadata
- Page titles and headings
- Internal Wikipedia links inside article paragraphs

This is a lightweight candidate extractor, not a statistical
named-entity recognition model.
"""

from __future__ import annotations

from html.parser import HTMLParser
import json
import re
from typing import Any
from urllib.parse import (
    quote,
    unquote,
    urldefrag,
    urljoin,
    urlparse,
    urlunparse,
)

_SKIP_NAMES = {
    "home",
    "next",
    "previous",
    "add to basket",
    "all products",
    "catalogue",
    "search",
    "login",
    "log in",
    "register",
    "menu",
    "more",
    "read more",
}

_WIKIPEDIA_NAMESPACES = {
    "category",
    "file",
    "image",
    "help",
    "talk",
    "special",
    "wikipedia",
    "template",
    "portal",
    "user",
    "user talk",
    "module",
    "mediawiki",
    "draft",
    "timedtext",
}

class _CandidateParser(HTMLParser):
    """Extract entity candidates from archived HTML."""

    def __init__(self, original_url: str, entity_type_hint: str | None = None) -> None:
        super().__init__(convert_charrefs=True)

        self.original_url = original_url
        self.original_host = (
            urlparse(original_url).hostname or ""
        ).casefold()

        self.is_books_to_scrape = (
            self.original_host == "books.toscrape.com"
        )
        self.entity_type_hint = entity_type_hint
        self.canonical_domain: str | None = None

        self.is_wikipedia = (
            self.original_host == "wikipedia.org"
            or self.original_host.endswith(".wikipedia.org")
        )

        self.candidates: list[dict[str, Any]] = []
        self._page_temporal_attributes: dict[str, str] = {}
        self._text_stack: list[
            tuple[str, str, list[str]]
        ] = []

        self._json_ld_parts: list[str] | None = None

        # Different candidate types use different deduplication keys.
        self._seen: set[tuple[str, ...]] = set()

        # Track Wikipedia's main article content.
        self._in_article_content = False
        self._content_div_depth = 0
        self._in_paragraph = False

        # Store the link currently being processed.
        self._current_link: tuple[str, list[str]] | None = None

    @staticmethod
    def _clean(value: Any) -> str:
        return " ".join(str(value or "").split()).strip()

    @staticmethod
    def _normalize_url(url: str) -> str:
        """Normalize a URL for consistent entity identification."""

        url = urldefrag(url)[0]
        parsed = urlparse(url)

        scheme = parsed.scheme.casefold()
        hostname = (parsed.hostname or "").casefold()

        if not scheme or not hostname:
            return ""

        # Preserve the path's case because URL paths can be case-sensitive.
        path = quote(
            unquote(parsed.path),
            safe="/:@!$&'()*+,;=-._~%",
        )

        # Remove the default HTTP/HTTPS port.
        netloc = hostname

        if parsed.port is not None:
            if not (
                (scheme == "http" and parsed.port == 80)
                or (scheme == "https" and parsed.port == 443)
            ):
                netloc = f"{hostname}:{parsed.port}"

        return urlunparse((
            scheme,
            netloc,
            path,
            "",
            "",
            "",
        ))

    def _add(
        self,
        entity_type: str,
        name: Any,
        confidence: float,
        **attributes: Any,
    ) -> None:
        cleaned_name = self._clean(name)

        if (
            not cleaned_name
            or len(cleaned_name) > 200
            or cleaned_name.casefold() in _SKIP_NAMES
        ):
            return

        # A linked entity is identified by its normalized target URL.
        if entity_type == "linked_entity":
            link_url = self._clean(attributes.get("url"))

            if not link_url:
                return

            key = (
                entity_type.casefold(),
                link_url.casefold(),
            )
        else:
            key = (
                entity_type.casefold(),
                cleaned_name.casefold(),
            )

        if key in self._seen:
            return

        self._seen.add(key)

        values: dict[str, Any] = {
            "name": cleaned_name,
        }

        values.update({
            key: self._clean(value)
            for key, value in attributes.items()
            if self._clean(value)
        })

        self.candidates.append({
            "entity_type": entity_type,
            "attributes": values,
            "extraction_confidence": confidence,
        })

    
    def _add_json_ld(self, raw_json: str) -> None:
        try:
            document = json.loads(raw_json)
        except (json.JSONDecodeError, TypeError):
            return

        def visit(value: Any) -> None:
            if isinstance(value, list):
                for item in value:
                    visit(item)
                return

            if not isinstance(value, dict):
                return

            raw_type = value.get("@type")

            if isinstance(raw_type, list):
                raw_type = raw_type[0] if raw_type else None

            if raw_type and value.get("name"):
                type_name = (
                    str(raw_type)
                    .rsplit("/", 1)[-1]
                    .casefold()
                )

                type_map = {
                    "book": "book",
                    "product": "product",
                    "person": "person",
                    "organization": "organization",
                    "localbusiness": "organization",
                    "place": "place",
                    "event": "event",
                    "website": "website",
                    "newsarticle": "article",
                    "article": "article",
                }

                entity_type = type_map.get(
                    type_name,
                    type_name or "entity",
                )

                attrs: dict[str, Any] = {}

                for key in ("url", "isbn", "sku"):
                    item = value.get(key)

                    if isinstance(item, (str, int, float)):
                        attrs[key] = item

                author = value.get("author")

                if isinstance(author, dict):
                    attrs["author"] = author.get("name", "")
                elif isinstance(author, str):
                    attrs["author"] = author

                # Preserve publication and modification metadata.
                temporal_attrs = self._extract_temporal_attributes(
                    value,
                    is_event=(type_name == "event"),
                )
                attrs.update(temporal_attrs)

                self._add(
                    entity_type,
                    value.get("name"),
                    0.98,
                    **attrs,
                )

            for key in (
                "@graph",
                "mainEntity",
                "mainEntityOfPage",
                "itemListElement",
            ):
                if key in value:
                    visit(value[key])

            for key in (
                "author",
                "publisher",
                "brand",
                "item",
            ):
                if key in value:
                    visit(value[key])

        visit(document)


    
    @staticmethod
    def _extract_temporal_attributes(
        value: dict[str, Any],
        is_event: bool = False,
    ) -> dict[str, Any]:
        """Extract temporal metadata without mixing different time concepts."""

        result: dict[str, Any] = {}

        publication_time = value.get("datePublished")
        if isinstance(publication_time, str) and publication_time.strip():
            result["publication_time"] = publication_time.strip()

        modification_time = value.get("dateModified")
        if isinstance(modification_time, str) and modification_time.strip():
            result["modification_time"] = modification_time.strip()

        # Only explicit Schema.org Event entities provide event dates.
        if is_event:
            start_date = value.get("startDate")
            if isinstance(start_date, str) and start_date.strip():
                result["event_time"] = start_date.strip()

            end_date = value.get("endDate")
            if isinstance(end_date, str) and end_date.strip():
                result["event_time_end"] = end_date.strip()

        return result


    def _extract_wikipedia_link(
        self,
        href: str,
    ) -> str | None:
        """Return a valid internal Wikipedia article URL."""

        if not href.startswith("/wiki/"):
            return None

        target = href.split("/wiki/", 1)[-1]
        target = target.split("#", 1)[0]
        target = target.split("?", 1)[0]

        decoded_target = unquote(target).strip()

        if not decoded_target:
            return None

        # Exclude Wikipedia namespace pages.
        if ":" in decoded_target:
            namespace = decoded_target.split(":", 1)[0]

            if namespace.casefold() in _WIKIPEDIA_NAMESPACES:
                return None

            # Other colon-based namespaces are also excluded.
            return None

        absolute_url = urljoin(self.original_url, href)

        normalized_url = self._normalize_url(absolute_url)

        if not normalized_url:
            return None

        parsed = urlparse(normalized_url)

        # Only accept links belonging to the original Wikipedia host.
        if (parsed.hostname or "").casefold() != self.original_host:
            return None

        return normalized_url

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        attr_map = {
            key.casefold(): value
            for key, value in attrs
        }

        tag = tag.casefold()

        if tag == "link" and "canonical" in (attr_map.get("rel") or "").casefold():
            canonical_host = urlparse(attr_map.get("href") or "").hostname
            if canonical_host:
                self.canonical_domain = canonical_host.casefold()

        # Track the main Wikipedia article content.
        if self.is_wikipedia and tag == "div":
            if (
                not self._in_article_content
                and attr_map.get("id") == "mw-content-text"
            ):
                self._in_article_content = True
                self._content_div_depth = 1

            elif self._in_article_content:
                self._content_div_depth += 1

        if self.is_wikipedia and self._in_article_content:
            if tag == "p":
                self._in_paragraph = True

            # Extract internal links only from article paragraphs.
            if tag == "a" and self._in_paragraph:
                href = attr_map.get("href") or ""

                link_url = self._extract_wikipedia_link(href)

                if link_url:
                    self._current_link = (
                        link_url,
                        [],
                    )

        
        # Extract metadata.
        if tag == "meta":
            key = (
                attr_map.get("property")
                or attr_map.get("name")
                or attr_map.get("itemprop")
                or ""
            ).casefold()

            content = attr_map.get("content")

            if content:
                if key in {
                    "article:published_time",
                    "datepublished",
                }:
                    self._page_temporal_attributes[
                        "publication_time"
                    ] = content.strip()

                elif key in {
                    "article:modified_time",
                    "datemodified",
                }:
                    self._page_temporal_attributes[
                        "modification_time"
                    ] = content.strip()

                elif key in {
                    "og:title",
                    "twitter:title",
                }:
                    self._add(
                        "webpage",
                        content,
                        0.75,
                    )

                elif key in {
                    "author",
                    "article:author",
                }:
                    self._add(
                        "person",
                        content,
                        0.8,
                    )

        # Extract JSON-LD.
        if (
            tag == "script"
            and (attr_map.get("type") or "").casefold()
            == "application/ld+json"
        ):
            self._json_ld_parts = []

        # Extract titles and headings.
        if tag == "title" or tag in {
            "h1",
            "h2",
            "h3",
        }:
            if tag == "title":
                entity_type = "webpage"
                confidence = 0.7

            elif tag == "h1" and self.entity_type_hint:
                entity_type = self.entity_type_hint
                confidence = 0.82

            elif (
                self.is_books_to_scrape
                and tag in {"h1", "h3"}
            ):
                entity_type = "book"
                confidence = 0.82

            else:
                entity_type = "heading"
                confidence = 0.65

            self._text_stack.append((
                tag,
                entity_type,
                [str(confidence)],
            ))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()

        # Finish extracting the current article link.
        if tag == "a" and self._current_link is not None:
            link_url, text_parts = self._current_link

            link_name = self._clean(
                " ".join(text_parts)
            )

            # Ignore empty or numeric-only link labels.
            if (
                link_name
                and not re.fullmatch(r"[\W\d_]+", link_name)
            ):
                self._add(
                    "linked_entity",
                    link_name,
                    0.90,
                    url=link_url,
                )

            self._current_link = None

        if tag == "p":
            self._in_paragraph = False

        # Stop tracking when leaving the main article content.
        if (
            self.is_wikipedia
            and tag == "div"
            and self._in_article_content
        ):
            self._content_div_depth -= 1

            if self._content_div_depth <= 0:
                self._in_article_content = False
                self._content_div_depth = 0
                self._in_paragraph = False
                self._current_link = None

        # Finish JSON-LD extraction.
        if (
            tag == "script"
            and self._json_ld_parts is not None
        ):
            self._add_json_ld(
                "".join(self._json_ld_parts)
            )

            self._json_ld_parts = None

        # Finish title and heading extraction.
        for index in range(
            len(self._text_stack) - 1,
            -1,
            -1,
        ):
            open_tag, entity_type, parts = (
                self._text_stack[index]
            )

            if open_tag == tag:
                self._text_stack.pop(index)

                confidence = float(parts[0])

                attrs = {}
                if self.canonical_domain and entity_type in {
                    "organization", "project", "named_entity",
                }:
                    attrs["domain"] = self.canonical_domain

                self._add(
                    entity_type,
                    " ".join(parts[1:]),
                    confidence,
                    **attrs,
                )

                break

    def handle_data(self, data: str) -> None:
        # Collect the visible text of the current link.
        if self._current_link is not None:
            self._current_link[1].append(data)

        # Collect JSON-LD content.
        if self._json_ld_parts is not None:
            self._json_ld_parts.append(data)

        # Collect title and heading content.
        for _tag, _entity_type, parts in self._text_stack:
            parts.append(data)


def extract_entity_candidates(
    html: str,
    original_url: str,
    *,
    entity_type_hint: str | None = None,
) -> list[dict[str, Any]]:
    """Return structured entity candidates from archived HTML."""

    parser = _CandidateParser(original_url, entity_type_hint)

    parser.feed(html)
    parser.close()

    # Attach page-level temporal metadata to webpage candidates.
    if parser._page_temporal_attributes:
        for candidate in parser.candidates:
            if candidate["entity_type"] == "webpage":
                candidate["attributes"].update(
                    parser._page_temporal_attributes
                )

    return parser.candidates

from __future__ import annotations

import re
from html import unescape


class UnsafeCreativeHtml(ValueError):
    """Raised when model-authored HTML crosses the isolated slide contract."""


_FORBIDDEN_TAGS = re.compile(
    r"<\s*/?\s*(script|iframe|object|embed|link|form|input|button|video|audio)\b",
    re.IGNORECASE,
)
_EVENT_HANDLER = re.compile(r"\son[a-z]+\s*=", re.IGNORECASE)
_REMOTE_RESOURCE = re.compile(
    r"(?:src|href)\s*=\s*['\"]\s*(?:https?:|//)", re.IGNORECASE
)
_UNSAFE_CSS = re.compile(
    r"(?:@import|expression\s*\(|javascript\s*:|url\s*\(\s*['\"]?https?\s*:)",
    re.IGNORECASE,
)


def normalize_creative_html(value: str) -> str:
    """Validate, rather than silently repair, model-authored slide HTML.

    PPTAgent runs in a separate container and blocks network requests as a second
    boundary. Rejecting unsafe output here keeps retries deterministic and avoids
    turning the rendering service into a general-purpose browser.
    """

    html = str(value or "").strip()
    if html.startswith("```"):
        html = re.sub(r"^```(?:html)?\s*", "", html, flags=re.IGNORECASE)
        html = re.sub(r"\s*```$", "", html)
    if not html:
        raise UnsafeCreativeHtml("creative slide HTML is empty")
    if len(html) > 120_000:
        raise UnsafeCreativeHtml("creative slide HTML exceeds 120000 characters")
    if _FORBIDDEN_TAGS.search(html):
        raise UnsafeCreativeHtml("creative slide HTML contains a forbidden tag")
    if _EVENT_HANDLER.search(html):
        raise UnsafeCreativeHtml("creative slide HTML contains an event handler")
    if _REMOTE_RESOURCE.search(html):
        raise UnsafeCreativeHtml("creative slide HTML references a remote resource")
    if _UNSAFE_CSS.search(html):
        raise UnsafeCreativeHtml("creative slide HTML contains unsafe CSS")
    if not re.search(
        r"data-ppt-element\s*=\s*['\"](?:text|shape|image)['\"]",
        html,
        re.IGNORECASE,
    ):
        raise UnsafeCreativeHtml("creative slide HTML has no editable PPT elements")
    text_elements = re.findall(
        r"data-ppt-element\s*=\s*['\"]text['\"]", html, re.IGNORECASE
    )
    visible = re.sub(
        r"<style\b[^>]*>.*?</style>", " ", html, flags=re.IGNORECASE | re.DOTALL
    )
    visible = re.sub(r"<[^>]+>", " ", visible)
    visible = re.sub(r"\s+", " ", unescape(visible)).strip()
    if len(text_elements) < 2 or len(visible) < 12:
        raise UnsafeCreativeHtml(
            "creative slide HTML is visually sparse: at least two text elements "
            "and 12 visible characters are required"
        )
    return html

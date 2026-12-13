"""
HTML security check.

Validates HTML documents without executing or rendering them:
  - Encoding / structural integrity (via a tolerant parser)
  - Element and nesting limits (resource-exhaustion guard)
  - Active-content rejection: <script>, <iframe>, <object>, <embed>,
    <applet>, javascript: URLs, and inline event-handler attributes
  - Safe parsing via defusedxml-style hardening (no entity expansion)
"""

import re
from html.parser import HTMLParser

from document_service.security.config import DEFAULT_CONFIG, SecurityConfig
from document_service.security.models import SecurityCheckResult, SecurityReport
from document_service.security.utils.streaming import decode_text_bytes

from .base import FileSecurityCheck

# Elements that can execute code or fetch remote resources.
ACTIVE_CONTENT_TAGS = {
    "script",
    "iframe",
    "object",
    "embed",
    "applet",
    "frame",
    "frameset",
    "base",
}

# URL schemes that can execute code from a hyperlink/resource reference.
DANGEROUS_URL_SCHEMES = re.compile(
    r"^(javascript|vbscript|data|file):",
    re.IGNORECASE,
)

# Attributes that hold URLs on common elements.
URL_ATTRIBUTES = {
    "href", "src", "action", "formaction", "xlink:href", "poster",
    "data", "background", "cite", "longdesc",
}

# Inline event handlers: on*
EVENT_ATTR_PATTERN = re.compile(r"^on[a-z]+$", re.IGNORECASE)

# Dangerous style constructs (expression() was IE-specific but kept as policy).
DANGEROUS_STYLE = re.compile(
    r"expression\s*\(|javascript\s*:|vbscript\s*:|url\s*\(\s*['\"]?\s*(javascript|vbscript|data)\s*:",
    re.IGNORECASE,
)

# HTML void elements never have end tags; counting them in depth would
# monotonically inflate nesting depth on ordinary pages.
VOID_ELEMENTS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}


def _is_dangerous_url(value: str) -> bool:
    """Normalise like a browser URL parser before scheme-checking.

    Browsers strip leading C0 controls/space and remove TAB/LF/CR anywhere
    in a URL, so ``java\\tscript:`` must not slip past an anchored regex.
    """
    normalised = re.sub(r"[\t\n\r]", "", value or "")
    normalised = normalised.strip("".join(chr(c) for c in range(0x21)))
    return bool(DANGEROUS_URL_SCHEMES.match(normalised))


class _LimitExceeded(Exception):
    pass


class _HTMLAudit(HTMLParser):
    """Tolerant, non-executing HTML walker that collects security signals."""

    def __init__(self, config: SecurityConfig):
        super().__init__(convert_charrefs=True)
        self.config = config

        self.tag_count = 0
        self.max_depth = 0
        self.depth = 0

        self.active_tags = set()
        self.dangerous_urls = set()
        self.event_handler_attrs = set()
        self.dangerous_styles = False

        self.parse_error = None
        self._in_style = False

    # -- element bookkeeping -------------------------------------------------

    def _audit_attrs(self, tag_lower, attrs):
        attr_map = {}
        for name, value in attrs:
            attr_lower = name.lower()
            value = value or ""
            attr_map[attr_lower] = value

            if EVENT_ATTR_PATTERN.match(attr_lower):
                self.event_handler_attrs.add(attr_lower)

            if attr_lower in URL_ATTRIBUTES and _is_dangerous_url(value):
                self.dangerous_urls.add(f"{attr_lower}={value[:60]}")

            if attr_lower == "style" and DANGEROUS_STYLE.search(value):
                self.dangerous_styles = True

            if attr_lower == "srcdoc" and "<script" in value.lower():
                self.active_tags.add("srcdoc-script")

        # <meta http-equiv="refresh" content="0; url=javascript:...">
        if tag_lower == "meta" and attr_map.get("http-equiv", "").strip().lower() == "refresh":
            content = attr_map.get("content", "")
            m = re.search(r"(?:^|;)\s*url\s*=\s*(.+)$", content, re.IGNORECASE | re.DOTALL)
            if m and _is_dangerous_url(m.group(1).strip().strip("'\"")):
                self.dangerous_urls.add("meta-refresh")

    def handle_starttag(self, tag, attrs):
        lower = tag.lower()
        self.tag_count += 1
        if lower not in VOID_ELEMENTS:
            self.depth += 1
            self.max_depth = max(self.max_depth, self.depth)

        if self.tag_count > self.config.max_html_tag_count:
            self.parse_error = "Too many HTML elements"
            raise _LimitExceeded(self.parse_error)

        if self.max_depth > self.config.max_html_nesting_depth:
            self.parse_error = "HTML nesting too deep"
            raise _LimitExceeded(self.parse_error)

        if lower in ACTIVE_CONTENT_TAGS:
            self.active_tags.add(lower)

        if lower == "style":
            self._in_style = True

        self._audit_attrs(lower, attrs)

    def handle_startendtag(self, tag, attrs):
        # Self-closing syntax: count/audit the tag, but depth is unchanged.
        lower = tag.lower()
        self.tag_count += 1
        if self.tag_count > self.config.max_html_tag_count:
            self.parse_error = "Too many HTML elements"
            raise _LimitExceeded(self.parse_error)
        if lower in ACTIVE_CONTENT_TAGS:
            self.active_tags.add(lower)
        self._audit_attrs(lower, attrs)

    def handle_endtag(self, tag):
        lower = tag.lower()
        if lower == "style":
            self._in_style = False
        if lower not in VOID_ELEMENTS:
            self.depth = max(0, self.depth - 1)

    def handle_data(self, data):
        if self._in_style and DANGEROUS_STYLE.search(data):
            self.dangerous_styles = True

    def close(self):
        super().close()


class HtmlSecurityCheck(FileSecurityCheck):
    """Security validation for text/html documents."""

    def __init__(
        self,
        config: SecurityConfig = DEFAULT_CONFIG,
    ):
        super().__init__(config)

    def check(
        self,
        file_path,
        mime_type,
        file_size,
    ):
        base = super().check(
            file_path,
            mime_type,
            file_size,
        )

        if not base.passed:
            return base

        checks = base.checks.copy()
        reasons = []

        try:
            # Decode like the ingestion text parsers (BOM-aware), rejecting
            # only payloads that still look binary (see decode_text_bytes).
            with open(file_path, "rb") as f:
                content, _encoding = decode_text_bytes(f.read())

            checks["encoding"] = True

            auditor = _HTMLAudit(self.config)
            try:
                auditor.feed(content)
                auditor.close()
            except _LimitExceeded:
                pass  # parse_error recorded on the auditor, handled below
            except Exception as exc:
                checks["html_parseable"] = False
                reasons.append(f"HTML parse failed: {exc}")

            if auditor.parse_error:
                checks["html_limits"] = False
                reasons.append(auditor.parse_error)

            checks["active_content"] = (
                not (self.config.reject_html_scripts and auditor.active_tags)
            )
            if auditor.active_tags and self.config.reject_html_scripts:
                reasons.append(
                    "Active content elements present: "
                    + ", ".join(sorted(auditor.active_tags))
                )

            checks["dangerous_urls"] = not auditor.dangerous_urls
            if auditor.dangerous_urls:
                reasons.append(
                    "Dangerous URL schemes: "
                    + ", ".join(sorted(auditor.dangerous_urls))
                )

            checks["event_handlers"] = not auditor.event_handler_attrs
            if auditor.event_handler_attrs:
                reasons.append(
                    "Inline event handlers present: "
                    + ", ".join(sorted(auditor.event_handler_attrs))
                )

            checks["styles"] = not auditor.dangerous_styles
            if auditor.dangerous_styles:
                reasons.append("Dangerous style expression detected")

        except UnicodeDecodeError:
            checks["encoding"] = False
            reasons.append("Invalid text encoding")

        except Exception as exc:
            checks["parseable"] = False
            reasons.append(str(exc))

        failed = [key for key, value in checks.items() if not value]

        if failed:
            critical = {"encoding", "parseable"}
            result = (
                SecurityCheckResult.QUARANTINE
                if critical.intersection(failed)
                else SecurityCheckResult.FAIL
            )

            return SecurityReport(
                result=result,
                checks=checks,
                reason="; ".join(reasons) or "HTML validation failed",
                file_path=file_path,
                mime_type=mime_type,
                file_size=file_size,
                sha256=base.sha256,
            )

        return SecurityReport(
            result=SecurityCheckResult.PASS,
            checks=checks,
            file_path=file_path,
            mime_type=mime_type,
            file_size=file_size,
            sha256=base.sha256,
        )

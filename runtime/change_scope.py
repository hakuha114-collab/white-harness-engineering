"""Identify access-policy signals in changed lines, without opening project files."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import PurePosixPath

_SKIP_DIRS = {".harness", "test", "tests", "__tests__", "spec", "specs", "fixtures", "example", "examples",
              "samples", "sample", "demo", "docs", "doc", "documentation", "testdata", "javatests"}
_SKIP_FILE = re.compile(r"(?:^|[._-])(?:tests?|spec|example|sample|fixture|mock)(?:[._-]|$)|(?:Test|Tests|Spec)\.")
_DOCS = {".md", ".mdx", ".rst", ".adoc", ".txt", ".svg", ".pdf", ".patch", ".diff"}
_LITERAL = re.compile(r"""(?P<q>['"`])(?:\\.|(?!(?P=q))[^\\])*(?P=q)""")
_LOG = re.compile(
    r"(?:[\w.]*\b(?:s?log(?:ger)?|console|logging|system\.out|system\.err)\.\w+|print(?:ln|f)?|fmt\.Print\w*)"
    r"\s*\([^;]*\)\s*;?\s*\}?", re.I)
_CONDITIONAL = re.compile(r"^if\s*(?:\([^;{}]*?\)|[^;{}:]+:)\s*\{?\s*")
_KEY = re.compile(r"[\w.-]+$")


def _names(*patterns: str) -> re.Pattern[str]:
    # The same key may use camelCase, snake_case or kebab-case.
    body = "|".join(patterns).replace("_", "[_-]?")
    return re.compile(r"(?<![a-z0-9])(?:" + body + r")(?![a-z0-9_]|-[a-z])", re.I)


_LIST = r"(?:allow|deny|white|black|block)_list"
_NET = r"(?:ip(?:v[46])?s?|hosts?|host_names?|domains?|networks?|cidrs?|subnets?|addresses|proxies)"
_FILES = r"(?:downloads?|uploads?|files?|attachments?|media|storage)"
_AUTH = r"(?:auth(?:entication|orization)?|login|jwt|access_token|bearer_token|token|api_key|session)"
_RULES = {
    "network": _names(
        rf"(?:allowed|allow|trusted|denied|blocked|forbidden|permitted|restricted)_{_NET}",
        rf"{_NET}_(?:{_LIST}|filter|restriction|restricted|allowed|access_control)",
        r"(?:is|require|ensure|assert|allow(?:ed)?|block|deny|reject|validate|check|only)_(?:non_)?"
        r"(?:private|public|internal|external|local|loopback|link_local|global|intranet|reserved)"
        r"(?:_ip(?:v[46])?s?|_networks?|_hosts?|_address(?:es)?|_urls?|_access|_ranges?)",
        r"(?:public|private|internal|external|intranet)_(?:ip|network|net|host|url)s?_only",
        r"(?:is|check|verify|validate|require|ensure|assert)_"
        r"(?:allowed|trusted|permitted|blocked)_(?:ip|domain|host|url)",
        r"(?:is|check|verify|validate|require)_(?:ip|domain|host|url)_(?:allowed|safe|trusted|permitted)",
        r"(?:is|validate|check|ensure|assert)_safe_(?:url|host|ip|download_url|remote_url)",
        r"(?:listen_address|bind_address|listen_host|bind_host|server[.]address)",
        r"(?:allow_loopback|block_private_ranges|require_public_address|ip_range_filter|"
        r"ssrf|ssrf_protection|prevent_ssrf|block_ssrf|has_ip_address|ip_address_matcher)",
    ),
    "origin": _names(
        r"cors(?:_middleware|_filter|_configuration(?:_source)?|_config|_options|_policy|_enabled|_registry|_origin)?",
        r"(?:enable|disable|use|add|configure|allow|apply)_cors(?:_mappings|_policy)?",
        r"(?:(?:set|add)_)?(?:allow(?:ed)?|trusted|permitted|valid|blocked)_origins?(?:_patterns?|_regex)?",
        r"(?:check|validate|verify|require|enforce|is_allowed|is_trusted)_origin",
        r"(?:cors_allow_all_origins|cors_allowed_origins|cors_allow_credentials|"
        r"is_same_origin|require_same_origin|enforce_same_origin|"
        r"origin_(?:check|validator|allow_list|white_list)|cross_origin|same_origin(?:_policy)?)",
        r"(?:set_)?allow_credentials|access_control_allow_(?:origin|credentials|methods|headers|private_network)",
    ),
    "auth": _names(
        r"(?:require(?:d)?|enforce|check|verify|validate|authenticate|skip|disable|enable|bypass|"
        rf"ignore|use|with)_{_AUTH}",
        rf"{_AUTH}_(?:required|enabled|disabled|middleware|guard|filter|interceptor|validator|validation|"
        rf"verification|verify|verifier|check|protected|{_LIST}|exempt|ttl|expiry|expires_in|expiration)",
        r"(?:access_token_expire_minutes|require_bearer|jwt_secret|jwt_signing_key|"
        r"is_token_valid|is_valid_token|is_authenticated|is_authorized|"
        r"authenticated|authorize_http_requests|authorize_requests|"
        r"permit_all|deny_all|allow_anonymous|pre_authorize|post_authorize|has_any_role|has_role|"
        r"has_authority|has_permission|require_role|require_permission|permission_classes|"
        r"authentication_classes|auth_guard|use_guards|requires_authentication|allow_any|oauth2_resource_server)",
        r"(?:verify_signature|verify_exp|verify_aud|verify_iss|verify_expiration|validate_lifetime|"
        r"validate_issuer|validate_audience|jwt_authentication_filter|jwt_required)",
    ),
    "files": _names(
        rf"{_FILES}_(?:access(?:_scope|_policy|_control)?|permissions?|scope|visibility|acl|public|private|"
        rf"root|owner_only|{_LIST}|allowed|allowed_(?:paths?|dirs?|extensions?|types?|mime_types?)|"
        r"enabled|policy|restrictions?)",
        rf"(?:allow|deny|enable|disable|authorize|can|may|restrict|check|validate|require|is_allowed)_"
        rf"(?:public_|private_|anonymous_|unauthenticated_)?{_FILES}(?:_access|_permission|_path|_url|_scope)?",
        rf"(?:public|private|anonymous|protected|signed)_{_FILES}(?:_enabled|_only|_allowed|_access)?",
        r"(?:can_access_file|can_download_file|can_upload_file|is_file_owner|allow_file_download|allow_file_upload|"
        r"allowed_(?:file_types?|extensions?|mime_types?|upload_types?|download_paths?|file_paths?)|"
        r"safe_join|is_safe_path|is_path_allowed|prevent_path_traversal|require_signed_urls?|"
        r"block_public_access|public_read|public_read_write|all_users_read)",
    ),
}
_IP_CHECK = re.compile(
    r"\b(?:\w*ip(?:_?obj|_?addr(?:ess)?|\d*)|\w*addr(?:ess)?|ip_address\([^)]*\)|inetAddress)\s*\.\s*"
    r"is_?(?:global(?:unicast)?|private|loopback(?:address)?|reserved|link_?local(?:unicast|address)?|"
    r"siteLocalAddress|unspecified|multicast|public)\b", re.I)
# Include server binding changes in either direction. A client URL alone is unrelated.
_BIND = re.compile(
    r"(?:\b(?:listen|bind|listenAndServe|createServer|HTTPServer|TCPServer)\s*\("
    r"|\b(?:app|uvicorn|server)\.run\s*\(.*?\bhost\s*="
    r"|^(?:export\s+)?(?:host|server\.host|server_address)\s*[:=]"
    r"|^listen\s+|(?:^|\s)--(?:host|bind)(?:=|\s))"
    r"[^;]*?(?<![\w./-])(?:127(?:\.\d{1,3}){3}|localhost|0\.0\.0\.0|::1?)(?![\w.-])", re.I)
_GUARD = re.compile(r"\b(?:if|unless|while|assert|guard|when|not)\b|===?|!==?|&&|\|\||\.equals\s*\(", re.I)
_CHECKS = {
    "origin": re.compile(r"\borigin\b", re.I),
    "files": re.compile(
        r"\b(?:file|attachment|upload|download)\."
        r"(?:owner(?:_?id)?|user_?id|is_?public|visibility)\b", re.I),
    "auth": re.compile(
        r"\b(?:authorization|(?:access_?|bearer_?|auth_?)?token|"
        r"api_?key|req\.user|request\.user)\b", re.I),
    "network": re.compile(
        r"\b(?:ip|client_?ip|remote_?addr|request\.host|req\.hostname|host(?:_?name)?|domain|"
        r"(?:ip|addr|address)\.is(?:private|public|loopback)|"
        r"\w+\.is_(?:global|loopback|link_local))\b", re.I),
}
_CLIENT = re.compile(r"(?:\b(?:headers?|authorization)\s*(?:\[.*?\])?\s*[:=](?!=)|"
                     r"\b(?:fetch|requests?\.\w+|axios\.\w+|setRequestHeader|addHeader)\s*\()", re.I)
_JWT = re.compile(
        r"\b(?:jwt|jwtService|jwtUtils|jsonwebtoken|tokenService)\s*\.\s*"
        r"(?:verify|decode|validate|verifyToken|validateToken|"
        r"parse(?:WithClaims)?|parseClaimsJws)\s*\(", re.I)
_DIRECTIVE = re.compile(r"^(?:allow|deny|require\s+ip|require\s+host)\s+(?:all\b|[\da-f.:]+[/;\s]|\w+\.)", re.I)


def _lines(lines: list[str]) -> list[tuple[str, str]]:
    """Keep literal values for comparing revisions, but don't scan arbitrary string contents."""
    result = []
    in_block = None
    for raw in lines:
        text = raw.strip()
        if in_block:
            if in_block not in text:
                continue
            text = text.partition(in_block)[2].strip()
            in_block = None
        if text.startswith(('/*', '"""', "'''")):
            in_block = '*/' if text.startswith('/*') else text[:3]
            _, closed, rest = text[2 if in_block == '*/' else 3:].partition(in_block)
            if not closed:
                continue
            text = rest.strip()
            in_block = None
        if not text or text.startswith(('#', '//', '*', ';', '<!--', '-- ')):
            continue
        if _LOG.fullmatch(_CONDITIONAL.sub("", text)):
            continue
        parts, literals, offset = [], [], 0
        for match in _LITERAL.finditer(text):
            prefix = text[offset:match.start()]
            if re.search(r'//|/\*|#', prefix):
                break
            parts.append(prefix)
            value = match.group()[1:-1]
            suffix = text[match.end():].lstrip()
            # Quoted JSON keys, env lookups and policy header names carry semantics.
            key = (_KEY.fullmatch(value) and (suffix.startswith((':', '=')) or
                   re.search(r'(?:getenv|env\.get|config\.get|os\.environ(?:\.get)?)\s*[(\[]\s*$', prefix, re.I)
                   or value.lower().startswith('access-control-allow-')
                   or value.lower() in {'authorization', 'origin', 'public-read', 'public-read-write'}))
            # The binding pattern still requires a server operation in the code.
            if re.fullmatch(r"(?:localhost|127(?:\.\d{1,3}){3}|0\.0\.0\.0|\[?::1?\]?)(?::\d+)?", value, re.I):
                key = True
            parts.append(value if key else '""')
            literals.append(value)
            offset = match.end()
        parts.append(text[offset:])
        code = re.split(r'//|/\*|#', ''.join(parts), 1)[0].strip()
        if code:
            result.append((re.sub(r'\s+', '', code) + repr(literals), code))
    return result


def classify(path: str, removed: list[str], added: list[str]) -> set[str]:
    """Return policy categories for one file's actual changed lines, in either direction."""
    file = PurePosixPath(path.replace('\\', '/'))
    if (file.suffix.lower() in _DOCS or _SKIP_FILE.search(file.name)
            or any(part.lower() in _SKIP_DIRS for part in file.parts[:-1])):
        return set()
    old, new = _lines(removed), _lines(added)
    # Ignore formatting-only pairs even alongside an unrelated edit.
    before = Counter(key for key, _ in old)
    after = Counter(key for key, _ in new)
    scopes = set()
    for key, code in old + new:
        if before[key] == after[key]:
            continue
        scopes.update(name for name, regex in _RULES.items() if regex.search(code))
        if _IP_CHECK.search(code) or _DIRECTIVE.search(code) or _BIND.search(code):
            scopes.add('network')
        if _JWT.search(code):
            scopes.add('auth')
        if _GUARD.search(code):
            scopes.update(name for name, regex in _CHECKS.items() if regex.search(code)
                          and not (name == "auth" and _CLIENT.search(code)))
    return scopes

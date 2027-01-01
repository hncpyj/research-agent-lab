"""Public tool discovery for experiment drafts. Never install or import a repository."""
from __future__ import annotations

import base64
import json
import os
import re
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _get(path):
    request = Request("https://api.github.com" + path, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "ResearchAgentLab-tool-discovery",
    })
    with build_opener(_NoRedirect()).open(request, timeout=5) as response:
        data = response.read(512001)
    if len(data) > 512000:
        raise ValueError("Oversized response")
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("Invalid metadata")
    return value


def _examples(repo):
    """Only extract bounded import/API identifiers, never feed README prose to the model."""
    content = _get(f"/repos/{repo}/readme").get("content")
    if not isinstance(content, str):
        return []
    readme = base64.b64decode(content).decode("utf-8", errors="replace")
    # Exclude unrelated packages imported alongside the library in an example.
    normalize = lambda word: re.sub("[^a-z0-9]", "", word.lower())
    names = {normalize(repo.split("/")[1])}
    names.update(normalize(p) for p in re.findall(
        r"(?m)\bpip3? install (?:-U )?([a-zA-Z][a-zA-Z0-9_.-]{0,60})\b", readme))
    lines = re.findall(
        r"(?m)^[ \t]*(from [a-zA-Z_]\w*(?:\.\w+)* import [a-zA-Z_]\w*|import [a-zA-Z_]\w*)\b",
        readme, re.ASCII)
    imports = [line for line in dict.fromkeys(lines)
               if len(line) <= 120 and normalize(line.split()[1].split(".")[0]) in names][:8]
    if not imports:
        # Some libraries document all their APIs outside GitHub. Confirm a package
        # entry point in the source tree instead of guessing from the repo name.
        module = repo.split("/")[1].lower().replace("-", "_")
        if re.fullmatch("[a-z][a-z0-9_]{1,40}", module):
            path = module + "/__init__.py"
            entry = _get(f"/repos/{repo}/contents/{path}")
            if entry.get("type") == "file" and entry.get("path") == path:
                imports.append("import " + module)
    return imports


def _search(terms, *, exact_library=False):
    # A Python library with native extensions may have C as its primary language.
    language = "" if exact_library else " language:Python"
    params = urlencode({"q": terms + language + " archived:false", "per_page": 10,
                        "sort": "stars", "order": "desc"})
    items = _get("/search/repositories?" + params)["items"]
    if not isinstance(items, list):
        raise ValueError("Invalid search results")
    return [item for item in items if isinstance(item, dict)]


def discover(keywords: str, library: str | None = None) -> dict:
    """At most two searches, three README and three package lookups."""
    result = {"status": "disabled", "query": "", "repositories": []}
    if os.getenv("GITHUB_TOOL_SEARCH", "1").lower() in {"0", "false", "off"}:
        return result
    # Do not send a brief, file path, URL, search qualifier or credentials.
    if not re.fullmatch(r"[a-z]{2,20}(?:[ -][a-z]{2,20}){0,11}", keywords):
        return {**result, "status": "invalid_keywords"}
    # Models sometimes append a description of the study after the method.
    keywords = " ".join(keywords.split()[:3])
    result["query"] = keywords
    try:
        items = _search(keywords)
        if (library and library not in {"none", "null", "unknown"}
                and re.fullmatch("[a-z][a-z0-9_-]{1,35}", library)):
            result["library_query"] = library
            try:
                matches = _search(library + " in:name", exact_library=True)
                items = [r for r in matches if str(r.get("name")).lower() == library][:1] + items
            except (OSError, ValueError, KeyError, TypeError, HTTPException):
                result["library_search_failed"] = True
        seen = set()
        for item in items:
            if not isinstance(item, dict) or item.get("archived") or item.get("fork"):
                continue
            name = item.get("full_name")
            if not isinstance(name, str) or name in seen or not re.fullmatch(
                    r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,99}", name):
                continue
            license_info = item.get("license") or {}
            license_id = license_info.get("spdx_id") if isinstance(license_info, dict) else None
            if (not isinstance(license_id, str) or license_id == "NOASSERTION"
                    or not re.fullmatch(r"[A-Za-z0-9.+-]{1,60}", license_id)):
                continue
            seen.add(name)
            try:
                imports = _examples(name)
            except (OSError, ValueError, HTTPException):
                imports = []
            result["repositories"].append({
                "name": name, "url": "https://github.com/" + name,
                "license": license_id, "stars": item.get("stargazers_count", 0),
                "updated": item.get("pushed_at"), "imports": imports,
                "topics": [s for s in (item.get("topics") or [])[:8]
                           if isinstance(s, str) and re.fullmatch(r"[a-z0-9-]{1,40}", s)],
            })
            if len(result["repositories"]) == 3:
                break
        result["status"] = "found" if result["repositories"] else "no_match"
    except HTTPError as exc:
        result["status"] = "rate_limited" if exc.code in (403, 429) else "unavailable"
    except (OSError, ValueError, KeyError, TypeError, HTTPException):
        result["status"] = "unavailable"
    return result

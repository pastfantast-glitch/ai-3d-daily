#!/usr/bin/env python3
"""Autonomous, source-grounded Collector for AI/3D/Game-Art Production Intelligence.

This script owns only Collector/private artifacts. It never writes public HTML,
visual assets, publish-state markers, or publish receipts.
All policy remains config-driven from current main.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date as date_cls, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo
import hashlib
import json
import re
import sys
import time
import subprocess
import os

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from discovery_hybrid import load_hybrid_config, registered_source_probe_plan, registered_source_refill_plan
from url_identity import canonicalize_url
from content_quality import admission as content_admission, classify_content, normalize_title, production_summary, editorial_title, editorial_analysis, reviewed_reader_copy
from article_evidence import extract_article_evidence, review_record, loss_summary
from editorial_review import candidate_copy
from reader_quality import reader_errors
from navigation_categories import collection_category_ids
from collection_settings import load_settings, effective_hybrid, topic_matches, all_items, PRIMARY
from source_quality import source_window_errors
from content_supply import section_links, retained_entries, reserve_output
from collector_personalization import load_owner_preferences, apply_candidate_personalization, positive_expansion_terms, expand_source_links

INTEL_PATH = ROOT / "config" / "intelligence-v2.json"
DEPTH_PATH = ROOT / "config" / "full-analysis-depth.json"
PERSONAL_PATH = ROOT / "config" / "personalization-feedback.json"
RUNTIME_PATH = ROOT / "config" / "collector-runtime.json"
SNAPSHOT_PATH = ROOT / "data" / "candidates" / "published-registry-snapshot.json"
BACKLOG_PATH = ROOT / "data" / "candidates" / "rolling-backlog.json"
EDITORIAL_CONFIG_PATH = ROOT / "config" / "editorial-quality.json"
EDITORIAL_OVERRIDE_DIR = ROOT / "data" / "editorial-overrides"

TRACKING_SOURCE = "autonomous-github-collector-v1"
DATE_RE = re.compile(r"^20\d{2}-\d{2}-\d{2}$")
WS_RE = re.compile(r"\s+")
DATE_TEXT_RE = re.compile(r"(?<!\d)(20\d{2})[-/.](1[0-2]|0?[1-9])[-/.](3[01]|[12]\d|0?[1-9])(?!\d)")
ARTICLE_TYPES = {"article", "newsarticle", "blogposting", "techarticle", "report"}
BAD_PATH_PARTS = (
    "/tag/", "/tags/", "/category/", "/categories/", "/author/", "/authors/",
    "/search", "/login", "/signin", "/signup", "/privacy", "/terms", "/contact",
    "/about", "/feed", "/rss", "/wp-json/", "/cart", "/checkout",
)
BAD_EXTENSIONS = (
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".zip", ".pdf",
    ".mp4", ".mov", ".webm", ".css", ".js", ".xml",
)
RELEVANCE_TERMS = (
    "3d", "blender", "maya", "houdini", "substance", "unreal", "unity", "shader",
    "render", "material", "texture", "model", "sculpt", "character", "environment",
    "animation", "rig", "mocap", "retarget", "vfx", "fx", "procedural", "geometry",
    "game", "artist", "pipeline", "workflow", "plugin", "add-on", "addon", "tool",
    "ai", "genai", "image-to-3d", "text-to-3d", "world model", "gaussian", "nerf",
    "zbrush", "mari", "3ds max", "cinema 4d", "octane", "redshift", "arnold",
    "metahuman", "nanite", "lumen", "pcg", "kinefx", "groom", "retopo", "uv",
)
PRODUCTION_TERMS = (
    "workflow", "pipeline", "breakdown", "tutorial", "release", "update", "version",
    "tool", "plugin", "addon", "add-on", "production", "making", "create", "creating",
    "modeling", "texturing", "rigging", "animation", "rendering", "shader", "material",
    "technique", "case study", "behind", "overview", "guide", "documentation",
    "new", "beta", "alpha", "preview", "demo", "research",
)


def clean(value: object, limit: int | None = None) -> str:
    text = WS_RE.sub(" ", str(value or "")).strip()
    return text[:limit].rstrip() if limit and len(text) > limit else text


def load_json(path: Path):
    return json.loads(path.read_text("utf-8"))


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", "utf-8")


def current_date(runtime: dict) -> str:
    if len(sys.argv) > 1 and sys.argv[1]:
        value = sys.argv[1].strip()
    else:
        value = datetime.now(ZoneInfo(runtime["timezone"])).date().isoformat()
    if not DATE_RE.fullmatch(value):
        raise SystemExit("usage: run_daily_collector.py [YYYY-MM-DD]")
    return value


def same_registered_domain(url: str, domain: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    domain = domain.lower().lstrip(".")
    return host == domain or host.endswith("." + domain)


def article_like_url(url: str) -> bool:
    from collection_queue import index_url
    if index_url(url):
        return False
    parsed = urlparse(url)
    path = parsed.path.lower()
    if parsed.scheme != "https" or not parsed.netloc or path in ("", "/"):
        return False
    if any(part in path for part in BAD_PATH_PARTS) or path.endswith(BAD_EXTENSIONS):
        return False
    segments = [x for x in path.split("/") if x]
    host = (parsed.hostname or '').removeprefix('www.')
    if host == 'unity.com' and not path.startswith('/blog/'):
        return False
    if host == 'sidefx.com' and (not path.startswith(('/community/','/tutorials/','/stories/')) or '/section/' in path or '/get-' in path):
        return False
    if len(segments) < 1:
        return False
    leaf = segments[-1]
    if leaf in {"articles", "news", "blog", "community", "tutorials", "discover"}:
        return False
    return len(leaf) >= 4


def collector_http_headers(runtime):
    return {'User-Agent': runtime['http']['user_agent'],
            'Accept': 'text/html,application/xhtml+xml',
            'Accept-Language': 'en-US,en;q=0.8,zh-TW;q=0.5,ja;q=0.4'}


def fetch(session: requests.Session, url: str, timeout: int, *, allow_feed: bool = False) -> dict:
    started = time.monotonic()
    try:
        from publisher_feeds import feed_endpoint
        request_url = feed_endpoint(url) if allow_feed else url
        if getattr(session, 'managed_sources', False) is True:
            from public_source_http import get
            response = get(request_url, timeout, session.headers)
        else:
            response = session.get(request_url, timeout=timeout, allow_redirects=True)
        status = int(response.status_code)
        content_type = response.headers.get("content-type", "")
        sample = response.text[:500].lower()
        is_html = "html" in content_type.lower() or "<html" in sample
        is_feed = allow_feed and (
            any(token in content_type.lower() for token in ("xml", "rss", "atom"))
            or sample.lstrip().startswith(("<?xml", "<rss", "<feed"))
        )
        if status >= 400:
            return {
                "url": url, "final_url": response.url, "status": status, "html": "",
                "error": ('source-challenge-required' if response.headers.get('cf-mitigated') == 'challenge' else f"http-{status}"), "elapsed": time.monotonic() - started,
            }
        if not is_html and not is_feed:
            return {
                "url": url, "final_url": response.url, "status": status, "html": "",
                "error": "non-html", "elapsed": time.monotonic() - started,
            }
        return {
            "url": url, "final_url": response.url, "status": status, "html": response.text,
            "error": "", "elapsed": time.monotonic() - started,
        }
    except requests.RequestException as exc:
        return {
            "url": url, "final_url": url, "status": 0, "html": "",
            "error": type(exc).__name__, "error_detail": str(exc)[:180], "elapsed": time.monotonic() - started,
        }


def meta_content(soup: BeautifulSoup, *selectors: tuple[str, str]) -> str:
    for attr, key in selectors:
        node = soup.find("meta", attrs={attr: key})
        if node and clean(node.get("content")):
            return clean(node.get("content"))
    return ""


def json_ld_objects(soup: BeautifulSoup):
    for node in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = node.string or node.get_text()
        if not clean(raw):
            continue
        try:
            value = json.loads(raw)
        except Exception:
            continue
        stack = value if isinstance(value, list) else [value]
        while stack:
            item = stack.pop(0)
            if isinstance(item, dict):
                yield item
                graph = item.get("@graph")
                if isinstance(graph, list):
                    stack.extend(graph)
            elif isinstance(item, list):
                stack.extend(item)


def parse_date(value: object) -> str | None:
    text = clean(value)
    if not text:
        return None
    english = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text)
    for fmt in ("%A, %B %d, %Y", "%B %d, %Y", "%d %B %Y"):
        try:
            return datetime.strptime(english, fmt).date().isoformat()
        except ValueError:
            pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.date().isoformat()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(text).date().isoformat()
    except Exception:
        pass
    match = DATE_TEXT_RE.search(text)
    if match:
        try:
            return date_cls(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
        except ValueError:
            return None
    return None


def page_metadata(result: dict, fallback_title: str = "") -> dict | None:
    html = result.get("html") or ""
    if not html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    title = (
        meta_content(soup, ("property", "og:title"), ("name", "twitter:title"))
        or clean(soup.title.get_text(" ", strip=True) if soup.title else "")
        or clean(soup.h1.get_text(" ", strip=True) if soup.h1 else "")
        or clean(fallback_title)
    )
    title = normalize_title(title)
    description = meta_content(
        soup,
        ("property", "og:description"),
        ("name", "description"),
        ("name", "twitter:description"),
    )
    published = meta_content(
        soup,
        ("property", "article:published_time"),
        ("name", "article:published_time"),
        ("name", "date"),
        ("itemprop", "datePublished"),
    )
    article_type = False
    for obj in json_ld_objects(soup):
        typ = obj.get("@type")
        types = typ if isinstance(typ, list) else [typ]
        lowered = {clean(x).lower() for x in types if x}
        if lowered & ARTICLE_TYPES:
            article_type = True
            title = clean(obj.get("headline") or obj.get("name") or title)
            description = clean(obj.get("description") or description)
            published = clean(obj.get("datePublished") or published)
            break
    # Discourse replies carry datePublished too; bind to the original post.
    is_blender_forum = urlparse(result.get('final_url') or result.get('url') or '').hostname in {'forum.blender.org', 'devtalk.blender.org'}
    if is_blender_forum:
        first_time = soup.select_one('#post_1 time[datetime]')
        published = first_time.get('datetime') if first_time else ''
    page_url = urlparse(result.get('final_url') or result.get('url') or '')
    if not published and page_url.hostname == 'godotengine.org' and page_url.path.startswith('/article/'):
        # The publisher's original article date, not RSS update time or sidebar.
        dates = soup.select('span.date[data-post-date]')
        if len(dates) == 1:
            published = dates[0].get('data-post-date')
    if not published and not is_blender_forum:
        node = next((node for node in soup.find_all("time")
                     if not node.find_parent(["aside", "nav", "footer"])), None)
        if node:
            published = clean(node.get("datetime") or node.get_text(" ", strip=True))
    if not published and not is_blender_forum:
        # CG Channel's publication header precedes its h1. Do not consume dates
        # from the sidebar's latest-news list or a page-wide first-date search.
        heading = soup.find("h1")
        if heading:
            header = heading.find_previous_sibling()
            if header:
                match = re.search(r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+[A-Z][a-z]+\s+\d{1,2}(?:st|nd|rd|th)?,\s+20\d{2}", header.get_text(" ", strip=True))
                if match:
                    published = match.group(0)
    final_url = canonicalize_url(result.get("final_url") or result.get("url") or "")
    if not final_url.startswith("https://") or not title:
        return None
    reviewed = reviewed_reader_copy({"url": final_url})
    if not parse_date(published) and reviewed:
        published = reviewed.get("source_published_at")
    # Only an explicit article body contributes extra method evidence. Avoid
    # scanning page-wide navigation/related-story copy for reader facts.
    evidence = extract_article_evidence(html, final_url)
    excerpt = " ".join(block['text'] for block in evidence['blocks'])
    if not description:
        description = next((b['text'] for b in evidence['blocks'] if len(b['text']) >= 60), '')
    return {
        "url": final_url,
        "title": clean(title, 220),
        "description": clean(description, 650),
        "article_excerpt": excerpt,
        "article_evidence": evidence,
        "published": parse_date(published),
        "article_type": article_type,
        "html": html,
    }


def extract_links(html: str, base_url: str, domain: str, limit: int) -> list[tuple[str, str]]:
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    for node in soup.select("nav,header,footer,aside"):
        node.decompose()
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        href = clean(anchor.get("href"))
        if not href or href.startswith(("#", "mailto:", "javascript:", "tel:")):
            continue
        absolute = canonicalize_url(urljoin(base_url, href))
        if not absolute.startswith("https://") or not same_registered_domain(absolute, domain) or not article_like_url(absolute):
            continue
        if absolute in seen:
            continue
        text = clean(anchor.get_text(" ", strip=True), 220)
        if len(text) < 4:
            text = clean(anchor.get('aria-label') or anchor.get('title') or '', 220)
        if len(text) < 4:
            # Empty overlay links are article identities, not article evidence.
            text = urlparse(absolute).path.rstrip('/').split('/')[-1].replace('-', ' ')[:220]
        if len(text) < 4:
            continue
        seen.add(absolute)
        out.append((absolute, text))
        if len(out) >= limit:
            break
    return out


def prioritize_source_links(indexed, queued, focused_mode=False):
    # Daily news must not spend its whole body budget revisiting the old queue.
    # Unvisited pending URLs remain in the continuation ledger.
    return list(dict(indexed + queued if focused_mode else queued + indexed).items())


def extract_pagination_links(html: str, base_url: str, domain: str, limit: int) -> list[str]:
    """Discover bounded same-domain index pagination without treating it as article content."""
    if not html or limit <= 0:
        return []
    soup = BeautifulSoup(html, "html.parser")
    out: list[str] = []
    seen: set[str] = set()

    def add(href: object) -> None:
        absolute = canonicalize_url(urljoin(base_url, clean(href)))
        if not absolute.startswith("https://") or not same_registered_domain(absolute, domain):
            return
        if absolute == canonicalize_url(base_url) or absolute in seen:
            return
        seen.add(absolute)
        out.append(absolute)

    for node in soup.find_all("link", href=True):
        rel = {str(x).casefold() for x in (node.get("rel") or [])}
        if "next" in rel:
            add(node.get("href"))
            if len(out) >= limit:
                return out

    next_labels = {"next", "next page", "older", "older posts", "more", "下一頁", "次へ", "次のページ"}
    for anchor in soup.find_all("a", href=True):
        href = clean(anchor.get("href"))
        label = clean(anchor.get_text(" ", strip=True), 80).casefold()
        absolute = canonicalize_url(urljoin(base_url, href))
        path_query = urlparse(absolute).path.casefold() + "?" + urlparse(absolute).query.casefold()
        looks_paged = (
            label in next_labels
            or re.search(r"/page/\d+(?:/|$)", path_query) is not None
            or re.search(r"(?:^|[?&])(?:page|paged)=\d+(?:&|$)", "?" + urlparse(absolute).query.casefold()) is not None
        )
        if looks_paged:
            add(href)
            if len(out) >= limit:
                break
    return out


def extract_feed_urls(html: str, base_url: str, domain: str, limit: int) -> list[str]:
    """Use publisher-declared RSS/Atom autodiscovery only; do not guess site-specific feed URLs."""
    if not html or limit <= 0:
        return []
    soup = BeautifulSoup(html, "html.parser")
    out: list[str] = []
    seen: set[str] = set()
    for node in soup.find_all("link", href=True):
        rel = {str(x).casefold() for x in (node.get("rel") or [])}
        kind = clean(node.get("type")).casefold()
        if "alternate" not in rel or not any(token in kind for token in ("rss", "atom", "xml")):
            continue
        absolute = canonicalize_url(urljoin(base_url, clean(node.get("href"))))
        if not absolute.startswith("https://") or not same_registered_domain(absolute, domain) or absolute in seen:
            continue
        seen.add(absolute)
        out.append(absolute)
        if len(out) >= limit:
            break
    return out


def extract_feed_article_links(feed_text: str, base_url: str, domain: str, limit: int) -> list[tuple[str, str]]:
    """Extract article identities from RSS/Atom while preserving the article page as verification evidence."""
    if not feed_text or limit <= 0:
        return []
    import xml.etree.ElementTree as ET
    from html import unescape
    if '<!DOCTYPE' in feed_text.upper() or '<!ENTITY' in feed_text.upper():
        return []
    try:
        tree = ET.fromstring(feed_text)
    except ET.ParseError:
        return []
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    local = lambda node: node.tag.rsplit('}', 1)[-1]
    for entry in tree.iter():
        if local(entry) not in ('item', 'entry'):
            continue
        title_node = next((n for n in entry if local(n) == 'title'), None)
        title = clean(''.join(title_node.itertext()) if title_node is not None else '', 220)
        link_node = next((n for n in entry if local(n) == 'link' and n.get('rel','alternate') == 'alternate'), None)
        href = clean(link_node.get('href') or link_node.text or '') if link_node is not None else ''
        if not href:
            continue
        absolute = canonicalize_url(urljoin(base_url, unescape(href)))
        if not absolute.startswith("https://") or not same_registered_domain(absolute, domain) or not article_like_url(absolute):
            continue
        if absolute in seen:
            continue
        seen.add(absolute)
        out.append((absolute, title or absolute))
        if len(out) >= limit:
            break
    return out


def relevant(meta: dict) -> bool:
    admitted, _ = content_admission(meta)
    return admitted


def stable_id(source_id: str, url: str, title: str, used: set[str]) -> str:
    # URL identity, not arrival order or mutable headlines, owns new candidate IDs.
    identity = canonicalize_url(url)
    parts = [p for p in urlparse(identity).path.strip('/').split('/')
             if p and not re.fullmatch(r'comment-page-\d+', p, re.I)]
    raw = parts[-1] if parts else 'candidate'
    raw = re.sub(r'\.(html?|php)$', '', raw, flags=re.I)
    raw = re.sub(r'[^a-zA-Z0-9]+', '-', raw).strip('-').lower() or 'candidate'
    stem = f'{source_id}-{raw}'[:67].rstrip('-')
    candidate = f'{stem}-{hashlib.sha256(identity.encode()).hexdigest()[:16]}'
    used.add(candidate)
    return candidate


def classify(text: str) -> tuple[str, str]:
    t = text.casefold()
    if any(k in t for k in ("meshy", "tripo", "hunyuan", "image-to-3d", "text-to-3d", "ai 3d", "genai", "generative ai")):
        return "ai-generation", "ai-3d"
    if any(k in t for k in ("motion generation", "ai motion", "motion ai", "video-to-motion")):
        return "ai-generation", "ai-motion"
    if any(k in t for k in ("image generation", "concept art ai", "comfyui", "upscal")):
        return "ai-generation", "ai-2d"
    if any(k in t for k in ("rigging", " rig ", "control rig", "skeleton", "skinning", "skin weight")):
        return "3d-animation", "rigging"
    if any(k in t for k in ("mocap", "motion capture")):
        return "3d-animation", "mocap"
    if "retarget" in t:
        return "3d-animation", "retarget"
    if any(k in t for k in ("facial animation", "face animation", "lip sync")):
        return "3d-animation", "facial"
    if any(k in t for k in ("animation", "animator", "keyframe", "body mechanics", "locomotion")):
        return "3d-animation", "animation"
    if "unreal" in t or "ue5" in t:
        return "engine-art", "unreal"
    if "unity" in t:
        return "engine-art", "unity"
    if any(k in t for k in ("shader", "material graph", "toon", "npr")):
        return "engine-art", "shader"
    if any(k in t for k in ("rendering", "renderer", "lumen", "nanite", "ray tracing", "path tracing")):
        return "engine-art", "rendering"
    if any(k in t for k in ("optimization", "performance", "lod", "hlod", "draw call")):
        return "engine-art", "optimization"
    if any(k in t for k in ("world model", "world-model")):
        return "emerging-case", "world-model"
    if any(k in t for k in ("gaussian splat", "nerf", "research", "paper", "siggraph")):
        return "emerging-case", "research"
    if any(k in t for k in ("case study", "postmortem", "breakdown", "behind the scenes", "behind-the-scenes", "vfx breakdown")):
        return "emerging-case", "case-study"
    if "procedural" in t:
        return "emerging-case", "procedural"
    if "blender" in t:
        if any(k in t for k in ("addon", "add-on", "plugin", "tool")):
            return "blender-dcc", "addon"
        return "blender-dcc", "blender"
    if "maya" in t:
        return "blender-dcc", "maya"
    if "houdini" in t:
        return "blender-dcc", "houdini"
    if "substance" in t:
        return "blender-dcc", "substance"
    if any(k in t for k in ("3ds max", "cinema 4d", "mari", "nuke", "octane", "redshift", "arnold", "v-ray")):
        return "blender-dcc", "other-dcc"
    if any(k in t for k in ("character", "portrait", "hair", "groom", "cloth", "anatomy", "creature")):
        return "3d-production", "character-production"
    if any(k in t for k in ("environment", "terrain", "landscape", "building", "architecture", "foliage", "scene")):
        return "3d-production", "environment-production"
    if any(k in t for k in ("weapon", "vehicle", "hard surface", "hard-surface", "prop")):
        return "3d-production", "prop-production"
    if any(k in t for k in ("model", "texture", "material", "uv", "retopo", "baking", "scan", "photogrammetry")):
        return "3d-production", "production-workflow"
    return "emerging-case", "case-study"


def window_for(published: str | None, report_date: str) -> str:
    if not published:
        return "evergreen"
    try:
        age = (date_cls.fromisoformat(report_date) - date_cls.fromisoformat(published)).days
    except ValueError:
        return "evergreen"
    if age <= 1:
        return "24h"
    if age <= 7:
        return "7d"
    if age <= 30:
        return "30d"
    if age <= 183:
        return "6m"
    return "evergreen"


def brief_reason(text: str, source_id: str) -> str:
    t = text.casefold()
    if any(k in t for k in ("alpha", "beta", "preview", "experimental")):
        return "early-release-limited-evidence"
    if any(k in t for k in ("tutorial", "how to", "guide", "tips", "workflow")):
        return "practical-tutorial-limited-depth"
    if any(k in t for k in ("addon", "add-on", "plugin", "tool")):
        return "useful-tool-or-addon-limited-depth"
    if any(k in t for k in ("research", "paper", "world model", "gaussian", "nerf")):
        return "emerging-research-limited-production-evidence"
    if any(k in t for k in ("breakdown", "case study", "postmortem", "behind")):
        return "production-reference-limited-depth"
    if source_id in {
        "blender-official", "epic-developer-community", "unity-official",
        "sidefx-official", "autodesk-area", "adobe-substance-3d",
    }:
        return "short-official-announcement"
    return "single-source-verified-production-tip"


def score_candidate(meta: dict, category: str, source_id: str, report_date: str) -> float:
    score = 58.0
    window = window_for(meta.get("published"), report_date)
    score += {"24h": 22, "7d": 16, "30d": 10, "6m": 5, "evergreen": 2}[window]
    text = (meta["title"] + " " + meta.get("description", "")).casefold()
    if any(k in text for k in ("release", "update", "version", "beta", "alpha", "new ")):
        score += 6
    if any(k in text for k in ("workflow", "pipeline", "breakdown", "tutorial", "case study")):
        score += 7
    if category in {"3d-production", "3d-animation", "engine-art", "ai-generation"}:
        score += 3
    if source_id in {
        "blender-official", "epic-developer-community", "unity-official",
        "sidefx-official", "autodesk-area", "adobe-substance-3d",
    }:
        score += 3
    return round(max(0.0, min(100.0, score)), 2)


def chinese_summary(meta: dict, category: str) -> str:
    desc = clean(meta.get("description"), 240)
    title = clean(meta.get("title"), 180)
    if desc:
        return clean(
            f"來源頁面顯示「{title}」。{desc} 此項目與 {category} 製作流程相關，"
            "Collector 僅依公開來源可驗證內容收錄。",
            420,
        )
    return clean(
        f"來源頁面顯示「{title}」，內容與 {category} 製作流程具直接關聯。"
        "公開頁面可驗證其主題，但目前證據深度有限，因此以 BRIEF 收錄。",
        420,
    )


def analysis_blocks(meta: dict, category: str, subcategory: str) -> list[dict]:
    title = clean(meta.get("title"), 180)
    desc = clean(meta.get("description"), 260)
    evidence = desc if desc else "公開來源目前主要提供標題與頁面層級資訊，未提供可安全延伸的效能或量化結果"
    return [
        {
            "label": "技術／流程變更",
            "text": clean(
                f"來源可驗證的重點是「{title}」；頁面內容指出：{evidence}。"
                f"Collector 因此只把它歸入 {subcategory} 的技術／流程情報，不補寫來源沒有公開的 benchmark、"
                "內部實作或品質數字。",
                520,
            ),
        },
        {
            "label": "Production 影響",
            "text": clean(
                f"對 Production 的實際價值是把這項內容當成 {category} 的近期工具、流程或案例參考，"
                "用來決定是否值得安排小型 A/B 測試、更新團隊規範或深入閱讀原始來源；"
                "目前不把尚未由來源證實的省時比例、效能提升或品質增益當成既知結果。",
                520,
            ),
        },
        {
            "label": "導入測試與限制",
            "text": clean(
                "目前證據深度以單一公開來源為主，因此維持 BRIEF。正式導入前應依團隊實際 DCC／引擎版本、"
                "資產規格、效能預算與輸出需求驗證相容性、可重現性和品質，並確認原始來源是否有後續更新、"
                "已知限制或授權條件。",
                520,
            ),
        },
    ]


def stars(score: float) -> str:
    filled = 5 if score >= 88 else 4 if score >= 74 else 3 if score >= 62 else 2
    return "★" * filled + "☆" * (5 - filled)


def load_registry(
    report_date: str,
    snapshot: dict,
    *,
    exclude_target_date: bool = False,
) -> tuple[set[str], set[str], dict]:
    def eligible(entry) -> bool:
        if not exclude_target_date or not isinstance(entry, dict):
            return True
        day = str(entry.get("date") or "").strip()
        return not day or day < report_date

    sources = {
        canonicalize_url(str(x.get("source_url") or ""))
        for x in snapshot.get("published_sources") or []
        if eligible(x) and canonicalize_url(str(x.get("source_url") or ""))
    }
    ids = {
        str(x.get("id") if isinstance(x, dict) else x).strip()
        for x in snapshot.get("published_ids") or []
        if eligible(x) and str(x.get("id") if isinstance(x, dict) else x).strip()
    }
    latest_done = ""
    supplemented = 0
    for receipt_path in sorted((ROOT / "data" / "publish").glob("20??-??-??.done.json")):
        try:
            receipt = load_json(receipt_path)
        except Exception:
            continue
        if str(receipt.get("state", "")).upper() != "DONE":
            continue
        day = str(receipt.get("date") or receipt_path.name[:10])
        if day >= report_date:
            continue
        latest_done = max(latest_done, day)
    generated = str(snapshot.get("generated_through") or "")
    if latest_done and generated < latest_done:
        for receipt_path in sorted((ROOT / "data" / "publish").glob("20??-??-??.done.json")):
            try:
                receipt = load_json(receipt_path)
            except Exception:
                continue
            day = str(receipt.get("date") or receipt_path.name[:10])
            if str(receipt.get("state", "")).upper() != "DONE" or not (generated < day <= latest_done):
                continue
            daily = ROOT / "data" / "daily" / f"{day}.json"
            if not daily.exists():
                continue
            try:
                data = load_json(daily)
            except Exception:
                continue
            for item in all_items(data):
                source = canonicalize_url(str(item.get("source_url") or ""))
                rid = str(item.get("id") or "").strip()
                if source:
                    sources.add(source)
                if rid:
                    ids.add(rid)
                supplemented += 1
    audit = {
        "snapshot_state": snapshot.get("state"),
        "snapshot_generated_through": generated,
        "latest_verified_done": latest_done,
        "history_supplemented_items": supplemented,
        "source_identities": len(sources),
        "stable_ids": len(ids),
    }
    return sources, ids, audit


def source_probe(
    source: dict,
    endpoints: list[str],
    runtime: dict,
    session: requests.Session,
    report_date: str,
    used_ids: set[str],
    *,
    expansion_terms: list[str] | None = None,
    personal_cfg: dict | None = None,
    published_sources: set[str] | None = None,
    collection_settings: dict | None = None,
) -> tuple[list[dict], dict]:
    http_cfg = runtime["http"]
    disc_cfg = runtime["discovery"]
    timeout = int(http_cfg["timeout_seconds"])
    max_links = int(disc_cfg["max_links_per_endpoint"])
    max_pages = int(disc_cfg["max_pages_per_source"])
    refill_pages = int(disc_cfg["refill_pages_per_source"])
    index_pages = int(disc_cfg.get("index_pages_per_source", 0) or 0)
    feed_urls_limit = int(disc_cfg.get("feed_urls_per_source", 0) or 0)
    source_id = source["id"]
    max_pages = getattr(session, 'daily_budgets', {}).get(source_id, max_pages)
    if source_id in getattr(session, 'light_probes', ()):
        refill_pages = min(refill_pages, 1)
    domain = source["domain"]
    published_sources = published_sources or set()
    skipped_published: set[str] = set()
    queued = getattr(session, 'pending_by_source', {}).get(source_id, [])

    def unpublished_link(url: str) -> bool:
        identity = canonicalize_url(url)
        if identity in published_sources:
            skipped_published.add(identity)
            return False
        return True

    index_results = [fetch(session, url, timeout, allow_feed=True) for url in endpoints]
    successes = [x for x in index_results if x.get("html")]
    if not successes and not queued:
        statuses = [int(x.get("status", 0)) for x in index_results]
        blocked = any(x in (401, 403, 429) for x in statuses)
        status = "blocked" if blocked else "unavailable"
        reason = ",".join(
            sorted({x.get("error") or f"http-{x.get('status', 0)}" for x in index_results})
        ) or "no-readable-index"
        return [], {
            "status": status,
            "method": "latest-index",
            "candidates_found": 0,
            "candidate_ids": [],
            "reason": clean(reason, 180),
            "index_pages_checked": 0,
            "feed_urls_checked": 0,
            "refill_links_checked": 0,
            "endpoint_results": [{"url":r.get('url',endpoints[i]),"status":r.get('status',0),"error":r.get('error','')} for i,r in enumerate(index_results)],
            "coverage_scope": "bounded-configured-indexes",
        }

    # Bounded source-grounded fill ladder: traverse declared indexes, same-domain
    # pagination and publisher-declared feeds. This increases recall without
    # converting source registration into preference, quota or all-source scanning.
    index_seen = {
        canonicalize_url(x.get("final_url") or x.get("url") or "")
        for x in successes
        if canonicalize_url(x.get("final_url") or x.get("url") or "")
    }
    pagination_queue: list[str] = []
    for result in list(successes):
        pagination_queue.extend(
            extract_pagination_links(
                result["html"], result["final_url"], domain, max(1, index_pages * 2)
            )
        )
    pagination_checked = 0
    while pagination_queue and pagination_checked < index_pages:
        page_url = pagination_queue.pop(0)
        if page_url in index_seen:
            continue
        index_seen.add(page_url)
        result = fetch(session, page_url, timeout)
        pagination_checked += 1
        if not result.get("html"):
            continue
        successes.append(result)
        for candidate_page in extract_pagination_links(
            result["html"], result["final_url"], domain, max(1, index_pages * 2)
        ):
            if candidate_page not in index_seen and candidate_page not in pagination_queue:
                pagination_queue.append(candidate_page)

    # Topic indexes are publisher-declared links, with a separate bounded budget.
    section_budget = int(disc_cfg.get('category_indexes_per_source', 0))
    sections_checked = 0
    for index in list(successes):
        for section_url in section_links(index['html'], index['final_url'],
                lambda url: same_registered_domain(url, domain), section_budget):
            if section_url in index_seen or sections_checked >= section_budget:
                continue
            index_seen.add(section_url)
            result = fetch(session, section_url, timeout)
            sections_checked += 1
            if result.get('html'):
                successes.append(result)

    feed_urls: list[str] = []
    seen_feed_urls: set[str] = set()
    for result in successes:
        for feed_url in extract_feed_urls(
            result["html"], result["final_url"], domain, feed_urls_limit
        ):
            if feed_url not in seen_feed_urls:
                seen_feed_urls.add(feed_url)
                feed_urls.append(feed_url)
            if len(feed_urls) >= feed_urls_limit:
                break
        if len(feed_urls) >= feed_urls_limit:
            break

    links: list[tuple[str, str]] = []
    seen_links: set[str] = set()
    for result in successes:
        from tracking_rules import focused
        listing_html = result["html"]
        if focused(collection_settings):
            listing = BeautifulSoup(listing_html, 'html.parser')
            for node in listing.select('nav,header,footer,aside'): node.decompose()
            listing_html = str(listing)
        for url, title in (extract_feed_article_links(result["html"], result["final_url"], domain, max_links) + extract_links(listing_html, result["final_url"], domain, max_links)):
            if url not in seen_links:
                seen_links.add(url)
                links.append((url, title))

    feeds_checked = 0
    feed_links = []
    for feed_url in feed_urls[:feed_urls_limit]:
        feed_result = fetch(session, feed_url, timeout, allow_feed=True)
        feeds_checked += 1
        if not feed_result.get("html"):
            continue
        for url, title in extract_feed_article_links(
            feed_result["html"], feed_result["final_url"], domain, max_links
        ):
            feed_links.append((url, title))
            if url not in seen_links:
                seen_links.add(url)
                links.append((url, title))

    # Feed entries get article-fetch budget before older links buried in indexes.
    feed_ids = {url for url, _ in feed_links}
    links = list(dict(feed_links).items()) + [(url, title) for url, title in links if url not in feed_ids]

    # Known published URLs never consume the bounded article fetch budget.
    links = [(url, title) for url, title in links if unpublished_link(url)]
    queued = [(url, title) for url, title in queued if same_registered_domain(url, domain) and article_like_url(url) and unpublished_link(url)]
    from tracking_rules import focused
    links = prioritize_source_links(links, queued, focused(collection_settings))
    discovered_links = list(links)
    if personal_cfg:
        links, expanded_urls = expand_source_links(links, max_pages, expansion_terms or [], personal_cfg)
    else:
        links, expanded_urls = links[:max_pages], set()

    # Explicitly retain URLs deferred by the bounded article budget.
    observations = {url: {'source_url':url, 'state':'discovered', 'errors':['article-budget-deferred']} for url, _ in discovered_links if url not in {u for u,_ in links}}
    def get_page(pair):
        url, fallback = pair
        result = fetch(session, url, timeout)
        meta = page_metadata(result, fallback)
        observations[url] = {'source_url':url, 'state':'source_unavailable' if not meta else 'rejected',
                             'errors':[result.get('error') or ('metadata-unavailable' if not meta else 'topic-or-date-ineligible')]}
        if meta:
            meta['topic_ids'] = topic_matches(meta, source, collection_settings,
                primary_match=relevant(meta), reference_date=report_date) if collection_settings else ([PRIMARY] if relevant(meta) else [])
        return url, meta

    metas: list[dict] = []
    readable_before_topic, topic_rejected = set(), set()
    def record_page(url, meta):
        if meta and same_registered_domain(meta['url'], domain):
            evidence = meta.get('article_evidence') or {}
            if evidence.get('status') == 'extracted' and evidence.get('truncated') is False:
                readable_before_topic.add(meta['url'])
            if meta.get('topic_ids'):
                metas.append(meta)
            else:
                topic_rejected.add(meta['url'])
    with ThreadPoolExecutor(max_workers=int(http_cfg["max_workers"])) as pool:
        futures = [pool.submit(get_page, pair) for pair in links]
        for future in as_completed(futures):
            record_page(*future.result())

    # One bounded same-source related-page traversal is the targeted refill pass.
    # It is performed for every selected source and remains independent of source
    # preference or publisher weighting.
    refill_links: list[tuple[str, str]] = []
    refill_seen = set(seen_links)
    for meta in (metas if refill_pages > 0 else []):
        for url, title in extract_links(meta["html"], meta["url"], domain, max_links):
            if url not in refill_seen and unpublished_link(url):
                refill_seen.add(url)
                refill_links.append((url, title))
            if len(refill_links) >= refill_pages:
                break
        if len(refill_links) >= refill_pages:
            break
    if refill_links:
        with ThreadPoolExecutor(max_workers=int(http_cfg["max_workers"])) as pool:
            futures = [pool.submit(get_page, pair) for pair in refill_links]
            for future in as_completed(futures):
                record_page(*future.result())

    unique: dict[str, dict] = {}
    for meta in metas:
        unique.setdefault(meta["url"], meta)

    candidates = []
    for meta in unique.values():
        cid = stable_id(source_id, meta["url"], meta["title"], used_ids)
        text = f"{meta['title']} {meta.get('description', '')}"
        category, subcategory = classify_content(meta["title"], meta.get("description", ""))
        candidates.append({
            "candidate_id": cid,
            "source_id": source_id,
            "source_url": meta["url"],
            "title": meta["title"],
            "description": meta.get("description", ""),
            "published": meta.get("published"),
            "window": window_for(meta.get("published"), report_date),
            "category": category,
            "subcategory": subcategory,
            "ranking_score": score_candidate(meta, category, source_id, report_date),
            "brief_reason": brief_reason(text, source_id),
            "meta": meta,
            "topic_ids": meta.get("topic_ids", [PRIMARY]),
            "from_semantic_expansion": meta["url"] in expanded_urls,
        })
    candidates.sort(key=lambda x: (-x["ranking_score"], x["source_url"]))
    return candidates, {
        "status": "checked",
        "method": "latest-index",
        "reason": "no-article-links-in-readable-index" if not discovered_links else "no-readable-article-body" if not readable_before_topic else "article-evidence-observed",
        "candidates_found": len(candidates),
        "candidate_ids": [x["candidate_id"] for x in candidates],
        "index_pages_checked": len(successes),
        "feed_urls_checked": feeds_checked,
        "category_indexes_checked": sections_checked,
        "article_pages_checked": len(links) + len(refill_links),
        "evidence_extracted": sum(m.get("article_evidence", {}).get("status") == "extracted" for m in metas),
        "body_readable_before_topic": len(readable_before_topic),
        "topic_rejected": len(topic_rejected),
        "refill_links_checked": len(refill_links),
        "semantic_expansion_links_checked": len(expanded_urls),
        "published_links_skipped": len(skipped_published),
        "discovered_links": len(discovered_links),
        "deferred_links": max(0, len(discovered_links)-len(links)),
        "pagination_remaining": len(pagination_queue),
        "url_observations": list(observations.values())[:200],
        "observation_overflow": max(0, len(observations)-200),
        "endpoint_results": [{"url":r.get('url', endpoints[i]),"status":r.get('status',0),"error":r.get('error','')} for i,r in enumerate(index_results)],
        "coverage_scope": "bounded-configured-indexes",
    }


def readable_candidates(candidates: list[dict], report_date: str) -> tuple[list[dict], list[tuple[dict, list[str]]]]:
    """Use the final editorial gate before ranking admission, including collisions.

    Source-specific facts remain required. Ambiguous or repeated copy is rejected
    with evidence instead of weakening QA or padding the batch with article names.
    """
    accepted, rejected, copies = [], [], []
    from editorial_controls import held_urls
    held = held_urls(ROOT)
    from editorial_exclusions import load_exclusions, matching_exclusion
    exclusions = load_exclusions(ROOT)
    for candidate in candidates:
        if candidate['source_url'] in held:
            candidate['scheduled_review'] = {'status': 'held'}
            rejected.append((candidate, ['owner-held-for-later']))
            continue
        age_errors = source_window_errors({'source_url': candidate['source_url'],
            'source_published_at': candidate['meta'].get('published')}, report_date)
        if age_errors:
            candidate['scheduled_review'] = {'status': 'source-date-ineligible', 'reason': '; '.join(age_errors)}
            rejected.append((candidate, age_errors))
            continue
        evidence = candidate['meta'].get('article_evidence') or {}
        exclusion = matching_exclusion(exclusions, candidate['source_url'], evidence.get('sha256'), int(os.environ.get('GITHUB_RUN_ID') or 0))
        if exclusion:
            candidate['scheduled_review'] = {'status':'editorial-excluded', 'reason':exclusion['reason']}
            rejected.append((candidate, ['editorial-excluded: ' + exclusion['reason']]))
            continue
        reviewed, review_errors = candidate_copy(candidate, report_date, ROOT)
        reader = reviewed or candidate.get("reader_copy")
        if reader is None and not reviewed_reader_copy(candidate['meta']):
            evidence = candidate['meta'].get('article_evidence') or {}
            readable = evidence.get('status') == 'extracted' and evidence.get('truncated') is False
            candidate['scheduled_review'] = {'status': 'awaiting-review' if readable else 'evidence-insufficient'}
            rejected.append((candidate, review_errors or ['awaiting-editorial-review' if readable else 'complete-source-evidence-required']))
            continue
        if reader is None:
            meta = candidate["meta"]
            reader = {
                "id": candidate["candidate_id"],
                "source_url": candidate["source_url"],
                "source_published_at": meta.get("published"),
                "title": editorial_title(meta, candidate["category"], candidate["subcategory"]),
                "summary": production_summary(meta, candidate["category"], candidate["subcategory"]),
                "full_analysis": editorial_analysis(meta, candidate["category"], candidate["subcategory"]),
            }
            candidate["reader_copy"] = reader
        # Cached/reviewed copy must not lose the source evidence used by QA.
        reader = {**reader, "source_url": candidate["source_url"],
                  "source_published_at": candidate["meta"].get("published")}
        candidate["reader_copy"] = reader
        if reviewed is not None:
            reader = reviewed
            candidate["reader_copy"] = reader
        errors = reader_errors(copies + [reader], report_date)
        if review_errors:
            errors += review_errors
        if errors:
            rejected.append((candidate, errors))
        else:
            accepted.append(candidate)
            copies.append(reader)
    return accepted, rejected


def unpublished_survivor_count(
    candidates: list[dict],
    published_sources: set[str],
    published_ids: set[str],
    report_date: str | None = None,
) -> int:
    """Count unique verified candidates that survive early Registry identity dedupe."""
    unique: dict[str, dict] = {}
    for candidate in candidates:
        source_url = canonicalize_url(str(candidate.get("source_url") or ""))
        if source_url:
            unique.setdefault(source_url, candidate)
    eligible = []
    for source_url, candidate in unique.items():
        if source_url in published_sources:
            continue
        if str(candidate.get("candidate_id") or "") in published_ids:
            continue
        eligible.append(candidate)
    if report_date:
        eligible, _ = readable_candidates(sorted(eligible, key=lambda x: (-x["ranking_score"], x["source_url"])), report_date)
    return sum(PRIMARY in c.get("topic_ids", [PRIMARY]) for c in eligible)


def selection_fingerprint(items: list[dict]) -> str:
    payload = [
        {
            "id": str(item.get("id") or ""),
            "source_url": canonicalize_url(str(item.get("source_url") or "")),
            "rank_global": int(item.get("rank_global", 0) or 0),
            "category": str(item.get("category") or ""),
            "subcategory": str(item.get("subcategory") or ""),
        }
        for item in items
    ]
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def git_json_at_ref(ref: str, relative_path: str):
    ref = str(ref or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", ref):
        raise SystemExit("COLLECTOR FAILED: historical selection restore requires a full 40-char receipt commit SHA")
    proc = subprocess.run(
        ["git", "show", f"{ref}:{relative_path}"],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    if proc.returncode:
        raise SystemExit(
            f"COLLECTOR FAILED: cannot read verified historical artifact {relative_path} at {ref}"
        )
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise SystemExit(
            f"COLLECTOR FAILED: malformed historical JSON {relative_path} at {ref}"
        )


def historical_selection_restore_ref(data: dict, done: dict, override: dict, report_date: str) -> str:
    """Authorize an editorial-only rollback only to an exact selection from an ancestor DONE receipt."""
    ref = str(override.get("restore_selection_from_receipt_commit") or "").strip().lower()
    if not ref:
        return ""

    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", ref, "HEAD"],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if ancestor.returncode:
        raise SystemExit("COLLECTOR FAILED: historical selection receipt commit is not an ancestor of current main")

    historical_done = git_json_at_ref(ref, f"data/publish/{report_date}.done.json")
    historical_data = git_json_at_ref(ref, f"data/daily/{report_date}.json")
    if str(historical_done.get("state") or "").upper() != "DONE":
        raise SystemExit("COLLECTOR FAILED: historical selection restore requires state=DONE receipt")
    if str(historical_done.get("date") or "") != report_date or str(historical_data.get("date") or "") != report_date:
        raise SystemExit("COLLECTOR FAILED: historical selection restore date mismatch")

    current_items = data.get("items") or []
    historical_items = historical_data.get("items") or []
    current_ids = [str(x.get("id") or "") for x in current_items]
    historical_ids = [str(x) for x in ((historical_done.get("canonical") or {}).get("ids") or [])]
    if current_ids != historical_ids:
        raise SystemExit("COLLECTOR FAILED: restored canonical IDs/order differ from historical verified DONE receipt")
    if selection_fingerprint(current_items) != selection_fingerprint(historical_items):
        raise SystemExit("COLLECTOR FAILED: restored selection fingerprint differs from historical verified canonical dataset")

    publish_sha = str(historical_done.get("publish_commit_sha") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", publish_sha):
        raise SystemExit("COLLECTOR FAILED: historical verified DONE receipt has invalid publish SHA")
    exists = subprocess.run(
        ["git", "cat-file", "-e", f"{publish_sha}^{{commit}}"],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if exists.returncode:
        raise SystemExit("COLLECTOR FAILED: historical verified publish commit is unavailable in full history")

    current_done_ids = [str(x) for x in ((done.get("canonical") or {}).get("ids") or [])]
    if current_done_ids == current_ids:
        raise SystemExit("COLLECTOR FAILED: historical selection restore requested but current DONE already matches canonical selection")
    return ref


def run_editorial_repair(report_date: str, runtime: dict, override_path: Path) -> int:
    daily_path = ROOT / "data" / "daily" / f"{report_date}.json"
    session_path = ROOT / "data" / "candidates" / "collection-session" / f"{report_date}.json"
    ledger_path = ROOT / "data" / "candidates" / "decision-ledger" / f"{report_date}.json"
    done_path = ROOT / "data" / "publish" / f"{report_date}.done.json"
    data = load_json(daily_path)
    collection = load_json(session_path)
    override = load_json(override_path)
    editorial_cfg = load_json(EDITORIAL_CONFIG_PATH)
    done = load_json(done_path)
    snapshot = load_json(SNAPSHOT_PATH)

    if int(override.get("schema_version", 0) or 0) != 1 or override.get("date") != report_date:
        raise SystemExit("COLLECTOR FAILED: editorial override schema/date mismatch")
    if override.get("preserve_selection") is not True:
        raise SystemExit("COLLECTOR FAILED: editorial repair must explicitly preserve selection")
    if str(done.get("state") or "").upper() != "DONE":
        raise SystemExit("COLLECTOR FAILED: editorial repair requires verified DONE target")

    items = data.get("items") or []
    patches = override.get("items") or {}
    if not isinstance(patches, dict):
        raise SystemExit("COLLECTOR FAILED: editorial override items must be an object")

    ids = [str(item.get("id") or "") for item in items]
    if set(ids) != set(patches) or len(ids) != len(patches):
        missing = sorted(set(ids) - set(patches))
        unknown = sorted(set(patches) - set(ids))
        raise SystemExit(
            f"COLLECTOR FAILED: editorial override must match canonical item set exactly; "
            f"missing={missing} unknown={unknown}"
        )

    restore_ref = historical_selection_restore_ref(data, done, override, report_date)
    done_ids = [str(x) for x in ((done.get("canonical") or {}).get("ids") or [])]
    if not restore_ref and ids != done_ids:
        raise SystemExit("COLLECTOR FAILED: editorial repair item set differs from verified DONE receipt")

    source_review = override.get("source_review") or {}
    review_valid = (
        str(source_review.get("status") or "") == "verified"
        and str(source_review.get("reviewed_on") or "") == report_date
        and int(source_review.get("reviewed_count", 0) or 0) == len(items)
        and str(source_review.get("method") or "") == "external-source-review-plus-verified-DONE-identity"
    )

    registry_pairs = {
        (
            str(entry.get("date") or ""),
            str(entry.get("id") or ""),
            canonicalize_url(str(entry.get("source_url") or "")),
        )
        for entry in (snapshot.get("published_sources") or [])
        if isinstance(entry, dict)
    }
    registry_pairs.update({
        (
            str(entry.get("date") or ""),
            str(entry.get("id") or ""),
            canonicalize_url(str(entry.get("source_url") or "")),
        )
        for entry in (snapshot.get("published_ids") or [])
        if isinstance(entry, dict)
    })

    before_fingerprint = selection_fingerprint(items)
    source_session = requests.Session()
    source_session.headers.update(collector_http_headers(runtime))
    timeout = int(runtime["http"]["timeout_seconds"])
    direct_reverified = 0
    verified_done_fallback = 0
    fallback_ids: list[str] = []

    for item in items:
        rid = str(item.get("id") or "")
        patch = patches[rid]
        if not isinstance(patch, dict):
            raise SystemExit(f"COLLECTOR FAILED: editorial patch for {rid} must be an object")
        source_url = canonicalize_url(str(item.get("source_url") or ""))
        patch_url = canonicalize_url(str(patch.get("source_url") or source_url))
        if not source_url or patch_url != source_url:
            raise SystemExit(f"COLLECTOR FAILED: editorial repair source identity mismatch for {rid}")

        result = fetch(source_session, source_url, timeout)
        meta = page_metadata(result, str(item.get("title") or rid))
        if meta:
            verified_url = canonicalize_url(str(meta.get("url") or ""))
            if verified_url != source_url:
                raise SystemExit(
                    f"COLLECTOR FAILED: editorial repair source redirected to different identity for {rid}: "
                    f"{source_url} -> {verified_url}"
                )
            direct_reverified += 1
        else:
            # Some publishers block GitHub-hosted collectors while remaining readable
            # to normal web clients. This fallback is intentionally restricted to an
            # editorial-only repair of an already verified-DONE selection: the exact
            # date/id/source identity must still exist in the authoritative snapshot,
            # and the override must carry a current external source-review audit.
            final_url = canonicalize_url(str(result.get("final_url") or result.get("url") or ""))
            if final_url and final_url != source_url:
                raise SystemExit(
                    f"COLLECTOR FAILED: editorial repair blocked source redirected to different identity for {rid}: "
                    f"{source_url} -> {final_url}"
                )
            if not review_valid or (report_date, rid, source_url) not in registry_pairs:
                raise SystemExit(
                    f"COLLECTOR FAILED: editorial repair source unavailable in runner without "
                    f"verified-DONE identity + external review evidence for {rid}"
                )
            verified_done_fallback += 1
            fallback_ids.append(rid)

        title = clean(patch.get("title"), 180)
        summary = clean(patch.get("summary"), 520)
        analysis = patch.get("full_analysis")
        if not title or not re.search(r"[\u3400-\u9fff]", title):
            raise SystemExit(f"COLLECTOR FAILED: editorial repair title lacks zh-Hant framing for {rid}")
        if len(summary) < 28 or not re.search(r"[\u3400-\u9fff]", summary):
            raise SystemExit(f"COLLECTOR FAILED: editorial repair summary invalid for {rid}")
        if not isinstance(analysis, list) or len(analysis) != 3:
            raise SystemExit(f"COLLECTOR FAILED: editorial repair requires exactly three analysis blocks for {rid}")

        item["title"] = title
        item["summary"] = summary
        item["full_analysis"] = analysis

    after_fingerprint = selection_fingerprint(items)
    if before_fingerprint != after_fingerprint:
        raise SystemExit("COLLECTOR FAILED: editorial repair changed canonical selection/order/classification")

    metadata = data.setdefault("metadata", {})
    metadata["policy_recollect"] = True
    metadata["editorial"] = {
        "contract": str(editorial_cfg.get("contract") or "source-grounded-editorial-v1"),
        "style_reference": str(override.get("style_reference") or editorial_cfg.get("style_reference") or "2026-09-25"),
        "selection_changed": False,
        "repair_reason": clean(override.get("reason"), 220),
        "source_reverified_count": direct_reverified + verified_done_fallback,
        "source_live_reverified_count": direct_reverified,
        "source_verified_done_fallback_count": verified_done_fallback,
        "source_verified_done_fallback_ids": fallback_ids,
        "source_review_method": str(source_review.get("method") or ""),
        "selection_fingerprint": before_fingerprint,
        "factual_fallback_allowed": True,
        "repair_mode": (
            "historical-verified-selection-restore-source-reverified"
            if restore_ref
            else "selection-preserving-source-reverified"
        ),
        "restored_from_verified_receipt_commit": restore_ref or None,
    }

    decisions = collection.get("candidate_decisions") or []
    repaired_decisions = 0
    canonical_ids = set(ids)
    for decision in decisions:
        if str(decision.get("decision") or "") != "published":
            continue
        canonical_id = str(decision.get("canonical_id") or "")
        if canonical_id not in canonical_ids:
            continue
        channels = [str(x) for x in (decision.get("discovery_channels") or []) if str(x)]
        marker = "editorial-repair-source-reverify"
        if marker not in channels:
            channels.append(marker)
        decision["discovery_channels"] = channels
        repaired_decisions += 1
    if repaired_decisions != len(items):
        raise SystemExit(
            f"COLLECTOR FAILED: editorial repair traceability mismatch "
            f"published_decisions={repaired_decisions} items={len(items)}"
        )

    coverage = collection.get("discovery_coverage") or {}
    note = str(coverage.get("notes") or "").strip()
    repair_note = (
        f"{report_date} editorial-only policy recollect preserved all {len(items)} canonical IDs, "
        f"source URLs, ranks and classifications; sources reverified before copy replacement "
        f"(live={direct_reverified}, verified-DONE+external-review fallback={verified_done_fallback})."
    )
    coverage["notes"] = (note + " " + repair_note).strip()
    collection["discovery_coverage"] = coverage

    ledger = {
        "schema_version": 1,
        "date": report_date,
        "items": decisions,
    }
    write_json(daily_path, data)
    write_json(session_path, collection)
    write_json(ledger_path, ledger)
    print(
        f"EDITORIAL REPAIR PERSISTENCE READY: date={report_date} items={len(items)} "
        f"reverified={direct_reverified + verified_done_fallback} live={direct_reverified} "
        f"verified_done_fallback={verified_done_fallback} selection_changed=false "
        f"style_reference={metadata['editorial']['style_reference']}"
    )
    return 0

def main() -> int:
    runtime = load_json(RUNTIME_PATH)
    intel = load_json(INTEL_PATH)
    depth = load_json(DEPTH_PATH)
    personal_cfg = load_json(PERSONAL_PATH)
    settings = load_settings(ROOT)
    hybrid = effective_hybrid(load_hybrid_config(), settings)
    report_date = current_date(runtime)
    replace_done = "--replace-done" in set(sys.argv[2:])
    append_done = "--append-done" in set(sys.argv[2:])
    if append_done and not replace_done:
        raise SystemExit('Append requires the controlled policy-republish route')
    append_base = append_manifest = None
    if append_done:
        from edition_append import load_base
        append_base, append_manifest = load_base(ROOT, report_date)

    done = ROOT / "data" / "publish" / f"{report_date}.done.json"
    done_verified = done.exists() and str(load_json(done).get("state", "")).upper() == "DONE"
    if done_verified and not replace_done:
        print(f"COLLECTOR NOOP: {report_date} already state=DONE")
        return 0
    if replace_done and not done_verified:
        raise SystemExit("COLLECTOR FAILED: --replace-done requires an existing verified DONE receipt")
    if replace_done:
        print(f"COLLECTOR POLICY RECOLLECT: replacing {report_date} canonical/private artifacts; DONE/public surfaces remain untouched until canonical republish")
        override_path = EDITORIAL_OVERRIDE_DIR / f"{report_date}.json"
        if override_path.exists():
            if append_done:
                raise SystemExit('Append cannot be combined with an editorial repair override')
            return run_editorial_repair(report_date, runtime, override_path)

    preference_weights, personal = load_owner_preferences(personal_cfg)
    expansion_terms = positive_expansion_terms(preference_weights, personal_cfg)
    print(f"COLLECTOR PERSONALIZATION: status={personal['status']} votes={personal['vote_count']}")

    snapshot = load_json(SNAPSHOT_PATH)
    published_sources, published_ids, registry_audit = load_registry(
        report_date,
        snapshot,
        exclude_target_date=replace_done,
    )

    backlog = load_json(BACKLOG_PATH)
    if int(backlog.get("schema_version", 0) or 0) != 1 or not isinstance(backlog.get("items"), list):
        raise SystemExit("COLLECTOR FAILED: rolling backlog must be schema_version=1 with items[]")

    plan = registered_source_probe_plan(report_date, hybrid)
    source_map = {
        str(x.get("id")): x
        for x in ((hybrid.get("discovery_source_pool") or {}).get("sources") or [])
        if x.get("enabled") is True
    }
    selected = list(plan["selected"])
    configured_endpoints = {s["id"]:s["endpoints"] for s in settings["sources"]} if settings else (runtime.get("source_endpoints") or {})
    session = requests.Session()
    session.managed_sources = bool(settings)
    session.headers.update(collector_http_headers(runtime))

    from collection_queue import pending_seeds
    from editorial_controls import held_urls
    session.pending_by_source = pending_seeds(ROOT, report_date, settings, published_sources, held_urls(ROOT))
    from source_yield import daily_budgets, observation_days
    monitor_path = ROOT / 'data/ops/collection-monitor.json'
    prior_monitor = load_json(monitor_path) if monitor_path.exists() else {}
    session.light_probes = {sid for sid in source_map if observation_days(prior_monitor, sid, report_date)}
    session.daily_budgets = daily_budgets(ROOT, report_date, selected, session.pending_by_source, runtime['discovery'])
    # Queue URLs get priority inside source_probe, not authority to change the
    # deterministic initial/refill source plan. Unscheduled sources stay queued
    # until reached by this run's bounded refill or a later rotation.

    used_ids: set[str] = set()
    discovered: list[dict] = []
    probe_records: dict[str, dict] = {}

    ordered_sources = [
        str(x.get("id"))
        for x in ((hybrid.get("discovery_source_pool") or {}).get("sources") or [])
        if x.get("enabled") is True
    ]
    for source_id in ordered_sources:
        source = source_map[source_id]
        if source_id not in selected:
            probe_records[source_id] = {
                "status": "not-scheduled",
                "method": "rolling-window",
                "candidates_found": 0,
                "candidate_ids": [],
                "reason": "deterministic-rolling-probe-not-selected",
            }
            continue
        endpoints = configured_endpoints.get(source_id) or [source["base_url"]]
        candidates, record = source_probe(
            source, endpoints, runtime, session, report_date, used_ids,
            expansion_terms=expansion_terms, personal_cfg=personal_cfg,
            published_sources=published_sources, collection_settings=settings,
        )
        record["article_budget"] = session.daily_budgets.get(source_id, runtime['discovery']['max_pages_per_source'])
        record["selection_phase"] = "daily-plan"
        probe_records[source_id] = record
        discovered.extend(candidates)

    backlog_checked = 0
    from editorial_reserve import reserve_seeds
    seeds = reserve_seeds(ROOT, report_date, (hybrid.get('discovery_source_pool') or {}).get('sources') or [])
    if append_base:
        from edition_append import retained_seeds
        seeds = retained_seeds(append_base, list(source_map.values())) + seeds
    prior_reserve = retained_entries((backlog.get('items') or []) + seeds, report_date, published_sources,
        int((hybrid.get('rolling_backlog') or {}).get('max_age_days', 180)))
    prior_reserve = list({entry['source_url']: entry for entry in prior_reserve}.values())[:int((hybrid.get('rolling_backlog') or {}).get('max_items', 240))]
    already_discovered = {c['source_url'] for c in discovered}
    retry_reserve = []
    from editorial_controls import held_urls
    held_reserve_urls = held_urls(ROOT)
    for entry in prior_reserve:
        if entry['source_url'] in held_reserve_urls:
            continue
        if entry['source_url'] in already_discovered:
            continue
        source_url = canonicalize_url(str(entry.get("source_url") or ""))
        if not source_url.startswith("https://") or source_url in published_sources:
            continue
        backlog_checked += 1
        result = fetch(session, source_url, int(runtime["http"]["timeout_seconds"]))
        if not result.get('html') and (int(result.get('status', 0)) in (0, 401, 403, 408, 429) or int(result.get('status', 0)) >= 500):
            retry_reserve.append(entry)
            continue
        meta = page_metadata(result, str(entry.get("title") or ""))
        source_id = str(entry.get("source_id") or "backlog")
        if source_id not in source_map or not meta:
            continue
        meta['topic_ids'] = topic_matches(meta, source_map[source_id], settings,
            primary_match=relevant(meta), reference_date=report_date) if settings else ([PRIMARY] if relevant(meta) else [])
        if not meta['topic_ids']:
            continue
        cid = stable_id(source_id, meta["url"], meta["title"], used_ids)
        text = f"{meta['title']} {meta.get('description', '')}"
        category, subcategory = classify_content(meta["title"], meta.get("description", ""))
        discovered.append({
            "candidate_id": cid,
            "source_id": source_id,
            "source_url": meta["url"],
            "title": meta["title"],
            "description": meta.get("description", ""),
            "published": meta.get("published"),
            "window": window_for(meta.get("published"), report_date),
            "category": category,
            "subcategory": subcategory,
            "ranking_score": score_candidate(meta, category, source_id, report_date),
            "brief_reason": brief_reason(text, source_id),
            "meta": meta,
            "topic_ids": meta.get("topic_ids", [PRIMARY]),
            "from_backlog": True,
        })

    low_cfg = hybrid.get("low_volume_release") or {}
    fallback = int(low_cfg.get("fallback_floor", 0) or 0)
    from tracking_rules import focused, reviewed_routes
    focused_mode = focused(settings)
    if focused_mode:
        fallback = 1
    normal_floor = int(low_cfg.get("normal_floor", 0) or 0)
    refill_cfg = hybrid.get("targeted_refill") or {}
    refill_goal = normal_floor
    if refill_cfg.get("registered_source_refill_goal") == "daily-target":
        refill_goal = max(normal_floor, int(intel["collection"]["daily_target_items"]))
    reserve_target = int(runtime['discovery'].get('quality_surplus_target', 0))
    # A surplus is an exploration target, never a lower release/admission threshold.
    refill_goal += min(int(runtime['discovery'].get('reserve_target', 80)), len(prior_reserve) + reserve_target)
    candidate_target = int(runtime['discovery'].get('candidate_target', 0))
    max_refill_batches = int(refill_cfg.get("registered_source_refill_max_batches", 0) or 0)
    if focused_mode:
        # Never widen the news date window or add unrelated sources to fill a quota.
        refill_goal, candidate_target, max_refill_batches = 1, 0, 0

    pre_refill_survivors = unpublished_survivor_count(
        discovered, published_sources, published_ids, report_date
    )
    post_refill_survivors = pre_refill_survivors
    refill_selected: list[str] = []
    refill_batches = 0

    # Deficit-aware registered-source refill is an authoritative extension of the
    # daily deterministic probe plan. Daily supply and reserve goals share the same
    # bounded batches; neither goal gives source/ranking/admission credit.
    if (
        refill_cfg.get("enabled") is True
        and refill_cfg.get("trigger_total_survivors_below_normal_floor") is True
        and (post_refill_survivors < refill_goal or len(discovered) < candidate_target)
    ):
        while (post_refill_survivors < refill_goal or len(discovered) < candidate_target) and refill_batches < max_refill_batches:
            deficit = max(refill_goal - post_refill_survivors, candidate_target - len(discovered), 0)
            refill_plan = registered_source_refill_plan(
                report_date,
                selected + refill_selected,
                deficit,
                hybrid,
            )
            batch = [sid for sid in refill_plan.get("selected", []) if sid not in selected + refill_selected]
            if not batch:
                break
            session.daily_budgets.update(daily_budgets(ROOT, report_date, batch, session.pending_by_source, runtime['discovery']))
            for source_id in batch:
                source = source_map[source_id]
                endpoints = configured_endpoints.get(source_id) or [source["base_url"]]
                candidates, record = source_probe(
                    source, endpoints, runtime, session, report_date, used_ids,
                    expansion_terms=expansion_terms, personal_cfg=personal_cfg,
                    published_sources=published_sources, collection_settings=settings,
                )
                record["article_budget"] = session.daily_budgets.get(source_id, runtime['discovery']['max_pages_per_source'])
                record["selection_phase"] = "targeted-refill"
                probe_records[source_id] = record
                for candidate in candidates:
                    candidate["from_registered_refill"] = True
                discovered.extend(candidates)
                refill_selected.append(source_id)
            refill_batches += 1
            post_refill_survivors = unpublished_survivor_count(
                discovered, published_sources, published_ids, report_date
            )
            if (
                refill_cfg.get("stop_when_normal_floor_met") is True
                and post_refill_survivors >= refill_goal and len(discovered) >= candidate_target
            ):
                break

    post_refill_survivors = unpublished_survivor_count(
        discovered, published_sources, published_ids, report_date
    )
    remaining_refill = registered_source_refill_plan(
        report_date,
        selected + refill_selected,
        max(0, refill_goal - post_refill_survivors),
        hybrid,
    )
    registered_refill_exhausted = bool(
        post_refill_survivors >= refill_goal
        or refill_batches >= max_refill_batches
        or not (remaining_refill.get("selected") or [])
    )

    by_source: dict[str, dict] = {}
    for candidate in discovered:
        by_source.setdefault(candidate["source_url"], candidate)
    discovered = list(by_source.values())

    def decision_channels(candidate: dict) -> list[str]:
        if candidate.get("from_backlog"):
            return ["rolling-backlog", "published-registry-snapshot"]
        channels = [
            "registered-source-crawl",
            f"registered-source-probe:{candidate['source_id']}",
            "published-registry-snapshot",
        ]
        if candidate.get("from_registered_refill"):
            channels.insert(2, "registered-source-targeted-refill")
        if candidate.get("from_semantic_expansion"):
            channels.insert(2, "semantic-feedback-expansion")
        return channels

    decisions: list[dict] = []
    survivors: list[dict] = []
    window_counts = {w: 0 for w in intel["collection"]["discovery_windows"]}
    category_counts = {x["id"]: 0 for x in intel["categories"]}

    for candidate in discovered:
        window_counts[candidate["window"]] = window_counts.get(candidate["window"], 0) + 1
        cid = candidate["candidate_id"]
        source_url = canonicalize_url(candidate["source_url"])
        channels = decision_channels(candidate)
        base = {
            "candidate_id": cid,
            "source_url": source_url,
            "discovery_channels": channels,
        }
        if source_url in published_sources:
            decisions.append({
                **base,
                "decision": "duplicate",
                "reason_code": "published-registry-exact-identity",
            })
            continue
        if cid in published_ids:
            decisions.append({
                **base,
                "decision": "duplicate",
                "reason_code": "published-registry-stable-id",
            })
            continue
        category_counts[candidate["category"]] += 1
        survivors.append(candidate)

    # Admission and Registry dedupe have already run. Feedback adjusts ranking,
    # never eligibility, publisher selection or source identity.
    personal['ranking_adjusted_count'] = apply_candidate_personalization(survivors, preference_weights, personal_cfg)
    personal['semantic_expansion_candidates'] = sum(bool(x.get('from_semantic_expansion')) for x in discovered)
    survivors.sort(key=lambda x: (-x["ranking_score"], x["source_url"]))
    if append_base:
        from edition_append import recheck_retained
        recheck_retained(survivors, append_base, ROOT)
    survivors, editorial_rejections = readable_candidates(survivors, report_date)
    if focused_mode:
        routed = []
        for candidate in survivors:
            candidate['tracking_routes'] = reviewed_routes(candidate, settings, report_date)
            if candidate['tracking_routes']:
                routed.append(candidate)
            else:
                editorial_rejections.append((candidate, ['reviewed-content-outside-tracking-rules']))
        survivors = routed
    for candidate, errors in editorial_rejections:
        decisions.append({
            "candidate_id": candidate["candidate_id"],
            "source_url": candidate["source_url"],
            "discovery_channels": decision_channels(candidate),
            "decision": "pending" if errors == ['awaiting-editorial-review'] else "rejected",
            "reason_code": "awaiting-editorial-review" if errors == ['awaiting-editorial-review'] else ("source-date-ineligible" if (candidate.get('scheduled_review') or {}).get('status') == 'source-date-ineligible' else "editorial-quality-rejected"),
            "editorial_errors": errors,
        })
    maximum = int(intel["collection"]["daily_max_items"])
    if append_base:
        from edition_append import pin_retained
        survivors = pin_retained(survivors, append_base, maximum)
    from topic_contract import select_topics
    from review_window import TARGET, allocation, feature_order, fresh_first, review_window
    survivors = fresh_first(survivors, report_date)
    ceiling, primary_count, recent_news = allocation(survivors, report_date, normal_floor, maximum)
    if focused_mode or append_base:
        ceiling = maximum
    selected_items, topic_selected, overflow = select_topics(survivors, settings, ceiling)
    if not focused_mode and not append_base:
        selected_items = feature_order(selected_items, report_date)

    for candidate in selected_items + topic_selected:
        decisions.append({
            "candidate_id": candidate["candidate_id"],
            "source_url": candidate["source_url"],
            "discovery_channels": decision_channels(candidate),
            "decision": "published",
            "canonical_id": candidate["candidate_id"],
        })
    for candidate in overflow:
        decisions.append({
            "candidate_id": candidate["candidate_id"],
            "source_url": candidate["source_url"],
            "discovery_channels": decision_channels(candidate),
            "decision": "backlog",
            "reason_code": "quality-pass-protected-reserve" if ceiling < maximum else "quality-pass-beyond-daily-maximum",
        })

    # Preserve bounded public-source diagnostics in the runner log even when a
    # failed attempt cannot commit its private artifacts. Never log owner data.
    for source_id, record in probe_records.items():
        source_candidates = [c for c in discovered if c['source_id'] == source_id]
        record['evidence_extracted'] = sum((c['meta'].get('article_evidence') or {}).get('status') == 'extracted'
            and (c['meta'].get('article_evidence') or {}).get('truncated') is False for c in source_candidates)
        record['awaiting_review'] = sum((c.get('scheduled_review') or {}).get('status') == 'awaiting-review' for c in source_candidates)
        record['review_approved'] = sum((c.get('scheduled_review') or {}).get('status') == 'approved' for c in source_candidates)
        record['quality_pass_unpublished'] = sum(c['source_id'] == source_id for c in survivors)
        record['probe_depth'] = ('light' if source_id in session.light_probes else 'normal') if record.get('status') != 'not-scheduled' else 'deferred'
        record['selected'] = sum(c['source_id'] == source_id for c in selected_items + topic_selected)
        record['approved_reserve'] = sum(c['source_id'] == source_id for c in overflow)
    evidence_audit = loss_summary(discovered, editorial_rejections)
    supply = {
        'schema_version': 1, 'date': report_date,
        'body_readable': sum(1 for c in discovered if (c['meta'].get('article_evidence') or {}).get('status') == 'extracted' and (c['meta'].get('article_evidence') or {}).get('truncated') is False),
        'review_approved': sum(1 for c in discovered if (c.get('scheduled_review') or {}).get('status') == 'approved' or reviewed_reader_copy(c['meta'])),
        'awaiting_review': sum(1 for c, _ in editorial_rejections if (c.get('scheduled_review') or {}).get('status') == 'awaiting-review'),
        'quality_pass_unpublished': len(survivors), 'selected': len(selected_items),
        'topic_selected': len(topic_selected),
        'published': None, 'approved_reserve': len(overflow),
        'note': 'Registry dedupe precedes prose QA; review_approved counts recorded approvals, quality_pass_unpublished counts final unique survivors; selected is not published.'
    }
    window = review_window(report_date, editorial_rejections, runtime, enabled=os.environ.get('COLLECTOR_REVIEW_WINDOW') == 'true')
    evidence_audit['review_window'] = window
    evidence_audit['content_supply'] = supply
    print("COLLECTOR ARTICLE EVIDENCE AUDIT: " + json.dumps(evidence_audit, ensure_ascii=False), flush=True)
    # Evidence packets are temporary review artifacts, never public reader copy.
    # Explicit field allowlists exclude HTML, credentials and owner preferences.
    audit_path = os.environ.get('COLLECTOR_REVIEW_PACKET')
    if audit_path:
        error_map = {c['candidate_id']: errors for c, errors in editorial_rejections}
        write_json(Path(audit_path), {
            'schema_version': 1, 'date': report_date, 'summary': evidence_audit,
            'source_run_id': int(os.environ['GITHUB_RUN_ID']) if os.environ.get('GITHUB_RUN_ID') else None,
            'source_head_sha': os.environ.get('GITHUB_SHA'),
            'sources': {sid: {key: record.get(key) for key in (
                'status', 'candidates_found', 'published_links_skipped', 'reason',
                'index_pages_checked', 'feed_urls_checked', 'refill_links_checked',
                'probe_depth', 'article_budget', 'article_pages_checked', 'evidence_extracted', 'body_readable_before_topic', 'topic_rejected', 'awaiting_review', 'review_approved',
                'quality_pass_unpublished', 'selected', 'approved_reserve',
                'discovered_links', 'deferred_links', 'pagination_remaining', 'url_observations',
                'endpoint_results', 'coverage_scope', 'observation_overflow',
            )} for sid, record in probe_records.items()},
            'articles': [review_record(c, error_map.get(c['candidate_id'], [])) for c in discovered],
        })
    print("COLLECTOR DISCOVERY AUDIT: " + json.dumps({
        "date": report_date,
        "readable_survivors": len(survivors),
        "selected": len(selected_items),
        "selected_sources": [candidate["source_url"] for candidate in selected_items],
        "backlog": len(overflow),
        "editorial_rejected": sum(errors != ['awaiting-editorial-review'] for _, errors in editorial_rejections),
        "awaiting_review": sum(errors == ['awaiting-editorial-review'] for _, errors in editorial_rejections),
        "refill_goal": refill_goal,
        "candidate_target": candidate_target,
        "reserve_recheck_unavailable": len(retry_reserve),
        "sources": {source_id: {key: record.get(key) for key in ("status", "candidates_found", "published_links_skipped", "reason")} for source_id, record in probe_records.items()},
        "rejection_examples": [{"id": candidate["candidate_id"], "source_url": candidate["source_url"], "source_title": candidate["meta"].get("title"), "errors": errors} for candidate, errors in editorial_rejections[:20]],
    }, ensure_ascii=False), flush=True)

    if window['defer']:
        raise SystemExit('COLLECTOR AWAITING_REVIEW: fresh evidence saved; release cutoff ' + window['release_after_local'] + ' Asia/Taipei; no canonical/session written')
    if len(selected_items) < fallback:
        raise SystemExit(
            f"COLLECTOR FAILED: verified unpublished survivors={len(selected_items)} "
            f"below configured fallback floor={fallback}; no Collector artifacts written"
        )

    homepage = intel["homepage"]
    canonical_items = []
    for rank, candidate in enumerate(selected_items + topic_selected, 1):
        reader = candidate["reader_copy"]
        reader_title = reader["title"]
        if not re.search(r"[\u3400-\u9fff]", reader_title):
            reader_title = clean(f"製作情報：{reader_title}", 180)
        if not re.search(r"[\u3400-\u9fff]", reader_title):
            raise SystemExit(
                f"COLLECTOR FAILED: canonical title lacks zh-Hant framing for {candidate['candidate_id']}"
            )
        canonical_items.append({
            "id": candidate["candidate_id"],
            "topic_ids": candidate.get("topic_ids", [PRIMARY]),
            **({"navigation_category_ids": candidate.get('tracking_routes', collection_category_ids(candidate["meta"], {"id": candidate["source_id"]}, settings, report_date))} if settings and settings.get("navigation") else {}),
            "title": reader_title,
            "summary": reader["summary"],
            "quick_impact": stars(candidate["base_ranking_score"]),
            "source_url": candidate["source_url"],
            "category": candidate["category"],
            "subcategory": candidate["subcategory"],
            "ranking_score": candidate["ranking_score"],
            "base_ranking_score": candidate["base_ranking_score"],
            "source_published_at": candidate["meta"].get("published"),
            "analysis_level": reader.get("analysis_level", "BRIEF"),
            **({"content_kind": reader["content_kind"]} if reader.get("content_kind") else {}),
            "brief_reason": candidate["brief_reason"],
            "full_analysis": reader["full_analysis"],
            "rank_global": rank,
            "homepage_tier": (
                "top5" if rank <= int(homepage["top5"])
                else "next10"
                if rank <= int(homepage["top5"]) + int(homepage["next10"])
                else "category_only"
            ),
        })

    topic_items = canonical_items[len(selected_items):]
    canonical_items = canonical_items[:len(selected_items)]
    if append_base:
        from edition_append import preserve_copy
        preserve_copy(canonical_items + topic_items, append_base)
    for item in topic_items:
        item['homepage_tier'] = 'category_only'
    from normalize_registry_identity import assign_homepage_tiers, load_depth_config
    assign_homepage_tiers(canonical_items, int(homepage['top5']), int(homepage['next10']),
                          load_depth_config().get('top5_policy') or {})
    attempted_source_ids = list(dict.fromkeys(selected + refill_selected))
    targeted_refill_stage_complete = bool(attempted_source_ids) and all(
        isinstance(probe_records.get(source_id), dict)
        and "refill_links_checked" in probe_records[source_id]
        for source_id in attempted_source_ids
    )
    fill_ladder_exhausted = bool(
        targeted_refill_stage_complete and registered_refill_exhausted
    )
    backlog_remaining_eligible = sum(
        1 for candidate in overflow if candidate.get("from_backlog")
    )

    coverage = {
        "fill_ladder_exhausted": fill_ladder_exhausted,
        "backlog_checked": True,
        "backlog_remaining_eligible": backlog_remaining_eligible,
        **({"reserve_allocation": {"target": TARGET, "primary_verified": primary_count,
                                   "recent_news": recent_news}} if ceiling < min(primary_count, maximum) else {}),
        "targeted_refill_performed": targeted_refill_stage_complete,
        "quality_first_confirmed": True,
        "windows": {
            w: {
                "status": str(
                    (hybrid.get("coverage_audit") or {}).get(
                        "exhaustion_status", "exhausted"
                    )
                ),
                "candidates_found": int(window_counts.get(w, 0)),
            }
            for w in intel["collection"]["discovery_windows"]
        },
        "category_candidates": {
            cid: {"candidates_considered": int(category_counts.get(cid, 0))}
            for cid in [x["id"] for x in intel["categories"]]
        },
        "registered_source_probe": {
            "performed": True,
            "initial_selected": selected,
            "refill_selected": refill_selected,
            "refill_batches": refill_batches,
            "pre_refill_survivors": pre_refill_survivors,
            "post_refill_survivors": post_refill_survivors,
            "sources": probe_records,
        },
        "notes": (
            f"{report_date} autonomous GitHub Collector loaded the Published Registry snapshot before discovery, "
            "supplemented it from verified-DONE history when needed, checked rolling backlog, executed the current-main "
            "deterministic registered-source probe plan, crawled configured source indexes plus bounded same-source refill, "
            "then used the current-main deficit-aware deterministic registered-source refill only when the verified survivor "
            "count remained below the normal floor, and applied exact source/stable identity dedupe before ranking. "
            f"Registered refill: pre={pre_refill_survivors} post={post_refill_survivors} "
            f"batches={refill_batches} selected={json.dumps(refill_selected, ensure_ascii=False)}. "
            f"Registry audit: {json.dumps(registry_audit, ensure_ascii=False, sort_keys=True)}. "
            f"Backlog entries rechecked={backlog_checked}. No source registration/domain supplied ranking bonus, quota or admission bypass."
        ),
    }


    metadata = {
        **({"collection_settings": settings} if settings else {}),
        "content_supply": supply,
        "total_items": len(canonical_items),
        "collection_mode": "production-intelligence-preference-v1-hybrid",
        "collection_contract_effective_date": intel["collection_contract_effective_date"],
        "preference_contract_effective_date": intel["preference_contract_effective_date"],
        "admission_policy_effective_date": intel["admission_policy_effective_date"],
        "collector_runtime": TRACKING_SOURCE,
        "policy_recollect": replace_done,
        **({'append_edition': append_manifest} if append_manifest else {}),
        "discovery_windows": list(intel["collection"]["discovery_windows"]),
        "analysis_level_counts": {
            "FULL": sum(i["analysis_level"] == "FULL" for i in canonical_items),
            "BRIEF": sum(i["analysis_level"] == "BRIEF" for i in canonical_items),
            "REJECT": 0,
        },
        "analysis_level_policy": (
            "evidence-depth-tiered; FULL=3-5 source-supported blocks; "
            "BRIEF=3 readable source-grounded angles with explicit limits; REJECT=not-publishable"
        ),
        "full_analysis_depth_contract": "v6-tiered-evidence-three-angle-reading",
        "full_analysis_style_reference": depth.get(
            "brief_reading_style_reference", "2026-09-12"
        ),
        "full_analysis_heading_language": "zh-Hant",
        "editorial": {
            "contract": str((load_json(EDITORIAL_CONFIG_PATH) if EDITORIAL_CONFIG_PATH.exists() else {}).get("contract") or "source-grounded-editorial-v1"),
            "style_reference": str((load_json(EDITORIAL_CONFIG_PATH) if EDITORIAL_CONFIG_PATH.exists() else {}).get("style_reference") or "2026-09-25"),
            "selection_changed": None,
            "factual_fallback_allowed": True,
            "repair_mode": "automatic-source-factual-fallback",
        },
        "discovery_coverage": coverage,
        "personalization": personal,
    }
    daily = {
        "date": report_date,
        "schema_version": int(intel["schema_version"]),
        "metadata": metadata,
        "items": canonical_items,
        "topic_items": topic_items,
        "visual_evidence": {},
    }
    session_data = {
        "schema_version": 1,
        "date": report_date,
        "discovery_coverage": coverage,
        "candidate_decisions": decisions,
        "personalization": personal,
    }
    ledger = {
        "schema_version": 1,
        "date": report_date,
        "items": decisions,
    }

    max_backlog = int((hybrid.get("rolling_backlog") or {}).get("max_items", 240))
    if append_base:
        from edition_append import append_errors
        errors = append_errors(daily, append_base)
        if errors:
            raise SystemExit('; '.join(errors))
    backlog_items = reserve_output(overflow, retry_reserve, prior_reserve, report_date, max_backlog, held=held_reserve_urls)
    backlog_out = {
        "schema_version": 1,
        "updated_for": report_date,
        "policy": "verified-unpublished-quality-pass-only",
        "items": backlog_items,
    }

    write_json(ROOT / "data" / "daily" / f"{report_date}.json", daily)
    write_json(
        ROOT / "data" / "candidates" / "collection-session" / f"{report_date}.json",
        session_data,
    )
    write_json(
        ROOT / "data" / "candidates" / "decision-ledger" / f"{report_date}.json",
        ledger,
    )
    write_json(BACKLOG_PATH, backlog_out)

    print(
        f"COLLECTOR PERSISTENCE READY: date={report_date} "
        f"selected={len(canonical_items)} survivors={len(survivors)} "
        f"decisions={len(decisions)} backlog={len(backlog_items)} "
        f"probe_selected={selected}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

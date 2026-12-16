"""Actions for the local-first private-equity domain radar."""
from __future__ import annotations

import base64
import csv
import html.parser
import io
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
INPUT_DIR = ROOT / "input"
OUTPUT_DIR = ROOT / "output"
TRADES = {
    "law firms": ("law firm", "lawfirms", "lawyer", "lawyers", "attorney", "attorneys"),
    "physical therapy": ("physical therapy", "physicaltherapy", "physiotherapy"),
    "veterinary": ("veterinary", "veterinarian", "animal hospital", "animalhospital", "vet clinic", "vetclinic", "vet"),
    "med spas": ("med spa", "medspa", "medical spa", "medicalspa"),
    "dental": ("dental", "dentist", "orthodont"),
    "real estate": ("real estate", "realestate", "realtor", "realty"),
    "remodeling": ("remodeling", "remodelling", "renovation", "home improvement"),
    "chiropractic": ("chiropractic", "chiropractor"),
    "fitness": ("fitness", "gym", "fitness studio", "fitnessstudio"),
    "moving": ("moving company", "movingcompany", "movers"),
    "tree services": ("tree service", "treeservice", "tree care", "treecare", "arborist"),
    "auto repair": ("auto repair", "autorepair", "car repair", "carrepair", "auto mechanic", "automechanic"),
    "fencing": ("fencing", "fence contractor", "fencecontractor"),
    "garage doors": ("garage door", "garage doors", "garagedoor"),
    "pool services": ("pool service", "poolservice", "pool repair", "poolrepair", "pool"),
    "pest control": ("pest control", "pestcontrol", "exterminator", "pest management"),
    "insurance": ("insurance", "insurance agent", "insuranceagency", "insurance broker"),
    "roofing": ("roofing", "roofer", "roofers"),
    "flooring": ("flooring", "floor contractor", "floorcontractor"),
    "concrete and paving": ("concrete", "paving", "asphalt"),
    "plumbing": ("plumbing", "plumber", "plumbers"),
    "painting": ("painting", "painter", "painters"),
    "accounting": ("accounting", "accountant", "accountants", "bookkeeping"),
    "landscaping": ("landscaping", "landscape", "lawn care", "lawncare"),
    "cleaning and janitorial": ("cleaning", "janitorial", "commercial clean"),
    "hvac": ("hvac", "heating", "air conditioning", "airconditioning", "furnace", "cooling"),
    "insulation": ("insulation", "insulation contractor"),
    "junk removal": ("junk removal", "junkremoval", "waste removal", "wasteremoval"),
    "electrical": ("electrician", "electrical", "electric"),
}
WEBSITE_COVERAGE_PCT = {
    "law firms": 95.6,
    "physical therapy": 95.3,
    "veterinary": 94.7,
    "med spas": 94.6,
    "dental": 91.8,
    "real estate": 92.9,
    "remodeling": 91.1,
    "chiropractic": 90.9,
    "fitness": 90.0,
    "moving": 88.7,
    "tree services": 67.3,
    "auto repair": 66.3,
    "fencing": 88.4,
    "garage doors": 87.2,
    "pool services": 86.2,
    "pest control": 85.6,
    "insurance": 85.8,
    "roofing": 83.5,
    "flooring": 82.0,
    "concrete and paving": 81.4,
    "plumbing": 78.8,
    "painting": 77.4,
    "accounting": 77.2,
    "landscaping": 76.9,
    "cleaning and janitorial": 76.9,
    "hvac": 75.3,
    "insulation": 75.2,
    "junk removal": 74.2,
    "electrical": 73.5,
}
WEBSITE_COVERAGE_ASOF = "2026-12-16"
ROLLUP_TERMS = ("group", "partners", "holdings", "alliance", "brands", "collective", "platform", "network")
COMPANY_SUFFIXES = ROLLUP_TERMS + ("service", "services", "company", "companies", "contractor", "contractors", "pros", "experts", "solutions")
HEADERS = {"Accept": "application/rdap+json, application/json"}
GOOGLE_NEWS_RSS = "https://news.google.com/rss/search"
RDAP_COM_ENDPOINT = "https://rdap.verisign.com/com/v1/domain/"
NEWS_TERMS = ("acquisition", "acquires", "acquired", "acquiring", "merger", "merges", "buys", "bought", "purchase", "purchased", "invests", "invested", "investment", "recapitalization", "private equity")
WHOISDS_PAGE = "https://www.whoisds.com/newly-registered-domains"


class _DownloadLinkParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            href = dict(attrs).get("href", "")
            if href and "/whois-database/newly-registered-domains/" in href and href.endswith("/nrd"):
                self.links.append(href)


def fetch_domains(payload: dict[str, Any], dry_run: bool = False) -> tuple[dict[str, Any], str]:
    if dry_run:
        cached = sorted(INPUT_DIR.glob("whoisds-????-??-??.zip"), reverse=True)
        if cached:
            match = re.fullmatch(r"whoisds-(\d{4}-\d{2}-\d{2})\.zip", cached[0].name)
            source_date = match.group(1) if match else date.today().isoformat()
            return {"source_file": str(cached[0]), "source_date": source_date, "source_url": "", "download_bytes": 0}, f"[DRY RUN] Would use cached WhoisDS domains-only list for {source_date}"
        source_date = payload.get("source_date") or date.today().isoformat()
        target = INPUT_DIR / f"whoisds-{source_date}.zip"
        return {"source_file": str(target), "source_date": source_date, "source_url": "", "download_bytes": 0}, f"[DRY RUN] Would fetch public WhoisDS domains-only list for {source_date}"
    request = urllib.request.Request(WHOISDS_PAGE, headers={"User-Agent": "PrivateEquityRadar/0.1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        page = response.read().decode("utf-8", errors="replace")
    parser = _DownloadLinkParser()
    parser.feed(page)
    if not parser.links:
        raise RuntimeError("WhoisDS page exposed no public daily domains-only download links")
    download_url = urllib.parse.urljoin(WHOISDS_PAGE, parser.links[0])
    encoded_name = parser.links[0].rstrip("/").split("/")[-2]
    try:
        filename = base64.b64decode(encoded_name + "=" * (-len(encoded_name) % 4)).decode("ascii")
        source_date_match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\.zip", filename)
        if not source_date_match:
            raise ValueError("unexpected daily filename")
        source_date = source_date_match.group(1)
    except (ValueError, UnicodeDecodeError, AttributeError) as exc:
        raise RuntimeError(f"Could not identify the date in WhoisDS download link: {encoded_name}") from exc
    target = INPUT_DIR / f"whoisds-{source_date}.zip"
    if not dry_run:
        with urllib.request.urlopen(urllib.request.Request(download_url, headers={"User-Agent": "PrivateEquityRadar/0.1"}), timeout=60) as response:
            archive_bytes = response.read()
        if not zipfile.is_zipfile(io.BytesIO(archive_bytes)):
            raise RuntimeError("WhoisDS download did not return a valid ZIP; refusing to save it")
        INPUT_DIR.mkdir(parents=True, exist_ok=True)
        target.write_bytes(archive_bytes)
        return {"source_file": str(target), "source_date": source_date, "source_url": download_url, "download_bytes": len(archive_bytes)}, f"Downloaded public WhoisDS domains-only list for {source_date} ({len(archive_bytes)} bytes)"
    return {"source_file": str(target), "source_date": source_date, "source_url": download_url, "download_bytes": 0}, f"[DRY RUN] Would download public WhoisDS domains-only list for {source_date}"


def _load_domains(path: Path) -> list[str]:
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            names = [n for n in archive.namelist() if not n.endswith("/")]
            if not names:
                return []
            text = archive.read(names[0]).decode("utf-8", errors="replace")
    else:
        text = path.read_text(encoding="utf-8", errors="replace")
    result = []
    for line in text.splitlines():
        candidate = line.strip().lower().split()[0] if line.strip() else ""
        candidate = candidate.strip(".,;\"'<>[]()")
        candidate = candidate.removeprefix("www.")
        if re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.com", candidate):
            result.append(candidate)
    return sorted(set(result))


def _normalized(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _trade_alias_matches(label: str, compact_label: str, alias: str) -> bool:
    pattern = r"[- ]*".join(re.escape(part) for part in alias.split())
    if re.search(rf"(?<![a-z0-9]){pattern}(?![a-z0-9])", label.lower()):
        return True
    needle = _normalized(alias)
    if not needle:
        return False
    offset = compact_label.find(needle)
    while offset >= 0:
        end = offset + len(needle)
        left = compact_label[:offset]
        right = compact_label[end:]
        if (not left and not right) or (left and not right) or (left and left[-1].isdigit()) or (right and right[0].isdigit()):
            return True
        if any(right.startswith(_normalized(suffix)) for suffix in COMPANY_SUFFIXES):
            return True
        if any(left.endswith(_normalized(prefix)) for prefix in COMPANY_SUFFIXES):
            return True
        offset = compact_label.find(needle, offset + 1)
    return False


def _rollup_term_matches(label: str, compact_label: str, term: str) -> bool:
    if re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", label.lower()):
        return True
    normalized_term = _normalized(term)
    return compact_label.startswith(normalized_term) or compact_label.endswith(normalized_term)


def _candidate_search_name(label: str, trade_matches: list[str], rollup_terms: list[str]) -> str:
    search_name = label.lower().replace("-", " ")
    replacements: list[tuple[str, str]] = []
    compact = _normalized(label)
    for trade in trade_matches:
        matched_aliases = [alias for alias in TRADES[trade] if _trade_alias_matches(label, compact, alias)]
        if matched_aliases:
            alias = max(matched_aliases, key=lambda value: len(_normalized(value)))
            replacements.append((alias, alias))
    for term in rollup_terms:
        replacements.append((term, term))
    for alias, display in sorted(replacements, key=lambda pair: len(_normalized(pair[0])), reverse=True):
        pattern = r"[- ]*".join(re.escape(part) for part in alias.split())
        search_name = re.sub(pattern, f" {display} ", search_name, count=1, flags=re.IGNORECASE)
    return " ".join(search_name.split())


def _prioritize_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def candidate_key(candidate: dict[str, Any]) -> tuple[Any, ...]:
        return (-len(candidate.get("trade_matches", [])), len(candidate["domain"]), -candidate.get("trade_website_coverage_pct", 0), candidate["domain"])

    explicit = sorted((candidate for candidate in candidates if candidate.get("rollup_terms")), key=candidate_key)
    buckets: dict[str, list[dict[str, Any]]] = {}
    for candidate in candidates:
        if not candidate.get("rollup_terms"):
            buckets.setdefault(candidate["trade"], []).append(candidate)
    for bucket in buckets.values():
        bucket.sort(key=candidate_key)
    trade_order = sorted(buckets, key=lambda trade: (-WEBSITE_COVERAGE_PCT.get(trade, 0), trade))
    diversified = []
    while any(buckets[trade] for trade in trade_order):
        for trade in trade_order:
            if buckets[trade]:
                diversified.append(buckets[trade].pop(0))
    return explicit + diversified


def ingest_domains(payload: dict[str, Any], dry_run: bool = False) -> tuple[dict[str, Any], str]:
    fetched = payload.get("outputs", {}).get("fetch_domains", {})
    source = Path(payload.get("source_file") or fetched.get("source_file") or INPUT_DIR / "domains.txt").expanduser()
    if not source.is_absolute():
        source = ROOT / source
    domains = _load_domains(source) if source.exists() else []
    candidates = []
    for domain in domains:
        label = domain[:-4]
        compact = _normalized(label)
        matched_trades = [trade for trade, aliases in TRADES.items() if any(_trade_alias_matches(label, compact, alias) for alias in aliases)]
        matched_trades.sort(key=lambda trade: (-WEBSITE_COVERAGE_PCT.get(trade, 0), trade))
        matched_terms = [term for term in ROLLUP_TERMS if _rollup_term_matches(label, compact, term)]
        if matched_trades:
            priority_trade = matched_trades[0]
            candidates.append({"domain": domain, "trade": priority_trade, "trade_matches": matched_trades, "trade_website_coverage_pct": WEBSITE_COVERAGE_PCT[priority_trade], "website_coverage_asof": WEBSITE_COVERAGE_ASOF, "rollup_terms": matched_terms, "has_rollup_term": bool(matched_terms), "search_name": _candidate_search_name(label, matched_trades, matched_terms)})
    candidates = _prioritize_candidates(candidates)
    source_date = payload.get("source_date") or fetched.get("source_date") or date.today().isoformat()
    return {"candidates": candidates, "source_file": str(source), "source_date": source_date}, f"Parsed {len(domains)} .com domains; retained {len(candidates)} trade-keyword candidates ({sum(bool(c['rollup_terms']) for c in candidates)} also use roll-up terms)"


def _fetch_news_rss(request: urllib.request.Request) -> tuple[ET.Element | None, str]:
    transient_codes = {429, 500, 502, 503, 504}
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=12) as response:
                return ET.fromstring(response.read()), "ok"
        except urllib.error.HTTPError as exc:
            if exc.code not in transient_codes or attempt == 1:
                status_code = exc.code
                exc.close()
                return None, f"http_{status_code}"
            retry_after = (exc.headers or {}).get("Retry-After", "")
            exc.close()
            try:
                delay = min(30.0, max(1.0, float(retry_after))) if retry_after else 3.0 * (2**attempt)
            except ValueError:
                delay = 3.0 * (2**attempt)
            time.sleep(delay)
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt == 1:
                return None, "unavailable"
            time.sleep(1.5 * (attempt + 1))
        except ET.ParseError:
            return None, "invalid_response"
    return None, "unavailable"


def search_public_news(payload: dict[str, Any], dry_run: bool = False) -> tuple[dict[str, Any], str]:
    candidates = payload.get("outputs", {}).get("ingest_domains", {}).get("candidates", [])
    limit = int(payload.get("max_candidates", 25))
    search_days = int(payload.get("news_lookback_days", 90))
    cutoff = date.fromordinal(date.today().toordinal() - search_days).isoformat()
    news_by_domain: dict[str, dict[str, Any]] = {}
    if dry_run:
        for candidate in candidates[:limit]:
            news_by_domain[candidate["domain"]] = {"news_status": "dry_run", "news_hits": [], "matched_news_count": 0}
        return {"news_by_domain": news_by_domain, "candidate_count": len(news_by_domain), "truncated": len(candidates) > limit, "lookback_days": search_days}, f"[DRY RUN] Would search public Google News RSS for {len(news_by_domain)} candidates"
    for index, candidate in enumerate(candidates[:limit]):
        search_name = candidate.get("search_name", candidate["domain"][:-4].replace("-", " "))
        query = f'"{search_name}" (acquisition OR acquires OR acquired OR merger OR buys OR bought OR purchase OR investment OR "private equity" OR recapitalization) after:{cutoff}'
        params = urllib.parse.urlencode({"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"})
        request = urllib.request.Request(f"{GOOGLE_NEWS_RSS}?{params}", headers={"User-Agent": "PrivateEquityRadar/0.1", "Accept": "application/rss+xml, application/xml"})
        root, fetch_status = _fetch_news_rss(request)
        if root is None:
            news_by_domain[candidate["domain"]] = {"news_status": fetch_status, "news_hits": [], "matched_news_count": 0}
        else:
            hits = []
            for item in root.findall(".//item")[:10]:
                title = item.findtext("title", default="").strip()
                source_node = item.find("source")
                source = source_node.text.strip() if source_node is not None and source_node.text else ""
                source_domain = urllib.parse.urlparse(source_node.get("url", "")).netloc.lower() if source_node is not None else ""
                published = item.findtext("pubDate", default="").strip()
                link = item.findtext("link", default="").strip()
                normalized_title = _normalized(title)
                trade_words = {_normalized(word) for alias in TRADES.get(candidate.get("trade", ""), ()) for word in alias.split()}
                generic_words = trade_words | {_normalized(term) for term in ROLLUP_TERMS} | {"service", "services", "company", "companies", "contractor", "contractors", "home"}
                distinctive = [word for word in re.findall(r"[a-z0-9]+", search_name.lower()) if len(word) >= 4 and _normalized(word) not in generic_words]
                name_match = bool(distinctive) and all(_normalized(word) in normalized_title for word in distinctive)
                has_event_term = any(_normalized(term) in normalized_title for term in NEWS_TERMS)
                hits.append({"title": title, "publisher": source, "publisher_domain": source_domain, "published": published, "url": link, "candidate_name_match": name_match, "acquisition_language": has_event_term})
            news_by_domain[candidate["domain"]] = {"news_status": "ok" if hits else "no_hits", "news_hits": hits, "matched_news_count": sum(h["candidate_name_match"] and h["acquisition_language"] for h in hits)}
        if index < min(len(candidates[:limit]) - 1, 24):
            time.sleep(1.5)
    return {"news_by_domain": news_by_domain, "candidate_count": len(news_by_domain), "truncated": len(candidates) > limit, "lookback_days": search_days}, f"Searched public Google News RSS for {len(news_by_domain)} candidates over {search_days} days (discovery only; source verification remains manual)"


def _get_json(url: str, timeout: int = 12) -> tuple[int, Any]:
    headers = {"User-Agent": os.environ.get("PE_RADAR_USER_AGENT", "PrivateEquityRadar/0.1"), **HEADERS}
    request = urllib.request.Request(url, headers=headers)
    transient_codes = {429, 500, 502, 503, 504}
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, json.loads(response.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            if exc.code not in transient_codes or attempt == 1:
                status = exc.code
                exc.close()
                return status, {}
            retry_after = (exc.headers or {}).get("Retry-After", "")
            exc.close()
            try:
                delay = min(15.0, max(1.0, float(retry_after))) if retry_after else 2.0
            except ValueError:
                delay = 2.0
            time.sleep(delay)
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt == 1:
                return 0, {}
            time.sleep(0.5)
        except ValueError:
            return 0, {}
    return 0, {}


def _rdap(domain: str) -> dict[str, Any]:
    url = RDAP_COM_ENDPOINT + urllib.parse.quote(domain, safe=".")
    status, data = _get_json(url)
    registrar = ""
    for entity in data.get("entities", []) if isinstance(data, dict) else []:
        if "registrar" in entity.get("roles", []):
            for item in entity.get("vcardArray", [None, []])[1]:
                if len(item) > 3 and item[0] == "fn":
                    registrar = str(item[3])
    created = next((e.get("eventDate") for e in data.get("events", []) if e.get("eventAction") == "registration"), "") if isinstance(data, dict) else ""
    return {"rdap_status": status, "registered_date": created, "registrar": registrar}


def _site(domain: str) -> str:
    headers = {
        "User-Agent": os.environ.get("PE_RADAR_USER_AGENT", "PrivateEquityRadar/0.1"),
        "Range": "bytes=0-32767",
    }
    placeholder_markers = ("coming soon", "under construction", "domain for sale", "buy this domain", "this domain is parked")
    for scheme in ("https", "http"):
        request = urllib.request.Request(f"{scheme}://{domain}", headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=7) as response:
                page = response.read(32768).decode("utf-8", errors="replace").lower()
                if any(marker in page for marker in placeholder_markers):
                    return f"placeholder:{response.status}"
                return f"live:{response.status}"
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            return f"http_error:{status}" if status < 500 else "error"
        except (urllib.error.URLError, TimeoutError, OSError):
            continue
    return "unreachable"


def enrich_candidates(payload: dict[str, Any], dry_run: bool = False) -> tuple[dict[str, Any], str]:
    candidates = payload.get("outputs", {}).get("ingest_domains", {}).get("candidates", [])
    limit = int(payload.get("max_candidates", 25))
    if dry_run:
        enriched = [{**candidate, "rdap_status": 0, "registered_date": "", "registrar": "", "site_status": "dry_run"} for candidate in candidates[:limit]]
        return {"enriched": enriched, "candidate_count": len(enriched), "truncated": len(candidates) > limit}, f"[DRY RUN] Would enrich {len(enriched)} candidates via RDAP and website checks (cap {limit})"
    enriched = []
    for index, candidate in enumerate(candidates[:limit]):
        record = dict(candidate)
        record.update(_rdap(record["domain"]))
        record["site_status"] = _site(record["domain"])
        enriched.append(record)
        if index < min(len(candidates[:limit]) - 1, 24):
            time.sleep(0.5)
    return {"enriched": enriched, "candidate_count": len(enriched), "truncated": len(candidates) > limit}, f"Enriched {len(enriched)} candidates (cap {limit})"


def score_candidates(payload: dict[str, Any], dry_run: bool = False) -> tuple[dict[str, Any], str]:
    enriched = payload.get("outputs", {}).get("enrich_candidates", {}).get("enriched", [])
    news_by_domain = payload.get("outputs", {}).get("search_public_news", {}).get("news_by_domain", {})
    source_date = payload.get("outputs", {}).get("ingest_domains", {}).get("source_date", "")
    try:
        run_date = date.fromisoformat(str(source_date)[:10])
    except ValueError:
        run_date = None
    scored = []
    for item in enriched:
        item = dict(item)
        news = news_by_domain.get(item["domain"], {"news_status": "not_searched", "news_hits": [], "matched_news_count": 0})
        item.update(news)
        matched_hits = [hit for hit in item.get("news_hits", []) if hit.get("candidate_name_match") and hit.get("acquisition_language")]
        score = 1
        reasons = ["1 point: domain matches a tracked local-service trade"]
        rollup_terms = item.get("rollup_terms", [])
        if rollup_terms:
            score += 1
            reasons.append("+1: domain includes an explicit consolidation term")
            if len(rollup_terms) >= 2:
                score += 1
                reasons.append("+1: domain includes multiple consolidation terms")
        registered = None
        try:
            if item.get("registered_date"):
                registered = date.fromisoformat(str(item["registered_date"])[:10])
        except ValueError:
            registered = None
        age_days = (run_date - registered).days if run_date and registered else None
        item["rdap_age_days"] = age_days
        if age_days is not None and 0 <= age_days <= 30:
            score += 1
            reasons.append("+1: RDAP date confirms registration within 30 days of the feed date")
        if item.get("site_status", "").startswith("live:"):
            score += 1
            reasons.append("+1: candidate website responds")
        if matched_hits:
            score += 2
            reasons.append(f"+2: {len(matched_hits)} public-news result(s) match the candidate name and acquisition language; verify the original source")
            publisher_count = len({hit.get("publisher_domain") for hit in matched_hits if hit.get("publisher_domain")})
            if publisher_count >= 2:
                score += 1
                reasons.append(f"+1: coverage appears from {publisher_count} distinct publishers")
            if len(matched_hits) >= 3:
                score += 1
                reasons.append("+1: three or more matching acquisition-related results")
        if len(item.get("trade_matches", [])) > 1:
            score += 1
            reasons.append("+1: name matches multiple tracked trade categories")
        item["score"] = min(score, 10)
        item["signal_level"] = "strong" if score >= 7 else "moderate" if score >= 4 else "weak"
        item["score_reasons"] = reasons
        scored.append(item)
    scored.sort(key=lambda x: (-x["score"], -x.get("trade_website_coverage_pct", 0), x["domain"]))
    return {"scored": scored, "row_count": len(scored)}, f"Rated {len(scored)} candidates on a transparent 1–10 heuristic; news links are leads, not verified deal evidence"


def write_report(payload: dict[str, Any], dry_run: bool = False) -> tuple[dict[str, Any], str]:
    scored = payload.get("outputs", {}).get("score_candidates", {}).get("scored", [])
    review = payload.get("outputs", {}).get("review_report", {})
    day = payload.get("outputs", {}).get("ingest_domains", {}).get("source_date", date.today().isoformat())
    csv_path = OUTPUT_DIR / f"radar-{day}.csv"
    json_path = OUTPUT_DIR / f"radar-{day}.json"
    history_path = OUTPUT_DIR / "radar-history.csv"
    fields = ["source_date", "domain", "trade", "trade_website_coverage_pct", "website_coverage_asof", "registered_date", "rdap_age_days", "registrar", "site_status", "news_status", "news_matched_titles", "news_matched_urls", "score", "signal_level", "score_reasons"]
    if not dry_run:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        with csv_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields[1:], extrasaction="ignore")
            writer.writeheader()
            for item in scored:
                row = dict(item)
                matched_hits = [hit for hit in row.get("news_hits", []) if hit.get("candidate_name_match") and hit.get("acquisition_language")]
                row["news_matched_titles"] = " | ".join(hit.get("title", "") for hit in matched_hits)
                row["news_matched_urls"] = " | ".join(hit.get("url", "") for hit in matched_hits)
                row["score_reasons"] = "; ".join(row.get("score_reasons", []))
                writer.writerow(row)
        json_path.write_text(json.dumps({"source_date": day, "review": review, "rows": scored}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        history: dict[tuple[str, str], dict[str, str]] = {}
        if history_path.exists():
            with history_path.open(newline="", encoding="utf-8") as handle:
                for row in csv.DictReader(handle):
                    history[(row.get("source_date", ""), row.get("domain", ""))] = row
        for item in scored:
            row = dict(item)
            row["source_date"] = day
            row["score_reasons"] = "; ".join(row.get("score_reasons", []))
            history[(day, row["domain"])] = {key: str(row.get(key, "")) for key in fields}
        with history_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(history[key] for key in sorted(history))
    verb = "Would write" if dry_run else "Wrote"
    return {"report_csv": str(csv_path), "report_json": str(json_path), "history_csv": str(history_path), "row_count": len(scored)}, f"{verb} {len(scored)} rows to {csv_path}, {json_path}, and cumulative {history_path}"

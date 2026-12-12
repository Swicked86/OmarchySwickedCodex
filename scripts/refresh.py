"""Verify public sources and atomically publish validated structured pricing."""
import argparse
import hashlib
import html
import re
import sys
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from common import ROOT, atomic, estimate, journal, load, lock, now, save
from validate import catalog
from integration import block

ALLOWED_HOSTS = {"learn.chatgpt.com", "openai.com", "developers.openai.com", "help.openai.com", "github.com"}


def trusted(url):
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.netloc in ALLOWED_HOSTS


class PublicRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not trusted(newurl):
            raise ValueError("redirect outside the public documentation allowlist")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def price_ranges(body):
    _, heading, after = body.partition("## Included usage\n")
    section, ending, _ = after.partition("## Speed multipliers")
    if not heading or not ending or not re.search(r"<th[^>]*>\s*Plus\s*</th>", section):
        raise ValueError("Plus pricing table layout changed")
    rows = {}
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", section, re.S):
        cells = [html.unescape(re.sub(r"<[^>]+>", "", cell)).strip()
                 for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)]
        if len(cells) == 3 and cells[0].startswith("GPT-"):
            bounds = re.fullmatch(r"([\d,]+)\s*[-–]\s*([\d,]+)", cells[1])
            if not bounds or cells[0] in rows:
                raise ValueError("ambiguous Plus estimate")
            rows[cells[0]] = [int(v.replace(",", "")) for v in bounds.groups()]
    if not rows:
        raise ValueError("empty Plus pricing table")
    return rows


def fingerprint(body):
    body = re.sub(r"(?ms)^import [^\n]+$|<!--.*?-->", "", body)
    return hashlib.sha256(" ".join(body.split()).encode()).hexdigest()


def retrieve(name, url, old):
    if not trusted(url):
        raise ValueError("source outside the public documentation allowlist")
    old = old if old.get("url") == url else {}
    headers = {"Accept": "text/markdown,text/plain;q=0.9,text/html;q=0.5"}
    for field, header in (("etag", "If-None-Match"), ("modified", "If-Modified-Since")):
        if old.get(field):
            headers[header] = old[field]
    try:
        with build_opener(PublicRedirect()).open(Request(url, headers=headers), timeout=12) as response:
            data = response.read(4_000_001)
            if not 50 <= len(data) <= 4_000_000:
                raise ValueError("unexpected source length")
            text = data.decode()
            if url.endswith(".md") and text.lstrip().lower().startswith(("<!doctype", "<html")):
                raise ValueError("expected Markdown")
            result = {"url": url, "etag": response.headers.get("ETag"),
                      "modified": response.headers.get("Last-Modified"), "hash": fingerprint(text),
                      "publication_date": old.get("publication_date")}
            if name == "pricing":
                result["ranges"] = price_ranges(text)
    except HTTPError as error:
        error.close()
        if error.code != 304 or not old.get("hash"):
            raise
        result = dict(old)
    return {**result, "verified_at": now().isoformat(), "response": "not_modified" if result == old else "retrieved"}


def due(meta, config, clock):
    success = meta.get("last_success")
    return clock.astimezone().date() >= (
        datetime.fromisoformat(success).astimezone().date() + timedelta(days=config["review_days"])
    ) if success else True


def apply_ranges(old, ranges, cfg, clock):
    existing = {row["name"] for row in old["models"] if row["five_hour_plus"] is not None}
    if not existing <= set(ranges):
        raise ValueError("published rows disappeared; review before removing estimates")
    changed = []
    for row in old["models"]:
        bounds = ranges.get(row["name"])
        if bounds is not None and bounds != row["five_hour_plus"]:
            changed.append(row["id"])
            row.update(five_hour_plus=bounds, verified=clock.date().isoformat())
    catalog(old, cfg)
    return changed


def refresh(scheduled=False):
    cfg = load("config.json")
    meta = load("cache/source_metadata.json")
    clock = now()
    if scheduled and (not due(meta, cfg, clock) or (
            meta.get("last_attempt") and clock - datetime.fromisoformat(meta["last_attempt"]) < timedelta(hours=12))):
        return 0
    meta["last_attempt"] = clock.isoformat()
    save("cache/source_metadata.json", meta)
    sources = load("data/sources.json")
    previous = meta.get("sources", {})
    reused = 0
    verified = dict(previous)
    detected = []
    errors = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs = {name: pool.submit(retrieve, name, url, previous.get(name, {})) for name, url in sources.items()}
        for name, job in jobs.items():
            try:
                row = job.result()
                verified[name] = row
                reused += row["response"] == "not_modified"
                if row["hash"] != previous.get(name, {}).get("hash"):
                    detected.append(name)
            except (OSError, ValueError) as error:
                errors[name] = str(error)
    pending = set(meta.get("pending_review", [])) | {name for name in detected if name in previous}
    meta.update(sources=verified, pending_review=sorted(pending), errors=errors)
    stamp = clock.strftime("%Y%m%dT%H%M%S%fZ")
    changes = []
    if not errors:
        old = load("data/models.json")
        try:
            catalog(old, cfg)
            original = deepcopy(old)
            changes = apply_ranges(old, verified["pricing"]["ranges"], cfg, clock)
            missing = set(verified["pricing"]["ranges"]) - {row["name"] for row in old["models"]}
            if missing:
                pending.add("pricing")
                meta["unmapped_pricing_models"] = sorted(missing)
            else:
                meta.pop("unmapped_pricing_models", None)
            if changes:
                save("research/history/" + stamp + ".json", original)
                save("data/models.json", old)
                meta["last_substantive_change"] = clock.isoformat()
            meta.update(last_success=clock.isoformat(), pending_review=sorted(pending))
        except ValueError as error:
            errors["publication"] = str(error)
    save("cache/source_metadata.json", meta)
    if detected or changes or errors or not (ROOT / "research/latest.md").exists():
        report = (f"# Source review\n\n{clock.isoformat()}\n\n"
                  f"Public retrieval: {'partial failure' if errors else 'verified'}.\n\n"
                  f"Changed source fingerprints: {', '.join(detected) or 'none'}.\n\n"
                  f"Published estimate changes: {', '.join(changes) or 'none'}.\n\n"
                  f"Manual interpretation pending: {', '.join(sorted(pending)) or 'none'}.\n\n"
                  f"Errors: {errors or 'none'}.\n")
        atomic("research/latest.md", report)
        atomic("research/history/" + stamp + ".md", report)
    for suffix in ("*.json", "*.md"):
        for path in sorted((ROOT / "research/history").glob(suffix))[:-cfg["history_entries"]]:
            path.unlink()
    startup = estimate(block()) + sum(estimate((ROOT / name).read_text())
                                       for name in ("SOUL.md", "ROUTING.md")) if (ROOT / "SOUL.md").exists() else None
    journal("reviews", {"status": "failure" if errors else "success", "sources_changed": detected,
                        "models_changed": changes, "pending": sorted(pending), "errors": sorted(errors),
                        "verified_sources": len(sources) - len(set(errors) & sources.keys()),
                        "conditional_cache_hits": reused, "startup_tokens_estimated": startup,
                        "inference_requests": 0})
    print("Review failed" if errors else "Sources verified", errors or f"({len(changes)} estimate changes)")
    return bool(errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--if-due", action="store_true")
    parser.add_argument("--acknowledge", nargs="+", choices=load("data/sources.json"),
                        help="clear pending flags after interpreting those sources")
    parser.add_argument("--rollback-catalog", metavar="SNAPSHOT",
                        help="restore a validated previous catalog from research/history")
    args = parser.parse_args()
    if sum(bool(value) for value in (args.if_due, args.acknowledge, args.rollback_catalog)) > 1:
        parser.error("choose one maintenance action")
    try:
        with lock("cache/review.lock"):
            if args.rollback_catalog:
                name = args.rollback_catalog
                if not re.fullmatch(r"[0-9TZ]+\.json", name):
                    parser.error("pass the snapshot basename from research/history")
                restored = load("research/history/" + name)
                catalog(restored, load("config.json"))
                stamp = now().strftime("%Y%m%dT%H%M%S%fZ")
                save("research/history/" + stamp + ".json", load("data/models.json"))
                save("data/models.json", restored)
                journal("reviews", {"status": "rolled_back", "snapshot": name})
                return 0
            if args.acknowledge:
                meta = load("cache/source_metadata.json")
                meta["pending_review"] = sorted(set(meta.get("pending_review", [])) - set(args.acknowledge))
                save("cache/source_metadata.json", meta)
                journal("reviews", {"status": "acknowledged", "sources": args.acknowledge})
                return 0
            return refresh(args.if_due)
    except BlockingIOError:
        print("Review already running")
        return 0


if __name__ == "__main__":
    sys.exit(main())

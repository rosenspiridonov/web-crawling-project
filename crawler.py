import argparse
import json
import os
import re
from collections import deque
from datetime import datetime, timezone
from urllib.parse import urlparse, urljoin, urldefrag, urlunparse
from urllib.robotparser import RobotFileParser
import warnings

import requests
from bs4 import BeautifulSoup
from urllib3.exceptions import InsecureRequestWarning

USER_AGENT = "JobListingsTracker/1.0"

JOB_MARKERS = [
    "job",
    "jobs",
    "position",
    "opening",
    "vacancy",
    "career",
    "role",
    "listing",
    "opportunity",
]
COMPANY_MARKERS = ["company", "employer", "organization", "org", "brand"]
LOCATION_MARKERS = ["location", "city", "place", "remote", "country"]
DATE_MARKERS = ["date", "posted", "time", "created", "publish"]


def ensure_scheme(url):
    parsed = urlparse(url)
    if parsed.scheme:
        return url
    return f"https://{url}"


def normalize_url(url):
    url, _ = urldefrag(url)
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    return urlunparse((scheme, netloc, path, "", parsed.query, ""))


def is_http_url(url):
    scheme = urlparse(url).scheme.lower()
    return scheme in ("http", "https")


def same_domain(url, base_netloc):
    return urlparse(url).netloc.lower() == base_netloc


def make_output_path(output_path):
    if output_path:
        return output_path
    base_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    os.makedirs(base_dir, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return os.path.join(base_dir, f"crawl_{timestamp}.json")


def save_json(data, output_path):
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def get_robots_parser(seed_url, session, user_agent):
    parsed = urlparse(seed_url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    robots_url = urljoin(base, "/robots.txt")
    parser = RobotFileParser()
    parser.set_url(robots_url)
    try:
        resp = session.get(robots_url, headers={"User-Agent": user_agent}, timeout=10)
        if resp.status_code == 200:
            parser.parse(resp.text.splitlines())
        else:
            parser.parse([])
    except requests.RequestException:
        parser.parse([])
    return parser


def get_visible_text(soup):
    texts = []
    for element in soup.find_all(string=True):
        parent = element.parent.name if element.parent else ""
        if parent in {"script", "style", "noscript", "svg"}:
            continue
        text = element.strip()
        if text:
            texts.append(text)
    return " ".join(texts)


def extract_page_data(url, resp, soup):
    fetched_at = datetime.now(timezone.utc).isoformat()
    status_code = resp.status_code
    content_type = resp.headers.get("Content-Type", "")

    title = ""
    meta_description = ""
    headings = []
    links = []
    text_sample = ""
    word_count = 0

    if soup:
        if soup.title and soup.title.string:
            title = soup.title.string.strip()
        meta = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
        if not meta:
            meta = soup.find("meta", attrs={"property": "og:description"})
        if meta and meta.get("content"):
            meta_description = meta["content"].strip()

        headings = [
            h.get_text(" ", strip=True)
            for h in soup.find_all(re.compile(r"^h[1-6]$"))
            if h.get_text(strip=True)
        ]

        seen_links = set()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href:
                continue
            abs_url = urljoin(url, href)
            abs_url, _ = urldefrag(abs_url)
            if abs_url not in seen_links:
                seen_links.add(abs_url)
                links.append(abs_url)

        text = get_visible_text(soup)
        word_count = len(re.findall(r"\b\w+\b", text))
        text_sample = text[:300]

    return {
        "url": url,
        "title": title,
        "meta_description": meta_description,
        "headings": headings,
        "links": links,
        "text_sample": text_sample,
        "word_count": word_count,
        "status_code": status_code,
        "content_type": content_type,
        "fetched_at": fetched_at,
    }


def has_marker(tag, markers):
    attrs = []
    classes = tag.get("class") or []
    attrs.extend(classes)
    if tag.get("id"):
        attrs.append(tag.get("id"))
    haystack = " ".join(attrs).lower()
    return any(marker in haystack for marker in markers)


def clean_text(value):
    return " ".join(value.split()).strip()


def find_first_by_markers(element, markers):
    for tag in element.find_all(True):
        if has_marker(tag, markers):
            text = tag.get_text(" ", strip=True)
            if text:
                return text
    return ""


def find_labeled_value(element, labels):
    escaped = [re.escape(label) for label in labels]
    pattern = re.compile(rf"^({'|'.join(escaped)})\s*:", re.I)
    for tag in element.find_all(["p", "li", "span", "div"]):
        text = tag.get_text(" ", strip=True)
        if not text:
            continue
        if pattern.match(text):
            return clean_text(text.split(":", 1)[1])
    return ""


def extract_jobs_from_cards(soup, base_url):
    jobs = []
    seen = set()
    cards = soup.select("div.card")
    for card in cards:
        title_tag = card.find(["h1", "h2", "h3", "h4"])
        if not title_tag:
            continue
        title = clean_text(title_tag.get_text(" ", strip=True))
        if not title:
            continue

        company = clean_text(find_first_by_markers(card, COMPANY_MARKERS))
        location = clean_text(find_first_by_markers(card, LOCATION_MARKERS))
        date = ""
        time_tag = card.find("time")
        if time_tag:
            date = clean_text(time_tag.get_text(" ", strip=True))

        if not location:
            location = find_labeled_value(card, ["location"])
        if not date:
            date = find_labeled_value(card, ["posted", "date"])

        link = ""
        anchors = card.find_all("a", href=True)
        if anchors:
            link = urljoin(base_url, anchors[-1].get("href").strip())
            link, _ = urldefrag(link)
            if not is_http_url(link):
                link = ""

        snippet = ""
        for p in card.find_all("p"):
            text = clean_text(p.get_text(" ", strip=True))
            if not text:
                continue
            if re.match(r"^(location|posted|date)\s*:", text, re.I):
                continue
            if text in {location, date}:
                continue
            snippet = text
            break
        if not snippet:
            snippet = clean_text(card.get_text(" ", strip=True))
        if len(snippet) > 200:
            snippet = snippet[:197] + "..."

        if not (company or location or date):
            continue

        job = {
            "title": title,
            "company": company,
            "location": location,
            "date": date,
            "link": link,
            "snippet": snippet,
            "source_url": base_url,
        }
        key = (job["title"], job["company"], job["location"], job["link"])
        if key in seen:
            continue
        seen.add(key)
        jobs.append(job)

    return jobs


def extract_jobs(soup, base_url):
    candidates = [
        el
        for el in soup.find_all(["article", "section", "li", "div", "a"])
        if has_marker(el, JOB_MARKERS)
    ]

    jobs = []
    seen = set()
    for element in candidates:
        title = ""
        link = ""

        if element.name in {"a", "h1", "h2", "h3", "h4"}:
            title = element.get_text(" ", strip=True)
            if element.name == "a" and element.get("href"):
                link = urljoin(base_url, element.get("href").strip())
        if not title:
            header = element.find(["h1", "h2", "h3", "h4"])
            if header:
                title = header.get_text(" ", strip=True)
        if not link:
            anchor = element.find("a", href=True)
            if anchor:
                link = urljoin(base_url, anchor.get("href").strip())

        title = clean_text(title)
        if link:
            link, _ = urldefrag(link)
            if not is_http_url(link):
                link = ""

        company = clean_text(find_first_by_markers(element, COMPANY_MARKERS))
        location = clean_text(find_first_by_markers(element, LOCATION_MARKERS))
        date = clean_text(find_first_by_markers(element, DATE_MARKERS))

        snippet = ""
        p = element.find("p")
        if p:
            snippet = p.get_text(" ", strip=True)
        else:
            snippet = element.get_text(" ", strip=True)
        snippet = clean_text(snippet)
        if len(snippet) > 200:
            snippet = snippet[:197] + "..."

        if not title:
            continue
        if not (link or company or location):
            continue

        job = {
            "title": title,
            "company": company,
            "location": location,
            "date": date,
            "link": link,
            "snippet": snippet,
            "source_url": base_url,
        }
        key = (job["title"], job["company"], job["location"], job["link"])
        if key in seen:
            continue
        seen.add(key)
        jobs.append(job)

    if jobs:
        return jobs
    return extract_jobs_from_cards(soup, base_url)


def count_keyword_matches(keyword, jobs, pages):
    if not keyword:
        return 0, "none"
    needle = keyword.lower()

    if jobs:
        matches = 0
        for job in jobs:
            haystack = " ".join(
                [
                    job.get("title", ""),
                    job.get("company", ""),
                    job.get("location", ""),
                    job.get("snippet", ""),
                ]
            ).lower()
            if needle in haystack:
                matches += 1
        return matches, "jobs"

    matches = 0
    for page in pages:
        haystack = " ".join(
            [
                page.get("title", ""),
                page.get("meta_description", ""),
                " ".join(page.get("headings", [])),
                page.get("text_sample", ""),
            ]
        ).lower()
        if needle in haystack:
            matches += 1
    return matches, "pages"


def crawl_site(seed_url, max_pages=1, keyword=None, output_path=None, insecure=False):
    if max_pages < 1:
        max_pages = 1

    seed_url = ensure_scheme(seed_url)
    parsed_seed = urlparse(seed_url)
    base_netloc = parsed_seed.netloc.lower()

    session = requests.Session()
    if insecure:
        warnings.simplefilter("ignore", InsecureRequestWarning)

    robots = get_robots_parser(seed_url, session, USER_AGENT)
    if not robots.can_fetch(USER_AGENT, seed_url):
        result = {
            "seed_url": seed_url,
            "max_pages": max_pages,
            "keyword": keyword or "",
            "crawled_at": datetime.now(timezone.utc).isoformat(),
            "pages_crawled": 0,
            "pages": [],
            "jobs": [],
            "keyword_matches": 0,
            "keyword_match_scope": "none",
            "blocked_by_robots": True,
            "skipped_by_robots": 1,
        }
        output_path = make_output_path(output_path)
        save_json(result, output_path)
        result["output_path"] = output_path
        return result

    queue = deque([seed_url])
    visited = set()
    pages = []
    skipped_by_robots = 0

    while queue and len(pages) < max_pages:
        url = queue.popleft()
        normalized = normalize_url(url)
        if normalized in visited:
            continue
        visited.add(normalized)

        if not robots.can_fetch(USER_AGENT, url):
            skipped_by_robots += 1
            continue

        try:
            resp = session.get(
                url,
                headers={"User-Agent": USER_AGENT},
                timeout=10,
                verify=not insecure,
                allow_redirects=True,
            )
        except requests.RequestException:
            page_data = {
                "url": url,
                "title": "",
                "meta_description": "",
                "headings": [],
                "links": [],
                "text_sample": "",
                "word_count": 0,
                "status_code": 0,
                "content_type": "",
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "jobs": [],
            }
            pages.append(page_data)
            continue

        content_type = resp.headers.get("Content-Type", "")
        soup = None
        if "text/html" in content_type.lower():
            soup = BeautifulSoup(resp.text, "html.parser")

        jobs = extract_jobs(soup, url) if soup else []
        page_data = extract_page_data(url, resp, soup)
        page_data["jobs"] = jobs
        pages.append(page_data)

        if soup:
            for link in page_data["links"]:
                if not is_http_url(link):
                    continue
                if not same_domain(link, base_netloc):
                    continue
                if normalize_url(link) in visited:
                    continue
                queue.append(link)

    all_jobs = []
    seen_jobs = set()
    for page in pages:
        for job in page.get("jobs", []):
            key = job.get("link") or (
                job.get("title", ""),
                job.get("company", ""),
                job.get("location", ""),
            )
            if key in seen_jobs:
                continue
            seen_jobs.add(key)
            all_jobs.append(job)

    keyword_matches, keyword_match_scope = count_keyword_matches(keyword or "", all_jobs, pages)

    result = {
        "seed_url": seed_url,
        "max_pages": max_pages,
        "keyword": keyword or "",
        "crawled_at": datetime.now(timezone.utc).isoformat(),
        "pages_crawled": len(pages),
        "pages": pages,
        "jobs": all_jobs,
        "keyword_matches": keyword_matches,
        "keyword_match_scope": keyword_match_scope,
        "blocked_by_robots": False,
        "skipped_by_robots": skipped_by_robots,
    }

    output_path = make_output_path(output_path)
    save_json(result, output_path)
    result["output_path"] = output_path
    return result


def print_summary(result):
    print(f"Pages crawled: {result.get('pages_crawled', 0)}")
    print(f"Jobs found: {len(result.get('jobs', []))}")
    scope = result.get("keyword_match_scope", "none")
    print(f"Keyword matches: {result.get('keyword_matches', 0)} ({scope})")
    if result.get("blocked_by_robots"):
        print("Blocked by robots.txt")
    if result.get("skipped_by_robots"):
        print(f"Skipped by robots.txt: {result.get('skipped_by_robots')}")
    print(f"Output saved to: {result.get('output_path', '')}")


def main():
    parser = argparse.ArgumentParser(description="Job Listings Tracker crawler")
    parser.add_argument("url", help="Seed URL to crawl")
    parser.add_argument("--max-pages", type=int, default=1, help="Max pages to crawl")
    parser.add_argument("--output", default=None, help="Path to JSON output file")
    parser.add_argument("--insecure", action="store_true", help="Ignore SSL certificate errors")
    parser.add_argument("--keyword", default=None, help="Keyword to match")
    args = parser.parse_args()

    result = crawl_site(
        args.url,
        max_pages=args.max_pages,
        keyword=args.keyword,
        output_path=args.output,
        insecure=args.insecure,
    )
    print_summary(result)


if __name__ == "__main__":
    main()

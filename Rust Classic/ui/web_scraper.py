from __future__ import annotations

import base64
import html
import re
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
from PIL import Image

Report = Callable[[float, str], None]
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"}


def website_domain(value: str) -> str:
    value = value.strip()
    parsed = urlsplit(value if "://" in value else "https://" + value)
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        raise ValueError("Enter a website URL")
    host = (parsed.hostname or "").lower().rstrip(".").removeprefix("www.")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,}", host):
        raise ValueError("Enter a website URL")
    return host


def belongs_to(url: str, domain: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return host == domain or host.endswith("." + domain)


class PageMetadata(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.image = ""
        self.video = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "meta":
            return
        data = dict(attrs)
        name = (data.get("property") or data.get("name") or "").lower()
        content = data.get("content") or ""
        if name in ("og:image", "twitter:image", "twitter:image:src") and not self.image:
            self.image = content
        if name.startswith("og:video") or name == "og:type" and content.startswith("video"):
            self.video = True


def result_page(link: str) -> str:
    link = html.unescape(link)
    parsed = urlsplit(link)
    if parsed.hostname and parsed.hostname.endswith("bing.com") and parsed.path.startswith("/ck/"):
        encoded = parse_qs(parsed.query).get("u", [""])[0]
        if encoded.startswith("a1"):
            encoded = encoded[2:]
            return base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()
    return link


def thumbnail(url: str) -> tuple[bytes, int, int]:
    response = requests.get(url, headers=HEADERS, timeout=15)
    response.raise_for_status()
    with Image.open(BytesIO(response.content)) as image:
        w, h = image.size
        image.thumbnail((360, 240))
        buffer = BytesIO()
        image.convert("RGB").save(buffer, "JPEG", quality=85)
        return buffer.getvalue(), w, h


def matches(width: int, height: int, pixels: int, aspect: str) -> bool:
    if pixels and width * height < pixels:
        return False
    return not (aspect == "Landscape" and width <= height or
                aspect == "Portrait" and height <= width or
                aspect == "Square" and width != height)


def download_video(source: str, destination: str, report: Report) -> str:
    import yt_dlp
    def progress(info: dict) -> None:
        total = info.get("total_bytes") or info.get("total_bytes_estimate") or 1
        report(min(.99, info.get("downloaded_bytes", 0)/total), "Downloading video")
    target = str(Path(destination).with_suffix("")) + ".%(ext)s"
    with yt_dlp.YoutubeDL({"format": "best[ext=mp4]/best", "outtmpl": target,
                           "quiet": True, "progress_hooks": [progress]}) as downloader:
        info = downloader.extract_info(source, download=True)
        result = downloader.prepare_filename(info)
    report(1, "Download complete")
    return result


def search_web(site: str, query: str, kind: str, pixels: int, aspect: str, report: Report) -> list[dict]:
    domain = website_domain(site)
    results: list[dict] = []
    seen: set[str] = set()
    if domain == "youtube.com" and kind in ("all", "video"):
        import yt_dlp
        report(0.05, "Searching YouTube")
        with yt_dlp.YoutubeDL({"extract_flat": True, "quiet": True, "no_warnings": True}) as ydl:
            data = ydl.extract_info(f"ytsearchall:{query}", download=False)
            for entry in (data or {}).get("entries", []):
                report(0.1, "Reading video results")
                if not entry or not entry.get("id"):
                    continue
                url = "https://www.youtube.com/watch?v=" + entry["id"]
                if url in seen:
                    continue
                seen.add(url)
                w, h = entry.get("width") or 0, entry.get("height") or 0
                if not matches(w, h, pixels, aspect):
                    continue
                try:
                    preview, _, _ = thumbnail(f"https://i.ytimg.com/vi/{entry['id']}/hqdefault.jpg")
                    results.append({"url": url, "page": url, "kind": "video", "width": w,
                                    "height": h, "preview": preview})
                except (OSError, requests.RequestException):
                    continue
        if kind == "video":
            return results
    first = 1
    while True:
        report(0.15, f"Searching {domain}, page {first // 10 + 1}")
        response = requests.get("https://www.bing.com/search",
                                params={"q": f"site:{domain} {query}", "first": first},
                                headers=HEADERS, timeout=20)
        response.raise_for_status()
        links = re.findall(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)', response.text, re.I)
        fresh = False
        for link in links:
            try:
                page = result_page(link)
                if page in seen:
                    continue
                seen.add(page)
                fresh = True
                if not belongs_to(page, domain):
                    continue
                report(0.2, f"Reading {page}")
                document = requests.get(page, headers=HEADERS, timeout=15)
                if not document.ok or not belongs_to(document.url, domain):
                    continue
                metadata = PageMetadata()
                metadata.feed(document.text)
                if not metadata.image:
                    continue
                image_url = urljoin(document.url, metadata.image)
                media = "video" if metadata.video else "gif" if urlsplit(image_url).path.lower().endswith(".gif") else "photo"
                if kind not in ("all", media):
                    continue
                preview, w, h = thumbnail(image_url)
                if matches(w, h, pixels, aspect):
                    results.append({"url": page if media == "video" else image_url, "page": page,
                                    "kind": media, "width": w, "height": h, "preview": preview})
            except (ValueError, UnicodeError, OSError, requests.RequestException):
                continue
        if not fresh:
            break
        first += len(links)
    report(1, "Web search complete")
    return results

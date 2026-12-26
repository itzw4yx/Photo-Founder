use crate::{backend, clip::Result};
use base64::{
    engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD},
    Engine,
};
use regex::Regex;
use serde_json::{json, Value};
use std::{io::Read, path::Path};
use url::Url;

fn fetch(url: &str, max: u64) -> Result<Vec<u8>> {
    let response=ureq::get(url).set("User-Agent","Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36")
        .timeout(std::time::Duration::from_secs(20)).call()?;
    let mut bytes = Vec::new();
    response.into_reader().take(max).read_to_end(&mut bytes)?;
    Ok(bytes)
}
fn unescape(s: &str) -> String {
    s.replace("&amp;", "&")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
}
fn site(input: &str) -> Result<Url> {
    let input = input.trim();
    if input.is_empty() {
        return Err("Enter a website URL".into());
    }
    let url = Url::parse(&if input.contains("://") {
        input.to_owned()
    } else {
        format!("https://{input}")
    })?;
    if !matches!(url.scheme(), "http" | "https")
        || !url.username().is_empty()
        || url.password().is_some()
        || !url.host_str().unwrap_or("").contains('.')
    {
        return Err("Enter a website URL".into());
    }
    Ok(url)
}
fn host(u: &Url) -> &str {
    u.host_str().unwrap_or("").trim_start_matches("www.")
}
fn belongs(u: &Url, s: &Url) -> bool {
    host(u) == host(s) || host(u).ends_with(&format!(".{}", host(s)))
}
fn result_page(s: &str) -> Option<Url> {
    let url = Url::parse(&unescape(s)).ok()?;
    if host(&url).ends_with("bing.com") && url.path().starts_with("/ck/") {
        let v = url.query_pairs().find(|(k, _)| k == "u")?.1;
        let raw = v.strip_prefix("a1")?;
        let decoded = URL_SAFE_NO_PAD.decode(raw.trim_end_matches('=')).ok()?;
        return Url::parse(std::str::from_utf8(&decoded).ok()?).ok();
    }
    Some(url)
}
fn preview(url: &str) -> Result<(String, u32, u32)> {
    let bytes = fetch(url, 20 * 1024 * 1024)?;
    let image = image::load_from_memory(&bytes)?;
    let (w, h) = (image.width(), image.height());
    let mut out = std::io::Cursor::new(Vec::new());
    image
        .thumbnail(360, 240)
        .write_to(&mut out, image::ImageFormat::Png)?;
    Ok((STANDARD.encode(out.into_inner()), w, h))
}
pub fn search(
    site_input: &str,
    query: &str,
    kind: &str,
    pixels: u64,
    aspect: &str,
    mut progress: impl FnMut(f64, String),
) -> Result<Vec<Value>> {
    let s = site(site_input)?;
    let domain = host(&s);
    let mut results = Vec::new();
    let mut seen = std::collections::HashSet::new();
    if domain == "youtube.com" && kind == "video" {
        progress(0.05, "Searching YouTube".into());
        let exe = std::env::var_os("PHOTO_FOUNDER_YTDLP")
            .ok_or("yt-dlp is required for YouTube search")?;
        let out = backend::command(exe)
            .args([
                "--flat-playlist",
                "--dump-json",
                "--no-warnings",
                &format!("ytsearchall:{query}"),
            ])
            .output()?;
        if !out.status.success() {
            return Err(String::from_utf8_lossy(&out.stderr).into_owned().into());
        }
        for line in String::from_utf8_lossy(&out.stdout).lines() {
            if let Ok(v) = serde_json::from_str::<Value>(line) {
                let Some(id) = v["id"].as_str() else { continue };
                let page = format!("https://www.youtube.com/watch?v={id}");
                if !seen.insert(page.clone()) {
                    continue;
                }
                if let Ok((data, w, h)) =
                    preview(&format!("https://i.ytimg.com/vi/{id}/hqdefault.jpg"))
                {
                    if matches(w, h, pixels, aspect) {
                        results.push(json!({"url":page,"page":page,"kind":"video","width":w,"height":h,"preview":data}));
                    }
                }
            }
        }
        return Ok(results);
    }
    let links = Regex::new(r#"(?i)<h2[^>]*>\s*<a[^>]*href="([^"]+)""#)?;
    let meta = Regex::new(r"(?is)<meta\b[^>]*>")?;
    let name = Regex::new(r#"(?i)(?:property|name)\s*=\s*["']([^"']+)["']"#)?;
    let content = Regex::new(r#"(?i)content\s*=\s*["']([^"']+)["']"#)?;
    let mut first = 1u64;
    loop {
        progress(0.15, format!("Searching {domain}, page {}", first / 10 + 1));
        let response=ureq::get("https://www.bing.com/search")
            .set("User-Agent","Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36")
            .timeout(std::time::Duration::from_secs(20)).query("q",&format!("site:{domain} {query}"))
            .query("first",&first.to_string()).call()?.into_string()?;
        let mut fresh = false;
        let mut count = 0;
        for cap in links.captures_iter(&response) {
            count += 1;
            let Some(page) = result_page(&cap[1]) else {
                continue;
            };
            if !seen.insert(page.to_string()) {
                continue;
            }
            fresh = true;
            if !belongs(&page, &s) {
                continue;
            }
            progress(0.2, format!("Reading {page}"));
            let Ok(resp) = ureq::get(page.as_str())
                .timeout(std::time::Duration::from_secs(15))
                .call()
            else {
                continue;
            };
            let final_url = Url::parse(resp.get_url()).unwrap_or(page.clone());
            if !belongs(&final_url, &s) {
                continue;
            }
            let Ok(html) = resp.into_string() else {
                continue;
            };
            let mut image = None;
            let mut video = false;
            for m in meta.find_iter(&html) {
                let tag = m.as_str();
                let Some(n) = name.captures(tag) else {
                    continue;
                };
                let Some(c) = content.captures(tag) else {
                    continue;
                };
                let n = n[1].to_ascii_lowercase();
                let c = unescape(&c[1]);
                if matches!(
                    n.as_str(),
                    "og:image" | "twitter:image" | "twitter:image:src"
                ) && image.is_none()
                {
                    image = Some(c.clone());
                }
                if n.starts_with("og:video") || (n == "og:type" && c.starts_with("video")) {
                    video = true
                }
            }
            let Some(img) = image.and_then(|x| final_url.join(&x).ok()) else {
                continue;
            };
            let media = if video {
                "video"
            } else if img.path().to_ascii_lowercase().ends_with(".gif") {
                "gif"
            } else {
                "photo"
            };
            if kind != "all" && kind != media {
                continue;
            }
            if let Ok((data, w, h)) = preview(img.as_str()) {
                if matches(w, h, pixels, aspect) {
                    let url = if video { page.as_str() } else { img.as_str() };
                    results.push(json!({"url":url,"page":page.as_str(),"kind":media,"width":w,"height":h,"preview":data}));
                }
            }
        }
        if !fresh || count == 0 {
            break;
        }
        first += count;
    }
    progress(1.0, "Web search complete".into());
    Ok(results)
}
fn matches(w: u32, h: u32, pixels: u64, aspect: &str) -> bool {
    w as u64 * h as u64 >= pixels
        && !(aspect == "Landscape" && w <= h
            || aspect == "Portrait" && h <= w
            || aspect == "Square" && w != h)
}
pub fn download(source: &str, destination: &Path) -> Result<String> {
    let exe =
        std::env::var_os("PHOTO_FOUNDER_YTDLP").ok_or("yt-dlp is required for video download")?;
    let stem = destination.with_extension("");
    let template = format!("{}.%(ext)s", stem.display());
    let out = backend::command(exe)
        .args([
            "--no-warnings",
            "--no-playlist",
            "-f",
            "best[ext=mp4]/best",
            "-o",
            &template,
            "--print",
            "after_move:filepath",
            source,
        ])
        .output()?;
    if !out.status.success() {
        return Err(String::from_utf8_lossy(&out.stderr).into_owned().into());
    }
    Ok(String::from_utf8_lossy(&out.stdout)
        .lines()
        .last()
        .ok_or("No downloaded file")?
        .to_owned())
}

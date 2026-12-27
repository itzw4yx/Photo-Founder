use crate::{backend, clip::Result};
use base64::{
    engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD},
    Engine,
};
use regex::Regex;
use serde_json::{json, Value};
use std::{
    io::{BufRead, BufReader, Read},
    path::Path,
    process::Stdio,
    sync::mpsc,
};
use url::Url;

const AGENT: &str =
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36";

pub fn fetch(url: &str, max: u64) -> Result<Vec<u8>> {
    let response = ureq::get(url)
        .set("User-Agent", AGENT)
        .timeout(std::time::Duration::from_secs(15))
        .call()?;
    let mut bytes = Vec::new();
    response.into_reader().take(max + 1).read_to_end(&mut bytes)?;
    if bytes.len() as u64 > max {
        return Err("File is larger than the download limit".into());
    }
    Ok(bytes)
}
fn site(input: &str) -> Result<Url> {
    let s = input.trim();
    let url = Url::parse(&if s.contains("://") {
        s.to_owned()
    } else {
        format!("https://{s}")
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
fn unescape(s: &str) -> String {
    s.replace("&amp;", "&")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
}
fn result_page(s: &str) -> Option<Url> {
    let url = Url::parse(&unescape(s)).ok()?;
    if (host(&url) == "bing.com" || host(&url).ends_with(".bing.com"))
        && url.path().starts_with("/ck/")
    {
        let v = url.query_pairs().find(|(k, _)| k == "u")?.1;
        let raw = v.strip_prefix("a1")?;
        let decoded = URL_SAFE_NO_PAD.decode(raw.trim_end_matches('=')).ok()?;
        return Url::parse(std::str::from_utf8(&decoded).ok()?).ok();
    }
    Some(url)
}
fn matches(w: u32, h: u32, pixels: u64, aspect: &str) -> bool {
    w as u64 * h as u64 >= pixels
        && !(aspect == "Landscape" && w <= h
            || aspect == "Portrait" && h <= w
            || aspect == "Square" && w != h)
}
fn thumbnail(url: &str) -> Result<(String, u32, u32)> {
    let image = image::load_from_memory(&fetch(url, 20 * 1024 * 1024)?)?;
    let (w, h) = (image.width(), image.height());
    let mut out = std::io::Cursor::new(Vec::new());
    image
        .thumbnail(360, 240)
        .to_rgb8()
        .write_to(&mut out, image::ImageFormat::Jpeg)?;
    Ok((STANDARD.encode(out.into_inner()), w, h))
}
fn page_item(page: &Url, site: &Url, kind: &str, pixels: u64, aspect: &str) -> Option<Value> {
    let response = ureq::get(page.as_str())
        .set("User-Agent", AGENT)
        .timeout(std::time::Duration::from_secs(12))
        .call()
        .ok()?;
    let final_url = Url::parse(response.get_url()).ok()?;
    if !belongs(&final_url, site) {
        return None;
    }
    let html = response.into_string().ok()?;
    let tags = Regex::new(r"(?is)<meta\b[^>]*>").ok()?;
    let name = Regex::new(r#"(?i)(?:property|name)\s*=\s*["']([^"']+)["']"#).ok()?;
    let content = Regex::new(r#"(?i)content\s*=\s*["']([^"']+)["']"#).ok()?;
    let mut image = None;
    let mut video = false;
    for tag in tags.find_iter(&html) {
        let (Some(n), Some(c)) = (name.captures(tag.as_str()), content.captures(tag.as_str()))
        else {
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
            video = true;
        }
    }
    let img = final_url.join(&image?).ok()?;
    let media = if video {
        "video"
    } else if img.path().to_ascii_lowercase().ends_with(".gif") {
        "gif"
    } else {
        "photo"
    };
    if kind != "all" && kind != media {
        return None;
    }
    let (data, mut w, mut h) = thumbnail(img.as_str()).ok()?;
    // A video's poster dimensions do not describe the video itself.
    if video {
        w = 0;
        h = 0;
    }
    if !matches(w, h, pixels, aspect) {
        return None;
    }
    let url = if video { page.as_str() } else { img.as_str() };
    Some(json!({"url":url,"page":page.as_str(),"kind":media,"width":w,"height":h,"preview":data}))
}
fn youtube_batch(
    batch: &mut Vec<Value>,
    pixels: u64,
    aspect: &str,
    category: &str,
    emit: &mut impl FnMut(Value),
) -> usize {
    let mut count = 0;
    let (tx, rx) = mpsc::channel();
    std::thread::scope(|scope| {
        for value in batch.drain(..) {
            let tx = tx.clone();
            scope.spawn(move || {
                let Some(id) = value["id"].as_str() else { return };
                  // Flat search results often omit dimensions and live status.
                  // Resolve metadata for the two specialized searches before filtering.
                  let mut details = value.clone();
                  if category != "videos" {
                      let Some(exe) = std::env::var_os("PHOTO_FOUNDER_YTDLP") else { return };
                      let url = format!("https://www.youtube.com/watch?v={id}");
                      let Ok(output) = backend::command(exe)
                          .args(["--no-warnings", "--no-playlist", "--skip-download", "--dump-json", &url])
                          .output() else { return };
                      if !output.status.success() { return; }
                      let Ok(full) = serde_json::from_slice::<Value>(&output.stdout) else { return };
                      details = full;
                  }
                  let value = &details;
                let w = value["width"].as_u64().unwrap_or(0) as u32;
                let h = value["height"].as_u64().unwrap_or(0) as u32;
                let live = value["is_live"].as_bool().unwrap_or(false)
                    || matches!(value["live_status"].as_str(), Some("was_live" | "is_live" | "post_live"));
                let shorts = value["webpage_url"].as_str().is_some_and(|s| s.contains("/shorts/"))
                    || (!live && w > 0 && h > w && value["duration"].as_f64().is_some_and(|d| d <= 180.0));
                let category_matches = match category {
                    "shorts" => shorts && !live,
                    "recordings" => live && !value["is_live"].as_bool().unwrap_or(false),
                    _ => !shorts && !live,
                };
                if !category_matches { return; }
                if !matches(w, h, pixels, aspect) { return; }
                if let Ok((data, _, _)) = thumbnail(&format!("https://i.ytimg.com/vi/{id}/hqdefault.jpg")) {
                    let page = format!("https://www.youtube.com/watch?v={id}");
                    let _ = tx.send(json!({"url":page,"page":page,"kind":"video","width":w,"height":h,"preview":data}));
                }
            });
        }
        drop(tx);
        for item in rx {
            emit(item);
            count += 1;
        }
    });
    count
}
fn youtube(
    query: &str,
    pixels: u64,
    aspect: &str,
    category: &str,
    mut emit: impl FnMut(Value),
) -> Result<usize> {
    let exe =
        std::env::var_os("PHOTO_FOUNDER_YTDLP").ok_or("yt-dlp is required for YouTube search")?;
    let mut child = backend::command(exe)
        .args([
            "--flat-playlist",
            "--dump-json",
            "--no-warnings",
            &format!(
                "ytsearchall:{query}{}",
                match category {
                    "shorts" => " shorts",
                    "recordings" => " live stream recording",
                    _ => "",
                }
            ),
        ])
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()?;
    let mut count = 0;
    let mut batch = Vec::new();
    let mut seen = std::collections::HashSet::new();
    let stdout = child.stdout.take().ok_or("Cannot read yt-dlp output")?;
    for line in BufReader::new(stdout)
        .lines()
        .map_while(std::result::Result::ok)
    {
        let Ok(value) = serde_json::from_str::<Value>(&line) else {
            continue;
        };
        let Some(id) = value["id"].as_str() else {
            continue;
        };
        if !seen.insert(id.to_owned()) {
            continue;
        }
        batch.push(value);
        if seen.len() == 1 || batch.len() >= 6 {
            count += youtube_batch(&mut batch, pixels, aspect, category, &mut emit);
        }
    }
    count += youtube_batch(&mut batch, pixels, aspect, category, &mut emit);
    if !child.wait()?.success() && count == 0 {
        return Err("YouTube search failed. Check yt-dlp and your connection.".into());
    }
    Ok(count)
}
fn commons(
    query: &str,
    kind: &str,
    pixels: u64,
    aspect: &str,
    mut emit: impl FnMut(Value),
) -> Result<usize> {
    if kind == "video" {
        return Ok(0);
    }
    let mut continuation = String::new();
    let mut continue_token = String::new();
    let mut count = 0;
    loop {
        let mut req = ureq::get("https://commons.wikimedia.org/w/api.php")
            .set("User-Agent", "PhotoFounder/1.0")
            .timeout(std::time::Duration::from_secs(15))
            .query("action", "query")
            .query("format", "json")
            .query("generator", "search")
            .query("gsrnamespace", "6")
            .query("gsrlimit", "30")
            .query("gsrsearch", query)
            .query("prop", "imageinfo")
            .query("iiprop", "url|size|mime")
            .query("iiurlwidth", "360");
        if !continuation.is_empty() {
            req = req
                .query("gsroffset", &continuation)
                .query("continue", &continue_token);
        }
        let data: Value = req.call()?.into_json()?;
        let mut jobs = Vec::new();
        if let Some(pages) = data["query"]["pages"].as_object() {
            for page in pages.values() {
                let info = &page["imageinfo"][0];
                let Some(url) = info["url"].as_str() else {
                    continue;
                };
                let mime = info["mime"].as_str().unwrap_or("");
                if !matches!(
                    mime,
                    "image/jpeg" | "image/png" | "image/webp" | "image/gif"
                ) {
                    continue;
                }
                let media = if mime == "image/gif" { "gif" } else { "photo" };
                if kind != "all" && kind != media {
                    continue;
                }
                let w = info["width"].as_u64().unwrap_or(0) as u32;
                let h = info["height"].as_u64().unwrap_or(0) as u32;
                if !matches(w, h, pixels, aspect) {
                    continue;
                }
                let thumb = info["thumburl"].as_str().unwrap_or(url);
                jobs.push((
                    thumb.to_owned(),
                    json!({"url":url,"page":info["descriptionurl"],
                    "kind":media,"width":w,"height":h}),
                ));
            }
        }
        for chunk in jobs.chunks(6) {
            let (tx, rx) = mpsc::channel();
            std::thread::scope(|scope| {
                for (thumb, item) in chunk {
                    let tx = tx.clone();
                    scope.spawn(move || {
                        if let Ok((preview, _, _)) = thumbnail(thumb) {
                            let mut item = item.clone();
                            item["preview"] = json!(preview);
                            let _ = tx.send(item);
                        }
                    });
                }
                drop(tx);
                for item in rx {
                    emit(item);
                    count += 1;
                }
            });
        }
        let Some(next) = data["continue"]["gsroffset"].as_u64() else {
            break;
        };
        let next = next.to_string();
        continue_token = data["continue"]["continue"]
            .as_str()
            .unwrap_or("-||")
            .to_owned();
        if next == continuation {
            break;
        }
        continuation = next;
    }
    Ok(count)
}
pub fn search(
    site_input: &str,
    query: &str,
    kind: &str,
    pixels: u64,
    aspect: &str,
    category: &str,
    mut progress: impl FnMut(f64, String),
    mut emit: impl FnMut(Value),
) -> Result<usize> {
    let site = site(site_input)?;
    let domain = host(&site);
    if domain == "youtube.com" && kind == "video" {
        progress(0.05, "Searching YouTube".into());
        return youtube(query, pixels, aspect, category, emit);
    }
    if domain == "commons.wikimedia.org" {
        progress(0.05, "Searching Wikimedia Commons".into());
        return commons(query, kind, pixels, aspect, emit);
    }
    let links = Regex::new(r#"(?i)<h2[^>]*>\s*<a[^>]*href="([^"]+)""#)?;
    let mut seen = std::collections::HashSet::new();
    let mut first = 1u64;
    let mut count = 0usize;
    loop {
        progress(0.1, format!("Searching {domain}, page {}", first / 10 + 1));
        let request = || -> Result<String> {
            Ok(ureq::get("https://www.bing.com/search")
                .set("User-Agent", AGENT)
                .timeout(std::time::Duration::from_secs(15))
                .query("q", &format!("site:{domain} {query}"))
                .query("first", &first.to_string())
                .call()?
                .into_string()?)
        };
        let mut attempt = 0;
        let html = loop {
            match request() {
                Ok(html) => break html,
                Err(e) if attempt == 2 => return Err(e),
                Err(_) => {
                    attempt += 1;
                    std::thread::sleep(std::time::Duration::from_secs(attempt));
                }
            }
        };
        let mut pages = Vec::new();
        let mut link_count = 0;
        for cap in links.captures_iter(&html) {
            link_count += 1;
            if let Some(page) = result_page(&cap[1]) {
                if seen.insert(page.to_string()) && belongs(&page, &site) {
                    pages.push(page);
                }
            }
        }
        if link_count == 0 {
            if first == 1 && !html.contains("b_no") {
                return Err("Bing returned no readable results (blocked or page changed)".into());
            }
            break;
        }
        let had_pages = !pages.is_empty();
        // Page and thumbnail requests run concurrently, with a bounded number of workers.
        for chunk in pages.chunks(6) {
            let (tx, rx) = mpsc::channel();
            std::thread::scope(|scope| {
                for page in chunk {
                    let tx = tx.clone();
                    let site = &site;
                    scope.spawn(move || {
                        let _ = tx.send(page_item(page, site, kind, pixels, aspect));
                    });
                }
                drop(tx);
                for item in rx.into_iter().flatten() {
                    emit(item);
                    count += 1;
                }
            });
            progress(0.2, format!("{count} results found"));
        }
        if !had_pages {
            break;
        }
        first += link_count as u64;
    }
    progress(1.0, format!("Search complete · {count} results"));
    Ok(count)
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

pub fn download_playable(source: &str, destination: &Path) -> Result<String> {
    let exe =
        std::env::var_os("PHOTO_FOUNDER_YTDLP").ok_or("yt-dlp is required for video playback")?;
    let template = format!("{}.%(ext)s", destination.display());
    let mut cmd = backend::command(exe);
    cmd.args([
        "--no-warnings",
        "--no-playlist",
        "--no-progress",
        "--no-simulate",
        "--match-filter",
        "!is_live",
        "-f",
        "best[ext=mp4][vcodec^=avc1]/best[ext=mp4]/best",
        "-o",
        &template,
        "--print",
        "after_move:filepath",
        source,
    ]);
    let output = cmd.output()?;
    if !output.status.success() {
        return Err(String::from_utf8_lossy(&output.stderr)
            .trim()
            .to_owned()
            .into());
    }
    let path = String::from_utf8_lossy(&output.stdout)
        .lines()
        .last()
        .ok_or("No playable file was downloaded. Live streams can be opened in the browser.")?
        .to_owned();
    let ffmpeg = backend::tool("ffmpeg");
    let probe = backend::command(&ffmpeg).args(["-i", &path]).output()?;
    let info = String::from_utf8_lossy(&probe.stderr);
    if path.to_ascii_lowercase().ends_with(".mp4") && info.contains("Video: h264") {
        return Ok(path);
    }
    let playable = destination.with_extension("playable.mp4");
    let result = backend::command(ffmpeg)
        .args([
            "-v",
            "error",
            "-y",
            "-i",
            &path,
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "26",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
        ])
        .arg(&playable)
        .output()?;
    if !result.status.success() {
        return Err(String::from_utf8_lossy(&result.stderr)
            .trim()
            .to_owned()
            .into());
    }
    Ok(playable.to_string_lossy().into_owned())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn limits_results_to_selected_domain() {
        let selected = site("example.com").unwrap();
        assert!(belongs(
            &Url::parse("https://images.example.com/a").unwrap(),
            &selected
        ));
        assert!(!belongs(
            &Url::parse("https://example.com.other.org/a").unwrap(),
            &selected
        ));
        assert!(site("").is_err());
    }

    #[test]
    fn applies_resolution_and_aspect_filters() {
        assert!(matches(1920, 1080, 1280 * 720, "Landscape"));
        assert!(!matches(640, 480, 1280 * 720, "Any"));
        assert!(!matches(1920, 1080, 0, "Square"));
        assert!(!matches(0, 0, 1280 * 720, "Any"));
    }
}

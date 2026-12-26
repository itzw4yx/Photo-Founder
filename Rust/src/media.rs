use crate::{backend, clip::Result};
use image::DynamicImage;
use regex::Regex;
use std::{
    io::Read,
    path::Path,
    process::{Command, Stdio},
    sync::atomic::{AtomicBool, Ordering},
};
use url::Url;

#[derive(Clone, Debug)]
pub struct WebItem {
    pub title: String,
    pub page: String,
}

pub fn site_url(input: &str) -> Result<Url> {
    let s = input.trim();
    if s.is_empty() {
        return Err("Please enter a website URL".into());
    }
    let url = Url::parse(&if s.contains("://") {
        s.to_string()
    } else {
        format!("https://{s}")
    })?;
    if !matches!(url.scheme(), "http" | "https") || url.host_str().is_none() {
        return Err("Please enter a valid website URL".into());
    }
    Ok(url)
}

pub fn same_site(page: &Url, site: &Url) -> bool {
    let host = page.host_str().unwrap_or("").trim_start_matches("www.");
    let wanted = site.host_str().unwrap_or("").trim_start_matches("www.");
    !wanted.is_empty() && (host == wanted || host.ends_with(&format!(".{wanted}")))
}

fn unescape(s: &str) -> String {
    s.replace("&amp;", "&")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
}

pub fn web_search(site: &str, query: &str, cancel: &AtomicBool) -> Result<Vec<WebItem>> {
    let site = site_url(site)?;
    let host = site.host_str().ok_or("Missing website host")?;
    let item_re = Regex::new(r"(?s)<item>(.*?)</item>")?;
    let link_re = Regex::new(r"(?s)<link>(.*?)</link>")?;
    let title_re = Regex::new(r"(?s)<title>(.*?)</title>")?;
    let mut items = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for page in 0u64.. {
        if cancel.load(Ordering::Relaxed) {
            break;
        }
        let q = format!("site:{host} {query}");
        let xml = ureq::get("https://www.bing.com/search")
            .timeout(std::time::Duration::from_secs(20))
            .query("q", &q)
            .query("format", "rss")
            .query("first", &(page * 10 + 1).to_string())
            .call()?
            .into_string()?;
        let mut added = 0;
        for cap in item_re.captures_iter(&xml) {
            let item = &cap[1];
            let Some(link) = link_re.captures(item) else {
                continue;
            };
            let link = unescape(&link[1]);
            let Ok(url) = Url::parse(&link) else { continue };
            if !same_site(&url, &site) || !seen.insert(link.clone()) {
                continue;
            }
            let title = title_re
                .captures(item)
                .map(|c| unescape(&c[1]))
                .unwrap_or_else(|| link.clone());
            items.push(WebItem { title, page: link });
            added += 1;
        }
        if added == 0 {
            break;
        }
    }
    Ok(items)
}

pub fn download(url: &str) -> Result<DynamicImage> {
    let response = ureq::get(url)
        .timeout(std::time::Duration::from_secs(20))
        .call()?;
    let mut bytes = Vec::new();
    response
        .into_reader()
        .take(20 * 1024 * 1024)
        .read_to_end(&mut bytes)?;
    Ok(image::load_from_memory(&bytes)?)
}

pub fn web_preview(page: &str) -> Result<DynamicImage> {
    if let Ok(img) = download(page) {
        return Ok(img);
    }
    let html = ureq::get(page)
        .timeout(std::time::Duration::from_secs(20))
        .call()?
        .into_string()?;
    let meta = Regex::new(r"(?is)<meta\b[^>]*>")?;
    let property = Regex::new(r#"(?i)(?:property|name)\s*=\s*["'](?:og:image|twitter:image)["']"#)?;
    let content = Regex::new(r#"(?i)content\s*=\s*["']([^"']+)["']"#)?;
    let base = Url::parse(page)?;
    for tag in meta.find_iter(&html) {
        if property.is_match(tag.as_str()) {
            if let Some(c) = content.captures(tag.as_str()) {
                return download(base.join(&unescape(&c[1]))?.as_str());
            }
        }
    }
    Err("No preview image available on this page".into())
}

pub fn edit_video(
    input: &Path,
    output: &Path,
    start: f64,
    end: f64,
    speed: f64,
    rotate: bool,
    mute: bool,
    quality: u32,
    brightness: f64,
    saturation: f64,
    music: &Path,
) -> Result<()> {
    if input == output {
        return Err("Choose a different output file".into());
    }
    if end > 0.0 && end <= start {
        return Err("End must be after start".into());
    }
    let mut cmd = Command::new(backend::tool("ffmpeg"));
    cmd.args(["-v", "error", "-n", "-ss", &start.to_string(), "-i"])
        .arg(input);
    let has_music = !music.as_os_str().is_empty();
    if has_music {
        cmd.arg("-i").arg(music);
    }
    if end > 0.0 {
        cmd.args(["-t", &(end - start).to_string()]);
    }
    let rotation = if rotate { "transpose=1," } else { "" };
    let filter =
        format!("{rotation}eq=brightness={brightness}:saturation={saturation},setpts=PTS/{speed}");
    cmd.args(["-vf", &filter]);
    if has_music && !mute {
        cmd.args(["-map", "0:v:0", "-map", "1:a:0", "-shortest"]);
    } else if mute {
        cmd.arg("-an");
    } else if (speed - 1.0).abs() > 0.001 {
        // UI restricts speed to the atempo-supported range.
        cmd.args(["-af", &format!("atempo={speed}")]);
    }
    if output
        .extension()
        .and_then(|x| x.to_str())
        .map(|x| x.eq_ignore_ascii_case("gif"))
        .unwrap_or(false)
    {
        cmd.arg("-an");
    } else {
        cmd.args([
            "-c:v",
            "libx264",
            "-crf",
            &quality.to_string(),
            "-pix_fmt",
            "yuv420p",
        ]);
    }
    let result = cmd
        .arg(output)
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .output()?;
    if !result.status.success() {
        return Err(String::from_utf8_lossy(&result.stderr).to_string().into());
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn domain_boundaries() {
        let site = site_url("example.com").unwrap();
        assert!(same_site(
            &Url::parse("https://sub.example.com/a").unwrap(),
            &site
        ));
        assert!(!same_site(
            &Url::parse("https://example.com.other.org").unwrap(),
            &site
        ));
        assert!(site_url("").is_err());
    }
}

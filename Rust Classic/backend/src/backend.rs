use crate::clip::{Clip, Result};
use image::DynamicImage;
use rusqlite::{params, Connection};
use std::{
    fs,
    path::{Path, PathBuf},
    process::Command,
    sync::atomic::{AtomicBool, Ordering},
    time::UNIX_EPOCH,
};

pub fn command(program: impl AsRef<std::ffi::OsStr>) -> Command {
    let mut cmd = Command::new(program);
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    cmd
}

pub fn data_dir() -> PathBuf {
    if let Some(dir) = std::env::var_os("PHOTO_FOUNDER_DATA") {
        let dir = PathBuf::from(dir);
        let _ = fs::create_dir_all(&dir);
        return dir;
    }
    let dir = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join("PhotoFounderRust");
    let _ = fs::create_dir_all(&dir);
    dir
}

pub fn tool(name: &str) -> PathBuf {
    if name == "ffmpeg" {
        if let Some(p) = std::env::var_os("PHOTO_FOUNDER_FFMPEG") {
            return PathBuf::from(p);
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        let local = exe
            .parent()
            .unwrap_or(Path::new("."))
            .join("tools")
            .join(format!("{name}.exe"));
        if local.exists() {
            return local;
        }
    }
    if name == "ffmpeg" {
        if let Some(home) = std::env::var_os("USERPROFILE") {
            let folder = PathBuf::from(home)
                .join("Desktop/Photo Founder/.venv/Lib/site-packages/imageio_ffmpeg/binaries");
            if let Ok(entries) = fs::read_dir(folder) {
                for entry in entries.flatten() {
                    let path = entry.path();
                    if path
                        .extension()
                        .is_some_and(|ext| ext.eq_ignore_ascii_case("exe"))
                        && path
                            .file_name()
                            .is_some_and(|n| n.to_string_lossy().starts_with("ffmpeg-"))
                    {
                        return path;
                    }
                }
            }
        }
    }
    PathBuf::from(name)
}

#[derive(Clone, Debug)]
pub struct Item {
    pub path: String,
    pub kind: String,
    pub width: u32,
    pub height: u32,
    pub score: f32,
}

pub fn connect() -> Result<Connection> {
    let db = Connection::open(data_dir().join("index.sqlite"))?;
    db.execute_batch(
        "PRAGMA journal_mode=WAL;
      CREATE TABLE IF NOT EXISTS media (
      path TEXT PRIMARY KEY, root TEXT NOT NULL, size INTEGER NOT NULL,
      modified INTEGER NOT NULL, kind TEXT NOT NULL, width INTEGER NOT NULL,
      height INTEGER NOT NULL, vector BLOB NOT NULL);
      CREATE INDEX IF NOT EXISTS media_root ON media(root);",
    )?;
    Ok(db)
}

pub fn kind(path: &Path) -> Option<&'static str> {
    match path.extension()?.to_str()?.to_ascii_lowercase().as_str() {
        "jpg" | "jpeg" | "png" | "webp" | "bmp" | "tif" | "tiff" => Some("image"),
        "gif" => Some("gif"),
        "mp4" | "webm" | "mov" | "mkv" | "avi" | "m4v" => Some("video"),
        _ => None,
    }
}

pub fn frame(path: &Path) -> Result<DynamicImage> {
    if kind(path) == Some("video") {
        return video_frame(path, 0.0);
    } else {
        Ok(image::open(path)?)
    }
}

fn video_frame(path: &Path, seconds: f64) -> Result<DynamicImage> {
    let out = command(tool("ffmpeg"))
        .args(["-v", "error", "-ss", &seconds.to_string(), "-i"])
        .arg(path)
        .args(["-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"])
        .output()?;
    if !out.status.success() {
        return Err("FFmpeg video frame could not be read".into());
    }
    Ok(image::load_from_memory(&out.stdout)?)
}

fn sample(path: &Path) -> Result<(u32, u32, Vec<DynamicImage>)> {
    let first = frame(path)?;
    let (w, h) = (first.width(), first.height());
    let mut frames = vec![first.thumbnail(256, 256)];
    if kind(path) == Some("video") {
        let probe = command(tool("ffmpeg")).arg("-i").arg(path).output()?;
        let text = String::from_utf8_lossy(&probe.stderr);
        if let Some(duration) = text
            .split("Duration: ")
            .nth(1)
            .and_then(|s| s.split(',').next())
        {
            let parts: Vec<f64> = duration
                .trim()
                .split(':')
                .filter_map(|s| s.parse().ok())
                .collect();
            if parts.len() == 3 {
                let seconds = parts[0] * 3600.0 + parts[1] * 60.0 + parts[2];
                for t in [seconds / 2.0, (seconds - 0.15).max(0.0)] {
                    if let Ok(img) = video_frame(path, t) {
                        frames.push(img.thumbnail(256, 256));
                    }
                }
            }
        }
    }
    Ok((w, h, frames))
}

fn collect(dir: &Path, files: &mut Vec<PathBuf>, cancel: &AtomicBool, skipped: &mut usize) -> Result<()> {
    for entry in fs::read_dir(dir)? {
        if cancel.load(Ordering::Relaxed) {
            break;
        }
        let entry = match entry {
            Ok(entry) => entry,
            Err(_) => { *skipped += 1; continue; }
        };
        let ft = match entry.file_type() {
            Ok(ft) => ft,
            Err(_) => { *skipped += 1; continue; }
        };
        if ft.is_dir() {
            if collect(&entry.path(), files, cancel, skipped).is_err() {
                *skipped += 1;
            }
        } else if ft.is_file() && kind(&entry.path()).is_some() {
            files.push(entry.path());
        }
    }
    Ok(())
}

pub fn index(
    root: &Path,
    clip: &Clip,
    cancel: &AtomicBool,
    mut progress: impl FnMut(usize, usize, usize),
) -> Result<(usize, usize, usize)> {
    let root = root.canonicalize()?;
    let root_key = root.to_string_lossy().to_string();
    let mut files = Vec::new();
    let mut skipped = 0;
    collect(&root, &mut files, cancel, &mut skipped)?;
    let db = connect()?;
    let total = files.len() + skipped;
    let mut failed = skipped;
    let mut processed = 0;
    for (i, path) in files.iter().enumerate() {
        if cancel.load(Ordering::Relaxed) {
            return Ok((processed, failed, total));
        }
        let p = path.to_string_lossy().to_string();
        let result = (|| -> Result<()> {
            let meta = fs::metadata(path)?;
            let modified = meta.modified()?.duration_since(UNIX_EPOCH)?.as_nanos() as i64;
            let size = meta.len() as i64;
            let unchanged: bool = db.query_row(
                "SELECT EXISTS(SELECT 1 FROM media WHERE path=?1 AND size=?2 AND modified=?3)",
                params![p, size, modified], |r| r.get(0),
            )?;
            if unchanged { return Ok(()); }
            // A changed file must not retain an obsolete embedding if decoding fails.
            db.execute("DELETE FROM media WHERE path=?1", [&p])?;
            let (width, height, frames) = sample(path)?;
            let mut vector = vec![0f32; 512];
            for image in &frames {
                for (a, b) in vector.iter_mut().zip(clip.image(image)?) { *a += b; }
            }
            let norm = vector.iter().map(|x| x * x).sum::<f32>().sqrt().max(1e-12);
            for x in &mut vector { *x /= norm; }
            let bytes: Vec<u8> = vector.iter()
                .flat_map(|x| half::f16::from_f32(*x).to_le_bytes()).collect();
            db.execute("INSERT OR REPLACE INTO media(path,root,size,modified,kind,width,height,vector) VALUES(?1,?2,?3,?4,?5,?6,?7,?8)",
                params![p,root_key,size,modified,kind(path).unwrap_or("image"),width,height,bytes])?;
            Ok(())
        })();
        if result.is_err() { failed += 1; } else { processed += 1; }
        progress(i + 1 + skipped, total, failed);
    }
    if !cancel.load(Ordering::Relaxed) {
        let mut stmt = db.prepare("SELECT path FROM media WHERE root=?1")?;
        let paths = stmt.query_map([&root_key], |r| r.get::<_, String>(0))?
            .collect::<std::result::Result<Vec<_>, _>>()?;
        for p in paths {
            if !Path::new(&p).exists() {
                db.execute("DELETE FROM media WHERE path=?1", [p])?;
            }
        }
    }
    Ok((processed, failed, total))
}

pub fn search(query: Option<&[f32]>, root: &str) -> Result<Vec<Item>> {
    let db = connect()?;
    let root = if root.is_empty() {
        None
    } else {
        Some(
            Path::new(root)
                .canonicalize()
                .unwrap_or_else(|_| PathBuf::from(root)),
        )
    };
    let mut stmt = db.prepare("SELECT path,kind,width,height,vector FROM media")?;
    let rows = stmt.query_map([], |r| {
        Ok((
            r.get::<_, String>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, u32>(2)?,
            r.get::<_, u32>(3)?,
            r.get::<_, Vec<u8>>(4)?,
        ))
    })?;
    let mut results = Vec::new();
    for row in rows {
        let (path, kind, width, height, bytes) = row?;
        if !Path::new(&path).is_file() { continue; }
        if root
            .as_ref()
            .is_some_and(|r| !Path::new(&path).starts_with(r))
        {
            continue;
        }
        let score = query
            .map(|q| {
                q.iter()
                    .zip(bytes.chunks_exact(2))
                    .map(|(a, b)| *a * half::f16::from_le_bytes([b[0], b[1]]).to_f32())
                    .sum()
            })
            .unwrap_or(0.0);
        results.push(Item {
            path,
            kind,
            width,
            height,
            score,
        });
    }
    results.sort_by(|a, b| b.score.total_cmp(&a.score));
    Ok(results)
}

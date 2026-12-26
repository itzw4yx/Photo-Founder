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

pub fn data_dir() -> PathBuf {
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

fn connect() -> Result<Connection> {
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
        "jpg" | "jpeg" | "png" | "webp" => Some("image"),
        "gif" => Some("gif"),
        "mp4" | "webm" | "mov" | "mkv" | "avi" => Some("video"),
        _ => None,
    }
}

pub fn frame(path: &Path) -> Result<DynamicImage> {
    if kind(path) == Some("video") {
        let out = Command::new(tool("ffmpeg"))
            .args(["-v", "error", "-i"])
            .arg(path)
            .args([
                "-frames:v",
                "1",
                "-vf",
                "scale=640:640:force_original_aspect_ratio=decrease",
                "-f",
                "image2pipe",
                "-vcodec",
                "png",
                "-",
            ])
            .output()?;
        if !out.status.success() {
            return Err("FFmpeg video frame could not be read".into());
        }
        Ok(image::load_from_memory(&out.stdout)?)
    } else {
        Ok(image::open(path)?)
    }
}

fn collect(dir: &Path, files: &mut Vec<PathBuf>, cancel: &AtomicBool) -> Result<()> {
    for entry in fs::read_dir(dir)? {
        if cancel.load(Ordering::Relaxed) {
            return Ok(());
        }
        let entry = entry?;
        let ft = entry.file_type()?;
        if ft.is_dir() {
            collect(&entry.path(), files, cancel)?;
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
    mut progress: impl FnMut(String),
) -> Result<()> {
    let root = root.canonicalize()?;
    let root_key = root.to_string_lossy().to_string();
    let mut files = Vec::new();
    collect(&root, &mut files, cancel)?;
    let db = connect()?;
    let total = files.len();
    let mut failed = 0;
    for (i, path) in files.iter().enumerate() {
        if cancel.load(Ordering::Relaxed) {
            return Ok(());
        }
        let p = path.to_string_lossy().to_string();
        let meta = fs::metadata(path)?;
        let modified = meta.modified()?.duration_since(UNIX_EPOCH)?.as_secs() as i64;
        let size = meta.len() as i64;
        let unchanged: bool = db.query_row(
            "SELECT EXISTS(SELECT 1 FROM media WHERE path=?1 AND size=?2 AND modified=?3)",
            params![p, size, modified],
            |r| r.get(0),
        )?;
        if !unchanged {
            let result = (|| -> Result<()> {
                let image = frame(path)?;
                let vector = clip.image(&image)?;
                let bytes: Vec<u8> = vector
                    .iter()
                    .flat_map(|x| half::f16::from_f32(*x).to_le_bytes())
                    .collect();
                db.execute("INSERT OR REPLACE INTO media(path,root,size,modified,kind,width,height,vector) VALUES(?1,?2,?3,?4,?5,?6,?7,?8)",
                    params![p,root_key,size,modified,kind(path).unwrap_or("image"),image.width(),image.height(),bytes])?;
                Ok(())
            })();
            if result.is_err() {
                failed += 1;
            }
        }
        progress(format!("Indexed {}/{} · {} skipped", i + 1, total, failed));
    }
    // Remove entries for files that no longer exist only after a complete scan.
    if !cancel.load(Ordering::Relaxed) {
        let mut stmt = db.prepare("SELECT path FROM media WHERE root=?1")?;
        let paths = stmt
            .query_map([&root_key], |r| r.get::<_, String>(0))?
            .collect::<std::result::Result<Vec<_>, _>>()?;
        for p in paths {
            if !Path::new(&p).exists() {
                db.execute("DELETE FROM media WHERE path=?1", [p])?;
            }
        }
    }
    progress(format!("Finished · {total} files · {failed} skipped"));
    Ok(())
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

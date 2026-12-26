mod backend;
mod clip;
mod render;
mod video;
mod web;
use clip::{Clip, Result};
use serde_json::{json, Value};
use std::{
    io::{self, BufRead, Write},
    path::{Path, PathBuf},
    sync::atomic::AtomicBool,
};

fn emit(v: Value) {
    println!("{v}");
    let _ = io::stdout().flush();
}
fn progress(f: f64, s: String) {
    emit(json!({"event":"progress","fraction":f,"message":s}));
}
fn string<'a>(v: &'a Value, k: &str) -> Result<&'a str> {
    v.get(k)
        .and_then(Value::as_str)
        .ok_or_else(|| format!("Missing {k}").into())
}
fn model<'a>(cache: &'a mut Option<(PathBuf, Clip)>, v: &Value) -> Result<&'a Clip> {
    let path = PathBuf::from(string(v, "model")?);
    if cache.as_ref().map(|(p, _)| p) != Some(&path) {
        progress(0.0, "Loading CLIP model".into());
        *cache = Some((path.clone(), Clip::load(&path)?));
    }
    Ok(&cache.as_ref().unwrap().1)
}
fn import(path: &Path) -> Result<usize> {
    use rusqlite::{params, Connection, OpenFlags};
    use std::time::UNIX_EPOCH;
    if !path.is_file() {
        return Ok(0);
    }
    let old = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    let mut stmt =
        old.prepare("SELECT root,path,kind,size,mtime,width,height,embedding FROM media")?;
    let rows = stmt.query_map([], |r| {
        Ok((
            r.get::<_, String>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, String>(2)?,
            r.get::<_, i64>(3)?,
            r.get::<_, i64>(4)?,
            r.get::<_, u32>(5)?,
            r.get::<_, u32>(6)?,
            r.get::<_, Vec<u8>>(7)?,
        ))
    })?;
    let mut db = backend::connect()?;
    let tx = db.transaction()?;
    let mut count = 0;
    for row in rows {
        let (root, p, kind, size, mtime, w, h, mut bytes) = row?;
        let Ok(meta) = std::fs::metadata(&p) else {
            continue;
        };
        let Ok(modified) = meta
            .modified()
            .and_then(|t| t.duration_since(UNIX_EPOCH).map_err(std::io::Error::other))
        else {
            continue;
        };
        if meta.len() as i64 != size || modified.as_nanos() as i64 != mtime {
            continue;
        }
        if bytes.len() == 2048 {
            bytes = bytes
                .chunks_exact(4)
                .flat_map(|b| {
                    half::f16::from_f32(f32::from_le_bytes([b[0], b[1], b[2], b[3]])).to_le_bytes()
                })
                .collect();
        }
        if bytes.len() != 1024 {
            continue;
        }
        let Ok(p) = Path::new(&p).canonicalize() else {
            continue;
        };
        let root = Path::new(&root)
            .canonicalize()
            .unwrap_or_else(|_| PathBuf::from(root));
        let kind = if kind == "photo" { "image" } else { &kind };
        count+=tx.execute("INSERT OR IGNORE INTO media(path,root,size,modified,kind,width,height,vector) VALUES(?1,?2,?3,?4,?5,?6,?7,?8)",
            params![p.to_string_lossy(),root.to_string_lossy(),size,mtime,kind,w,h,bytes])?;
    }
    tx.commit()?;
    Ok(count)
}
fn handle(v: Value, cache: &mut Option<(PathBuf, Clip)>) -> Result<Value> {
    match string(&v, "op")? {
        "ping" => Ok(json!({"version":1})),
        "release" => {
            *cache = None;
            Ok(Value::Null)
        }
        "import" => Ok(json!({"count":import(Path::new(string(&v,"path")?))?})),
        "index" => {
            let clip = model(cache, &v)?;
            let (done, failed, total) = backend::index(
                Path::new(string(&v, "folder")?),
                clip,
                &AtomicBool::new(false),
                |i, n, _| progress(i as f64 / n.max(1) as f64, format!("Indexed {i}/{n}")),
            )?;
            Ok(json!({"processed":done,"failed":failed,"total":total}))
        }
        "search" => {
            let q = v["query"].as_str().unwrap_or("");
            let vector = if q.trim().is_empty() {
                None
            } else {
                Some(model(cache, &v)?.text(q)?)
            };
            let rows = backend::search(vector.as_deref(), string(&v, "folder")?)?;
            let result: Vec<Value> = rows
                .into_iter()
                .map(|r| {
                    json!({"path":r.path,"kind":if r.kind=="image" {"photo"} else {&r.kind},
                "width":r.width,"height":r.height,"score":r.score})
                })
                .collect();
            Ok(json!(result))
        }
        "render" | "resize" => {
            let w = v["width"].as_u64().ok_or("Missing width")? as u32;
            let h = v["height"].as_u64().ok_or("Missing height")? as u32;
            let bytes = std::fs::read(string(&v, "input")?)?;
            let image = image::RgbaImage::from_raw(w, h, bytes).ok_or("Invalid image buffer")?;
            let image = if v["op"] == "resize" {
                let width = v["target_width"].as_u64().ok_or("Missing width")? as u32;
                let height = v["target_height"].as_u64().ok_or("Missing height")? as u32;
                if width == 0 || height == 0 || width > 16384 || height > 16384 {
                    return Err("Invalid output size".into());
                }
                let resized = image::imageops::resize(
                    &image,
                    width,
                    height,
                    image::imageops::FilterType::Lanczos3,
                );
                if v["sharpen"].as_bool().unwrap_or(false) {
                    image::DynamicImage::ImageRgba8(resized)
                        .unsharpen(1.5, 120)
                        .to_rgba8()
                } else {
                    resized
                }
            } else {
                render::render(image, &v["operations"], &v["values"])?
            };
            std::fs::write(string(&v, "output")?, image.as_raw())?;
            Ok(json!({"width":image.width(),"height":image.height()}))
        }
        "web" | "web_stream" => {
            let streaming = v["op"] == "web_stream";
            let mut rows = Vec::new();
            let count = web::search(
                string(&v, "site")?,
                string(&v, "query")?,
                string(&v, "kind")?,
                v["pixels"].as_u64().unwrap_or(0),
                v["aspect"].as_str().unwrap_or("Any"),
                v["category"].as_str().unwrap_or("videos"),
                progress,
                |item| {
                    if streaming {
                        emit(json!({"event":"item","value":item}));
                    } else {
                        rows.push(item);
                    }
                },
            )?;
            if streaming {
                Ok(json!({"count":count}))
            } else {
                Ok(json!(rows))
            }
        }
        "fetch_image" => {
            let source = string(&v, "source")?;
            let url = url::Url::parse(source)?;
            if !matches!(url.scheme(), "http" | "https") {
                return Err("Invalid image URL".into());
            }
            let bytes = web::fetch(source, 100 * 1024 * 1024)?;
            std::fs::write(string(&v, "output")?, bytes)?;
            Ok(Value::Null)
        }
        "prepare_playback" => Ok(json!(web::download_playable(
            string(&v, "source")?,
            Path::new(string(&v, "destination")?)
        )?)),
        "download" => Ok(json!(web::download(
            string(&v, "source")?,
            Path::new(string(&v, "destination")?)
        )?)),
        "video" => Ok(json!(video::export(
            string(&v, "source")?,
            string(&v, "output")?,
            &v["settings"],
            progress
        )?)),
        _ => Err("Unknown operation".into()),
    }
}
fn main() {
    let stdin = io::stdin();
    let mut cache = None;
    for line in stdin.lock().lines().map_while(std::result::Result::ok) {
        let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let v: Value = serde_json::from_str(&line)?;
            handle(v, &mut cache)
        }));
        match result {
            Ok(Ok(value)) => emit(json!({"event":"result","value":value})),
            Ok(Err(e)) => emit(json!({"event":"error","message":e.to_string()})),
            Err(_) => {
                cache = None;
                emit(json!({"event":"error","message":"Core operation failed"}));
            }
        }
    }
}

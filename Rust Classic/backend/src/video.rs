use crate::{backend, clip::Result};
use serde_json::Value;
use std::{
    fs::OpenOptions,
    io::{BufRead, BufReader, Read},
    process::Stdio,
    time::{SystemTime, UNIX_EPOCH},
};
fn num(s: &Value, k: &str, d: f64) -> f64 {
    s.get(k).and_then(Value::as_f64).unwrap_or(d)
}
fn tempo(mut speed: f64) -> String {
    let mut parts = Vec::new();
    while speed < 0.5 {
        parts.push("atempo=0.5".to_owned());
        speed /= 0.5;
    }
    while speed > 2.0 {
        parts.push("atempo=2".to_owned());
        speed /= 2.0;
    }
    parts.push(format!("atempo={speed}"));
    parts.join(",")
}
pub fn export(
    source: &str,
    output: &str,
    s: &Value,
    mut progress: impl FnMut(f64, String),
) -> Result<String> {
    let start = num(s, "start", 0.0);
    let end = num(s, "end", 0.0);
    let speed = num(s, "speed", 1.0);
    let same_file = matches!(
        (std::fs::canonicalize(source), std::fs::canonicalize(output)),
        (Ok(a), Ok(b)) if a == b
    );
    if end <= start || speed <= 0.0 || source == output || same_file {
        return Err("Invalid video range or output".into());
    }
    let duration = (end - start) / speed;
    let ffmpeg = backend::tool("ffmpeg");
    let probe = backend::command(&ffmpeg).args(["-i", source]).output()?;
    let has_audio = String::from_utf8_lossy(&probe.stderr).contains("Audio:");
    let mut filters = vec![
        format!("setpts={:.12}*PTS", 1.0 / speed),
        format!(
            "eq=brightness={}:contrast={}:saturation={}",
            num(s, "brightness", 0.0),
            num(s, "contrast", 1.0),
            num(s, "saturation", 1.0)
        ),
    ];
    match num(s, "rotation", 0.0) as u32 {
        90 => filters.push("transpose=1".into()),
        180 => {
            filters.push("hflip".into());
            filters.push("vflip".into());
        }
        270 => filters.push("transpose=2".into()),
        _ => {}
    }
    if s["flip_h"].as_bool().unwrap_or(false) {
        filters.push("hflip".into())
    }
    if s["flip_v"].as_bool().unwrap_or(false) {
        filters.push("vflip".into())
    }
    let aspect = s["aspect"].as_str().unwrap_or("Original");
    if let Some((a, b)) = aspect.split_once(':') {
        if let (Ok(a), Ok(b)) = (a.parse::<u32>(), b.parse::<u32>()) {
            if a > 0 && b > 0 {
                filters.push(format!("crop='min(iw,ih*{a}/{b})':'min(ih,iw*{b}/{a})'"));
            }
        }
    }
    let height = num(s, "height", 0.0) as u32;
    if height > 0 {
        filters.push(format!("scale=-2:{height}"))
    }
    filters.push("pad=ceil(iw/2)*2:ceil(ih/2)*2".into());
    let mut cmd = backend::command(ffmpeg);
    cmd.args([
        "-y",
        "-ss",
        &start.to_string(),
        "-t",
        &(end - start).to_string(),
        "-i",
        source,
    ]);
    let music = s["music"].as_str().unwrap_or("");
    let mute = s["mute"].as_bool().unwrap_or(false);
    if !music.is_empty() && !mute {
        cmd.args(["-stream_loop", "-1", "-i", music]);
    }
    if output.to_ascii_lowercase().ends_with(".gif") {
        let graph = format!(
            "[0:v]{},fps=15,split[a][b];[a]palettegen[p];[b][p]paletteuse[v]",
            filters.join(",")
        );
        cmd.args([
            "-filter_complex",
            &graph,
            "-map",
            "[v]",
            "-an",
            "-loop",
            "0",
        ]);
    } else {
        cmd.args(["-vf", &filters.join(","), "-map", "0:v:0"]);
        let audio = format!(
            "{},volume={}",
            tempo(speed),
            num(s, "volume", 100.0) / 100.0
        );
        if mute {
            cmd.arg("-an");
        } else if !music.is_empty() && has_audio {
            let graph=format!("[0:a]{audio}[original];[1:a]volume={}[music];[original][music]amix=inputs=2:duration=first[a]",num(s,"music_volume",100.0)/100.0);
            cmd.args(["-filter_complex", &graph, "-map", "[a]"]);
        } else if !music.is_empty() {
            cmd.args([
                "-map",
                "1:a:0",
                "-af",
                &format!("volume={}", num(s, "music_volume", 100.0) / 100.0),
            ]);
        } else if has_audio {
            cmd.args(["-map", "0:a:0", "-af", &audio]);
        } else {
            cmd.arg("-an");
        }
        cmd.args([
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-crf",
            &(num(s, "crf", 23.0) as u32).to_string(),
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
        ]);
    }
    cmd.args([
        "-t",
        &duration.to_string(),
        "-progress",
        "pipe:1",
        "-nostats",
        output,
    ])
    .stdout(Stdio::piped());
    let stamp = SystemTime::now().duration_since(UNIX_EPOCH)?.as_nanos();
    let err_path =
        std::env::temp_dir().join(format!("photo-founder-{}-{stamp}.log", std::process::id()));
    let err = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&err_path)?;
    cmd.stderr(Stdio::from(err));
    let mut child = cmd.spawn()?;
    if let Some(stdout) = child.stdout.take() {
        for line in BufReader::new(stdout)
            .lines()
            .map_while(std::result::Result::ok)
        {
            if let Some(t) = line.strip_prefix("out_time_us=") {
                if let Ok(us) = t.parse::<f64>() {
                    progress(
                        (us / 1_000_000.0 / duration).clamp(0.0, 0.99),
                        "Rendering video".into(),
                    );
                }
            }
        }
    }
    let status = child.wait()?;
    let mut error = String::new();
    if let Ok(mut f) = std::fs::File::open(&err_path) {
        let _ = f.read_to_string(&mut error);
    }
    let _ = std::fs::remove_file(err_path);
    if !status.success() {
        return Err(error.into());
    }
    progress(1.0, "Export complete".into());
    Ok(output.to_owned())
}

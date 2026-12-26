use crate::clip::Result;
use image::{DynamicImage, Rgba, RgbaImage};
use serde_json::Value;

fn rotate(img: &RgbaImage, degrees: f64) -> RgbaImage {
    let a = degrees.rem_euclid(360.0);
    if a.abs() < 0.00001 {
        return img.clone();
    }
    let d = DynamicImage::ImageRgba8(img.clone());
    if (a - 90.0).abs() < 0.00001 {
        return d.rotate270().to_rgba8();
    }
    if (a - 180.0).abs() < 0.00001 {
        return d.rotate180().to_rgba8();
    }
    if (a - 270.0).abs() < 0.00001 {
        return d.rotate90().to_rgba8();
    }
    let rad = a.to_radians();
    let (s, c) = rad.sin_cos();
    let (w, h) = (img.width() as f64, img.height() as f64);
    let nw = (w * c.abs() + h * s.abs()).ceil() as u32;
    let nh = (w * s.abs() + h * c.abs()).ceil() as u32;
    RgbaImage::from_fn(nw, nh, |x, y| {
        let dx = x as f64 + 0.5 - nw as f64 / 2.0;
        let dy = y as f64 + 0.5 - nh as f64 / 2.0;
        let sx = c * dx - s * dy + w / 2.0 - 0.5;
        let sy = s * dx + c * dy + h / 2.0 - 0.5;
        if sx < 0.0 || sy < 0.0 || sx > w - 1.0 || sy > h - 1.0 {
            return Rgba([0, 0, 0, 0]);
        }
        let x0 = sx.floor() as u32;
        let y0 = sy.floor() as u32;
        let x1 = (x0 + 1).min(img.width() - 1);
        let y1 = (y0 + 1).min(img.height() - 1);
        let fx = sx - x0 as f64;
        let fy = sy - y0 as f64;
        let mut p = [0u8; 4];
        for i in 0..4 {
            let v = img.get_pixel(x0, y0)[i] as f64 * (1.0 - fx) * (1.0 - fy)
                + img.get_pixel(x1, y0)[i] as f64 * fx * (1.0 - fy)
                + img.get_pixel(x0, y1)[i] as f64 * (1.0 - fx) * fy
                + img.get_pixel(x1, y1)[i] as f64 * fx * fy;
            p[i] = v.round().clamp(0.0, 255.0) as u8;
        }
        Rgba(p)
    })
}
fn byte(x: f64) -> u8 {
    x.clamp(0.0, 255.0) as u8
}
fn lum(p: &Rgba<u8>) -> f64 {
    0.299 * p[0] as f64 + 0.587 * p[1] as f64 + 0.114 * p[2] as f64
}
pub fn render(mut img: RgbaImage, ops: &Value, values: &Value) -> Result<RgbaImage> {
    for op in ops.as_array().into_iter().flatten() {
        let a = op.get(0).and_then(Value::as_str).unwrap_or("");
        let v = &op[1];
        match a {
            "rotate" => img = rotate(&img, v.as_f64().unwrap_or(0.0)),
            "flip" => {
                let d = DynamicImage::ImageRgba8(img);
                img = if v.as_str() == Some("h") {
                    d.fliph()
                } else {
                    d.flipv()
                }
                .to_rgba8();
            }
            "crop" => {
                if let Some(r) = v.as_array() {
                    if r.len() == 4 {
                        let w = img.width();
                        let h = img.height();
                        let n = |i: usize, dim: u32| {
                            (r[i].as_f64().unwrap_or(0.0) * dim as f64)
                                .round()
                                .clamp(0.0, dim as f64) as u32
                        };
                        let x = n(0, w).min(w.saturating_sub(1));
                        let y = n(1, h).min(h.saturating_sub(1));
                        let right = n(2, w).max(x + 1).min(w);
                        let bottom = n(3, h).max(y + 1).min(h);
                        img =
                            image::imageops::crop_imm(&img, x, y, right - x, bottom - y).to_image();
                    }
                }
            }
            _ => return Err(format!("Unsupported operation: {a}").into()),
        }
    }
    let get = |key: &str, default: f64| values.get(key).and_then(Value::as_f64).unwrap_or(default);
    let bright = 2f64.powf(get("Exposure", 0.0)) * get("Brightness", 1.0);
    let contrast = get("Contrast", 1.0);
    let saturation = get("Saturation", 1.0);
    let vibrance = get("Vibrance", 1.0);
    let warmth = get("Warmth", 0.0);
    for p in img.pixels_mut() {
        for c in 0..3 {
            p[c] = byte(p[c] as f64 * bright);
        }
    }
    let mean = if img.is_empty() {
        0.0
    } else {
        (img.pixels().map(lum).sum::<f64>() / img.pixels().len() as f64 + 0.5).floor()
    };
    for p in img.pixels_mut() {
        for c in 0..3 {
            p[c] = byte(mean + (p[c] as f64 - mean) * contrast);
        }
        let l = lum(p);
        for c in 0..3 {
            p[c] = byte(l + (p[c] as f64 - l) * saturation);
        }
        if vibrance != 1.0 {
            let max = p[0].max(p[1]).max(p[2]) as f64;
            let min = p[0].min(p[1]).min(p[2]) as f64;
            let sat = if max == 0.0 { 0.0 } else { (max - min) / max };
            let factor = (1.0 + (vibrance - 1.0) * (1.0 - sat)).clamp(0.0, 1.0 / sat.max(0.0001));
            for c in 0..3 {
                p[c] = byte(max - (max - p[c] as f64) * factor);
            }
        }
        p[0] = byte(p[0] as f64 * (1.0 + warmth * 0.2));
        p[2] = byte(p[2] as f64 * (1.0 - warmth * 0.2));
    }
    let sharp = get("Sharpness", 1.0);
    if (sharp - 1.0).abs() > 0.0001 && img.width() > 2 && img.height() > 2 {
        let original = img.clone();
        for y in 1..img.height() - 1 {
            for x in 1..img.width() - 1 {
                for c in 0..3 {
                    let mut sum = 0.0;
                    for dy in 0..3 {
                        for dx in 0..3 {
                            let weight = if dx == 1 && dy == 1 { 5.0 } else { 1.0 };
                            sum += original.get_pixel(x + dx - 1, y + dy - 1)[c] as f64 * weight;
                        }
                    }
                    let smooth = sum / 13.0;
                    let orig = original.get_pixel(x, y)[c] as f64;
                    img.get_pixel_mut(x, y)[c] = byte(smooth + (orig - smooth) * sharp);
                }
            }
        }
    }
    let blur = get("Blur", 0.0);
    if blur > 0.0 {
        img = image::imageops::blur(&img, blur as f32);
    }
    Ok(img)
}

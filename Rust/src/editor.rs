use crate::clip::Result;
use image::{DynamicImage, ImageBuffer, Rgba};
use std::path::Path;

#[derive(Clone, Copy, PartialEq)]
pub struct Settings {
    pub brightness: i32,
    pub contrast: f32,
    pub saturation: f32,
    pub turns: u8,
    pub flip: bool,
    pub crop: f32,
    pub scale: f32,
}
impl Default for Settings {
    fn default() -> Self {
        Self {
            brightness: 0,
            contrast: 0.0,
            saturation: 1.0,
            turns: 0,
            flip: false,
            crop: 0.0,
            scale: 1.0,
        }
    }
}
pub fn apply(source: &DynamicImage, s: Settings) -> DynamicImage {
    let mut img = source.clone();
    for _ in 0..s.turns % 4 {
        img = img.rotate90();
    }
    if s.flip {
        img = img.fliph();
    }
    let (w, h) = (img.width(), img.height());
    let dx = ((w as f32 * s.crop / 200.0) as u32).min(w.saturating_sub(1) / 2);
    let dy = ((h as f32 * s.crop / 200.0) as u32).min(h.saturating_sub(1) / 2);
    img = img.crop_imm(dx, dy, w - 2 * dx, h - 2 * dy);
    let img = img
        .adjust_contrast(s.contrast)
        .brighten(s.brightness)
        .to_rgba8();
    let mut out: ImageBuffer<Rgba<u8>, Vec<u8>> = img;
    for p in out.pixels_mut() {
        let gray = 0.2126 * p[0] as f32 + 0.7152 * p[1] as f32 + 0.0722 * p[2] as f32;
        for c in 0..3 {
            p[c] = (gray + (p[c] as f32 - gray) * s.saturation).clamp(0.0, 255.0) as u8;
        }
    }
    let img = DynamicImage::ImageRgba8(out);
    if (s.scale - 1.0).abs() > 0.001 {
        img.resize_exact(
            (img.width() as f32 * s.scale).max(1.0) as u32,
            (img.height() as f32 * s.scale).max(1.0) as u32,
            image::imageops::FilterType::Lanczos3,
        )
    } else {
        img
    }
}
pub fn save(img: &DynamicImage, settings: Settings, output: &Path) -> Result<()> {
    let result = apply(img, settings);
    if matches!(
        output.extension().and_then(|x| x.to_str()),
        Some("jpg" | "jpeg" | "JPG" | "JPEG")
    ) {
        result.to_rgb8().save(output)?;
    } else {
        result.save(output)?;
    }
    Ok(())
}

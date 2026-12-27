use candle_core::{DType, Device, Tensor};
use candle_nn::VarBuilder;
use candle_transformers::models::clip::{div_l2_norm, ClipConfig, ClipModel};
use image::{imageops, DynamicImage, GenericImageView};
use std::path::Path;
use tokenizers::Tokenizer;

pub type Result<T> = std::result::Result<T, Box<dyn std::error::Error + Send + Sync>>;

pub struct Clip {
    model: ClipModel,
    tokenizer: Tokenizer,
}

impl Clip {
    pub fn load(folder: &Path) -> Result<Self> {
        let weights = folder.join("model.safetensors");
        let tokenizer = Tokenizer::from_file(folder.join("tokenizer.json"))?;
        // The model file must remain unchanged while the memory map is in use.
        let vars =
            unsafe { VarBuilder::from_mmaped_safetensors(&[weights], DType::F32, &Device::Cpu)? };
        let model = ClipModel::new(vars, &ClipConfig::vit_base_patch32())?;
        Ok(Self { model, tokenizer })
    }

    pub fn text(&self, text: &str) -> Result<Vec<f32>> {
        let encoded = self.tokenizer.encode(text, true)?;
        let mut ids = encoded.get_ids().to_vec();
        if ids.len() > 77 {
            ids.truncate(77);
            ids[76] = 49407;
        }
        let input = Tensor::from_vec(ids.clone(), (1, ids.len()), &Device::Cpu)?;
        let vector = div_l2_norm(&self.model.get_text_features(&input)?)?;
        Ok(vector.to_vec2::<f32>()?.remove(0))
    }

    pub fn image(&self, source: &DynamicImage) -> Result<Vec<f32>> {
        let (w, h) = source.dimensions();
        if w == 0 || h == 0 {
            return Err("Empty image".into());
        }
        // Crop before resizing so very wide images never allocate a huge intermediate.
        let side = w.min(h);
        let crop = source.crop_imm((w - side) / 2, (h - side) / 2, side, side)
            .resize_exact(224, 224, imageops::FilterType::CatmullRom)
            .to_rgb8();
        let mean = [0.48145466, 0.4578275, 0.40821073];
        let std = [0.26862954, 0.2613026, 0.2757771];
        let mut pixels = vec![0f32; 3 * 224 * 224];
        for (x, y, p) in crop.enumerate_pixels() {
            for c in 0..3 {
                pixels[c * 224 * 224 + y as usize * 224 + x as usize] =
                    (p[c] as f32 / 255.0 - mean[c]) / std[c];
            }
        }
        let input = Tensor::from_vec(pixels, (1, 3, 224, 224), &Device::Cpu)?;
        let vector = div_l2_norm(&self.model.get_image_features(&input)?)?;
        Ok(vector.to_vec2::<f32>()?.remove(0))
    }
}

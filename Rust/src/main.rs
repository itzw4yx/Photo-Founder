#![cfg_attr(target_os = "windows", windows_subsystem = "windows")]
mod backend;
mod clip;
mod editor;
mod media;

use clip::{Clip, Result};
use eframe::egui::{self, Color32, RichText};
use image::DynamicImage;
use std::{
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc, Arc, Mutex,
    },
    thread,
};

enum Message {
    Progress(String),
    Local(Vec<backend::Item>),
    Web(Vec<media::WebItem>),
    Preview(u64, DynamicImage),
    Photo(DynamicImage),
    Finished(std::result::Result<(), String>),
    PreviewError(u64, String),
}
#[derive(Clone, Copy, PartialEq)]
enum Page {
    Search,
    Photo,
    Video,
}
struct App {
    page: Page,
    online: bool,
    folder: String,
    model: String,
    site: String,
    query: String,
    status: String,
    busy: bool,
    cancel: Arc<AtomicBool>,
    tx: mpsc::Sender<Message>,
    rx: mpsc::Receiver<Message>,
    clip: Arc<Mutex<Option<(PathBuf, Clip)>>>,
    local: Vec<backend::Item>,
    web: Vec<media::WebItem>,
    selected: Option<usize>,
    preview_id: u64,
    preview: Option<egui::TextureHandle>,
    logo: egui::TextureHandle,
    preview_image: Option<DynamicImage>,
    photo_path: String,
    photo: Option<DynamicImage>,
    photo_texture: Option<egui::TextureHandle>,
    settings: editor::Settings,
    last_settings: editor::Settings,
    undo: Vec<editor::Settings>,
    redo: Vec<editor::Settings>,
    video_path: String,
    video_out: String,
    start: f64,
    end: f64,
    speed: f64,
    rotate: bool,
    mute: bool,
    quality: u32,
    brightness: f64,
    saturation: f64,
    music: String,
}
fn texture(ctx: &egui::Context, name: &str, img: &DynamicImage) -> egui::TextureHandle {
    let img = img.thumbnail(1200, 1200).to_rgba8();
    let size = [img.width() as usize, img.height() as usize];
    ctx.load_texture(
        name,
        egui::ColorImage::from_rgba_unmultiplied(size, img.as_raw()),
        egui::TextureOptions::LINEAR,
    )
}
fn model_default() -> String {
    if let Some(p) = std::env::var_os("PHOTO_FOUNDER_MODEL") {
        return p.to_string_lossy().into_owned();
    }
    let mut candidates = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        for parent in exe.ancestors().skip(1).take(5) {
            candidates.push(parent.join("local_model"));
        }
    }
    if let Some(home) = std::env::var_os("USERPROFILE") {
        candidates.push(PathBuf::from(home).join("Desktop/Photo Founder/local_model"));
    }
    candidates
        .into_iter()
        .find(|p| p.join("model.safetensors").exists())
        .unwrap_or_else(|| PathBuf::from("local_model"))
        .to_string_lossy()
        .into_owned()
}
fn with_clip<T>(
    cache: &Arc<Mutex<Option<(PathBuf, Clip)>>>,
    path: &Path,
    f: impl FnOnce(&Clip) -> Result<T>,
) -> Result<T> {
    let mut guard = cache.lock().map_err(|_| "Model lock unavailable")?;
    if guard.as_ref().map(|(p, _)| p.as_path()) != Some(path) {
        *guard = Some((path.to_path_buf(), Clip::load(path)?));
    }
    f(&guard.as_ref().ok_or("Model unavailable")?.1)
}
impl App {
    fn new(cc: &eframe::CreationContext<'_>) -> Self {
        let ctx = &cc.egui_ctx;
        let mut visuals = egui::Visuals::dark();
        visuals.panel_fill = Color32::from_rgb(15, 17, 20);
        visuals.window_fill = Color32::from_rgb(20, 23, 27);
        visuals.selection.bg_fill = Color32::from_rgb(22, 108, 148);
        ctx.set_visuals(visuals);
        let logo_img =
            image::load_from_memory(include_bytes!("../assets/cover.png")).expect("logo");
        let logo = texture(ctx, "logo", &logo_img);
        let (tx, rx) = mpsc::channel();
        Self {
            page: Page::Search,
            online: false,
            folder: String::new(),
            model: model_default(),
            site: String::new(),
            query: String::new(),
            status: "Ready".into(),
            busy: false,
            cancel: Arc::new(AtomicBool::new(false)),
            tx,
            rx,
            clip: Arc::new(Mutex::new(None)),
            local: vec![],
            web: vec![],
            selected: None,
            preview_id: 0,
            preview: None,
            logo,
            preview_image: None,
            photo_path: String::new(),
            photo: None,
            photo_texture: None,
            settings: Default::default(),
            last_settings: Default::default(),
            undo: vec![],
            redo: vec![],
            video_path: String::new(),
            video_out: String::new(),
            start: 0.0,
            end: 0.0,
            speed: 1.0,
            rotate: false,
            mute: false,
            quality: 23,
            brightness: 0.0,
            saturation: 1.0,
            music: String::new(),
        }
    }
    fn job(
        &mut self,
        f: impl FnOnce(mpsc::Sender<Message>, Arc<AtomicBool>) -> Result<()> + Send + 'static,
    ) {
        if self.busy {
            return;
        }
        self.busy = true;
        self.cancel = Arc::new(AtomicBool::new(false));
        let tx = self.tx.clone();
        let cancel = self.cancel.clone();
        thread::spawn(move || {
            let result =
                std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| f(tx.clone(), cancel)))
                    .map_err(|_| "Background task failed".to_string())
                    .and_then(|r| r.map_err(|e| e.to_string()));
            let _ = tx.send(Message::Finished(result));
        });
    }
    fn search(&mut self, index: bool) {
        let folder = self.folder.clone();
        let model = PathBuf::from(&self.model);
        let query = self.query.clone();
        let site = self.site.clone();
        let online = self.online;
        if online && media::site_url(&site).is_err() {
            self.status = "Enter a website URL".into();
            return;
        }
        if index && !Path::new(&folder).is_dir() {
            self.status = "Choose a folder first".into();
            return;
        }
        let cache = self.clip.clone();
        self.status = if index {
            "Loading model…"
        } else {
            "Searching…"
        }
        .into();
        self.selected = None;
        self.preview = None;
        self.preview_image = None;
        self.preview_id += 1;
        self.job(move |tx, cancel| {
            if online {
                let items = media::web_search(&site, &query, &cancel)?;
                let _ = tx.send(Message::Web(items));
            } else {
                if index {
                    with_clip(&cache, &model, |clip| {
                        backend::index(Path::new(&folder), clip, &cancel, |s| {
                            let _ = tx.send(Message::Progress(s));
                        })
                    })?;
                }
                let vector = if query.trim().is_empty() {
                    None
                } else {
                    Some(with_clip(&cache, &model, |clip| clip.text(&query))?)
                };
                let items = backend::search(vector.as_deref(), &folder)?;
                let _ = tx.send(Message::Local(items));
            }
            Ok(())
        });
    }
    fn select(&mut self, i: usize) {
        self.selected = Some(i);
        self.preview = None;
        self.preview_image = None;
        self.preview_id += 1;
        let id = self.preview_id;
        let tx = self.tx.clone();
        let local = if !self.online {
            self.local.get(i).map(|x| x.path.clone())
        } else {
            None
        };
        let web = if self.online {
            self.web.get(i).map(|x| x.page.clone())
        } else {
            None
        };
        thread::spawn(move || {
            let result = if let Some(p) = local {
                backend::frame(Path::new(&p))
            } else if let Some(p) = web {
                media::web_preview(&p)
            } else {
                return;
            };
            let _ = tx.send(match result {
                Ok(img) => Message::Preview(id, img),
                Err(e) => Message::PreviewError(id, e.to_string()),
            });
        });
    }
    fn open_photo(&mut self, p: String) {
        self.photo_path = p.clone();
        self.photo = None;
        self.photo_texture = None;
        self.settings = Default::default();
        self.last_settings = Default::default();
        self.page = Page::Photo;
        self.undo.clear();
        self.redo.clear();
        self.status = "Loading photo…".into();
        self.job(move |tx, _| {
            let img = image::open(p)?;
            let _ = tx.send(Message::Photo(img));
            Ok(())
        });
    }
    fn receive(&mut self, ctx: &egui::Context) {
        while let Ok(msg) = self.rx.try_recv() {
            match msg {
                Message::Progress(s) => self.status = s,
                Message::Local(items) => {
                    self.local = items;
                    self.web.clear();
                }
                Message::Web(items) => {
                    self.web = items;
                    self.local.clear();
                }
                Message::Preview(id, img) if id == self.preview_id => {
                    self.preview = Some(texture(ctx, "preview", &img));
                    self.preview_image = Some(img);
                }
                Message::PreviewError(id, e) if id == self.preview_id => {
                    self.status = format!("Preview unavailable: {e}")
                }
                Message::Photo(img) => {
                    self.photo_texture = Some(texture(ctx, "photo", &img));
                    self.photo = Some(img);
                }
                Message::Finished(r) => {
                    self.busy = false;
                    self.status = match r {
                        Ok(()) => "Done".into(),
                        Err(e) => format!("Error: {e}"),
                    };
                }
                _ => {}
            }
        }
        if self.busy {
            ctx.request_repaint_after(std::time::Duration::from_millis(100));
        }
    }
    fn search_ui(&mut self, ui: &mut egui::Ui) {
        ui.heading("Media search");
        ui.horizontal(|ui| {
            if ui.selectable_label(!self.online, "Local AI").clicked() {
                self.online = false;
                self.selected = None;
                self.preview = None;
                self.preview_image = None;
                self.preview_id += 1;
            }
            if ui.selectable_label(self.online, "Online web").clicked() {
                self.online = true;
                self.selected = None;
                self.preview = None;
                self.preview_image = None;
                self.preview_id += 1;
            }
        });
        ui.separator();
        if self.online {
            ui.label("Website URL");
            ui.text_edit_singleline(&mut self.site);
        } else {
            ui.label("Media folder");
            ui.horizontal(|ui| {
                ui.text_edit_singleline(&mut self.folder);
                if ui.button("Browse").clicked() {
                    if let Some(p) = rfd::FileDialog::new().pick_folder() {
                        self.folder = p.display().to_string();
                    }
                }
            });
            ui.label("CLIP model folder");
            ui.horizontal(|ui| {
                ui.text_edit_singleline(&mut self.model);
                if ui.button("Browse").clicked() {
                    if let Some(p) = rfd::FileDialog::new().pick_folder() {
                        self.model = p.display().to_string();
                    }
                }
                if ui
                    .add_enabled(!self.busy, egui::Button::new("Release model"))
                    .clicked()
                {
                    if let Ok(mut cache) = self.clip.lock() {
                        *cache = None;
                        self.status = "Model released".into();
                    }
                }
            });
        }
        ui.label("Search prompt");
        let enter = ui.text_edit_singleline(&mut self.query).lost_focus()
            && ui.input(|i| i.key_pressed(egui::Key::Enter));
        ui.horizontal(|ui| {
            if ui
                .add_enabled(!self.busy, egui::Button::new("Search"))
                .clicked()
                || (enter && !self.busy)
            {
                self.search(false);
            }
            if !self.online
                && ui
                    .add_enabled(!self.busy, egui::Button::new("Index folder"))
                    .clicked()
            {
                self.search(true);
            }
            if self.busy && ui.button("Cancel").clicked() {
                self.cancel.store(true, Ordering::Relaxed);
            }
        });
        ui.separator();
        let count = if self.online {
            self.web.len()
        } else {
            self.local.len()
        };
        ui.label(format!("{count} results"));
        ui.columns(2, |cols| {
            egui::ScrollArea::vertical()
                .id_salt("results")
                .max_height(380.0)
                .show(&mut cols[0], |ui| {
                    for i in 0..count {
                        let label = if self.online {
                            self.web[i].title.clone()
                        } else {
                            let x = &self.local[i];
                            format!(
                                "{} · {} · {}×{} · {:.3}",
                                Path::new(&x.path)
                                    .file_name()
                                    .unwrap_or_default()
                                    .to_string_lossy(),
                                x.kind,
                                x.width,
                                x.height,
                                x.score
                            )
                        };
                        if ui
                            .selectable_label(self.selected == Some(i), label)
                            .clicked()
                        {
                            self.select(i);
                        }
                    }
                });
            if let Some(tex) = &self.preview {
                let size = tex.size_vec2();
                let scale = (cols[1].available_width() / size.x)
                    .min(300.0 / size.y)
                    .min(1.0);
                cols[1].image((tex.id(), size * scale));
            } else {
                cols[1].label("Select a result to preview");
            }
            if let Some(i) = self.selected {
                if !self.online {
                    if let Some(item) = self.local.get(i) {
                        let p = item.path.clone();
                        let kind = item.kind.clone();
                        if cols[1].button("Open").clicked() {
                            open_external(&p);
                        }
                        if kind == "image" || kind == "gif" {
                            if cols[1].button("Edit image").clicked() && !self.busy {
                                self.open_photo(p.clone());
                            }
                        }
                        if kind == "video" && cols[1].button("Edit video").clicked() {
                            self.video_path = p;
                            self.page = Page::Video;
                        }
                    }
                } else if let Some(item) = self.web.get(i) {
                    if cols[1].button("Open page").clicked() {
                        open_external(&item.page);
                    }
                    if cols[1]
                        .add_enabled(
                            self.preview_image.is_some() && !self.busy,
                            egui::Button::new("Edit preview image"),
                        )
                        .clicked()
                    {
                        if let Some(img) = self.preview_image.clone() {
                            self.photo_path = item.page.clone();
                            self.photo_texture = self.preview.clone();
                            self.photo = Some(img);
                            self.settings = Default::default();
                            self.last_settings = Default::default();
                            self.undo.clear();
                            self.redo.clear();
                            self.page = Page::Photo;
                        }
                    }
                }
            }
        });
    }
    fn photo_ui(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        ui.heading("Photo editor");
        if ui
            .add_enabled(!self.busy, egui::Button::new("Open image"))
            .clicked()
        {
            if let Some(p) = rfd::FileDialog::new()
                .add_filter("Images", &["png", "jpg", "jpeg", "webp", "gif"])
                .pick_file()
            {
                self.open_photo(p.display().to_string());
            }
        }
        ui.label(&self.photo_path);
        if self.photo.is_none() {
            return;
        }
        ui.add(egui::Slider::new(&mut self.settings.brightness, -100..=100).text("Brightness"));
        ui.add(egui::Slider::new(&mut self.settings.contrast, -80.0..=80.0).text("Contrast"));
        ui.add(egui::Slider::new(&mut self.settings.saturation, 0.0..=2.0).text("Saturation"));
        ui.add(egui::Slider::new(&mut self.settings.crop, 0.0..=80.0).text("Center crop %"));
        ui.add(egui::Slider::new(&mut self.settings.scale, 0.25..=2.0).text("Resize"));
        ui.horizontal(|ui| {
            if ui.button("Rotate").clicked() {
                self.settings.turns = (self.settings.turns + 1) % 4;
            }
            ui.checkbox(&mut self.settings.flip, "Flip");
            if ui.button("Reset").clicked() {
                self.settings = Default::default();
            }
            if ui
                .add_enabled(!self.undo.is_empty(), egui::Button::new("Undo"))
                .clicked()
            {
                if let Some(s) = self.undo.pop() {
                    self.redo.push(self.settings);
                    self.settings = s;
                    self.last_settings = s;
                    self.refresh_photo(ctx);
                }
            }
            if ui
                .add_enabled(!self.redo.is_empty(), egui::Button::new("Redo"))
                .clicked()
            {
                if let Some(s) = self.redo.pop() {
                    self.undo.push(self.settings);
                    self.settings = s;
                    self.last_settings = s;
                    self.refresh_photo(ctx);
                }
            }
            if ui
                .add_enabled(!self.busy, egui::Button::new("Export"))
                .clicked()
            {
                if let Some(p) = rfd::FileDialog::new()
                    .add_filter("PNG", &["png"])
                    .add_filter("JPEG", &["jpg"])
                    .add_filter("WebP", &["webp"])
                    .set_file_name("edited.png")
                    .save_file()
                {
                    let img = self.photo.as_ref().unwrap().clone();
                    let settings = self.settings;
                    self.status = "Exporting…".into();
                    self.job(move |_, _| {
                        editor::save(&img, settings, &p)?;
                        Ok(())
                    });
                }
            }
        });
        if self.settings != self.last_settings {
            self.undo.push(self.last_settings);
            if self.undo.len() > 100 {
                self.undo.remove(0);
            }
            self.redo.clear();
            self.refresh_photo(ctx);
            self.last_settings = self.settings;
        }
        if let Some(tex) = &self.photo_texture {
            let size = tex.size_vec2();
            let k = (ui.available_width() / size.x).min(320.0 / size.y).min(1.0);
            ui.image((tex.id(), size * k));
        }
    }
    fn refresh_photo(&mut self, ctx: &egui::Context) {
        if let Some(img) = &self.photo {
            let small = img.thumbnail(900, 900);
            let mut s = self.settings;
            s.scale = 1.0;
            self.photo_texture = Some(texture(ctx, "edited", &editor::apply(&small, s)));
        }
    }
    fn video_ui(&mut self, ui: &mut egui::Ui) {
        ui.heading("Video editor");
        ui.label("Input");
        ui.horizontal(|ui| {
            ui.text_edit_singleline(&mut self.video_path);
            if ui.button("Browse").clicked() {
                if let Some(p) = rfd::FileDialog::new()
                    .add_filter("Video", &["mp4", "webm", "mov", "mkv", "avi"])
                    .pick_file()
                {
                    self.video_path = p.display().to_string();
                }
            }
        });
        ui.label("Output (MP4 or GIF)");
        ui.horizontal(|ui| {
            ui.text_edit_singleline(&mut self.video_out);
            if ui.button("Save as").clicked() {
                if let Some(p) = rfd::FileDialog::new()
                    .set_file_name("edited.mp4")
                    .save_file()
                {
                    self.video_out = p.display().to_string();
                }
            }
        });
        ui.add(
            egui::DragValue::new(&mut self.start)
                .range(0.0..=86400.0)
                .speed(0.1)
                .prefix("Start (s) "),
        );
        ui.add(
            egui::DragValue::new(&mut self.end)
                .range(0.0..=86400.0)
                .speed(0.1)
                .prefix("End (s, 0 = full) "),
        );
        ui.add(egui::Slider::new(&mut self.speed, 0.5..=2.0).text("Speed"));
        ui.add(egui::Slider::new(&mut self.quality, 16..=35).text("Quality (CRF)"));
        ui.add(egui::Slider::new(&mut self.brightness, -0.5..=0.5).text("Brightness"));
        ui.add(egui::Slider::new(&mut self.saturation, 0.0..=2.0).text("Saturation"));
        ui.checkbox(&mut self.rotate, "Rotate 90°");
        ui.checkbox(&mut self.mute, "Mute");
        ui.horizontal(|ui| {
            ui.label("Music");
            ui.text_edit_singleline(&mut self.music);
            if ui.button("Browse").clicked() {
                if let Some(p) = rfd::FileDialog::new().pick_file() {
                    self.music = p.display().to_string();
                }
            }
            if ui.button("Clear").clicked() {
                self.music.clear();
            }
        });
        if ui
            .add_enabled(
                !self.busy && !self.video_path.is_empty() && !self.video_out.is_empty(),
                egui::Button::new("Export video"),
            )
            .clicked()
        {
            let input = PathBuf::from(&self.video_path);
            let output = PathBuf::from(&self.video_out);
            let (start, end, speed, rotate, mute, quality) = (
                self.start,
                self.end,
                self.speed,
                self.rotate,
                self.mute,
                self.quality,
            );
            let (brightness, saturation, music) =
                (self.brightness, self.saturation, PathBuf::from(&self.music));
            self.status = "Exporting video…".into();
            self.job(move |_, _| {
                media::edit_video(
                    &input, &output, start, end, speed, rotate, mute, quality, brightness,
                    saturation, &music,
                )
            });
        }
        ui.label("Video editing requires FFmpeg on PATH or in the tools folder.");
    }
}
fn open_external(path: &str) {
    #[cfg(target_os = "windows")]
    {
        let _ = std::process::Command::new("rundll32")
            .args(["url.dll,FileProtocolHandler", path])
            .spawn();
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = std::process::Command::new("xdg-open").arg(path).spawn();
    }
}
impl eframe::App for App {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        self.receive(ctx);
        egui::TopBottomPanel::top("header").show(ctx, |ui| {
            ui.add_space(8.0);
            ui.horizontal(|ui| {
                ui.image((self.logo.id(), egui::vec2(34.0, 34.0)));
                ui.label(RichText::new("Photo Founder").strong().size(21.0));
                ui.separator();
                ui.selectable_value(&mut self.page, Page::Search, "Search");
                ui.selectable_value(&mut self.page, Page::Photo, "Photo editor");
                ui.selectable_value(&mut self.page, Page::Video, "Video editor");
            });
            ui.add_space(8.0);
        });
        egui::TopBottomPanel::bottom("status").show(ctx, |ui| {
            ui.horizontal(|ui| {
                if self.busy {
                    ui.add(egui::Spinner::new().size(16.0));
                }
                ui.label(&self.status);
            });
        });
        egui::CentralPanel::default().show(ctx, |ui| {
            ui.add_space(10.0);
            egui::ScrollArea::vertical().show(ui, |ui| match self.page {
                Page::Search => self.search_ui(ui),
                Page::Photo => self.photo_ui(ui, ctx),
                Page::Video => self.video_ui(ui),
            });
        });
    }
}
fn main() -> eframe::Result<()> {
    if std::env::args().nth(1).as_deref() == Some("--self-test") {
        let result = (|| -> Result<()> {
            let folder = PathBuf::from(std::env::args().nth(2).ok_or("Pass model folder")?);
            let model = Clip::load(&folder)?;
            let text = model.text("a photograph of a cat")?;
            let sample = DynamicImage::new_rgb8(224, 224);
            let image = model.image(&sample)?;
            if text.len() != 512
                || image.len() != 512
                || text.iter().chain(image.iter()).any(|x| !x.is_finite())
            {
                return Err("Invalid embedding".into());
            }
            Ok(())
        })();
        let report = match result {
            Ok(()) => "CLIP self-test passed".to_string(),
            Err(e) => format!("CLIP self-test failed: {e}"),
        };
        if let Some(path) = std::env::args().nth(3) {
            let _ = std::fs::write(path, &report);
        }
        println!("{report}");
        return Ok(());
    }
    let img = image::load_from_memory(include_bytes!("../assets/cover.png"))
        .expect("logo")
        .to_rgba8();
    let icon = egui::IconData {
        rgba: img.as_raw().clone(),
        width: img.width(),
        height: img.height(),
    };
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1080.0, 740.0])
            .with_icon(icon),
        ..Default::default()
    };
    eframe::run_native(
        "Photo Founder",
        options,
        Box::new(|cc| Ok(Box::new(App::new(cc)))),
    )
}

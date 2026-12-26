# Photo Founder Classic + Rust

## Başlatma

`photo-founder.exe` dosyasını açın. Arayüz, eski Photo Founder sürümündeki PySide6 bileşenlerini, görselleri, stil dosyasını ve animasyonları kullanır. Eski uygulama ve verileri değiştirilmez.

Bu paket arayüz için eski Photo Founder klasöründeki `.venv` ortamını kullanır. Paketi başka bir yere taşırsanız `PHOTO_FOUNDER_PYTHON` değişkenine PySide6, Pillow, NumPy, requests, imageio-ffmpeg, OpenCV ve yt-dlp kurulu ortamın `pythonw.exe` yolunu yazın. Arka plan kaldırma için rembg ve uygun ONNX modeli de gerekir.

## Rust çekirdeği

- CLIP ile yerel indeksleme ve metin araması, SQLite kayıtları
- Siteye bağlı web araması ve önizleme hazırlama
- Fotoğraf ayarları, döndürme, kırpma ve ölçekleme
- FFmpeg ile video dışa aktarma

Model eski `local_model` klasöründen bulunur. `PHOTO_FOUNDER_MODEL` ile değiştirilebilir. Yeni indeks `%LOCALAPPDATA%\\PhotoFounderClassicRust` altında tutulur. Uyumlu eski Pro indeks kayıtları salt okunur kaynaktan içe aktarılır.

Qt çizimi, oynatma ve arayüz bağlantıları Python/PySide6 ile çalışır. Arka plan kaldırma mevcut rembg uygulamasını kullanır. FFmpeg ve yt-dlp ayrı araçlardır, mevcut ortamdan bulunur. Rust CLIP şu anda CPU kullanır.

## Kaynaktan derleme

~~~powershell
cd backend
cargo build --release --locked
~~~

`target/release/photo-founder.exe` başlatıcı, `target/release/photo-founder-core.exe` Rust servisi olur. Başlatıcıyı paket köküne, servisi `bin` klasörüne kopyalayın. `ui` klasörünü koruyun.

## Kontrol

Eski ortamın Python çalıştırıcısıyla `smoke.py` dosyasını çalıştırmak Qt ekranlarını, indeksleme ve aramayı, fotoğraf işlemesini kontrol eder. Model dosyalarının erişilebilir olması gerekir.

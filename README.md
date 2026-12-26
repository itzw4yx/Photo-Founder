<div align="center">
  <img src="Rust%20Classic/ui/assets/cover.png" width="100" alt="Photo Founder logosu" />
  <h1>Photo Founder</h1>
  <p>Fotoğraf ve video keşfi, yerel AI araması ve düzenleme için masaüstü uygulaması.</p>
</div>

## Özellikler

- Yerel klasörleri indeksleme ve metinle medya arama
- Siteye özel çevrimiçi fotoğraf ve video araması
- Fotoğraf düzenleme, arka plan kaldırma ve büyütme
- Video kırpma, görüntü ayarları ve dışa aktarma

## Başlangıç

Windows üzerinde Python 3.12 ile proje kökünde

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
& ".\Rust Classic\photo-founder.exe"
~~~

Yerel AI araması için CLIP model dosyalarını `local_model` klasörüne yerleştirin. Model dosyaları depoya dahil edilmez.

## Proje yapısı

- `Rust Classic/ui` — PySide6 arayüzü
- `Rust Classic/backend` — Rust çekirdeği

Rust testlerini çalıştırmak için

~~~powershell
cargo test --release --locked --manifest-path "Rust Classic/backend/Cargo.toml"
~~~

# Photo Founder

Güncel uygulama Rust Classic klasöründedir.

## Çalıştırma

Rust Classic/photo-founder.exe dosyasını açın.

Python 3.12 ve bağımlılıklar için proje kökünde

    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt

Yerel AI indeksleme için CLIP modelini local_model klasörüne yerleştirin. Model dosyaları Git deposuna eklenmez.

## Geliştirme

Rust kaynakları Rust Classic/backend, PySide6 arayüzü Rust Classic/ui içindedir.

    cargo build --release --locked --manifest-path "Rust Classic/backend/Cargo.toml"
    cargo test --release --locked --manifest-path "Rust Classic/backend/Cargo.toml"

Uygulama testi için

    .\.venv\Scripts\python.exe "Rust Classic/smoke.py"

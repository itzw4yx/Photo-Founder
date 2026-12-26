<div align="center">
  <img src="Rust%20Classic/ui/assets/cover.png" width="100" alt="Photo Founder logo" />
  <h1>Photo Founder</h1>
  <p>A desktop app for discovering and editing photos and videos with local AI search.</p>
</div>

## Features

- Index local folders and search media with text
- Search photos and videos on selected websites
- Edit photos, remove backgrounds, and upscale images
- Trim videos, adjust image settings, and export

## Getting started

On Windows, with Python 3.12, run the following from the project root

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
& ".\Rust Classic\photo-founder.exe"
~~~

For local AI search, place the CLIP model files in `local_model`. Model files are excluded from the repository.

## Project structure

- `Rust Classic/ui` — PySide6 interface
- `Rust Classic/backend` — Rust core

Run the Rust tests with

~~~powershell
cargo test --release --locked --manifest-path "Rust Classic/backend/Cargo.toml"
~~~

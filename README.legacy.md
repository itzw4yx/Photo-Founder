<div align="center">

<img src="assets/cover.png" alt="Photo Founder logo" width="160">

# Photo Founder

Local AI media search, site-specific web discovery, and photo and video editing.

</div>

## Features

- Index local images, GIFs and videos with CLIP and search by description.
- Search a specified website for images or videos. Results are restricted to pages from that site, although their media may be hosted on a CDN.
- Filter by media type, resolution and aspect ratio.
- Edit photos with brightness, contrast, rotation, black-and-white, upscaling and background removal.
- Edit videos with trimming, rotation, brightness, contrast, resizing and audio removal. Export MP4 or GIF.
- Preview results and load additional cards while scrolling.

## Installation

Use Python 3.12 and create a virtual environment in the project folder.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install PySide6 pillow sentence-transformers torch numpy requests rembg onnxruntime ddgs yt-dlp opencv-python imageio-ffmpeg
python app.py
```

The first AI index may download the CLIP model. To save it locally for offline use, run this once while connected to the internet.

```powershell
python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('clip-ViT-B-32').save('./local_model')"
```

Select a folder and run **Quick Index** before searching local media. Use **Online (Web)** with a website URL to search that site. Select **Edit** on a result to open the corresponding studio.

## Data and dependencies

Settings and the SQLite index use the PhotoFounder directory under Windows Local AppData, or existing project copies when no local copies exist. The application uses internet services for online search and downloads. Video editing uses FFmpeg through imageio-ffmpeg. CUDA is used when the installed PyTorch build and GPU support it.

Search providers and individual websites may limit available results. Online editing requires a downloadable video. The project currently runs from Python source.

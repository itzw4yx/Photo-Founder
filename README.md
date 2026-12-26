<div align="center">
<img src="assets/cover.png" width="112" alt="Photo Founder logo">
<h1>Photo Founder</h1>
<p>Yerel AI keşfi, siteye özel medya araması ve fotoğraf/video stüdyosu.</p>
</div>

## Çalıştırma

Python 3.12 kullanın. Proje klasöründe

~~~powershell
python -m pip install -r requirements.txt
python app.py
~~~

İlk indekslemede CLIP modeli indirilebilir. `local_model` klasörü varsa yerel model kullanılır. CUDA destekli PyTorch kurulmuşsa GPU otomatik seçilir.

## Arayüz

Varsayılan uygulama koyu temalı klasik arayüzü, hareketli düğmeleri, sayfa geçişlerini ve sıvı ilerleme efektlerini kullanır. Siyah çerçeveli logo şeffaf arka planla sunulur. Fotoğraf düzenleyicide **Advanced Photo Studio**, video kartlarında **Edit** gelişmiş araçları açar.

## Modüller

| Dosya | Görev |
| --- | --- |
| `app.py` | Başlatıcı ve klasik arayüz bağlantıları |
| `legacy_app.py` | Klasik PySide6 arayüzü ve animasyonlar |
| `backend_bridge.py` | Arayüz ile modüler arka uç arasındaki uyarlayıcılar |
| `ai_engine.py` | CLIP, artımlı indeks ve arama |
| `database.py` | SQLite kayıtları |
| `web_scraper.py` | Siteye özel arama ve indirme |
| `photo_studio.py`, `video_studio.py` | Gelişmiş düzenleme ve dışa aktarma |
| `workers.py`, `ui_widgets.py`, `styles.qss` | Görevler ve alternatif Pro arayüz bileşenleri |

Eski indeks kayıtları uygun olduğunda Pro indeksine kopyalanır. Kaynak veritabanı korunur. Web sonuçları sağlayıcıya ve sitenin sunduğu verilere bağlıdır.

## Test

~~~powershell
python -m unittest discover -s tests -v
~~~

Çekirdek testler gerçek CLIP modelini indirmeden çalışır. Video dışa aktarma için imageio-ffmpeg kullanılır.

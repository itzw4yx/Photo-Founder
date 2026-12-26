# Photo Founder — Rust

Windows masaüstü uygulaması. Arayüz egui/Glow, yerel indeks SQLite, CLIP çıkarımı Candle ile çalışır. Python, PyTorch ve Qt çalışma zamanı gerekmez.

## Başlatma

Derlenmiş sürümde `photo-founder.exe` dosyasını açın. Kaynaktan derlemek için Rust ve Windows C++ derleme araçları gerekir.

~~~powershell
cargo build --release --locked
.\target\release\photo-founder.exe
~~~

## Yerel arama

1. **Local AI** bölümünde medya klasörünü seçin.
2. **CLIP model folder** alanına `model.safetensors` ve `tokenizer.json` içeren CLIP ViT-B/32 klasörünü girin. Uygulama eski Photo Founder klasöründeki `local_model` dizinini de otomatik arar. `PHOTO_FOUNDER_MODEL` ortam değişkeni ile yol belirtilebilir.
3. **Index folder** ile ilk taramayı yapın. Sonraki taramalarda boyut ve değiştirilme zamanı aynı olan dosyalar yeniden işlenmez.
4. Metin girip **Search** düğmesine basın. Boş sorgu indekslenen dosyaları listeler.

İndeks `%LOCALAPPDATA%\PhotoFounderRust\index.sqlite` dosyasına yazılır. Eski Python indeksi değiştirilmez. Video indekslemesi ilk kareyi kullanır ve FFmpeg gerektirir. GIF için ilk kare kullanılır. Model CPU üzerinde çalışır ve yaklaşık 605 MB model dosyasına ek çalışma belleği gerektirir.

## Web ve düzenleme

**Online web** bölümünde bir site adresi ve sorgu girin. Sonuçlar Bing RSS üzerinden alınır ve seçilen alan adı ile alt alan adlarıyla sınırlandırılır. Sağlayıcının sonuçları ve sitelerin önizleme etiketleri değişebilir. Önizleme sunmayan sayfalarda yalnızca bağlantı açılabilir.

**Photo editor** parlaklık, kontrast, doygunluk, merkezden kırpma, döndürme, yansıtma, boyutlandırma, geri al/yinele ve PNG/JPEG/WebP dışa aktarma sunar. GIF açıldığında ilk kare düzenlenir.

**Video editor** yerel video kesme, hız, döndürme, parlaklık, doygunluk, ses kapatma, müzik ekleme ve MP4/GIF dışa aktarma sunar. FFmpeg ayrı bir çalıştırılabilir dosyadır. PATH üzerinde bulundurun, uygulamanın yanındaki `tools\ffmpeg.exe` konumuna koyun veya `PHOTO_FOUNDER_FFMPEG` değişkenini tam dosya yoluna ayarlayın. Eski Photo Founder kurulumundaki FFmpeg de otomatik bulunabilir. FFmpeg dağıtıma dahil değildir.

## Doğrulama

~~~powershell
cargo test --locked
.\target\release\photo-founder.exe --self-test C:\path\to\local_model C:\path\to\report.txt
~~~

Model testi metin ve görüntü vektörlerini üretir. Sonuç rapor dosyasına yazılır.

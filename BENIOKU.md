# Video Studio

RelayVSR, MiniMax H3 LipSync ve SCAIL2 tek pencerede. (English below)

## Çalıştırma
1. ComfyUI'yi açın.
2. `calistir.bat` dosyasına çift tıklayın (ilk seferde gerekli paketleri kurar).
3. `ffmpeg.exe` ve `ffprobe.exe` PATH'te değilse bu klasöre koyun.

`.exe` yapmak için `compile.bat`.

## Kullanım
- Soldan aracı seçin, dosyaları ekleyin, **Kuyruğa ekle**'ye basın.
- Tüm işler tek kuyrukta sırayla çalışır. **Durdur** kuyruğu bekletir, **Devam et** kaldığı yerden sürdürür.
- Program kapanıp açıldığında kuyruk durur; **Kuyruğu başlat** ile devam edin.
- Karakter değiştirmede önce **Kısa deneme** yapın; tam üretim denenmiş parçaları tekrar üretmez.
- Dil: Ayarlar > Dil.

## Eski programlardan farklar
- Eski programların ayarları (düzenlediğiniz şablonlar, düğüm ID'leri) aktarılmaz.
- Aynı videoda iki araç kullanılırsa çalışma klasörleri ayrılır (`_upscale_work`, `_swap_work`).
- Canlandırma çıktıları `outputs/` klasörüne gider. Diğerleri videonun yanına kaydedilir.

---

## English
Start ComfyUI, then run `calistir.bat` (installs the packages and starts the app). Put `ffmpeg.exe` and
`ffprobe.exe` in this folder if they are not in PATH. `compile.bat` builds an exe. Pick a tool, add files,
press **Add to queue**. Change the language under Settings. Settings from the three old programs are not imported.

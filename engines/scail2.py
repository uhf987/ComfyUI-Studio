# Engine taken unchanged from the original project; only the Tkinter window was removed.
"""
Auto-SCAIL2 - long-video character replacement with ComfyUI (Wan2.1 SCAIL-2)

What it does
- Takes ANY length of video + a reference character image
- Normalizes the video (fps / size), splits it into 81-frame windows that overlap by 5 frames
  (exactly the scheme your workflow uses: 81-frame chunks, 76-frame step)
- Sends the windows to a running ComfyUI one by one. Window 1 uses the "first segment" part of your
  workflow, every following window uses the "continuation" part and gets the last 5 frames of the
  previous result as anchor (previous_frames) + color transfer, just like segment 2 in your graph
- Optional scene-cut handling: the chain is restarted at every cut
- Per-segment prompts: one character prompt + an action text for every segment, which can be typed by
  hand or written automatically by a vision model (Ollama / LM Studio / Claude API)
- Progress is saved in state.json, so an interrupted job resumes where it stopped

Requirements: Python 3.8+, requests, ffmpeg + ffprobe (PATH or next to the program)
Optional    : tkinterdnd2 -> drag & drop
"""
import base64
import copy
import hashlib
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from fractions import Fraction

FROZEN = getattr(sys, "frozen", False) or "__compiled__" in globals()
BASE = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))


def _fatal(err):
    """Show/save a startup error even when the exe has no console."""
    try:
        with open(os.path.join(BASE, "crash.log"), "w", encoding="utf-8") as f:
            f.write(err)
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, err[-1500:], "Auto-SCAIL2 - startup error", 0x10)
    except Exception:
        print(err, file=sys.stderr)


import requests
import numpy as np

BUNDLE = getattr(sys, "_MEIPASS", BASE)
WF_NAME = "video_wan21_scail2_character_replacement_int8.json"

if os.path.isfile(os.path.join(BASE, "ffmpeg.exe")):
    os.environ["PATH"] = BASE + os.pathsep + os.environ.get("PATH", "")

CONFIG_FILE = os.path.join(BASE, "scail2_gui_config.json")
VIDEO_EXT = (".mp4", ".mov", ".mkv", ".webm", ".avi")
SRC_EXT = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".ts", ".m2ts", ".mts", ".mpg", ".mpeg",
           ".vob", ".m4v", ".wmv", ".flv", ".3gp")
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

BACKENDS = {
    "Ollama (local)": ("http://127.0.0.1:11434", "qwen2.5vl:7b"),
    "OpenAI-compatible (LM Studio ...)": ("http://127.0.0.1:1234/v1", "qwen2.5-vl-7b-instruct"),
    "Claude API": ("https://api.anthropic.com", "claude-haiku-5-5"),
}

DEFAULTS = {
    "comfy_url": "http://127.0.0.1:8188",
    "workflow": os.path.join(BASE, WF_NAME) if os.path.isfile(os.path.join(BASE, WF_NAME))
    else os.path.join(BUNDLE, WF_NAME),
    "ref_image": "",
    "seg_frames": 81,        # frames per window (4k+1). SCAIL-2 was trained with 81
    "proc_fps": 16,          # Wan runs at 16 fps; 0 = keep the source fps
    "width": 960,
    "height": 544,
    "budget": "512x1024",    # pixels that fit your VRAM, as WxH (or a pixel count)
    "aspect": "auto",        # auto | 16:9 | 9:16 | 4:3 | 3:4 | 1:1 | custom
    "step": 1,               # 0 = exact budget size, 1 = best fit, every further step ~ -25% pixels
    "ref_fit": "crop",       # crop (like the workflow) | pad (keep the whole reference image)
    "ref_zoom": 100,         # pad mode: size of the reference inside the frame, in percent
    "lang": "",              # "" = detect, en | tr
    "seed": -1,              # -1 = keep the seed of the workflow
    "scene_thresh": 0.0,     # 0 = off
    "min_shot_sec": 1.0,
    "max_segments": 0,       # 0 = all (use e.g. 2 for a quick test)
    "out_fps": 0,            # 0 = keep the processing fps
    "prompt": "",
    "negative": "",
    "track_drv": "",
    "track_ref": "",
    "prompt_mode": "same",   # same | auto
    "vlm_backend": "Ollama (local)",
    "vlm_url": BACKENDS["Ollama (local)"][0],
    "vlm_model": BACKENDS["Ollama (local)"][1],
    "vlm_key": "",
    "subject": "the character",
    "person": "",            # which tracked person(s) to replace, 1-based, e.g. "2" or "1,3"; empty = all
    "sort_by": "left_to_right",
}

STATE_VERSION = 1
MIN_LEN = 17      # shortest window that is sent to the model
NORM_CRF = 8      # normalized copy of the source
CHUNK_CRF = 10    # windows sent to ComfyUI
FINAL_CRF = 14    # final merged video


class Stop(Exception):
    """Raised when the user presses Stop."""


# =============================================================================================
#  Languages (English / Turkish)
# =============================================================================================
LANG = "en"


def detect_lang():
    loc = ""
    try:
        import locale
        loc = locale.getlocale()[0] or ""
        if not loc:
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                loc = locale.getdefaultlocale()[0] or ""
    except Exception:
        pass
    loc = loc or os.environ.get("LANG", "")
    return "tr" if loc.lower().startswith("tr") else "en"


def set_lang(lang):
    global LANG
    LANG = "tr" if lang == "tr" else "en"


STR = {
    # ----- window / general
    "app_title": ("Auto-SCAIL2 - long video character replacement", "Auto-SCAIL2 - uzun videolarda karakter değiştirme"),
    "tab_video": ("  Video & settings  ", "  Video ve ayarlar  "),
    "tab_prompts": ("  Prompts  ", "  Prompt'lar  "),
    "btn_start": ("Start / Resume", "Başlat / Devam et"),
    "btn_stop": ("Stop", "Durdur"),
    "ready": ("Ready", "Hazır"),
    "dnd_on": ("Drag & drop is enabled: drop a video and/or a character image onto the window.",
               "Sürükle-bırak açık: videoyu ve/veya karakter görselini pencereye bırakabilirsiniz."),
    "dnd_off": ("Tip: pip install tkinterdnd2 to enable drag & drop.",
                "İpucu: sürükle-bırak için pip install tkinterdnd2 komutunu çalıştırın."),
    "browse": ("Browse...", "Gözat..."),
    # ----- video tab
    "l_video": ("Video", "Video"),
    "l_image": ("Character image", "Karakter görseli"),
    "l_url": ("ComfyUI address", "ComfyUI adresi"),
    "l_wf": ("Workflow (API .json)", "Workflow (API .json)"),
    "g_proc": ("Processing", "İşleme"),
    "l_segframes": ("Frames per segment (4k+1)", "Segment başına kare (4k+1)"),
    "l_fps": ("Processing fps (0 = source)", "İşleme fps (0 = kaynak)"),
    "l_budget": ("VRAM budget (size that fits)", "VRAM bütçesi (sığan boyut)"),
    "h_budget": ("The video is downscaled to about this many pixels (W x H). Use a size that fits your VRAM, "
                 "e.g. 512x1024.",
                 "Video yaklaşık bu piksel sayısına (G x Y) küçültülür. VRAM'inize sığan bir boyut yazın, "
                 "örn. 512x1024."),
    "l_aspect": ("Aspect ratio", "En-boy oranı"),
    "asp_auto": ("Auto (match video)", "Otomatik (videoya göre)"),
    "asp_custom": ("Custom", "Özel"),
    "l_size": ("Size (multiples of 32)", "Boyut (32'nin katı)"),
    "calc_res": ("{asp} -> {w}x{h}  ({pct}% of the budget)", "{asp} -> {w}x{h}  (bütçenin %{pct}'i)"),
    "calc_none": ("Select a video to see the size", "Boyutu görmek için bir video seçin"),
    "calc_bad": ("Invalid budget (use 512x1024 or a pixel count)",
                 "Geçersiz bütçe (512x1024 gibi ya da piksel sayısı yazın)"),
    "l_seed": ("Seed (-1 = keep workflow's)", "Seed (-1 = workflow'daki)"),
    "l_scene": ("Scene cut threshold (0 = off)", "Sahne kesmesi eşiği (0 = kapalı)"),
    "l_ofps": ("Output fps (0 = same as processing)", "Çıktı fps (0 = işlemedeki ile aynı)"),
    "l_test": ("Test: only first N segments (0 = all)", "Test: sadece ilk N segment (0 = hepsi)"),
    "g_people": ("Several people in the video?", "Videoda birden fazla kişi mi var?"),
    "l_person": ("Person(s) to replace", "Değişecek kişi(ler)"),
    "b_pick": ("Pick on first frame...", "İlk karede seç..."),
    "h_person": ("Numbers are counted in the chosen order (1 = first). Empty = everyone that SAM3 finds.",
                 "Numaralar seçilen sıraya göre verilir (1 = ilk). Boş = SAM3'ün bulduğu herkes."),
    "l_order": ("Order people by", "Kişi sıralaması"),
    "sort_left_to_right": ("left to right", "soldan sağa"),
    "sort_area": ("biggest first", "büyük olan önce"),
    "tip_test": ("Tip: first run with 'Test: only first N segments' = 2 to check the character and prompt, then set "
                 "it back to 0.\nEvery segment = 81 frames (about 5 s at 16 fps); each next one adds 76 new frames.",
                 "İpucu: önce 'Test: sadece ilk N segment' = 2 ile karakteri ve prompt'u kontrol edin, sonra 0'a "
                 "geri alın.\nHer segment 81 kare (16 fps'de yaklaşık 5 sn); sonraki her segment 76 yeni kare ekler."),
    # ----- prompts tab
    "l_prompt": ("Character / scene prompt", "Karakter / sahne prompt'u"),
    "h_prompt": ("Describe the NEW character (looks, clothes, place) in English. The action of each segment is "
                 "appended. Use {action} to choose where it goes.",
                 "YENİ karakteri İngilizce tarif edin (görünüş, kıyafet, mekân). Her segmentin hareketi sonuna "
                 "eklenir; yerini {action} ile belirleyebilirsiniz."),
    "l_neg": ("Negative prompt (empty = keep workflow's)", "Negatif prompt (boş = workflow'daki)"),
    "l_td": ("Replace in video (SAM3 text)", "Videoda değişecek (SAM3 metni)"),
    "l_tr": ("Character in image (SAM3 text)", "Görseldeki karakter (SAM3 metni)"),
    "h_td": ("'Replace in video' must name who/what to replace in THIS video, e.g. man, or girl, guitar",
             "'Videoda değişecek' alanı BU videoda kimin/neyin değişeceğini yazmalı, örn. man veya girl, guitar"),
    "g_segprompts": ("Segment prompts", "Segment prompt'ları"),
    "r_same": ("Same prompt for every segment", "Her segment için aynı prompt"),
    "r_auto": ("Automatic: a vision model writes the action of every segment",
               "Otomatik: bir görsel model her segmentin hareketini yazsın"),
    "l_vlm": ("Vision model", "Görsel model"),
    "l_urlv": ("URL", "URL"),
    "l_model": ("Model", "Model"),
    "l_key": ("API key (Claude / optional)", "API anahtarı (Claude / isteğe bağlı)"),
    "l_subj": ("Call the person", "Kişiye hitap (prompt'ta)"),
    "col_type": ("Type", "Tür"),
    "col_time": ("Time", "Zaman"),
    "col_text": ("Action text", "Hareket metni"),
    "b_plan": ("Analyze video & list segments", "Videoyu analiz et ve segmentleri listele"),
    "b_fill": ("Auto-fill prompts", "Prompt'ları otomatik doldur"),
    "b_apply": ("Apply to selected", "Seçiliye uygula"),
    "b_clear": ("Clear all", "Hepsini temizle"),
    "b_redo": ("Redo from selected", "Seçiliden itibaren yeniden üret"),
    "kind_first": ("Base", "Base"),
    "kind_cont": ("Extend", "Extend"),
    # ----- dialogs
    "m_err": ("Error", "Hata"),
    "m_clear_t": ("Clear", "Temizle"),
    "m_clear_q": ("Delete all segment action texts?", "Tüm segment hareket metinleri silinsin mi?"),
    "m_fin_t": ("Finished", "Tamamlandı"),
    "m_fin": ("Done:\n{path}", "Bitti:\n{path}"),
    "e_pickvideo": ("Select a valid video file.", "Geçerli bir video dosyası seçin."),
    "e_numeric": ("Please check the numeric fields.", "Lütfen sayı alanlarını kontrol edin."),
    "e_personfmt": ("Person(s) to replace: use numbers like 2 or 1,3 (or leave empty).",
                    "Değişecek kişi(ler): 2 veya 1,3 gibi sayılar yazın (veya boş bırakın)."),
    "e_mult32": ("Width and height must be multiples of 32.", "Genişlik ve yükseklik 32'nin katı olmalı."),
    "e_budget": ("Invalid VRAM budget. Use e.g. 512x1024.", "Geçersiz VRAM bütçesi. Örn. 512x1024 yazın."),
    "e_nowf": ("Workflow file not found.", "Workflow dosyası bulunamadı."),
    "e_noff": ("ffmpeg / ffprobe was not found in PATH.", "ffmpeg / ffprobe PATH içinde bulunamadı."),
    "e_selimg": ("Select the character image.", "Karakter görselini seçin."),
    "n_redo": ("Segment {i} and the following ones of this shot will be rendered again on the next Start.",
               "{i}. segment ve bu çekimdeki sonrakiler bir sonraki Başlat'ta yeniden üretilecek."),
    "n_stopreq": ("Stop requested (it will stop at the next checkpoint)...",
                  "Durdurma istendi (bir sonraki kontrol noktasında duracak)..."),
    "pick_title": ("Pick the person(s) to replace", "Değişecek kişi(ler)i seçin"),
    "pick_head": ("People found with the text '{text}'. Tick who should be replaced:",
                  "'{text}' metniyle bulunan kişiler. Değişecek olanları işaretleyin:"),
    "pick_person": ("Person {n}", "Kişi {n}"),
    "pick_ok": ("OK", "Tamam"),
    "pick_cancel": ("Cancel", "İptal"),
    "pick_none": ("Nobody ticked = everyone is replaced.", "Hiç kimse işaretli değilse herkes değişir."),
    # ----- resolution step / crop warning / checks
    "l_step": ("Resolution step", "Çözünürlük adımı"),
    "h_step": ("0 = exactly the size typed in the budget field (e.g. 512x1024). 1x = best fit inside the budget "
               "for the chosen ratio. Every further step lowers the resolution one notch (about -25% pixels).",
               "0 = bütçe alanına yazdığınız boyutun aynısı (örn. 512x1024). 1x = seçilen oran için bütçeye en iyi "
               "sığan boyut. Sonraki her adım çözünürlüğü bir kademe düşürür (yaklaşık %25 daha az piksel)."),
    "w_crop_w": ("Warning: {pct}% of the video width will be cut off (the video is wider than this ratio). Pick "
                 "a ratio closer to the video or 'Auto'.",
                 "Uyarı: videonun genişliğinin %{pct}'i kırpılacak (video bu orandan daha geniş). Videoya daha "
                 "yakın bir oran ya da 'Otomatik' seçin."),
    "w_crop_h": ("Warning: {pct}% of the video height will be cut off (the video is taller than this ratio). Pick "
                 "a ratio closer to the video or 'Auto'.",
                 "Uyarı: videonun yüksekliğinin %{pct}'i kırpılacak (video bu orandan daha uzun). Videoya daha "
                 "yakın bir oran ya da 'Otomatik' seçin."),
    "e_nosam": ("'Replace in video' (and, for rendering, 'Character in image') must not be empty. Write what SAM3 "
                "should find, e.g. person / human.",
                "'Videoda değişecek' (ve üretim için 'Görseldeki karakter') alanı boş olamaz. SAM3'ün neyi bulacağını "
                "yazın, örn. person / human."),
    "n_noprompt": ("Warning: the prompt of segment {i} is empty (write the new character in the Prompts tab).",
                   "Uyarı: {i}. segmentin prompt'u boş (Prompt'lar sekmesine yeni karakteri yazın)."),
    # ----- step 0, reference fit, preview, pick diagnostics
    "step_exact": ("0 (exact size)", "0 (tam boyut)"),
    "calc_exact": ("exact size {asp} -> {w}x{h}  ({pct}% of the budget)", "tam boyut {asp} -> {w}x{h}  (bütçenin %{pct}'i)"),
    "calc_exact_bad": ("Step 0 needs the budget typed as WxH, e.g. 512x1024.",
                       "0 adımı için bütçe GxY olarak yazılmalı, örn. 512x1024."),
    "l_reffit": ("Reference image fit", "Referans görsel yerleşimi"),
    "ref_crop": ("Crop to fill (like the workflow)", "Kırparak doldur (workflow'daki gibi)"),
    "ref_pad": ("Keep the whole image (add borders)", "Görselin tamamını koru (kenar boşluğu ekle)"),
    "h_reffit": ("The workflow centre-crops the character image to the width:height above. A full-body picture "
                 "in the wrong ratio loses head or legs, a close-up stays a close-up. 'Keep the whole image' pads "
                 "it with its corner colour instead. Below 100 % the picture is shrunk and sits on the bottom edge: use it to "
                 "make the person in the reference as big as the person in the video.",
                 "Workflow, karakter görselini yukarıdaki en-boy oranına göre ortadan kırpar. Oranı uymayan boy "
                 "bir görselde baş ya da bacaklar gider, yakın plan görsel yakın plan kalır. 'Görselin tamamını "
                 "koru' bunun yerine köşe rengiyle kenar boşluğu ekler. Boyut %100'ün altındaysa görsel küçülür ve alt kenara "
                 "oturur: referanstaki kişiyi videodaki kişi kadar büyük göstermek için kullanın."),
    "l_refzoom": ("Reference size in frame (%)", "Referansın kare içindeki boyutu (%)"),
    "g_preview": ("Preview: what the model gets", "Önizleme: modelin göreceği"),
    "pv_video": ("Video (first frame)", "Video (ilk kare)"),
    "pv_ref": ("Character image", "Karakter görseli"),
    "h_preview": ("Both are scaled to the size on the left and centre-cropped exactly like the workflow does. If "
                  "a face fills the picture here, the model gets the same.",
                  "İkisi de soldaki boyuta ölçeklenip workflow'daki gibi ortadan kırpılır. Burada yüz kadrajı "
                  "dolduruyorsa model de aynısını görür."),
    "w_refcrop_w": ("Character image: {pct}% of its width is cut off.", "Karakter görseli: genişliğinin %{pct}'i kırpılıyor."),
    "w_refcrop_h": ("Character image: {pct}% of its height is cut off.", "Karakter görseli: yüksekliğinin %{pct}'i kırpılıyor."),
    "w_empty": ("the mask is empty", "maske boş"),
    "w_err": ("ComfyUI said: {msg}", "ComfyUI şunu söyledi: {msg}"),
    "n_pick_end": ("Person {n}: {why} -> SAM3 found {m} person(s) in the first frame (text: '{text}').",
                   "Kişi {n}: {why} -> SAM3 ilk karede {m} kişi buldu (metin: '{text}')."),
    "n_pick_max": ("Reached the workflow's limit of {n} tracked objects (max_objects).",
                   "Workflow'daki en fazla {n} nesne (max_objects) sınırına ulaşıldı."),
    # ----- engine: errors
    "e_fps": ("Could not read the frame rate of the video.", "Videonun kare hızı okunamadı."),
    "e_ui_wf": ("This workflow is in UI format. In ComfyUI use 'Export (API)' to save it in API format.",
                "Bu workflow UI formatında. ComfyUI'da 'Export (API)' ile API formatında kaydedin."),
    "e_wf_nodes": ("The workflow must contain one WanSCAILToVideo without 'previous_frames' (first segment) and one "
                   "with 'previous_frames' (continuation segment). Found {a} / {b}.",
                   "Workflow'da 'previous_frames' olmayan bir WanSCAILToVideo (ilk segment) ve 'previous_frames' olan "
                   "bir WanSCAILToVideo (devam segmenti) bulunmalı. Bulunan: {a} / {b}."),
    "e_wf_dec": ("Could not find the VAEDecode nodes of the two segments.",
                 "İki segmentin VAEDecode düğümleri bulunamadı."),
    "e_wf_cm": ("No SCAIL2ColoredMask node found in the workflow.", "Workflow'da SCAIL2ColoredMask düğümü bulunamadı."),
    "e_vlm": ("Vision model request failed ({be}): {e}{detail}", "Görsel model isteği başarısız ({be}): {e}{detail}"),
    "e_vlm_empty": ("The vision model returned an empty answer.", "Görsel model boş yanıt döndürdü."),
    "e_frames": ("Frames per segment must be 4k+1 (e.g. 81, 65, 49) and at least {min}.",
                 "Segment başına kare sayısı 4k+1 olmalı (örn. 81, 65, 49) ve en az {min} olmalı."),
    "e_version": ("'{name}' was created by another version. Delete that folder and start again.",
                  "'{name}' başka bir sürümle oluşturulmuş. Klasörü silip yeniden başlayın."),
    "e_noconn": ("Cannot connect to ComfyUI. Is it running?", "ComfyUI'ya bağlanılamıyor. Çalışıyor mu?"),
    "e_prev_rej": ("ComfyUI rejected the preview request ({code}): {txt}",
                   "ComfyUI önizleme isteğini reddetti ({code}): {txt}"),
    "e_prev_fail": ("ComfyUI failed on the preview: {msg}", "ComfyUI önizlemede hata verdi: {msg}"),
    "e_prev_gone": ("The preview job disappeared from the ComfyUI queue.",
                    "Önizleme işi ComfyUI kuyruğundan kayboldu."),
    "e_noperson": ("No person was found with the text '{text}'. Try a more general text such as 'person' in "
                   "'Replace in video'.",
                   "'{text}' metniyle kimse bulunamadı. 'Videoda değişecek' alanına 'person' gibi daha genel bir "
                   "metin yazın."),
    "e_noimg": ("No image found in the ComfyUI output.", "ComfyUI çıktısında görsel bulunamadı."),
    "e_prep_fail": ("Preparing the video failed (see {log}).", "Video hazırlama başarısız oldu ({log} dosyasına bakın)."),
    "e_cut": ("Scene detection failed:\n{err}", "Sahne tespiti başarısız:\n{err}"),
    "e_nframes": ("Could not determine the number of frames.", "Kare sayısı belirlenemedi."),
    "e_ended": ("The prepared video ended earlier than expected.", "Hazırlanan video beklenenden erken bitti."),
    "e_expected": ("{name}: expected {exp} frames but got {got}.", "{name}: {exp} kare bekleniyordu, {got} kare çıktı."),
    "e_vlm_hint": ("{e}\nCheck the vision model settings in the Prompts tab, or choose 'Same prompt for every "
                   "segment'.",
                   "{e}\nPrompt'lar sekmesindeki görsel model ayarlarını kontrol edin ya da 'Her segment için aynı "
                   "prompt' seçeneğini seçin."),
    "e_upload": ("Uploading {name} to ComfyUI failed (HTTP {code}): {txt}",
                 "{name} ComfyUI'ya yüklenemedi (HTTP {code}): {txt}"),
    "e_noref": ("Select the reference character image.", "Referans karakter görselini seçin."),
    "e_rej": ("ComfyUI rejected the request ({code}): {txt}", "ComfyUI isteği reddetti ({code}): {txt}"),
    "e_novid": ("No saved video found in the ComfyUI output.", "ComfyUI çıktısında kaydedilmiş video bulunamadı."),
    "e_lost": ("Lost connection to ComfyUI. Start it again and press Start to resume.",
               "ComfyUI bağlantısı koptu. Yeniden başlatıp Başlat'a basarak devam edin."),
    "e_segfail": ("ComfyUI failed on segment {i}: {msg}", "ComfyUI {i}. segmentte hata verdi: {msg}"),
    "e_framecount": ("Segment {i}: ComfyUI returned {got} frames, expected {exp}.",
                     "{i}. segment: ComfyUI {got} kare döndürdü, {exp} bekleniyordu."),
    "e_short": ("Segment {i} is shorter than expected.", "{i}. segment beklenenden kısa."),
    "e_merge_ff": ("ffmpeg failed while encoding the merged video (see {log}).",
                   "Birleşik video kodlanırken ffmpeg hata verdi ({log} dosyasına bakın)."),
    # ----- engine: log / progress
    "n_wf_ok": ("Workflow OK: first-segment node {first}, continuation node {cont}, anchor frames P={P}",
                "Workflow tamam: ilk segment düğümü {first}, devam düğümü {cont}, çapa kare sayısı P={P}"),
    "n_stopped": ("Stopped. Press Start to resume.", "Durduruldu. Devam etmek için Başlat'a basın."),
    "n_error": ("ERROR: {e}", "HATA: {e}"),
    "n_keep": ("Note: settings differ from the saved job, but some segments are finished, so the saved plan is kept. "
               "Delete '{name}' to start over with the new settings.",
               "Not: ayarlar kayıtlı işten farklı ama bazı segmentler bitmiş, bu yüzden kayıtlı plan korunuyor. "
               "Yeni ayarlarla baştan başlamak için '{name}' klasörünü silin."),
    "n_replan": ("Settings changed, planning again.", "Ayarlar değişti, plan yeniden yapılıyor."),
    "n_resume": ("Previous job found, resuming.", "Önceki iş bulundu, devam ediliyor."),
    "n_test": ("Test mode: only the first {n} of {total} segments are processed.",
               "Test modu: {total} segmentin sadece ilk {n} tanesi işlenecek."),
    "n_changed": ("Settings (image / prompt / seed / workflow) changed since segment {i} was rendered: rendering it "
                  "again (and the segments that depend on it).",
                  "{i}. segment üretildiğinden beri ayarlar (görsel / prompt / seed / workflow) değişti: bu segment "
                  "(ve ona bağlı segmentler) yeniden üretiliyor."),
    "n_looking": ("Looking for people in the first frame (SAM3 text: '{text}') ...",
                  "İlk karede kişiler aranıyor (SAM3 metni: '{text}') ..."),
    "p_person": ("Person {n} found", "Kişi {n} bulundu"),
    "n_found": ("{n} person(s) found.", "{n} kişi bulundu."),
    "n_prep": ("Preparing the video: {w}x{h}{fps} ...", "Video hazırlanıyor: {w}x{h}{fps} ..."),
    "n_prep_fps": (" @ {fps:g} fps", " @ {fps:g} fps"),
    "n_prep_src": (" (source fps)", " (kaynak fps)"),
    "p_prep": ("Preparing video...", "Video hazırlanıyor..."),
    "p_prep_pct": ("Preparing video: {pct}%", "Video hazırlanıyor: %{pct}"),
    "p_analyzing": ("Analyzing...", "Analiz ediliyor..."),
    "n_cuts": ("Detecting scene cuts (threshold {th}) ...", "Sahne kesmeleri aranıyor (eşik {th}) ..."),
    "n_plan": ("{total} frames @ {fps:g} fps ({sec:.1f} s) -> {shots} shot(s), {segs} segments.",
               "{total} kare @ {fps:g} fps ({sec:.1f} sn) -> {shots} çekim, {segs} segment."),
    "p_cutting": ("Cutting {i}/{n}", "Kesiliyor {i}/{n}"),
    "n_created": ("Created {n} windows in {dir}", "{n} pencere oluşturuldu: {dir}"),
    "p_planready": ("Plan ready", "Plan hazır"),
    "n_asking": ("Segment {i}: asking the vision model ({be}) ...", "{i}. segment: görsel modele soruluyor ({be}) ..."),
    "p_prompts": ("Prompts {i}/{n}", "Prompt'lar {i}/{n}"),
    "n_prompts_ready": ("Prompts are ready. You can edit them in the table.",
                        "Prompt'lar hazır. Tablodan düzenleyebilirsiniz."),
    "n_send": ("[{i}/{n}] Sending segment {i} ({kind}, {frames} frames) ...",
               "[{i}/{n}] {i}. segment gönderiliyor ({kind}, {frames} kare) ..."),
    "n_track": ("[{i}/{n}] Segment {i} is already in ComfyUI, tracking it.",
                "[{i}/{n}] {i}. segment zaten ComfyUI'da, takip ediliyor."),
    "n_missing": ("Segment {i} was not found in the queue, sending again.",
                  "{i}. segment kuyrukta bulunamadı, yeniden gönderiliyor."),
    "n_segdone": ("[{i}/{n}] segment {i} done.", "[{i}/{n}] {i}. segment tamam."),
    "eta_txt": ("{pct}%  ({done}/{total} segments)", "%{pct}  ({done}/{total} segment)"),
    "eta_h": ("  -  about {h}h {m}m left", "  -  yaklaşık {h} sa {m} dk kaldı"),
    "eta_m": ("  -  about {m}m {s}s left", "  -  yaklaşık {m} dk {s} sn kaldı"),
    "n_merge": ("Merging segments ...", "Segmentler birleştiriliyor ..."),
    "p_merge": ("Merging...", "Birleştiriliyor..."),
    "p_merge_i": ("Merging {i}/{n}", "Birleştiriliyor {i}/{n}"),
    "p_audio": ("Adding audio...", "Ses ekleniyor..."),
    "n_done": ("DONE: {path}", "BİTTİ: {path}"),
    "p_finished": ("Finished: 100%", "Tamamlandı: %100"),
}


def t(key, **kw):
    s = STR[key][1 if LANG == "tr" else 0]
    return s.format(**kw) if kw else s




def load_cfg():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def save_cfg(cfg):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            # the API key is never written to disk (use the field each time or the ANTHROPIC_API_KEY variable)
            json.dump({k: v for k, v in cfg.items() if k != "vlm_key"}, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def safe_name(s):
    return re.sub(r"[^\w\-]+", "_", s, flags=re.UNICODE).strip("_") or "video"


def run_ff(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NOWIN)
    if p.returncode != 0:
        raise RuntimeError(f"{cmd[0]} error:\n{p.stderr[-800:]}")
    return p


def probe_video(path, count=False):
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0"]
    if count:
        cmd.append("-count_packets")
    cmd += ["-show_entries",
            "stream=width,height,avg_frame_rate,r_frame_rate,nb_read_packets,"
            "color_space,color_range,color_primaries,color_transfer:stream_side_data=rotation",
            "-of", "json", path]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NOWIN)
    j = json.loads(p.stdout or "{}")
    if p.returncode != 0 or not j.get("streams"):
        raise RuntimeError(f"ffprobe error ({os.path.basename(path)}):\n{p.stderr[-500:]}")
    st = j["streams"][0]

    def fr(x):
        try:
            f = Fraction(x)
            return f if f > 0 else None
        except (ValueError, ZeroDivisionError, TypeError):
            return None
    fps = fr(st.get("avg_frame_rate")) or fr(st.get("r_frame_rate"))
    if not fps:
        raise RuntimeError(t("e_fps"))
    w, h = int(st["width"]), int(st["height"])
    for sd in st.get("side_data_list", []) or []:
        if "rotation" in sd and abs(int(float(sd["rotation"]))) % 180 == 90:
            w, h = h, w
    info = {"width": w, "height": h, "fps": fps,
            "frames": int(st["nb_read_packets"]) if count and st.get("nb_read_packets") else None}
    for k in ("color_space", "color_range", "color_primaries", "color_transfer"):
        info[k] = st.get(k)
    return info


ASPECTS = {"16:9": (16, 9), "9:16": (9, 16), "4:3": (4, 3), "3:4": (3, 4), "1:1": (1, 1)}
STEP_MAX = 5
STEP_FACTOR = 0.75        # pixel count multiplier for every resolution step


def parse_budget(text):
    """'512x1024' or '524288' -> number of pixels."""
    s_ = (text or "").strip().lower().replace("\u00d7", "x")
    m = re.fullmatch(r"(\d+)\s*[x*]\s*(\d+)", s_)
    v = int(m.group(1)) * int(m.group(2)) if m else int(s_) if s_.isdigit() else 0
    if v < 64 * 64:
        raise ValueError(text)
    return v


def step_budget(budget, step):
    return budget * STEP_FACTOR ** (max(1, step) - 1)


def size_for(rw, rh, budget):
    """Width/height (multiples of 32) that fit into `budget` pixels, close to the ratio rw:rh. The video is
    cropped to the ratio, so using the budget well matters more than an exact ratio."""
    target, best = rw / rh, None
    for h in range(64, 4097, 32):
        for w in range(64, 4097, 32):
            area = w * h
            if area > budget:
                break
            if area < 0.5 * budget:
                continue
            score = abs((w / h) / target - 1) + (1 - area / budget)
            if best is None or score < best[0]:
                best = (score, w, h)
    if not best:
        raise ValueError("budget too small")
    return best[1], best[2]


def nearest_aspect(vw, vh):
    r = vw / vh
    return min(ASPECTS, key=lambda k: abs(math.log(r / (ASPECTS[k][0] / ASPECTS[k][1]))))


def parse_wh(text):
    m = re.fullmatch(r"(\d+)\s*[x*]\s*(\d+)", (text or "").strip().lower().replace("\u00d7", "x"))
    return (int(m.group(1)), int(m.group(2))) if m else None


def exact_size(key, wh):
    """Step 0: the size typed in the budget field, turned to the orientation of the chosen ratio."""
    w, h = max(32, wh[0] // 32 * 32), max(32, wh[1] // 32 * 32)
    rw, rh = ASPECTS[key]
    if rw == rh:
        side = max(32, int(math.sqrt(w * h)) // 32 * 32)
        return side, side
    big, small = max(w, h), min(w, h)
    return (big, small) if rw > rh else (small, big)


def image_size(path):
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height", "-of", "json", path], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NOWIN)
    st = (json.loads(p.stdout or "{}").get("streams") or [{}])[0]
    return int(st["width"]), int(st["height"])


def corner_color(path):
    """Colour of the top-left pixel as 0xRRGGBB (used to pad a reference image)."""
    try:
        p = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf", "crop=1:1:0:0,format=rgb24",
                            "-frames:v", "1", "-f", "rawvideo", "-"], capture_output=True, creationflags=NOWIN)
        if len(p.stdout) >= 3:
            return "0x%02x%02x%02x" % tuple(p.stdout[:3])
    except Exception:
        pass
    return "0xffffff"


def fit_filter(mode, w, h, color="0xffffff", zoom=100):
    """ffmpeg filter that fits an image into w x h: 'crop' = like the workflow, 'pad' = keep everything.
    In pad mode `zoom` (10-100 %) shrinks the picture inside the frame; it sits on the bottom edge, so a
    head-and-shoulders photo keeps its shoulders at the bottom like the person in an interview video."""
    if mode == "pad":
        z = max(10, min(100, int(zoom))) / 100
        bw, bh = max(2, int(w * z) // 2 * 2), max(2, int(h * z) // 2 * 2)
        return (f"scale={bw}:{bh}:force_original_aspect_ratio=decrease:flags=bicubic,"
                f"pad={w}:{h}:(ow-iw)/2:oh-ih:color={color},format=rgb24")
    return f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic,crop={w}:{h},format=rgb24"


def crop_percent(vw, vh, w, h):
    """How much of the video width/height is cut off when it is scaled to fill w x h. -> (percent, 'w'|'h')"""
    rs, rt = vw / vh, w / h
    if abs(rs - rt) / rt < 0.02:
        return 0, ""
    return (round((1 - rt / rs) * 100), "w") if rs > rt else (round((1 - rs / rt) * 100), "h")


# =============================================================================================
#  Planning (pure functions)
# =============================================================================================
def padlen(n):
    """Window length sent to the model: 4k+1 frames and at least MIN_LEN."""
    return ((max(n, MIN_LEN) - 1 + 3) // 4) * 4 + 1


def make_shots(total, cuts, fps, min_shot_sec):
    min_n = max(1, int(round(min_shot_sec * fps)))
    bounds = [0]
    for c in sorted(cuts):
        if c - bounds[-1] >= min_n and total - c >= min_n:
            bounds.append(c)
    bounds.append(total)
    return list(zip(bounds[:-1], bounds[1:]))


def plan_segments(shots, W, P):
    """Window k of a shot covers W frames; the next window starts P frames before the end of the
    previous one (the P overlap frames are the anchor). Only the first window of a shot has no anchor.
    keep = number of frames of that window that end up in the final video."""
    segs = []
    for si, (a, b) in enumerate(shots):
        n = b - a
        real = min(W, n)
        segs.append({"kind": "first", "shot": si, "src": a, "real": real, "keep": real,
                     "pad": padlen(real)})
        covered = real
        while covered < n:
            r = n - covered
            real = min(W, P + r)
            segs.append({"kind": "cont", "shot": si, "src": a + covered - P, "real": real,
                         "keep": real - P, "pad": padlen(real)})
            covered += real - P
    return segs


def parse_person(text):
    """'2' / '1, 3' (1-based, as shown to the user) -> [1] / [0, 2] (what SCAIL2ColoredMask expects)."""
    out = []
    for tok in re.split(r"[,\s]+", (text or "").strip()):
        if tok.isdigit() and int(tok) >= 1 and int(tok) - 1 not in out:
            out.append(int(tok) - 1)
    return out


def compose_prompt(base, action):
    base, action = (base or "").strip(), (action or "").strip()
    if "{action}" in base:
        return re.sub(r"\s+", " ", base.replace("{action}", action)).strip()
    return f"{base} {action}".strip() if action else base


def load_prompts(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d.get("actions"), dict):
            return d
    except Exception:
        pass
    return {"actions": {}}


def save_prompts(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# =============================================================================================
#  Workflow handling
# =============================================================================================
def is_ref(v):
    return isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and isinstance(v[1], int)


def deps(wf, roots):
    """All node ids needed to compute `roots` (roots included)."""
    seen, stack = set(), list(roots)
    while stack:
        k = stack.pop()
        if k in seen or k not in wf:
            continue
        seen.add(k)
        for v in wf[k].get("inputs", {}).values():
            if is_ref(v):
                stack.append(v[0])
    return seen


def consumers(wf, nid):
    return [k for k, n in wf.items()
            if any(is_ref(v) and v[0] == nid for v in n.get("inputs", {}).values())]


def set_numeric(wf, link, value):
    """Set the PrimitiveInt behind `link` (directly or through a ComfyMathExpression)."""
    cur = link
    for _ in range(6):
        if not is_ref(cur) or cur[0] not in wf:
            return False
        n = wf[cur[0]]
        if n["class_type"] in ("PrimitiveInt", "PrimitiveFloat"):
            n["inputs"]["value"] = value
            return True
        if n["class_type"] == "ComfyMathExpression":
            cur = n["inputs"].get("values.a")
            continue
        return False
    return False


def get_numeric(wf, link):
    cur = link
    for _ in range(6):
        if not is_ref(cur):
            return cur if isinstance(cur, (int, float)) else None
        n = wf.get(cur[0])
        if not n:
            return None
        if n["class_type"] in ("PrimitiveInt", "PrimitiveFloat"):
            return n["inputs"].get("value")
        if n["class_type"] == "ComfyMathExpression":
            cur = n["inputs"].get("values.a")
            continue
        return None
    return None


class WorkflowKit:
    """Understands the 2-segment SCAIL-2 workflow (API format) and builds one-segment prompts from it."""

    def __init__(self, wf):
        if "nodes" in wf and "links" in wf:
            raise RuntimeError(t("e_ui_wf"))
        self.wf = {k: v for k, v in wf.items() if isinstance(v, dict) and "class_type" in v}
        wf = self.wf
        sc = [k for k, v in wf.items() if v["class_type"] == "WanSCAILToVideo"]
        first = [k for k in sc if "previous_frames" not in wf[k]["inputs"]]
        cont = [k for k in sc if is_ref(wf[k]["inputs"].get("previous_frames"))]
        if len(first) != 1 or not cont:
            raise RuntimeError(t("e_wf_nodes", a=len(first), b=len(cont)))
        self.first, self.cont = first[0], cont[0]
        self.prev_link = wf[self.cont]["inputs"]["previous_frames"]
        self.P = int(wf[self.cont]["inputs"].get("previous_frame_count", 5))
        decs = [k for k, v in wf.items() if v["class_type"] == "VAEDecode"]
        d_first = [d for d in decs if self.first in deps(wf, [d]) and self.cont not in deps(wf, [d])]
        d_cont = [d for d in decs if self.cont in deps(wf, [d])]
        if not d_first or not d_cont:
            raise RuntimeError(t("e_wf_dec"))
        self.out_first = d_first[0]
        o = d_cont[0]
        self.drop_nodes = []
        while True:
            nxt = [k for k in consumers(wf, o) if wf[k]["class_type"] in ("ImageFromBatch", "ColorTransfer")]
            if not nxt:
                break
            o = nxt[0]
            if wf[o]["class_type"] == "ImageFromBatch":
                self.drop_nodes.append(o)
        self.out_cont = o
        drv_sam = next((k for k in deps(wf, [self.first]) if wf[k]["class_type"] == "SAM3_VideoTrack"
                        and not (is_ref(wf[k]["inputs"].get("images"))
                                 and wf.get(wf[k]["inputs"]["images"][0], {}).get("class_type") == "LoadImage")), None)
        self.max_people = int(wf[drv_sam]["inputs"].get("max_objects", 4)) if drv_sam else 4
        self.tmpl_create = next((v for v in wf.values() if v["class_type"] == "CreateVideo"), None)
        self.tmpl_save = next((v for v in wf.values() if v["class_type"] == "SaveVideo"), None)

    def _text_node(self, scail_id, key):
        link = self.wf[scail_id]["inputs"].get(key)
        if is_ref(link) and self.wf.get(link[0], {}).get("class_type") == "CLIPTextEncode":
            return link[0]
        return None

    def defaults(self):
        """Values currently stored in the workflow (used to pre-fill the GUI)."""
        wf = self.wf
        d = {}
        tn = self._text_node(self.first, "positive")
        d["prompt"] = wf[tn]["inputs"].get("text", "") if tn else ""
        tn = self._text_node(self.first, "negative")
        d["negative"] = wf[tn]["inputs"].get("text", "") if tn else ""
        for k, n in wf.items():
            if n["class_type"] == "SAM3_VideoTrack" and is_ref(n["inputs"].get("conditioning")):
                img = n["inputs"].get("images")
                is_refimg = is_ref(img) and wf.get(img[0], {}).get("class_type") == "LoadImage"
                txt = wf.get(n["inputs"]["conditioning"][0], {}).get("inputs", {}).get("text", "")
                d.setdefault("track_ref" if is_refimg else "track_drv", txt)
        for k, n in wf.items():
            if n["class_type"] == "ResizeImageMaskNode":
                w_ = get_numeric(wf, n["inputs"].get("resize_type.width"))
                h_ = get_numeric(wf, n["inputs"].get("resize_type.height"))
                if w_ and h_:
                    d["width"], d["height"] = int(w_), int(h_)
                    break
        return d

    def describe(self):
        return t("n_wf_ok", first=self.first, cont=self.cont, P=self.P)

    def preview_graph(self, image_file, text, idx, sort_by):
        """Graph that tracks the people in ONE image and saves the mask of person number `idx` (0-based)."""
        wf = copy.deepcopy(self.wf)
        cm = next((k for k in deps(wf, [self.first]) if wf[k]["class_type"] == "SCAIL2ColoredMask"), None)
        if not cm:
            raise RuntimeError(t("e_wf_cm"))
        drv = wf[cm]["inputs"]["driving_track_data"][0]
        wf["x_frame"] = {"class_type": "LoadImage", "inputs": {"image": image_file}}
        wf[drv]["inputs"]["images"] = ["x_frame", 0]
        cond = wf[drv]["inputs"].get("conditioning")
        if text and is_ref(cond) and "text" in wf.get(cond[0], {}).get("inputs", {}):
            wf[cond[0]]["inputs"]["text"] = text
        wf[cm]["inputs"].update({"object_indices": str(idx), "sort_by": sort_by, "replacement_mode": True})
        wf[cm]["inputs"].pop("ref_track_data", None)
        wf["x_save"] = {"class_type": "SaveImage",
                        "inputs": {"filename_prefix": "scail2_pick", "images": [cm, 0]}}
        keep = deps(wf, ["x_save"])
        return {k: v for k, v in wf.items() if k in keep}

    def build(self, kind, p):
        """Prompt (API dict) that renders ONE window. p keys: video_file, image_file, prev_file,
        prefix, fps, width, height, positive, negative, track_drv, track_ref, seed."""
        wf = copy.deepcopy(self.wf)
        if kind == "first":
            images, scail = [self.out_first, 0], self.first
        else:
            images, scail = [self.out_cont, 0], self.cont
            wf["x_prev_load"] = {"class_type": "LoadVideo", "inputs": {"file": p["prev_file"]}}
            wf["x_prev"] = {"class_type": "GetVideoComponents", "inputs": {"video": ["x_prev_load", 0]}}
            for nid, n in wf.items():
                if nid.startswith("x_"):
                    continue
                for k, v in n["inputs"].items():
                    if v == self.prev_link:
                        n["inputs"][k] = ["x_prev", 0]
        cin = copy.deepcopy(self.tmpl_create["inputs"]) if self.tmpl_create else {}
        cin.pop("audio", None)
        cin.update({"fps": float(p["fps"]), "images": images})
        wf["x_make"] = {"class_type": "CreateVideo", "inputs": cin}
        sin = copy.deepcopy(self.tmpl_save["inputs"]) if self.tmpl_save else {"format": "auto", "codec": "auto"}
        sin.update({"filename_prefix": p["prefix"], "video": ["x_make", 0]})
        wf["x_save"] = {"class_type": "SaveVideo", "inputs": sin}
        keep = deps(wf, ["x_save"])
        wf = {k: v for k, v in wf.items() if k in keep}

        split = []
        for nid, n in wf.items():
            ct, inp = n["class_type"], n["inputs"]
            if ct == "SCAIL2ColoredMask":
                if p.get("sort_by"):
                    inp["sort_by"] = p["sort_by"]
                idx = parse_person(p.get("person", ""))
                if idx:
                    # the index list would also be applied to the reference image (which has other people
                    # or only one): so the video mask and the reference mask come from two nodes
                    clone = copy.deepcopy(n)
                    clone["inputs"]["object_indices"] = ""
                    inp["object_indices"] = ",".join(str(i) for i in idx)
                    inp.pop("ref_track_data", None)
                    split.append((nid, clone))
                continue
            if ct == "LoadVideo" and nid != "x_prev_load":
                inp["file"] = p["video_file"]
            elif ct == "LoadImage":
                inp["image"] = p["image_file"]
            elif ct == "ImageFromBatch":
                src = inp.get("image")
                s = wf.get(src[0]) if is_ref(src) else None
                if s and s["class_type"] == "GetVideoComponents" and \
                        is_ref(s["inputs"].get("video")) and s["inputs"]["video"][0] != "x_prev_load":
                    inp["batch_index"] = 0          # the window was already cut outside ComfyUI
                elif nid in self.drop_nodes:
                    inp["batch_index"] = self.P     # drop the anchor frames from the result
            elif ct == "SamplerCustom" and int(p.get("seed", -1)) >= 0:
                inp["noise_seed"] = int(p["seed"])
            elif ct == "ResizeImageMaskNode":
                for key, val in (("resize_type.width", p["width"]), ("resize_type.height", p["height"])):
                    if is_ref(inp.get(key)):
                        set_numeric(wf, inp[key], int(val))
                    elif key in inp:
                        inp[key] = int(val)
            elif ct == "SAM3_VideoTrack" and is_ref(inp.get("conditioning")):
                img = inp.get("images")
                is_refimg = is_ref(img) and wf.get(img[0], {}).get("class_type") == "LoadImage"
                txt = p.get("track_ref") if is_refimg else p.get("track_drv")
                tn = wf.get(inp["conditioning"][0])
                if txt and tn and "text" in tn["inputs"]:
                    tn["inputs"]["text"] = txt
        for nid, clone in split:
            wf[nid + "_ref"] = clone
            for other_id, n in wf.items():
                if other_id in (nid, nid + "_ref"):
                    continue
                for k, v in n["inputs"].items():
                    if v == [nid, 1]:
                        n["inputs"][k] = [nid + "_ref", 1]
        for key, val in (("positive", p.get("positive")), ("negative", p.get("negative"))):
            tn = self._text_node(scail, key)
            if val and tn and tn in wf:
                wf[tn]["inputs"]["text"] = val
        return wf


# =============================================================================================
#  Vision model -> per-segment action text
# =============================================================================================
VLM_INSTR = (
    "These are {n} frames sampled in order from a short video clip. Write the scene part of a text-to-video "
    "prompt in English, 1-2 sentences, present tense. Describe ONLY: what the person does (action and body "
    "movement), objects they hold or touch, the location/background, lighting and camera framing or movement. "
    "Refer to the person as \"{subject}\". Do NOT describe the person's face, hair, clothing, age, body or "
    "ethnicity - that is described elsewhere. Output only the description, no preface, no quotes.")


class VLM:
    def __init__(self, cfg):
        self.be = cfg.get("vlm_backend", "")
        self.url = (cfg.get("vlm_url") or "").rstrip("/")
        self.model = cfg.get("vlm_model", "")
        self.key = cfg.get("vlm_key", "") or (os.environ.get("ANTHROPIC_API_KEY", "")
                                              if cfg.get("vlm_backend", "").startswith("Claude") else "")
        self.subject = cfg.get("subject") or "the character"

    def describe(self, jpgs):
        instr = VLM_INSTR.format(n=len(jpgs), subject=self.subject)
        b64 = [base64.b64encode(j).decode() for j in jpgs]
        try:
            if self.be.startswith("Ollama"):
                r = requests.post(self.url + "/api/chat", timeout=600, json={
                    "model": self.model, "stream": False, "options": {"temperature": 0.3},
                    "messages": [{"role": "user", "content": instr, "images": b64}]})
                r.raise_for_status()
                text = r.json()["message"]["content"]
            elif self.be.startswith("OpenAI"):
                content = [{"type": "text", "text": instr}] + [
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + x}} for x in b64]
                hdr = {"Authorization": "Bearer " + self.key} if self.key else {}
                r = requests.post(self.url + "/chat/completions", headers=hdr, timeout=600, json={
                    "model": self.model, "temperature": 0.3, "max_tokens": 300,
                    "messages": [{"role": "user", "content": content}]})
                r.raise_for_status()
                text = r.json()["choices"][0]["message"]["content"]
            else:
                content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                         "data": x}} for x in b64]
                content.append({"type": "text", "text": instr})
                r = requests.post(self.url + "/v1/messages", timeout=120, json={
                    "model": self.model, "max_tokens": 300,
                    "messages": [{"role": "user", "content": content}]},
                    headers={"x-api-key": self.key, "anthropic-version": "2023-06-01",
                             "content-type": "application/json"})
                r.raise_for_status()
                text = "".join(b.get("text", "") for b in r.json()["content"] if b.get("type") == "text")
        except requests.RequestException as e:
            detail = ""
            try:
                detail = " - " + e.response.text[:200]
            except Exception:
                pass
            raise RuntimeError(t("e_vlm", be=self.be, e=e, detail=detail))
        text = re.sub(r"\s+", " ", text).strip().strip('"').strip()
        if not text:
            raise RuntimeError(t("e_vlm_empty"))
        return text[:700]


def sample_jpgs(path, n=3, width=512):
    cnt = probe_video(path, count=True)["frames"] or 1
    out = []
    with tempfile.TemporaryDirectory() as td:
        for k in range(n):
            idx = min(cnt - 1, int(cnt * (k + 0.5) / n))
            dest = os.path.join(td, f"f{k}.jpg")
            run_ff(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", path,
                    "-vf", f"select=eq(n\\,{idx}),scale={width}:-2", "-frames:v", "1", "-q:v", "3", dest])
            with open(dest, "rb") as fh:
                out.append(fh.read())
    return out


# =============================================================================================
#  Worker
# =============================================================================================
class Worker:
    def __init__(self, cfg, video, ui_q, stop_evt, mode="run"):
        self.cfg, self.video, self.q, self.stop, self.mode = cfg, video, ui_q, stop_evt, mode
        self.stem = os.path.splitext(os.path.basename(video))[0]
        self.key = safe_name(self.stem)
        vdir = os.path.dirname(video)
        self.work = os.path.join(vdir, f"{self.stem}_work")
        self.pre_dir = os.path.join(self.work, "pre")
        self.parts_dir = os.path.join(self.work, "parts")
        self.out_dir = os.path.join(self.work, "output")
        self.tail_dir = os.path.join(self.work, "tails")
        self.state_path = os.path.join(self.work, "state.json")
        self.prompts_path = os.path.join(self.work, "prompts.json")
        self.comfy = cfg["comfy_url"].rstrip("/")
        self.durations = []
        self.vlm = None
        self.image_file = None

    # ---------- helpers ----------
    def log(self, m):
        self.q.put(("log", m))

    def progress(self, frac, text=""):
        self.q.put(("progress", frac, text))

    def check_stop(self):
        if self.stop.is_set():
            raise Stop()

    def save_state(self):
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.state_path)

    # ---------- main flow ----------
    def run(self):
        ok = False
        try:
            self._run()
            ok = True
        except Stop:
            self.log(t("n_stopped"))
        except Exception as e:
            self.log(t("n_error", e=e))
        self.q.put(("done", ok, self.mode))

    def _sig(self):
        c = self.cfg
        st = os.stat(self.video)
        return {"video": [self.video, st.st_size, int(st.st_mtime)], "W": int(c["seg_frames"]),
                "P": self.kit.P, "fps": float(c["proc_fps"]), "size": [int(c["width"]), int(c["height"])],
                "scene": float(c["scene_thresh"]), "min_shot": float(c["min_shot_sec"])}

    def _new_state(self):
        return {"version": STATE_VERSION, "sig": self._sig(), "norm_done": False, "split_done": False,
                "segs": [], "fps": None, "total": None, "cuts": [], "merged": False}

    def _run(self):
        c = self.cfg
        W = int(c["seg_frames"])
        with open(c["workflow"], encoding="utf-8") as f:
            self.kit = WorkflowKit(json.load(f))
        self.log(self.kit.describe())
        if self.mode == "pick":
            return self._pick()
        if W < self.kit.P + 12 or (W - 1) % 4:
            raise RuntimeError(t("e_frames", min=self.kit.P + 12))
        os.makedirs(self.work, exist_ok=True)
        os.makedirs(self.out_dir, exist_ok=True)

        if os.path.exists(self.state_path):
            with open(self.state_path, encoding="utf-8") as f:
                self.state = json.load(f)
            if self.state.get("version") != STATE_VERSION:
                raise RuntimeError(t("e_version", name=os.path.basename(self.work)))
            if self.state["sig"] != self._sig():
                if any(s.get("status") == "done" for s in self.state["segs"]):
                    self.log(t("n_keep", name=os.path.basename(self.work)))
                else:
                    self.log(t("n_replan"))
                    self.state = self._new_state()
                    self.save_state()
            else:
                self.log(t("n_resume"))
        else:
            self.state = self._new_state()
            self.save_state()

        self.norm = os.path.join(self.pre_dir, f"{self.key}_norm.mp4")
        if not (self.state["norm_done"] and os.path.exists(self.norm)):
            self.normalize()
        if not self.state["split_done"]:
            self.split()
        segs = self.state["segs"]
        self.q.put(("plan", copy.deepcopy(segs), self.state["fps"]))

        if self.mode == "plan":
            self.progress(1.0, t("p_planready"))
            return
        if self.mode == "prompts":
            self.fill_prompts(only_missing=True)
            return

        # --- run ---
        limit = int(c.get("max_segments") or 0)
        todo = segs[:limit] if limit > 0 else segs
        if limit > 0:
            self.log(t("n_test", n=len(todo), total=len(segs)))
        self.upload_reference()
        self.gsig = self.run_signature()
        total = len(todo)
        redo, warned = False, False
        for i, s in enumerate(todo):
            self.check_stop()
            if s["kind"] == "first":
                redo = False                      # a new shot starts a fresh chain
            done = s["status"] == "done" and s.get("v") == 1 and os.path.exists(self.seg_out(i))
            if done and s.get("gsig") != self.gsig:
                redo = True                       # rendered with other settings: redo it and the rest of its chain
            if done and not redo:
                continue
            if done:
                if not warned:
                    self.log(t("n_changed", i=i + 1))
                    warned = True
                self.reset_segment(i)
            self.process_segment(i, total)
        self.check_stop()
        self.merge(todo, partial=len(todo) < len(segs))
        self.progress(1.0, t("p_finished"))
        self.q.put(("finished", self.final_path))

    def run_signature(self):
        c = self.cfg
        img = c["ref_image"]
        parts = [os.path.getsize(img), int(os.path.getmtime(img)), c.get("prompt", ""), c.get("negative", ""),
                 c.get("track_drv", ""), c.get("track_ref", ""), c.get("seed", -1), c["width"], c["height"],
                 c.get("person", ""), c.get("sort_by", ""), c.get("ref_fit", "crop"), c.get("ref_zoom", 100),
                 int(os.path.getmtime(c["workflow"]))]
        return hashlib.sha1(json.dumps(parts, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]

    def reset_segment(self, i):
        s = self.state["segs"][i]
        s.update({"status": "pending", "prompt_id": None})
        s.pop("v", None)
        s.pop("gsig", None)
        for pth in (self.seg_out(i), os.path.join(self.tail_dir, f"tail_{i:04d}.mp4")):
            if os.path.exists(pth):
                os.remove(pth)
        self.save_state()

    # ---------- pick the person to replace ----------
    @staticmethod
    def mask_is_empty(path):
        p = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf",
                            "format=gray,signalstats,metadata=mode=print:file=-", "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=NOWIN)
        m = re.search(r"YMIN=(\d+)", p.stdout)
        return bool(m) and int(m.group(1)) >= 250          # all white = nobody marked

    def _pick(self):
        c = self.cfg
        d = os.path.join(self.work, "pick")
        os.makedirs(d, exist_ok=True)
        Wd, Hd = int(c["width"]), int(c["height"])
        frame = os.path.join(d, "frame0.png")
        run_ff(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", self.video, "-vf",
                f"scale={Wd}:{Hd}:force_original_aspect_ratio=increase:flags=lanczos,crop={Wd}:{Hd},setsar=1",
                "-frames:v", "1", frame])
        no_conn = t("e_noconn")
        try:
            img = self.upload(frame, f"scail2/{self.key}")
        except requests.RequestException:
            raise RuntimeError(no_conn)
        text = c.get("track_drv", "")
        self.log(t("n_looking", text=text))
        thumbs, stop_why = [], None
        for k in range(self.kit.max_people):
            self.check_stop()
            wf = self.kit.preview_graph(img, text, k, c.get("sort_by") or "left_to_right")
            try:
                r = requests.post(f"{self.comfy}/prompt", json={"prompt": wf}, timeout=60)
            except requests.RequestException:
                raise RuntimeError(no_conn)
            if r.status_code != 200:
                raise RuntimeError(t("e_prev_rej", code=r.status_code, txt=r.text[:600]))
            pid, data = r.json()["prompt_id"], None
            while True:
                self.check_stop()
                try:
                    st, data = self.prompt_status(pid)
                except requests.RequestException:
                    raise RuntimeError(no_conn)
                if st == "done":
                    break
                if st == "error":
                    if k > 0:
                        stop_why, data = t("w_err", msg=data), None     # a person number that does not exist
                        break
                    raise RuntimeError(t("e_prev_fail", msg=data))
                if st == "missing":
                    raise RuntimeError(t("e_prev_gone"))
                time.sleep(0.5)
            if data is None:
                break
            mask = os.path.join(d, f"mask_{k}.png")
            self.download_image(data, mask)
            if self.mask_is_empty(mask):
                stop_why = t("w_empty")
                break
            thumb = os.path.join(d, f"person_{k + 1}.png")
            run_ff(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", frame, "-i", mask,
                    "-filter_complex", f"[1:v]scale={Wd}:{Hd}[m];[0:v][m]blend=all_mode=multiply,scale=360:-2",
                    "-frames:v", "1", thumb])
            thumbs.append(thumb)
            self.progress((k + 1) / self.kit.max_people, t("p_person", n=k + 1))
        else:
            self.log(t("n_pick_max", n=self.kit.max_people))
        if thumbs and stop_why:
            self.log(t("n_pick_end", n=len(thumbs) + 1, m=len(thumbs), why=stop_why, text=text))
        if not thumbs:
            raise RuntimeError(t("e_noperson", text=text))
        self.log(t("n_found", n=len(thumbs)))
        self.q.put(("pick", thumbs, text))

    def download_image(self, outputs, dest):
        for node_out in outputs.values():
            for f in (node_out.get("images", []) if isinstance(node_out, dict) else []):
                if isinstance(f, dict) and f.get("type", "output") == "output":
                    params = {"filename": f["filename"], "subfolder": f.get("subfolder", ""), "type": "output"}
                    r = requests.get(f"{self.comfy}/view", params=params, timeout=60)
                    r.raise_for_status()
                    with open(dest, "wb") as fh:
                        fh.write(r.content)
                    return
        raise RuntimeError(t("e_noimg"))

    def seg_name(self, i):
        return f"seg_{i:04d}.mp4"

    def seg_out(self, i):
        return os.path.join(self.out_dir, self.seg_name(i))

    # ---------- step 1: normalize ----------
    def normalize(self):
        c = self.cfg
        W_, H_ = int(c["width"]), int(c["height"])
        fps = float(c["proc_fps"])
        os.makedirs(self.pre_dir, exist_ok=True)
        vf = []
        if fps > 0:
            vf.append(f"fps={fps:g}")
        vf += [f"scale={W_}:{H_}:force_original_aspect_ratio=increase:flags=lanczos",
               f"crop={W_}:{H_}", "setsar=1", "format=yuv420p"]
        tmp = self.norm + ".part.mp4"
        self.log(t("n_prep", w=W_, h=H_, fps=t("n_prep_fps", fps=fps) if fps > 0 else t("n_prep_src")))
        self.progress(0, t("p_prep"))
        dur = 0.0
        try:
            p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                "-of", "default=nw=1:nk=1", self.video], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", creationflags=NOWIN)
            dur = float(p.stdout.strip())
        except Exception:
            pass
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-y",
               "-i", self.video, "-map", "0:v:0", "-an", "-sn", "-dn", "-map_chapters", "-1",
               "-map_metadata", "-1", "-vf", ",".join(vf), "-c:v", "libx264", "-crf", str(NORM_CRF),
               "-preset", "veryfast", "-pix_fmt", "yuv420p", tmp]
        logp = os.path.join(self.work, "normalize_ffmpeg.log")
        with open(logp, "w", encoding="utf-8") as logf:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=logf,
                                    text=True, encoding="utf-8", errors="replace", creationflags=NOWIN)
            try:
                for line in proc.stdout:
                    self.check_stop()
                    if dur > 0 and line.startswith("out_time_us="):
                        try:
                            tsec = int(line.split("=", 1)[1]) / 1e6
                        except ValueError:
                            continue
                        frac = max(0.0, min(1.0, tsec / dur))
                        self.progress(frac * 0.02, t("p_prep_pct", pct=int(frac * 100)))
                proc.wait()
            except BaseException:
                proc.kill()
                proc.wait()
                if os.path.exists(tmp):
                    os.remove(tmp)
                raise
        if proc.returncode != 0:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise RuntimeError(t("e_prep_fail", log=logp))
        os.replace(tmp, self.norm)
        self.state["norm_done"] = True
        self.state["split_done"] = False
        self.save_state()

    # ---------- step 2: plan + cut windows ----------
    def detect_cuts(self, fps, total, thresh):
        self.log(t("n_cuts", th=thresh))
        p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", self.norm, "-map", "0:v:0", "-an",
                            "-vf", f"scale=320:-2,select='gt(scene,{thresh})',showinfo", "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=NOWIN)
        if p.returncode != 0:
            raise RuntimeError(t("e_cut", err=p.stderr[-500:]))
        cuts = set()
        for m in re.finditer(r"pts_time:\s*(-?[0-9.]+)", p.stderr):
            f = int(round(float(m.group(1)) * float(fps)))
            if 0 < f < total:
                cuts.add(f)
        return sorted(cuts)

    def split(self):
        c = self.cfg
        self.progress(0.02, t("p_analyzing"))
        info = probe_video(self.norm, count=True)
        fps, total = info["fps"], info["frames"]
        if not total:
            raise RuntimeError(t("e_nframes"))
        thresh = float(c.get("scene_thresh") or 0)
        cuts = self.detect_cuts(fps, total, thresh) if thresh > 0 else []
        shots = make_shots(total, cuts, float(fps), float(c["min_shot_sec"]))
        segs = plan_segments(shots, int(c["seg_frames"]), self.kit.P)
        self.log(t("n_plan", total=total, fps=float(fps), sec=total / float(fps), shots=len(shots), segs=len(segs)))

        if os.path.isdir(self.parts_dir):
            shutil.rmtree(self.parts_dir)
        os.makedirs(self.parts_dir)
        Wd, Hd = info["width"], info["height"]
        fsize = Wd * Hd * 3 // 2
        reader = subprocess.Popen(["ffmpeg", "-v", "error", "-i", self.norm, "-map", "0:v:0", "-f", "rawvideo",
                                   "-pix_fmt", "yuv420p", "-"], stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, creationflags=NOWIN)
        buf, nread = deque(maxlen=int(c["seg_frames"])), 0
        try:
            for i, s in enumerate(segs):
                self.check_stop()
                end = s["src"] + s["real"]
                while nread < end:
                    f = reader.stdout.read(fsize)
                    if len(f) < fsize:
                        raise RuntimeError(t("e_ended"))
                    buf.append(f)
                    nread += 1
                base = nread - len(buf)
                frames = [buf[j - base] for j in range(s["src"], end)]
                frames += [frames[-1]] * (s["pad"] - s["real"])      # hold the last frame
                out = os.path.join(self.parts_dir, self.seg_name(i))
                enc = subprocess.Popen(
                    ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{Wd}x{Hd}",
                     "-framerate", str(fps), "-i", "-", "-c:v", "libx264", "-crf", str(CHUNK_CRF),
                     "-preset", "veryfast", "-pix_fmt", "yuv420p", out],
                    stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NOWIN)
                try:
                    for f in frames:
                        enc.stdin.write(f)
                    enc.stdin.close()
                    err = enc.stderr.read()
                    if enc.wait() != 0:
                        raise RuntimeError(f"ffmpeg error:\n{err.decode('utf-8', 'replace')[-600:]}")
                except BaseException:
                    enc.kill()
                    raise
                got = probe_video(out, count=True)["frames"]
                if got != s["pad"]:
                    raise RuntimeError(t("e_expected", name=self.seg_name(i), exp=s["pad"], got=got))
                s.update({"status": "pending", "prompt_id": None})
                self.progress(0.02 + 0.03 * (i + 1) / len(segs), t("p_cutting", i=i + 1, n=len(segs)))
        finally:
            try:
                reader.stdout.close()
            except Exception:
                pass
            reader.kill()
            reader.wait()
        self.state.update({"segs": segs, "fps": [fps.numerator, fps.denominator], "total": total,
                           "cuts": cuts, "split_done": True})
        self.save_state()
        self.log(t("n_created", n=len(segs), dir=self.parts_dir))

    # ---------- prompts ----------
    def get_vlm(self):
        if not self.vlm:
            self.vlm = VLM(self.cfg)
        return self.vlm

    def auto_action(self, i):
        self.log(t("n_asking", i=i + 1, be=self.cfg["vlm_backend"]))
        jpgs = sample_jpgs(os.path.join(self.parts_dir, self.seg_name(i)))
        return self.get_vlm().describe(jpgs)

    def fill_prompts(self, only_missing=True):
        data = load_prompts(self.prompts_path)
        segs = self.state["segs"]
        for i in range(len(segs)):
            self.check_stop()
            if only_missing and data["actions"].get(str(i), "").strip():
                continue
            try:
                data["actions"][str(i)] = self.auto_action(i)
            except RuntimeError as e:
                raise RuntimeError(t("e_vlm_hint", e=e))
            save_prompts(self.prompts_path, data)
            self.q.put(("prompts_changed",))
            self.progress((i + 1) / len(segs), t("p_prompts", i=i + 1, n=len(segs)))
        self.log(t("n_prompts_ready"))

    def seg_prompt(self, i):
        data = load_prompts(self.prompts_path)          # read fresh: edits made during a run still count
        action = data["actions"].get(str(i), "").strip()
        if not action and self.cfg.get("prompt_mode") == "auto":
            action = self.auto_action(i)
            data["actions"][str(i)] = action
            save_prompts(self.prompts_path, data)
            self.q.put(("prompts_changed",))
        prompt = compose_prompt(self.cfg.get("prompt", ""), action)
        if not prompt and not getattr(self, "_warned_prompt", False):
            self._warned_prompt = True
            self.log(t("n_noprompt", i=i + 1))
        return prompt

    # ---------- ComfyUI ----------
    def upload(self, src, subfolder):
        name = os.path.basename(src)
        with open(src, "rb") as fh:
            r = requests.post(f"{self.comfy}/upload/image",
                              files={"image": (name, fh, "application/octet-stream")},
                              data={"subfolder": subfolder, "type": "input", "overwrite": "true"}, timeout=300)
        if r.status_code != 200:
            raise RuntimeError(t("e_upload", name=name, code=r.status_code, txt=r.text[:300]))
        j = r.json()
        s = j.get("subfolder") or ""
        return f"{s}/{j['name']}" if s else j["name"]

    def prepared_reference(self):
        img = self.cfg.get("ref_image", "")
        if self.cfg.get("ref_fit") != "pad":
            return img
        os.makedirs(self.pre_dir, exist_ok=True)
        out = os.path.join(self.pre_dir, "reference_fit.png")
        run_ff(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", img, "-vf",
                fit_filter("pad", int(self.cfg["width"]), int(self.cfg["height"]), corner_color(img),
                           self.cfg.get("ref_zoom", 100)),
                "-frames:v", "1", out])
        return out

    def upload_reference(self):
        img = self.cfg.get("ref_image", "")
        if not os.path.isfile(img):
            raise RuntimeError(t("e_noref"))
        try:
            self.image_file = self.upload(self.prepared_reference(), f"scail2/{self.key}")
        except requests.RequestException:
            raise RuntimeError(t("e_noconn"))

    def ensure_tail(self, j):
        """Lossless-ish video with the last P frames of segment j (the anchor of segment j+1)."""
        os.makedirs(self.tail_dir, exist_ok=True)
        tail = os.path.join(self.tail_dir, f"tail_{j:04d}.mp4")
        if os.path.exists(tail):
            return tail
        src = self.seg_out(j)
        n = probe_video(src, count=True)["frames"]
        P, fps = self.kit.P, float(Fraction(*self.state["fps"]))
        run_ff(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-an",
                "-vf", f"select=gte(n\\,{n - P}),setpts=N/{fps:.6f}/TB", "-frames:v", str(P),
                "-c:v", "libx264", "-crf", "3", "-preset", "veryfast", "-pix_fmt", "yuv420p", tail])
        return tail

    def submit(self, i):
        s = self.state["segs"][i]
        name = self.seg_name(i)
        sub = f"scail2/{self.key}"
        video_file = self.upload(os.path.join(self.parts_dir, name), sub)
        prev_file = self.upload(self.ensure_tail(i - 1), sub) if s["kind"] == "cont" else None
        c = self.cfg
        prompt = self.seg_prompt(i)
        p = {"video_file": video_file, "image_file": self.image_file, "prev_file": prev_file,
             "prefix": f"video/SCAIL2_{self.key}_{name[:-4]}",
             "fps": float(Fraction(*self.state["fps"])), "width": int(c["width"]), "height": int(c["height"]),
             "positive": prompt, "negative": c.get("negative", ""), "track_drv": c.get("track_drv", ""),
             "track_ref": c.get("track_ref", ""), "seed": c.get("seed", -1),
             "person": c.get("person", ""), "sort_by": c.get("sort_by", "")}
        wf = self.kit.build(s["kind"], p)
        r = requests.post(f"{self.comfy}/prompt", json={"prompt": wf}, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(t("e_rej", code=r.status_code, txt=r.text[:700]))
        return r.json()["prompt_id"]

    def prompt_status(self, pid):
        r = requests.get(f"{self.comfy}/history/{pid}", timeout=15)
        data = r.json()
        if pid in data:
            st = data[pid].get("status", {})
            if st.get("status_str") == "error":
                msg = ""
                for m in st.get("messages", []):
                    if isinstance(m, list) and len(m) > 1 and isinstance(m[1], dict) \
                            and m[1].get("exception_message"):
                        msg = m[1]["exception_message"].strip().splitlines()[0]
                return "error", msg or "unknown error (check the ComfyUI console)"
            if st.get("completed"):
                return "done", data[pid].get("outputs", {})
            return "running", None
        q = requests.get(f"{self.comfy}/queue", timeout=15).json()
        for item in q.get("queue_running", []) + q.get("queue_pending", []):
            if len(item) > 1 and item[1] == pid:
                return "running", None
        return "missing", None

    def interrupt(self, pid):
        try:
            q = requests.get(f"{self.comfy}/queue", timeout=10).json()
            if any(len(it) > 1 and it[1] == pid for it in q.get("queue_running", [])):
                requests.post(f"{self.comfy}/interrupt", json={"prompt_id": pid}, timeout=10)
        except Exception:
            pass

    def download_output(self, outputs, dest):
        cands = []
        for node_id, node_out in outputs.items():
            if not isinstance(node_out, dict):
                continue
            for lst in node_out.values():
                if isinstance(lst, list):
                    for f in lst:
                        if isinstance(f, dict) and str(f.get("filename", "")).lower().endswith(VIDEO_EXT) \
                                and f.get("type", "output") == "output":
                            cands.append(f)
        if not cands:
            raise RuntimeError(t("e_novid"))
        f = cands[0]
        params = {"filename": f["filename"], "subfolder": f.get("subfolder", ""), "type": "output"}
        with requests.get(f"{self.comfy}/view", params=params, stream=True, timeout=60) as r:
            r.raise_for_status()
            tmp = dest + ".part"
            with open(tmp, "wb") as fh:
                for chunk in r.iter_content(1 << 20):
                    fh.write(chunk)
        os.replace(tmp, dest)

    def process_segment(self, i, total):
        s = self.state["segs"][i]
        pid = s.get("prompt_id")
        t0 = time.time()
        no_conn = t("e_noconn")
        if pid:
            try:
                st, _ = self.prompt_status(pid)
            except requests.RequestException:
                raise RuntimeError(no_conn)
            if st in ("missing", "error"):
                pid = None
        if not pid:
            self.log(t("n_send", i=i + 1, n=total, kind=t("kind_" + s["kind"]), frames=s["real"]))
            try:
                pid = self.submit(i)
            except requests.RequestException:
                raise RuntimeError(no_conn)
            s["status"], s["prompt_id"] = "submitted", pid
            self.save_state()
        else:
            self.log(t("n_track", i=i + 1, n=total))

        while True:
            if self.stop.is_set():
                self.interrupt(pid)
                raise Stop()
            try:
                st, data = self.prompt_status(pid)
            except requests.RequestException:
                raise RuntimeError(t("e_lost"))
            if st == "error":
                s["prompt_id"] = None
                self.save_state()
                raise RuntimeError(t("e_segfail", i=i + 1, msg=data))
            if st == "missing":
                self.log(t("n_missing", i=i + 1))
                pid = self.submit(i)
                s["prompt_id"] = pid
                self.save_state()
            if st == "done":
                dest = self.seg_out(i)
                self.download_output(data, dest)
                expect = s["pad"] if s["kind"] == "first" else s["pad"] - self.kit.P
                got = probe_video(dest, count=True)["frames"]
                if got != expect:
                    os.remove(dest)
                    s["prompt_id"] = None
                    self.save_state()
                    raise RuntimeError(t("e_framecount", i=i + 1, got=got, exp=expect))
                s["status"], s["v"], s["gsig"] = "done", 1, self.gsig
                stale = os.path.join(self.tail_dir, f"tail_{i:04d}.mp4")
                if os.path.exists(stale):
                    os.remove(stale)
                self.save_state()
                self.durations.append(time.time() - t0)
                break
            frac_in = 0.0
            if self.durations:
                frac_in = min(0.95, (time.time() - t0) / (sum(self.durations) / len(self.durations)))
            self.progress(0.05 + 0.9 * (i + frac_in) / total, self._eta_text(i, total, frac_in))
            time.sleep(2)
        self.progress(0.05 + 0.9 * (i + 1) / total, self._eta_text(i + 1, total, 0))
        self.log(t("n_segdone", i=i + 1, n=total))

    def _eta_text(self, done, total, frac_in):
        pct = int(5 + 90 * (done + frac_in) / total)
        txt = t("eta_txt", pct=pct, done=done, total=total)
        if self.durations:
            avg = sum(self.durations) / len(self.durations)
            remain = max(0, (total - done - frac_in) * avg)
            m, sec = divmod(int(remain), 60)
            h, m = divmod(m, 60)
            txt += t("eta_h", h=h, m=m) if h else t("eta_m", m=m, s=sec)
        return txt

    # ---------- merge ----------
    @staticmethod
    def _frames(path, fsize):
        p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-map", "0:v:0", "-f", "rawvideo",
                              "-pix_fmt", "yuv420p", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             creationflags=NOWIN)
        try:
            while True:
                buf = p.stdout.read(fsize)
                if len(buf) < fsize:
                    return
                yield buf
        finally:
            p.stdout.close()
            if p.poll() is None:
                p.kill()
            p.wait()

    def merge(self, segs, partial):
        self.log(t("n_merge"))
        self.progress(0.96, t("p_merge"))
        vdir = os.path.dirname(self.video)
        self.final_path = os.path.join(vdir, f"{self.stem}_scail2{'_test' if partial else ''}.mp4")
        info = probe_video(self.seg_out(0))
        Wd, Hd = info["width"], info["height"]
        fsize = Wd * Hd * 3 // 2
        fps = Fraction(*self.state["fps"])
        out_fps = float(self.cfg.get("out_fps") or 0)
        tmp = self.final_path + ".tmp.mp4"
        enc = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{Wd}x{Hd}",
               "-framerate", str(fps), "-i", "-"]
        if out_fps > 0:
            enc += ["-vf", f"fps={out_fps:g}"]
        enc += ["-c:v", "libx264", "-crf", str(FINAL_CRF), "-preset", "medium", "-pix_fmt", "yuv420p"]
        for k, opt in (("color_range", "-color_range"), ("color_space", "-colorspace"),
                       ("color_primaries", "-color_primaries"), ("color_transfer", "-color_trc")):
            v = info.get(k)
            if v and v not in ("unknown", "unspecified"):
                enc += [opt, v]
        enc.append(tmp)
        logf = open(os.path.join(self.work, "merge_ffmpeg.log"), "w", encoding="utf-8")
        proc = subprocess.Popen(enc, stdin=subprocess.PIPE, stderr=logf, creationflags=NOWIN)
        try:
            for i, s in enumerate(segs):
                self.check_stop()
                gen, k = self._frames(self.seg_out(i), fsize), 0
                try:
                    for f in gen:
                        if k >= s["keep"]:
                            break
                        proc.stdin.write(f)
                        k += 1
                finally:
                    gen.close()
                if k < s["keep"]:
                    raise RuntimeError(t("e_short", i=i + 1))
                self.progress(0.96 + 0.035 * (i + 1) / len(segs), t("p_merge_i", i=i + 1, n=len(segs)))
            proc.stdin.close()
            if proc.wait() != 0:
                raise RuntimeError(t("e_merge_ff", log=os.path.join(self.work, "merge_ffmpeg.log")))
        except BaseException:
            try:
                proc.stdin.close()
            except Exception:
                pass
            proc.kill()
            proc.wait()
            logf.close()
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        logf.close()

        self.progress(0.995, t("p_audio"))
        mux = ["ffmpeg", "-y", "-i", tmp, "-i", self.video, "-map", "0:v:0", "-map", "1:a?",
               "-map_chapters", "-1", "-map_metadata", "-1", "-c:v", "copy", "-shortest",
               "-movflags", "+faststart"]
        try:
            run_ff(mux + ["-c:a", "copy", self.final_path])
        except RuntimeError:
            run_ff(mux + ["-c:a", "aac", "-b:a", "256k", self.final_path])
        os.remove(tmp)
        self.state["merged"] = True
        self.save_state()
        self.log(t("n_done", path=self.final_path))


# =============================================================================================
#  GUI
# =============================================================================================

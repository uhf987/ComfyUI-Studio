'use strict';
const TOKEN = document.querySelector('meta[name=token]').content;
const $ = id => document.getElementById(id);

// ------------------------------------------------------------ languages: key: [Türkçe, English]
const TXT = {
  upscale: ['Kaliteyi yükselt', 'Upscale'], animate: ['Fotoğrafı canlandır', 'Animate a photo'],
  swap: ['Karakter değiştir', 'Swap character'], queue: ['Kuyruk', 'Queue'], settings: ['Ayarlar', 'Settings'],
  s_upscale: ['Videonu seç, gerisini program yapar.', 'Pick your video, the app does the rest.'],
  s_animate: ['Fotoğraf ve ses ver; konuşan, çalan ya da dans eden video al.', 'Give photos and audio; get a singing, playing or dancing video.'],
  s_swap: ['Videodaki kişiyi başka bir karakterle değiştir.', 'Replace the person in a video with another character.'],
  comfy_on: ['● ComfyUI bağlı', '● ComfyUI connected'], comfy_off: ['○ ComfyUI kapalı', '○ ComfyUI offline'],
  add: ['Kuyruğa ekle', 'Add to queue'], added: ['Kuyruğa eklendi.', 'Added to the queue.'],
  advanced: ['Gelişmiş ayarlar', 'Advanced settings'], wait: ['Hazırlanıyor…', 'Working…'],
  pick_video: ['Video seç', 'Choose video'], pick_videos: ['Video(lar) seç', 'Choose video(s)'],
  pick_photos: ['Fotoğraf ekle', 'Add photos'], pick_audio: ['Ses ekle', 'Add audio'],
  pick_image: ['Yeni karakter görseli', 'New character image'],
  click_drop: ['tıkla veya sürükle', 'click or drop'], remove: ['Sil', 'Remove'], browse: ['Gözat', 'Browse'],
  size: ['Yükseltmeden önce', 'Before upscaling'],
  size_none: ['Olduğu gibi yükselt', 'Upscale as it is'],
  size_hint: ['Video büyükse ve ekran kartı belleği yetmiyorsa küçük bir boyut seç. Videonun oranıyla aynı oranı seç, yoksa görüntü esner.', 'Choose a small size if the video is large and the GPU runs out of memory. Pick the same aspect ratio as the video, or the picture gets stretched.'],
  seedvr2: ['SeedVR2 kullan', 'Use SeedVR2'], seed_scale: ['SeedVR2 ölçeği (scale multiplier)', 'SeedVR2 scale multiplier'],
  seed_hint: ['Parçalar önce SeedVR2, sonra RelayVSR (4x) ile yükseltilir. Toplam büyütme: {total}x.', 'Chunks are upscaled with SeedVR2 first, then RelayVSR (4x). Total: {total}x.'],
  seed_out: ['Seçili boyutla çıktı yaklaşık {w}×{h} olur.', 'With the selected size the output is about {w}×{h}.'],
  elapsed: ['Geçen süre', 'Elapsed'], total_time: ['Süre', 'Time'],
  err_scale: ['SeedVR2 ölçeği 0.1 ile 4 arasında olmalı.', 'The SeedVR2 scale must be between 0.1 and 4.'],
  chunk_sec: ['Parça uzunluğu (sn)', 'Chunk length (s)'], overlap_sec: ['Bindirme (sn)', 'Overlap (s)'],
  scene_thresh: ['Sahne kesmesi eşiği (0 = kapalı)', 'Scene cut threshold (0 = off)'],
  pre_crf: ['Küçültme kalitesi (CRF)', 'Downscale quality (CRF)'], pre_preset: ['Küçültme preset', 'Downscale preset'],
  pre_cas: ['Keskinleştirme (0 = kapalı)', 'Sharpening (0 = off)'], pre_fps: ['Küçültme fps (0 = kaynak)', 'Downscale fps (0 = source)'],
  workflow: ['Workflow dosyası (boş = hazır gelen)', 'Workflow file (empty = built-in)'],
  mode: ['Ne yapsın?', 'What should it do?'], sing: ['Şarkı söylesin / konuşsun', 'Sing / talk'],
  instrument: ['Enstrüman çalsın', 'Play an instrument'], dance: ['Dans etsin', 'Dance'],
  LYRICS: ['Sözler (bu seste söylenen)', 'Words spoken or sung in this audio'],
  INSTRUMENT: ['Enstrüman (örn. guitar)', 'Instrument (e.g. guitar)'],
  GENRE_TEMPO: ['Tür / tempo (isteğe bağlı)', 'Genre / tempo (optional)'], DANCE: ['Dans tarzı (isteğe bağlı)', 'Dance style (optional)'],
  fast: ['Hızlı mod', 'Fast mode'], fast_hint: ['Kapatırsan daha kaliteli ama çok daha yavaş.', 'Turning it off is better quality but much slower.'],
  auto_res: ['Boyutu fotoğrafın oranına göre ayarla', "Match the photo's aspect ratio"],
  mp: ['Megapiksel', 'Megapixels'], pad: ['Süreye ek (sn)', 'Extra seconds'],
  templates: ['Prompt şablonu', 'Prompt template'], reset: ['Varsayılana dön', 'Reset'],
  nodes: ["Düğüm ID'leri", 'Node IDs'], wf_settings: ['Workflow ayarları (adım, sampler, fps…)', 'Workflow settings (steps, sampler, fps…)'],
  wf_show: ['Ayarları göster', 'Show settings'],
  what: ['Videoda ne değişecek? (İngilizce)', 'What should change in the video? (English)'],
  newchar: ['Yeni karakteri anlat (İngilizce)', 'Describe the new character (English)'],
  quality: ['Kalite', 'Quality'], q1: ['En iyi (önerilen)', 'Best (recommended)'], q2: ['Daha hızlı', 'Faster'],
  q3: ['En hızlı', 'Fastest'], q0: ['Bütçe boyutunun aynısı', 'Exactly the budget size'],
  preview: ['Önizleme', 'Preview'], size_now: ['Üretim boyutu', 'Render size'],
  warn_crop_video: ['Videonun %{pct} kadarı kırpılacak.', '{pct}% of the video will be cropped.'],
  warn_crop_ref: ['Karakter görselinin %{pct} kadarı kırpılacak.', '{pct}% of the character image will be cropped.'],
  test: ['Kısa deneme', 'Quick test'], test_n: ['Kısa denemede parça sayısı', 'Segments in a quick test'],
  budget: ['Ekran kartına sığan boyut (VRAM bütçesi)', 'Size that fits your GPU (VRAM budget)'],
  aspect: ['En-boy oranı', 'Aspect ratio'], auto: ['Otomatik', 'Automatic'],
  people: ['Birden fazla kişi varsa', 'If there are several people'], pick_people: ['İlk karede kişileri göster', 'Show people on the first frame'],
  person: ['Değişecek kişi no (boş = hepsi)', 'Person number(s) to replace (empty = all)'], sort_by: ['Kişi sırası', 'Person order'],
  left_to_right: ['Soldan sağa', 'Left to right'], area: ['Büyükten küçüğe', 'Largest first'], none: ['Algılanma sırası', 'Detection order'],
  negative: ['İstenmeyenler (negative prompt)', 'Negative prompt'], track_ref: ['Görseldeki karakter', 'Character in the image'],
  ref_fit: ['Karakter görseli yerleşimi', 'Character image placement'], crop: ['Kareyi doldur (kırpar)', 'Fill the frame (crops)'],
  pad_fit: ['Görselin tamamını koru', 'Keep the whole image'], ref_zoom: ['Kare içindeki boyut (%)', 'Size inside the frame (%)'],
  seg_frames: ['Parça başına kare (4k+1)', 'Frames per segment (4k+1)'], proc_fps: ['İşleme fps (0 = kaynak)', 'Processing fps (0 = source)'],
  out_fps: ['Çıktı fps (0 = aynı)', 'Output fps (0 = same)'], seed: ['Seed (-1 = workflow)', 'Seed (-1 = workflow)'],
  segments: ['Parça parça prompt düzenleme', 'Per-segment prompts'], plan: ['Parçaları hazırla', 'Prepare segments'],
  fill: ['Boş promptları otomatik yaz', 'Write empty prompts automatically'], redo: ['Buradan yeniden üret', 'Redo from here'],
  prompt_mode: ['Parça promptu', 'Segment prompt'], same: ['Hepsinde aynı', 'Same for all'], auto_vlm: ['Görüntü modeli yazsın', 'Written by a vision model'],
  vlm_backend: ['Görüntü modeli', 'Vision model'], vlm_url: ['Adres', 'Address'], vlm_model: ['Model adı', 'Model name'],
  vlm_key: ['API anahtarı (kaydedilmez)', 'API key (not saved)'], subject: ['Karaktere nasıl hitap edilsin', 'How to refer to the character'],
  waiting: ['sırada', 'waiting'], running: ['çalışıyor', 'running'], done: ['bitti', 'done'], error: ['hata', 'failed'], stopped: ['durduruldu', 'stopped'],
  empty: ['Henüz iş yok.', 'No jobs yet.'], stop: ['Durdur', 'Stop'], start_q: ['Kuyruğu başlat', 'Start queue'],
  paused: ['Kuyruk bekliyor.', 'The queue is paused.'], retry: ['Devam et', 'Resume'], details: ['Ayrıntılar', 'Details'],
  to_upscale: ['Bunu yükselt', 'Upscale this'], clear: ['Bitenleri temizle', 'Clear finished'],
  language: ['Dil', 'Language'], comfy_url: ['ComfyUI adresi', 'ComfyUI address'],
  err_file: ['Dosya bulunamadı.', 'File not found.'], err_ffmpeg: ['ffmpeg ve ffprobe bulunamadı. ffmpeg.exe dosyalarını programın yanına koyun.', 'ffmpeg and ffprobe were not found. Put them next to the program.'],
  err_ui_format: ["Workflow ComfyUI'den 'Export (API)' ile kaydedilmeli.", "Export the workflow with 'Export (API)' in ComfyUI."],
  err_audio: ['Ses dosyası okunamadı.', 'Could not read the audio file.'], err_comfy: ["ComfyUI'ye bağlanılamadı. Açık mı?", 'Cannot connect to ComfyUI. Is it running?'],
  err_novideo: ['Önce video seçin.', 'Choose a video first.'], err_nophoto: ['En az bir fotoğraf ekleyin.', 'Add at least one photo.'],
  err_noaudio: ['En az bir ses dosyası ekleyin.', 'Add at least one audio file.'], err_noimage: ['Karakter görselini seçin.', 'Choose the character image.'],
  err_req_LYRICS: ['Her şarkı satırına sözleri yazın.', 'Type the words for every singing row.'],
  err_req_INSTRUMENT: ['Enstrümanın adını yazın.', 'Type the instrument.'],
  err_track: ["'Ne değişecek' ve 'Görseldeki karakter' boş olamaz.", "'What should change' and 'Character in the image' cannot be empty."],
  err_person: ['Kişi numarası 2 veya 1,3 gibi yazılmalı.', 'Write person numbers like 2 or 1,3.'],
  err_budget: ['VRAM bütçesi 512x1024 gibi yazılmalı.', 'Write the VRAM budget like 512x1024.'],
  err_busy: ['Ekran kartı şu an meşgul. İş bitince veya durdurunca tekrar deneyin.', 'The GPU is busy. Try again after the job ends or is stopped.'],
  err_dialog: ['Dosya penceresi açılamadı. pywebview kurulu olmalı.', 'Could not open the file dialog. Install pywebview.'],
};
let S, TPL, BACKENDS, SWAPDEF, view = 'upscale', jobs = [], paused = false, comfyOk = false, vlmKey = '';
const form = {videos: [], photos: [], clips: [], video: null, image: null, people: [], segments: null, preview: null};
const open = {};                      // which <details> are open

function t(k, v) {
  let s = TXT[k] ? TXT[k][S.lang === 'en' ? 1 : 0] : k;
  if (v) s = s.replace(/\{(\w+)\}/g, (m, x) => x in v ? v[x] : m);
  return s;
}
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const tmsg = s => String(s).startsWith('@') ? t(String(s).slice(1)) : String(s);

async function api(url, body) {
  const r = await fetch(url, body === undefined ? {headers: {'X-Studio': TOKEN}} :
    {method: 'POST', headers: {'X-Studio': TOKEN, 'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const j = await r.json().catch(() => ({error: r.statusText}));
  if (!r.ok) throw new Error(tmsg(j.error));
  return j;
}
function note(m, ok) { const e = $('msg'); if (e) { e.textContent = m; e.className = ok ? 'ok' : ''; } }
let saveTimer;
function save() { clearTimeout(saveTimer); saveTimer = setTimeout(() => api('/api/settings', S).catch(e => note(e.message)), 300); }
async function guard(btn, fn) {
  if (btn) btn.disabled = true;
  note(t('wait'), true);
  try { await fn(); if ($('msg') && $('msg').textContent === t('wait')) note(''); }
  catch (e) { note(e.message); }
  finally { if (btn) btn.disabled = false; }
}

// ------------------------------------------------------------ form building blocks
// data-s="swap.budget" binds a control to S.swap.budget
const get = path => path.split('.').reduce((o, k) => o?.[k], S);
function set(path, v) { const k = path.split('.'), last = k.pop(); k.reduce((o, x) => o[x] ??= {}, S)[last] = v; save(); }
function input(path, label, type = 'text', hint = '') {
  return `<label class="f">${esc(label)}<input type="${type}" step="any" data-s="${path}" value="${esc(get(path))}"></label>` +
    (hint ? `<div class="hint">${esc(hint)}</div>` : '');
}
function select(path, label, opts) {
  const option = ([v, n]) => Array.isArray(n)       // [group name, [options]]
    ? `<optgroup label="${esc(v)}">${n.map(option).join('')}</optgroup>`
    : `<option value="${esc(v)}" ${String(get(path)) === String(v) ? 'selected' : ''}>${esc(n)}</option>`;
  return `<label class="f">${esc(label)}<select data-s="${path}">${opts.map(option).join('')}</select></label>`;
}
const check = (path, label) => `<label class="check"><input type="checkbox" data-s="${path}" ${get(path) ? 'checked' : ''}>${esc(label)}</label>`;
const details = (key, title, body) => `<details data-d="${key}" ${open[key] ? 'open' : ''}><summary>${esc(title)}</summary>${body}</details>`;
const drop = (act, title, sub, img) => `<button type="button" class="drop" data-act="${act}">${img ? `<img src="${img}" alt="">` : ''}<b>${esc(title)}</b><span>${esc(sub || t('click_drop'))}</span></button>`;
const footer = buttons => `<div class="actions"><span id="msg" aria-live="polite"></span>${buttons}</div>`;
const head = k => `<h1>${esc(t(k))}</h1><p class="sub">${esc(t('s_' + k))}</p>`;
const wfInput = k => `<div class="row"><div class="grow">${input(k + '.workflow', t('workflow'))}</div><button class="btn small" data-act="wf" data-k="${k}">${esc(t('browse'))}</button></div>`;

// "before upscaling" sizes, up to 1080p
const SIZES = {
  '16:9': ['426x240', '640x360', '854x480', '960x540', '1024x576', '1280x720', '1366x768', '1600x900', '1920x1080'],
  '4:3': ['320x240', '480x360', '512x384', '640x480', '736x552', '768x576', '800x600', '960x720', '1024x768',
    '1152x864', '1280x960', '1440x1080'],
};
const sizeOptions = () => [['', t('size_none')], ...Object.entries(SIZES).map(([ratio, list]) =>
  [ratio, list.map(v => [v, `${v.replace('x', '×')} (${ratio})`])])];
function seedInfo() {
  const k = Number(S.upscale.seed_scale) || 0;
  let s = t('seed_hint', {total: +(k * 4).toFixed(2)});
  if (S.upscale.size && k) {
    const [w, h] = S.upscale.size.split('x').map(n => Math.round(n * k * 4));
    s += ' ' + t('seed_out', {w, h});
  }
  return s;
}
function clock(j) {
  const s = Math.floor(j.elapsed + (j.started ? Math.max(0, Date.now() / 1000 - j.started) : 0));
  const p = n => String(n).padStart(2, '0');
  return s || j.started ? `⏱ ${t(j.started ? 'elapsed' : 'total_time')}: ${p(Math.floor(s / 3600))}:${p(Math.floor(s / 60) % 60)}:${p(s % 60)}` : '';
}

// ------------------------------------------------------------ views
const VIEWS = {
  upscale() {
    return head('upscale') +
      drop('videos', t('pick_videos'), form.videos.map(f => f.name).join(', ')) +
      select('upscale.size', t('size'), sizeOptions()) + `<div class="hint">${esc(t('size_hint'))}</div>` +
      check('upscale.seedvr2', t('seedvr2')) +
      (S.upscale.seedvr2 ? input('upscale.seed_scale', t('seed_scale'), 'number') +
        `<div class="hint" id="seedinfo">${esc(seedInfo())}</div>` : '') +
      details('up', t('advanced'), `<div class="cols">${['chunk_sec', 'overlap_sec', 'scene_thresh', 'pre_crf', 'pre_cas', 'pre_fps']
        .map(k => `<div>${input('upscale.' + k, t(k), 'number')}</div>`).join('')}<div>${input('upscale.pre_preset', t('pre_preset'))}</div></div>${wfInput('upscale')}`) +
      footer(`<button class="btn main" data-act="add">${esc(t('add'))}</button>`);
  },

  animate() {
    const clips = form.clips.map((c, i) => {
      const fields = {sing: ['LYRICS'], instrument: ['INSTRUMENT', 'GENRE_TEMPO'], dance: ['DANCE']}[c.mode];
      const photo = form.photos.length ? form.photos[i % form.photos.length] : null;
      return `<div class="card"><div class="row">${photo ? `<img src="${photo.url}" alt="" style="height:46px;border-radius:6px">` : ''}
        <b class="grow">${i + 1}. ${esc(c.name)} <span class="hint">${c.duration} s</span></b>
        <button class="btn small" data-act="rmclip" data-i="${i}">${esc(t('remove'))}</button></div>
        <audio controls src="${c.url}" style="width:100%;height:34px;margin-top:8px"></audio>
        <label class="f">${esc(t('mode'))}<select data-clip="${i}" data-k="mode">${['sing', 'instrument', 'dance'].map(m =>
          `<option value="${m}" ${m === c.mode ? 'selected' : ''}>${esc(t(m))}</option>`).join('')}</select></label>
        ${fields.map(f => `<label class="f">${esc(t(f))}${f === 'LYRICS'
          ? `<textarea data-clip="${i}" data-k="${f}">${esc(c.values[f])}</textarea>`
          : `<input type="text" data-clip="${i}" data-k="${f}" value="${esc(c.values[f])}">`}</label>`).join('')}</div>`;
    }).join('');
    const photos = form.photos.map((p, i) => `<div><img src="${p.url}" alt="" style="max-height:80px">
      <button class="btn small" data-act="rmphoto" data-i="${i}">${esc(t('remove'))}</button></div>`).join('');
    const m = S.animate.tplMode || 'sing';
    const nodes = Object.keys(S.animate.nodes).map(k => `<div>${input('animate.nodes.' + k, k)}</div>`).join('');
    return head('animate') + `<div class="grid2">${drop('photos', t('pick_photos'))}${drop('audio', t('pick_audio'))}</div>
      <div class="thumbs">${photos}</div>${clips}` +
      details('an', t('advanced'), check('animate.fast', t('fast')) + `<div class="hint">${esc(t('fast_hint'))}</div>` +
        check('animate.auto_res', t('auto_res')) +
        `<div class="cols"><div>${input('animate.mp', t('mp'), 'number')}</div><div>${input('animate.pad', t('pad'), 'number')}</div></div>` +
        select('animate.tplMode', t('templates'), [['sing', t('sing')], ['instrument', t('instrument')], ['dance', t('dance')]]) +
        `<textarea id="tpl" style="min-height:180px">${esc(S.animate.templates[m] || TPL[m])}</textarea>
         <button class="btn small" data-act="tplreset">${esc(t('reset'))}</button>` +
        wfInput('animate') +
        details('nodes', t('nodes'), `<div class="cols">${nodes}</div>`) +
        details('wfs', t('wf_settings'), `<button class="btn small" data-act="wfshow">${esc(t('wf_show'))}</button><div id="wfset"></div>`)) +
      footer(`<button class="btn main" data-act="add">${esc(t('add'))}</button>`);
  },

  swap() {
    const s = S.swap, pv = form.preview;
    const segs = (form.segments || []).map((g, i) => `<div class="card"><div class="row"><b class="grow">${i + 1}. ${g.from}–${g.to} s ${g.done ? '✓' : ''}</b>
      <button class="btn small" data-act="redo" data-i="${i}">${esc(t('redo'))}</button></div><textarea data-seg="${i}">${esc(g.text)}</textarea></div>`).join('');
    const vlm = s.prompt_mode !== 'auto' ? '' :
      select('swap.vlm_backend', t('vlm_backend'), Object.keys(BACKENDS).map(b => [b, b])) +
      `<div class="cols"><div>${input('swap.vlm_url', t('vlm_url'))}</div><div>${input('swap.vlm_model', t('vlm_model'))}</div></div>
       <label class="f">${esc(t('vlm_key'))}<input type="password" id="vlmkey" value="${esc(vlmKey)}"></label>` + input('swap.subject', t('subject'));
    return head('swap') +
      `<div class="grid2">${drop('video', t('pick_video'), form.video?.name)}${drop('image', t('pick_image'), form.image?.name, form.image?.url)}</div>` +
      input('swap.track_drv', t('what')) +
      `<label class="f">${esc(t('newchar'))}<textarea data-s="swap.prompt" placeholder="a young woman in a red jacket">${esc(s.prompt)}</textarea></label>` +
      select('swap.step', t('quality'), [[1, t('q1')], [2, t('q2')], [3, t('q3')], [0, t('q0')]]) +
      (pv ? `<div class="hint">${esc(t('size_now'))}: ${pv.width}×${pv.height}</div><div class="thumbs">${pv.images.map(u => `<img src="${u}" alt="${esc(t('preview'))}">`).join('')}</div>` +
        pv.warn.map(w => `<div class="warn">${esc(t(w.key, w))}</div>`).join('') : '') +
      details('sw', t('advanced'),
        input('swap.budget', t('budget')) +
        select('swap.aspect', t('aspect'), [['auto', t('auto')], ...['16:9', '9:16', '4:3', '3:4', '1:1'].map(a => [a, a])]) +
        input('swap.track_ref', t('track_ref')) + input('swap.negative', t('negative')) +
        select('swap.ref_fit', t('ref_fit'), [['crop', t('crop')], ['pad', t('pad_fit')]]) +
        (s.ref_fit === 'pad' ? input('swap.ref_zoom', t('ref_zoom'), 'number') : '') +
        `<div class="cols">${['seg_frames', 'proc_fps', 'out_fps', 'seed', 'scene_thresh'].map(k => `<div>${input('swap.' + k, t(k), 'number')}</div>`).join('')}
          <div>${input('swap.test_segments', t('test_n'), 'number')}</div></div>` + wfInput('swap') +
        details('ppl', t('people'), `<button class="btn small" data-act="people">${esc(t('pick_people'))}</button>
          <div class="thumbs">${form.people.map((u, i) => `<figure style="margin:0"><img src="${u}" alt=""><figcaption class="hint">${i + 1}</figcaption></figure>`).join('')}</div>` +
          input('swap.person', t('person')) + select('swap.sort_by', t('sort_by'), ['left_to_right', 'area', 'none'].map(k => [k, t(k)]))) +
        details('seg', t('segments'), select('swap.prompt_mode', t('prompt_mode'), [['same', t('same')], ['auto', t('auto_vlm')]]) + vlm +
          `<div class="row" style="margin-top:10px"><button class="btn small" data-act="plan">${esc(t('plan'))}</button>
           ${s.prompt_mode === 'auto' ? `<button class="btn small" data-act="fill">${esc(t('fill'))}</button>` : ''}</div>${segs}`)) +
      footer(`<button class="btn" data-act="preview">${esc(t('preview'))}</button><button class="btn" data-act="test">${esc(t('test'))}</button>
        <button class="btn main" data-act="add">${esc(t('add'))}</button>`);
  },

  queue() {
    const running = jobs.some(j => j.status === 'running');
    const cards = jobs.map(j => `<div class="card"><div class="row">
        <b class="grow">${esc(j.title)}</b><span class="hint">${esc(t(j.type))}</span><span class="st-${j.status}">${esc(t(j.status))}</span></div>
      <div class="hint" data-clock="${j.id}">${esc(clock(j))}</div>
      ${j.status === 'running' ? `<div class="bar"><i style="width:${Math.round(j.progress * 100)}%"></i></div>` : ''}
      ${j.text ? `<div class="hint">${esc(tmsg(j.text))}</div>` : ''}
      ${j.outputs.map((o, i) => `<video controls preload="metadata" src="${o.url}"></video><div class="row"><span class="hint grow">${esc(o.path)}</span>
        ${j.type !== 'upscale' ? `<button class="btn small" data-act="chain" data-id="${j.id}" data-i="${i}">${esc(t('to_upscale'))}</button>` : ''}</div>`).join('')}
      <div class="row" style="margin-top:8px">
        ${j.status === 'running' ? `<button class="btn small" data-act="q" data-a="stop">${esc(t('stop'))}</button>` : ''}
        ${['stopped', 'error'].includes(j.status) ? `<button class="btn small" data-act="q" data-a="retry" data-id="${j.id}">${esc(t('retry'))}</button>` : ''}
        ${j.status !== 'running' ? `<button class="btn small" data-act="q" data-a="remove" data-id="${j.id}">${esc(t('remove'))}</button>` : ''}</div>
      ${details('log' + j.id, t('details'), `<pre>${esc(j.log.join('\n'))}</pre>`)}</div>`).join('');
    return `<h1>${esc(t('queue'))}</h1>` +
      (paused && jobs.some(j => j.status === 'waiting') && !running ? `<div class="row"><span class="grow">${esc(t('paused'))}</span><button class="btn main" data-act="q" data-a="start">${esc(t('start_q'))}</button></div>` : '') +
      (cards || `<p class="sub">${esc(t('empty'))}</p>`) +
      footer(jobs.some(j => j.status === 'done') ? `<button class="btn" data-act="q" data-a="clear">${esc(t('clear'))}</button>` : '');
  },

  settings() {
    return `<h1>${esc(t('settings'))}</h1>` + select('lang', t('language'), [['tr', 'Türkçe'], ['en', 'English']]) +
      input('comfy_url', t('comfy_url')) + footer('');
  },
};

function renderNav() {
  const n = jobs.filter(j => ['waiting', 'running'].includes(j.status)).length;
  const item = (k, icon, extra = '') => `<button data-view="${k}" class="${view === k ? 'on' : ''}" ${view === k ? 'aria-current="page"' : ''}><span aria-hidden="true">${icon}</span>${esc(t(k))}${extra}</button>`;
  const html = item('upscale', '⤢') + item('animate', '🎤') + item('swap', '⇄') + '<div class="sp"></div>' +
    item('queue', '☰', n ? ` (${n})` : '') + item('settings', '⚙') + `<div id="comfy" class="${comfyOk ? 'st-done' : 'st-error'}">${esc(t(comfyOk ? 'comfy_on' : 'comfy_off'))}</div>`;
  if ($('nav').dataset.html !== html) { $('nav').innerHTML = html; $('nav').dataset.html = html; }
}
function render() {
  document.documentElement.lang = S.lang;
  const old = $('msg'), msg = old ? [old.textContent, old.className] : null, y = window.scrollY;
  $('main').innerHTML = VIEWS[view]();
  if (msg) { $('msg').textContent = msg[0]; $('msg').className = msg[1]; }
  window.scrollTo(0, y);
  renderNav();
}

// ------------------------------------------------------------ files
async function pick(kind, multi) { return (await api('/api/pick', {kind, multi})).paths; }
async function info(paths) { return (await api('/api/info', {paths})).files; }
const EXT = {audio: /\.(mp3|wav|flac|m4a|ogg|aac|opus|wma)$/i, image: /\.(png|jpe?g|webp|bmp)$/i};
async function addFiles(slot, paths) {
  if (!paths.length) return;
  const files = await info(paths);
  if (!files.length) return;
  if (slot === 'videos') form.videos = files;
  if (slot === 'photos') form.photos.push(...files);
  if (slot === 'audio') form.clips.push(...files.sort((a, b) => a.name.localeCompare(b.name, undefined, {numeric: true}))
    .map(f => ({...f, mode: form.clips.at(-1)?.mode || 'sing', values: {}})));
  if (slot === 'video') { form.video = files[0]; form.segments = null; form.people = []; form.preview = null; }
  if (slot === 'image') { form.image = files[0]; form.preview = null; }
  render();
  if (view === 'swap' && form.video && form.image) preview();
}
window.dropped = paths => {                       // called by the desktop window
  const images = paths.filter(p => EXT.image.test(p)), audio = paths.filter(p => EXT.audio.test(p));
  const videos = paths.filter(p => !EXT.image.test(p) && !EXT.audio.test(p));
  guard(null, async () => {
    if (view === 'animate') { await addFiles('photos', images); await addFiles('audio', audio); }
    else if (view === 'swap') { await addFiles('video', videos.slice(0, 1)); await addFiles('image', images.slice(0, 1)); }
    else { view = 'upscale'; await addFiles('videos', videos); render(); }
  });
};
document.addEventListener('dragover', e => e.preventDefault());
document.addEventListener('drop', e => e.preventDefault());

// ------------------------------------------------------------ actions
const swapParams = extra => ({...S.swap, video: form.video?.path || '', image: form.image?.path || '', ...extra});
function preview() {
  if (!form.video) return note(t('err_novideo'));
  guard(null, async () => { form.preview = await api('/api/swap/preview', swapParams()); render(); });
}
async function segments(action, extra = {}) {
  if (!form.video) throw new Error(t('err_novideo'));
  form.segments = (await api('/api/swap/segments', {params: swapParams(), action, key: vlmKey, ...extra})).segments;
}
function payload(test) {
  if (view === 'upscale') return {type: 'upscale', params: {...S.upscale, videos: form.videos.map(f => f.path)}};
  if (view === 'animate') return {type: 'animate', params: {...S.animate, photos: form.photos.map(f => f.path),
    clips: form.clips.map(c => ({audio: c.path, mode: c.mode, values: c.values}))}};
  return {type: 'swap', key: vlmKey, params: swapParams({max_segments: test ? Number(S.swap.test_segments) || 2 : 0})};
}
async function showWorkflow() {
  const wf = (await api('/api/workflow', {workflow: S.animate.workflow})).nodes;
  const ov = S.animate.overrides, box = $('wfset');
  box.innerHTML = wf.map(n => `<div class="card"><b>${esc(n.title)}</b> <span class="hint">#${esc(n.id)}</span><div class="cols">${n.inputs.map(([k, v]) => {
    const cur = ov[n.id]?.[k] ?? v, a = `data-ov="${esc(n.id)}" data-k="${esc(k)}" data-type="${typeof v}"`;
    return `<label class="f">${esc(k)}${typeof v === 'boolean' ? `<input type="checkbox" ${a} ${cur ? 'checked' : ''}>`
      : `<input type="${typeof v === 'number' ? 'number' : 'text'}" step="any" ${a} value="${esc(cur)}">`}</label>`;
  }).join('')}</div></div>`).join('');
}

const ACTIONS = {
  videos: async () => addFiles('videos', await pick('video', true)),
  photos: async () => addFiles('photos', await pick('image', true)),
  audio: async () => addFiles('audio', await pick('audio', true)),
  video: async () => addFiles('video', await pick('video', false)),
  image: async () => addFiles('image', await pick('image', false)),
  wf: async el => { const p = await pick('json', false); if (p[0]) { set(el.dataset.k + '.workflow', p[0]); render(); } },
  rmclip: el => { form.clips.splice(+el.dataset.i, 1); render(); },
  rmphoto: el => { form.photos.splice(+el.dataset.i, 1); render(); },
  tplreset: () => { delete S.animate.templates[S.animate.tplMode || 'sing']; save(); render(); },
  wfshow: () => showWorkflow(),
  add: async () => { await api('/api/add', payload(false)); await refresh(); note(t('added'), true); },
  test: async () => { await api('/api/add', payload(true)); await refresh(); note(t('added'), true); },
  preview: () => preview(),
  people: async () => { form.people = (await api('/api/swap/people', swapParams())).people; open.ppl = true; render(); },
  plan: async () => { await segments('plan'); render(); },
  fill: async () => { await segments('fill'); render(); },
  redo: async el => { await segments('redo', {index: +el.dataset.i}); render(); },
  q: async el => { await api('/api/queue', {action: el.dataset.a, id: el.dataset.id}); await refresh(); },
  chain: async el => {
    const o = jobs.find(j => j.id === el.dataset.id).outputs[+el.dataset.i];
    await api('/api/add', {type: 'upscale', params: {...S.upscale, videos: [o.path]}});
    await refresh();
  },
};

document.addEventListener('click', e => {
  const nav = e.target.closest('[data-view]');
  if (nav) { view = nav.dataset.view; $('main').innerHTML = ''; render(); return; }
  const el = e.target.closest('[data-act]');
  if (!el) return;
  const act = el.dataset.act;
  if (['rmclip', 'rmphoto', 'tplreset'].includes(act)) return ACTIONS[act](el);
  guard(el, async () => ACTIONS[act](el));
});
document.addEventListener('input', e => {
  const d = e.target.dataset;
  if (d.clip !== undefined && d.k !== 'mode') form.clips[+d.clip].values[d.k] = e.target.value;
  if (d.s && e.target.tagName !== 'SELECT' && e.target.type !== 'checkbox')
    set(d.s, e.target.type === 'number' && e.target.value !== '' ? Number(e.target.value) : e.target.value);
  if (e.target.id === 'tpl') set('animate.templates.' + (S.animate.tplMode || 'sing'), e.target.value);
  if (e.target.id === 'vlmkey') vlmKey = e.target.value;
  if (d.s === 'upscale.seed_scale') $('seedinfo').textContent = seedInfo();
});
document.addEventListener('change', e => {
  const d = e.target.dataset;
  if (d.clip !== undefined && d.k === 'mode') { form.clips[+d.clip].mode = e.target.value; render(); }
  if (d.seg !== undefined) guard(null, () => segments('save', {index: +d.seg, text: e.target.value}));
  if (d.ov !== undefined) {
    const v = d.type === 'boolean' ? e.target.checked : d.type === 'number' ? Number(e.target.value) : e.target.value;
    (S.animate.overrides[d.ov] ??= {})[d.k] = v;
    save();
  }
  if (d.s && (e.target.tagName === 'SELECT' || e.target.type === 'checkbox')) {
    set(d.s, e.target.type === 'checkbox' ? e.target.checked : d.s === 'swap.step' ? Number(e.target.value) : e.target.value);
    if (d.s === 'swap.vlm_backend') { [S.swap.vlm_url, S.swap.vlm_model] = BACKENDS[e.target.value]; save(); }
    render();
  }
  if (view === 'swap' && form.video && ['swap.step', 'swap.aspect', 'swap.budget', 'swap.ref_fit', 'swap.ref_zoom'].includes(d.s)) preview();
});
document.addEventListener('toggle', e => { const k = e.target.dataset?.d; if (k) open[k] = e.target.open; }, true);

// ------------------------------------------------------------ queue polling
let lastQueue = '';
async function refresh() {
  const j = await api('/api/jobs');
  jobs = j.jobs; paused = j.paused;
  renderNav();
  tick();
  const key = JSON.stringify(j);
  const playing = [...document.querySelectorAll('video')].some(v => !v.paused);
  if (view === 'queue' && key !== lastQueue && !playing) { lastQueue = key; render(); }
}
function tick() {                                  // running timers move without redrawing the page
  for (const e of document.querySelectorAll('[data-clock]')) {
    const j = jobs.find(x => x.id === e.dataset.clock);
    if (j) e.textContent = clock(j);
  }
}
async function ping() { try { comfyOk = (await api('/api/ping')).comfy; } catch { comfyOk = false; } renderNav(); }

(async () => {
  const i = await api('/api/init');
  S = i.settings; TPL = i.templates; BACKENDS = i.backends; SWAPDEF = i.swap_defaults;
  if (!S.swap.track_drv) S.swap.track_drv = 'person';
  if (!S.swap.track_ref) S.swap.track_ref = SWAPDEF.track_ref || 'human';
  render();
  await refresh(); ping();
  setInterval(() => refresh().catch(() => {}), 1500);
  setInterval(ping, 5000);
  setInterval(tick, 1000);
})();

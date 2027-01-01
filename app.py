"""
Video Studio - one simple window for three ComfyUI tools:
  upscale  (RelayVSR)      animate  (MiniMax H3 lip-sync)      swap  (SCAIL-2 character replacement)

All jobs go through ONE queue, so they never compete for GPU memory.
Run:  pip install -r requirements.txt   then   python app.py
"""
import copy
import json
import os
import queue
import random
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

FROZEN = getattr(sys, "frozen", False) or "__compiled__" in globals()
BASE = Path(sys.executable if FROZEN else __file__).resolve().parent
RES = Path(__file__).resolve().parent          # bundled files (ui, workflows)
if (BASE / "ffmpeg.exe").is_file():
    os.environ["PATH"] = str(BASE) + os.pathsep + os.environ.get("PATH", "")

import requests
from flask import Flask, abort, jsonify, request, send_file

from engines import relayvsr, scail2

DATA = BASE / "data"
OUTPUTS = BASE / "outputs"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TOKEN = secrets.token_hex(16)
WINDOW = None                                   # pywebview window, if any

app = Flask(__name__, static_folder=None)

DEFAULT_SETTINGS = {
    "lang": "tr",
    "comfy_url": "http://127.0.0.1:8188",
    "upscale": {"size": "", "chunk_sec": 10, "overlap_sec": 0.5, "scene_thresh": 0.3, "pre_crf": 10,
                "pre_preset": "slow", "pre_cas": 0.4, "pre_fps": 25, "workflow": "",
                "seedvr2": False, "seed_scale": 1.25},
    "animate": {"fast": True, "auto_res": True, "mp": 0.4, "pad": 0, "templates": {}, "overrides": {},
                "workflow": "", "placeholder": "[Lyrics]",
                "nodes": {"image": "137", "audio": "200", "prompt": "138", "duration": "132", "seed": "129",
                          "output": "92", "gen": "136", "fast": "146"}},
    "swap": {"budget": "512x1024", "aspect": "auto", "step": 1, "prompt": "", "negative": "", "track_drv": "",
             "track_ref": "", "person": "", "sort_by": "left_to_right", "seg_frames": 81, "proc_fps": 16,
             "seed": -1, "scene_thresh": 0.0, "out_fps": 0, "test_segments": 2, "ref_fit": "crop",
             "ref_zoom": 100, "prompt_mode": "same", "vlm_backend": "Ollama (local)",
             "vlm_url": scail2.BACKENDS["Ollama (local)"][0], "vlm_model": scail2.BACKENDS["Ollama (local)"][1],
             "subject": "the character", "workflow": ""},
}


# ------------------------------------------------------------------ small helpers
def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def settings():
    s = copy.deepcopy(DEFAULT_SETTINGS)
    for k, v in read_json(DATA / "settings.json", {}).items():
        if isinstance(s.get(k), dict) and isinstance(v, dict):
            s[k].update(v)
        else:
            s[k] = v
    return s


def workflow_path(kind, chosen=""):
    return chosen or str(RES / "workflows" / f"{kind}.json")


def load_workflow(kind, chosen=""):
    with open(workflow_path(kind, chosen), encoding="utf-8") as f:
        wf = json.load(f)
    if "nodes" in wf and "links" in wf:
        raise UserError("err_ui_format")
    return wf


class UserError(Exception):
    """An error with a translation key that the window shows in the chosen language."""


class Stopped(Exception):
    pass


def need_file(path):
    if not path or not os.path.isfile(path):
        raise UserError("err_file")
    return path


def need_ffmpeg():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise UserError("err_ffmpeg")


def media_duration(path):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                        "default=nw=1:nk=1", path], capture_output=True, text=True, creationflags=NOWIN)
    try:
        return round(float(p.stdout.strip()), 2)
    except ValueError:
        raise UserError("err_audio")


# ------------------------------------------------------------------ English engine messages -> Turkish
TR_RULES = [(re.compile(a), b) for a, b in (
    (r"^Finished: 100%", "Tamamlandı: %100"),
    (r"^Downscaling: (\d+)%", r"Küçültülüyor: %\1"),
    (r"^Downscaling\.\.\.", "Küçültülüyor..."),
    (r"^Analyzing\.\.\.", "Analiz ediliyor..."),
    (r"^Irregular timestamps: converting to a constant (\S+) fps first\.\.\.",
     r"Zaman damgaları düzensiz: önce sabit \1 fps'ye çevriliyor..."),
    (r"^Converting to constant frame rate\.\.\.", "Sabit kare hızına çevriliyor..."),
    (r"^Splitting (\S+)", r"Bölünüyor \1"),
    (r"^Merging (\S+)", r"Birleştiriliyor \1"),
    (r"^Merging\.\.\.", "Birleştiriliyor..."),
    (r"^Adding audio\.\.\.", "Ses ekleniyor..."),
    (r"(\d+)%  \((\S+) chunks\)", r"%\1  (\2 parça)"),
    (r"about (.+) left", r"yaklaşık \1 kaldı"),
    (r"^Previous job found, resuming\.", "Önceki iş bulundu, kaldığı yerden devam ediliyor."),
    (r"^(\d+) chunks in total\.", r"Toplam \1 parça."),
    (r"^Stage (\S+): SeedVR2 \(scale (\S+)\)", r"Aşama \1: SeedVR2 (ölçek \2)"),
    (r"^Stage (\S+): RelayVSR", r"Aşama \1: RelayVSR"),
    (r"^SeedVR2 scale changed.*", "SeedVR2 ölçeği değişti, tüm parçalar yeniden yükseltilecek."),
    (r"^\[(\S+)\] Sending (\S+)\.\.\.", r"[\1] \2 gönderiliyor..."),
    (r"^\[(\S+)\] (\S+) done\.", r"[\1] \2 bitti."),
    (r"^DONE: ", "BİTTİ: "),
    (r"Cannot connect to ComfyUI\. Is it running\?", "ComfyUI'ye bağlanılamadı. Açık mı?"),
    (r"Lost connection to ComfyUI.*", "ComfyUI bağlantısı koptu. ComfyUI'yi açıp 'Devam et'e basın."),
    (r"^ERROR: ", "HATA: "),
    (r"^Stopped\..*", "Durduruldu."),
)]


def localize(text, lang):
    if lang == "tr":
        for rx, rep in TR_RULES:
            text = rx.sub(rep, text)
    return text


# ------------------------------------------------------------------ ComfyUI
def comfy_cancel(host, pids):
    """Remove our own prompts from ComfyUI: pending ones are deleted, the running one is interrupted."""
    pids = [p for p in pids if p]
    if not pids:
        return
    try:
        q = requests.get(f"{host}/queue", timeout=5).json()
        requests.post(f"{host}/queue", json={"delete": pids}, timeout=5)
        for item in q.get("queue_running", []):
            if len(item) > 1 and item[1] in pids:
                requests.post(f"{host}/interrupt", json={"prompt_id": item[1]}, timeout=5)
    except Exception:
        pass


def comfy_free(host):
    try:
        requests.post(f"{host}/free", json={"unload_models": True, "free_memory": True}, timeout=10)
    except Exception:
        pass


# ------------------------------------------------------------------ the single queue
class Queue:
    def __init__(self):
        self.lock = threading.RLock()
        self.gpu = threading.Lock()             # held by a job, or by "pick person" / "plan"
        self.jobs = read_json(DATA / "jobs.json", [])
        for j in self.jobs:
            if j["status"] == "running":
                j["status"] = "stopped"
                self.end_clock(j, j.get("seen"))
        self.paused = any(j["status"] == "waiting" for j in self.jobs)   # never start the GPU by surprise
        self.stop_evt = threading.Event()
        self.secrets = {}                       # API keys: memory only
        self.last_type = None
        self.saved_at = 0

    @staticmethod
    def end_clock(job, now=None):
        """Add the run that just ended to the job's total working time."""
        started = job.pop("started", None)
        if started and now:
            job["elapsed"] = job.get("elapsed", 0) + max(0, now - started)

    def save(self, force=True):
        with self.lock:
            for j in self.jobs:
                if j["status"] == "running":
                    j["seen"] = time.time()      # counts the time if the window is closed mid-job
            if force or time.time() - self.saved_at > 3:
                write_json(DATA / "jobs.json", self.jobs)
                self.saved_at = time.time()

    def find(self, jid):
        return next((j for j in self.jobs if j["id"] == jid), None)

    def add(self, kind, title, params, secret=""):
        job = {"id": uuid.uuid4().hex[:12], "type": kind, "title": title, "params": params,
               "status": "waiting", "progress": 0, "text": "", "log": [], "outputs": []}
        with self.lock:
            self.jobs.append(job)
            self.secrets[job["id"]] = secret
            self.paused = False
            self.save()
        return job

    def log(self, job, msg):
        lang = settings()["lang"]
        with self.lock:
            job["log"] = (job["log"] + [f"[{time.strftime('%H:%M:%S')}] {localize(msg, lang)}"])[-200:]
        self.save(False)

    def progress(self, job, frac, text=""):
        with self.lock:
            job["progress"] = round(max(0.0, min(1.0, frac)), 4)
            if text:
                job["text"] = localize(text, settings()["lang"])

    def loop(self):
        while True:
            time.sleep(0.5)
            with self.lock:
                job = None if self.paused else next((j for j in self.jobs if j["status"] == "waiting"), None)
            if not job or not self.gpu.acquire(blocking=False):
                continue
            try:
                self.run(job)
            finally:
                self.gpu.release()

    def run(self, job):
        with self.lock:
            if job["status"] != "waiting" or job not in self.jobs:
                return
            job.update(status="running", text="", progress=0, started=time.time())
            self.stop_evt.clear()
            self.save()
        host = settings()["comfy_url"].rstrip("/")
        if self.last_type and self.last_type != job["type"]:
            comfy_free(host)                    # unload the previous tool's models
        self.last_type = job["type"]
        try:
            need_ffmpeg()
            ok = {"upscale": run_upscale, "animate": run_animate, "swap": run_swap}[job["type"]](self, job, host)
            status = "done" if ok else "error"
        except Stopped:
            status = "stopped"
        except UserError as e:
            self.log(job, str(e))
            job["text"] = "@" + str(e)
            status = "error"
        except Exception as e:  # noqa: BLE001
            self.log(job, f"ERROR: {e}")
            status = "error"
        with self.lock:
            if self.stop_evt.is_set() and status != "done":
                status = "stopped"
            job["status"] = status
            self.end_clock(job, time.time())
            if status == "done":
                job["progress"] = 1
            elif status == "error" and not job["text"].startswith("@"):
                last = job["log"][-1].split("] ", 1)[-1] if job["log"] else ""
                job["text"] = last
            self.save()

    def stop_current(self):
        with self.lock:
            self.paused = True
            self.stop_evt.set()


Q = Queue()


class Sink:
    """Receives the messages the original engines used to send to their Tkinter window."""

    def __init__(self, q, job):
        self.q, self.job = q, job
        self.ok, self.final, self.pick = False, None, None

    def put(self, m):
        kind = m[0]
        if kind == "log":
            self.q.log(self.job, m[1])
        elif kind == "progress":
            self.q.progress(self.job, m[1], m[2])
        elif kind == "done":
            self.ok = bool(m[1])
        elif kind == "finished":
            self.final = m[1]
        elif kind == "pick":
            self.pick = (m[1], m[2])


# ------------------------------------------------------------------ work folders
def work_folder(video, kind):
    """Both original tools used <video>_work with incompatible contents. Keep that name (so unfinished
    jobs from the old programs resume), but move aside if the folder belongs to the other tool."""
    stem, vdir = Path(video).stem, os.path.dirname(video)
    usual = os.path.join(vdir, f"{stem}_work")
    aside = os.path.join(vdir, f"{stem}_{kind}_work")
    if os.path.isdir(aside):
        return aside
    state = read_json(Path(usual) / "state.json", {})
    foreign = "segs" if kind == "upscale" else "chunks"
    return aside if foreign in state else usual


def use_folder(worker, folder):
    old = worker.work
    for name, value in list(vars(worker).items()):
        if isinstance(value, str) and (value == old or value.startswith(old + os.sep)):
            setattr(worker, name, folder + value[len(old):])
    return worker


# ------------------------------------------------------------------ irregular timestamps
def constant_rate_needed(path):
    """None if frame N sits at N/fps (safe to split). Otherwise the frame rate to convert to.
    Joined or phone videos often fail this, and splitting them would skip and repeat frames."""
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
                        "-of", "csv=p=0", path], capture_output=True, text=True, creationflags=NOWIN)
    times = []
    for line in p.stdout.split():
        try:
            times.append(float(line.strip(",")))
        except ValueError:
            pass
    times.sort()
    if len(times) < 3:
        return None
    avg = (times[-1] - times[0]) / (len(times) - 1)
    if max(abs(t - times[0] - i * avg) for i, t in enumerate(times)) <= 0.25 * avg:
        return None
    steps = sorted(b - a for a, b in zip(times, times[1:]) if b - a > 0.001)
    # the shortest frame duration that is really used (at least 5 % of the frames); the small
    # absolute tolerance covers formats that round timestamps to whole milliseconds
    def around(d):
        return [x for x in steps if abs(x - d) <= max(0.01 * d, 0.0011)]
    near = around(next(d for d in steps if len(around(d)) >= 0.05 * len(steps)))
    fps = len(near) / sum(near)
    for std in (24000 / 1001, 24, 25, 30000 / 1001, 30, 48, 50, 60000 / 1001, 60):
        if abs(fps / std - 1) < 0.004:
            return std
    return round(fps, 3)


def make_splitter_safe(q, job, worker):
    split = worker.split

    def safe_split():
        fps = constant_rate_needed(worker.proc_video)
        if fps:
            q.log(job, f"Irregular timestamps: converting to a constant {fps:.3f} fps first...")
            q.progress(job, 0, "Converting to constant frame rate...")
            os.makedirs(worker.pre_dir, exist_ok=True)
            out = os.path.join(worker.pre_dir, "constant_rate.mp4")
            worker.run_cmd(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", worker.proc_video,
                            "-map", "0:v:0", "-an", "-vf", f"fps={fps:.6f},crop=trunc(iw/2)*2:trunc(ih/2)*2",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "8", "-pix_fmt", "yuv420p", out])
            worker.proc_video = out
            worker.check_stop()
        split()
    worker.split = safe_split
    return worker


# ------------------------------------------------------------------ 1) upscale
def seed_scale(p):
    try:
        v = float(p.get("seed_scale", 1.25))
    except (TypeError, ValueError):
        raise UserError("err_scale")
    if not 0.1 <= v <= 4:
        raise UserError("err_scale")
    return v


def run_upscale(q, job, host):
    p = job["params"]
    cfg = dict(relayvsr.DEFAULTS)
    cfg.update(comfy_url=host, workflow=workflow_path("upscale", p["workflow"]), chunk_sec=p["chunk_sec"],
               overlap_sec=p["overlap_sec"], scene_thresh=p["scene_thresh"], pre480=bool(p["size"]))
    if p["size"]:
        w, h = (int(x) for x in p["size"].split("x"))
        cfg.update(pre_w=w, pre_h=h, pre_crf=p["pre_crf"], pre_preset=p["pre_preset"], pre_cas=p["pre_cas"],
                   pre_fps=p["pre_fps"])
    folder = work_folder(p["video"], "upscale")
    if p.get("seedvr2"):
        cfg.update(seed_workflow=workflow_path("seedvr2"), seed_scale=seed_scale(p))
        folder = os.path.join(os.path.dirname(p["video"]), f"{Path(p['video']).stem}_seedvr2_work")
    sink = Sink(q, job)
    worker = relayvsr.Worker(cfg, need_file(p["video"]), sink, q.stop_evt)
    use_folder(worker, folder)
    make_splitter_safe(q, job, worker).run()
    if q.stop_evt.is_set():                     # the original engine leaves the chunk running in ComfyUI
        chunks = getattr(worker, "state", {}).get("chunks", {})
        comfy_cancel(host, [c.get(pid) for c in chunks.values()
                            for st, pid in (("status", "prompt_id"), ("seed_status", "seed_prompt_id"))
                            if c.get(st) == "submitted"])
        raise Stopped()
    if sink.ok:
        job["outputs"] = [worker.final]
    return sink.ok


# ------------------------------------------------------------------ 2) animate (lip-sync)
MODES = {
    "sing": [("LYRICS", True, "")],
    "instrument": [("INSTRUMENT", True, ""), ("GENRE_TEMPO", False, "the rhythm and mood of the music in <Audio 1>")],
    "dance": [("DANCE", False, "energetic dance")],
}


def default_templates():
    return read_json(RES / "workflows" / "animate_templates.json", {})


def build_prompt(tpl, workflow_prompt, values, placeholder):
    vals = {k: str(v).strip().replace('"', "'").replace("\n", " ") for k, v in values.items()}
    if tpl.strip():
        for k, v in vals.items():
            tpl = tpl.replace("{" + k + "}", v)
        left = re.findall(r"\{[A-Z_]{2,}\}", tpl)
        if left:
            raise RuntimeError("Unfilled template field(s): " + ", ".join(left))
        return tpl
    lyrics = vals.get("LYRICS", "")
    if placeholder and placeholder in workflow_prompt:
        return workflow_prompt.replace(placeholder, lyrics)
    raise RuntimeError("Prompt template is empty.")


def image_wh(path):
    try:
        return scail2.image_size(path)
    except Exception:
        return 0, 0


def calc_size(w, h, mp, mult=32):
    hh = (mp * 1e6 / (w / h)) ** 0.5
    return max(mult, round(hh * (w / h) / mult) * mult), max(mult, round(hh / mult) * mult)


def animate_one(q, job, host, p, wf_template, clip, image, image_name, out_stem):
    def upload(path):
        with open(path, "rb") as fh:
            r = requests.post(f"{host}/upload/image",
                              files={"image": (f"ui_{uuid.uuid4().hex[:8]}_{os.path.basename(path)}", fh)},
                              data={"overwrite": "true"}, timeout=300)
        r.raise_for_status()
        j = r.json()
        return f"{j['subfolder']}/{j['name']}" if j.get("subfolder") else j["name"]

    n = p["nodes"]
    wf = copy.deepcopy(wf_template)
    for nid, vals in (p.get("overrides") or {}).items():
        for k, v in vals.items():
            if nid in wf and k in wf[nid]["inputs"] and not isinstance(wf[nid]["inputs"][k], list):
                wf[nid]["inputs"][k] = v
    wf[n["image"]]["inputs"]["image"] = image_name
    if p["auto_res"] and n.get("gen") in wf:
        iw, ih = image_wh(image)
        if iw:
            wf[n["gen"]]["inputs"]["width"], wf[n["gen"]]["inputs"]["height"] = calc_size(iw, ih, float(p["mp"]))
    if n.get("fast") in wf:
        wf[n["fast"]]["inputs"]["value"] = bool(p["fast"])
    wf[n["audio"]]["inputs"]["audio"] = upload(clip["audio"])
    wf[n["duration"]]["inputs"]["value"] = round(media_duration(clip["audio"]) + float(p["pad"]), 2)
    if n.get("seed") in wf:
        wf[n["seed"]]["inputs"]["noise_seed"] = random.randint(0, 2 ** 50)
    values = {k: (clip["values"].get(k) or "").strip() or default for k, _req, default in MODES[clip["mode"]]}
    tpl = (p["templates"].get(clip["mode"]) or "").strip() or default_templates().get(clip["mode"], "")
    prompt = build_prompt(tpl, str(wf[n["prompt"]]["inputs"]["value"]), values, p.get("placeholder", ""))
    wf[n["prompt"]]["inputs"]["value"] = prompt
    Path(out_stem + "_prompt.txt").write_text(prompt, encoding="utf-8")

    r = requests.post(f"{host}/prompt", json={"prompt": wf, "client_id": uuid.uuid4().hex}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"ComfyUI /prompt: {r.text[:400]}")
    pid = r.json()["prompt_id"]
    while True:
        if q.stop_evt.is_set():
            comfy_cancel(host, [pid])
            raise Stopped()
        hist = requests.get(f"{host}/history/{pid}", timeout=30).json().get(pid)
        if hist:
            st = hist.get("status", {})
            if st.get("status_str") == "error":
                for ev, d in st.get("messages", []):
                    if ev == "execution_error":
                        raise RuntimeError(f"{d.get('node_type')}: {d.get('exception_message')}")
                raise RuntimeError("ComfyUI error")
            if st.get("completed") or hist.get("outputs"):
                break
        time.sleep(1.5)
    outs = hist.get("outputs", {})
    for nid in [n["output"]] + [k for k in outs if k != n["output"]]:
        for val in outs.get(nid, {}).values():
            for f in val if isinstance(val, list) else []:
                if isinstance(f, dict) and f.get("filename") and f.get("type", "output") == "output":
                    v = requests.get(f"{host}/view", params={"filename": f["filename"], "type": "output",
                                                             "subfolder": f.get("subfolder", "")}, timeout=300)
                    v.raise_for_status()
                    dest = out_stem + (Path(f["filename"]).suffix or ".mp4")
                    Path(dest + ".part").write_bytes(v.content)
                    os.replace(dest + ".part", dest)
                    return dest
    raise RuntimeError("Output video not found")


def run_animate(q, job, host):
    p = job["params"]
    wf = load_workflow("animate", p["workflow"])
    missing = [nid for nid in p["nodes"].values() if nid and nid not in wf]
    if missing:
        raise RuntimeError("Node ID not found in the workflow: " + ", ".join(missing))
    run_dir = OUTPUTS / f"animate_{job['id']}"
    run_dir.mkdir(parents=True, exist_ok=True)
    clips, failed, uploaded = p["clips"], 0, {}
    for i, clip in enumerate(clips):
        if q.stop_evt.is_set():
            raise Stopped()
        done = clip.get("output")
        if done and os.path.isfile(done):       # resume: finished clips are kept
            continue
        q.progress(job, i / len(clips), f"{i + 1}/{len(clips)}  {os.path.basename(clip['audio'])}")
        q.log(job, f"#{i + 1} {os.path.basename(clip['audio'])} [{clip['mode']}]")
        try:
            image = need_file(p["photos"][i % len(p["photos"])])
            need_file(clip["audio"])
            if image not in uploaded:
                with open(image, "rb") as fh:
                    r = requests.post(f"{host}/upload/image",
                                      files={"image": (f"ui_{uuid.uuid4().hex[:8]}_{os.path.basename(image)}", fh)},
                                      data={"overwrite": "true"}, timeout=120)
                r.raise_for_status()
                uploaded[image] = r.json()["name"]
            stem = str(run_dir / f"{i + 1:02d}_{Path(clip['audio']).stem}")
            clip["output"] = animate_one(q, job, host, p, wf, clip, image, uploaded[image], stem)
            job["outputs"] = [c["output"] for c in clips if c.get("output")]
            q.save()
        except Stopped:
            raise
        except requests.ConnectionError:
            raise UserError("err_comfy")
        except Exception as e:  # noqa: BLE001
            failed += 1
            q.log(job, f"ERROR #{i + 1}: {e}")
    job["outputs"] = [c["output"] for c in clips if c.get("output")]
    return failed == 0


# ------------------------------------------------------------------ 3) swap (SCAIL-2)
def swap_config(p, host, key=""):
    """Builds the engine configuration from the simple form."""
    video = need_file(p["video"])
    cfg = dict(scail2.DEFAULTS)
    wf_file = workflow_path("swap", p["workflow"])
    defaults = scail2.WorkflowKit(load_workflow("swap", p["workflow"])).defaults()
    for k in ("budget", "aspect", "step", "prompt", "negative", "track_drv", "track_ref", "person", "sort_by",
              "seg_frames", "proc_fps", "seed", "scene_thresh", "out_fps", "ref_fit", "ref_zoom",
              "prompt_mode", "vlm_backend", "vlm_url", "vlm_model", "subject"):
        cfg[k] = p[k]
    for k in ("negative", "track_drv", "track_ref"):
        cfg[k] = cfg[k].strip() or defaults.get(k, "")
    if cfg["person"] and not re.fullmatch(r"\d+(\s*,\s*\d+)*", cfg["person"]):
        raise UserError("err_person")
    try:
        budget = scail2.parse_budget(p["budget"])
        info = scail2.probe_video(video)
        key_ = p["aspect"]
        if key_ == "auto":
            key_ = scail2.nearest_aspect(info["width"], info["height"])
        if int(p["step"]) == 0:
            wh = scail2.parse_wh(p["budget"])
            if not wh:
                raise ValueError
            width, height = scail2.exact_size(key_, wh)
        else:
            width, height = scail2.size_for(*scail2.ASPECTS[key_], scail2.step_budget(budget, int(p["step"])))
    except (ValueError, KeyError):
        raise UserError("err_budget")
    cfg.update(comfy_url=host, workflow=wf_file, ref_image=p.get("image", ""), width=width, height=height,
               vlm_key=key, max_segments=int(p.get("max_segments", 0)))
    return video, cfg, info


def run_engine_swap(q, job, host, mode, key=""):
    lang = settings()["lang"]
    scail2.set_lang(lang)
    video, cfg, _ = swap_config(job["params"], host, key)
    if mode == "run":
        need_file(cfg["ref_image"])
    sink = Sink(q, job)
    worker = scail2.Worker(cfg, video, sink, q.stop_evt, mode)
    use_folder(worker, work_folder(video, "swap")).run()
    return sink


def run_swap(q, job, host):
    sink = run_engine_swap(q, job, host, "run", q.secrets.get(job["id"], ""))
    if q.stop_evt.is_set():
        raise Stopped()
    if sink.ok and sink.final:
        job["outputs"] = [sink.final]
    return sink.ok


def read_segments(video):
    wd = work_folder(video, "swap")
    st = read_json(Path(wd) / "state.json", {})
    if not st.get("segs") or not st.get("fps"):
        return []
    fps = st["fps"][0] / st["fps"][1]
    acts = scail2.load_prompts(os.path.join(wd, "prompts.json"))["actions"]
    return [{"from": round(s["src"] / fps, 1), "to": round((s["src"] + s["real"]) / fps, 1),
             "done": s.get("status") == "done", "text": acts.get(str(i), "")}
            for i, s in enumerate(st["segs"])]


def redo_from(video, index):
    """Mark the chosen segment and the later segments of the same shot as not rendered."""
    wd = Path(work_folder(video, "swap"))
    st = read_json(wd / "state.json", {})
    segs = st.get("segs", [])
    if not 0 <= index < len(segs):
        return
    for j in range(index, len(segs)):
        if segs[j]["shot"] != segs[index]["shot"]:
            break
        segs[j].update(status="pending", prompt_id=None)
        segs[j].pop("v", None)
        for f in (wd / "output" / f"seg_{j:04d}.mp4", wd / "tails" / f"tail_{j:04d}.mp4"):
            if f.exists():
                f.unlink()
    write_json(wd / "state.json", st)


# ------------------------------------------------------------------ web API
SERVED = {}                                     # id -> file path (only these files can be downloaded)


def serve_url(path):
    fid = uuid.uuid5(uuid.NAMESPACE_URL, str(path)).hex
    SERVED[fid] = str(path)
    stamp = int(os.path.getmtime(path)) if os.path.exists(path) else 0
    return f"/file/{fid}?t={stamp}"


@app.before_request
def guard():
    # only this window may talk to the server (blocks other web pages in the user's browser)
    if request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
        abort(403)
    if request.path.startswith("/api/") and request.headers.get("X-Studio") != TOKEN:
        abort(403)


@app.errorhandler(UserError)
def user_error(e):
    return jsonify(error="@" + str(e)), 400


@app.errorhandler(RuntimeError)
def engine_error(e):
    return jsonify(error=str(e)), 400


@app.route("/")
def index():
    return (RES / "ui" / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", TOKEN)


@app.route("/app.js")
def app_js():
    return send_file(RES / "ui" / "app.js", mimetype="text/javascript")


@app.route("/file/<fid>")
def file(fid):
    path = SERVED.get(fid)
    if not path or not os.path.isfile(path):
        abort(404)
    return send_file(path, conditional=True)


@app.route("/api/init")
def api_init():
    s = settings()
    for k in ("upscale", "animate", "swap"):    # a chosen workflow file that was moved: use the built-in one
        if s[k]["workflow"] and not os.path.isfile(s[k]["workflow"]):
            s[k]["workflow"] = ""
    return jsonify(settings=s, templates=default_templates(), backends=scail2.BACKENDS,
                   swap_defaults=scail2.WorkflowKit(load_workflow("swap", s["swap"]["workflow"])).defaults())


@app.route("/api/workflow", methods=["POST"])
def api_workflow():
    """Plain (non-linked) values of the lip-sync workflow, for the settings editor."""
    wf = load_workflow("animate", request.get_json().get("workflow", ""))
    skip = {settings()["animate"]["nodes"].get(k) for k in ("image", "audio", "prompt", "duration", "seed", "fast")}
    nodes = []
    for nid, n in wf.items():
        inputs = [(k, v) for k, v in n.get("inputs", {}).items() if isinstance(v, (str, int, float, bool))]
        if inputs and nid not in skip:
            nodes.append({"id": nid, "title": n.get("_meta", {}).get("title") or n.get("class_type"),
                          "inputs": inputs})
    return jsonify(nodes=nodes)


@app.route("/api/settings", methods=["POST"])
def api_settings():
    write_json(DATA / "settings.json", request.get_json())
    return jsonify(ok=True)


@app.route("/api/ping")
def api_ping():
    try:
        requests.get(settings()["comfy_url"].rstrip("/") + "/queue", timeout=3).raise_for_status()
        return jsonify(comfy=True)
    except Exception:
        return jsonify(comfy=False)


KINDS = {"video": scail2.SRC_EXT, "image": scail2.IMG_EXT,
         "audio": (".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac", ".opus", ".wma"), "json": (".json",)}


@app.route("/api/pick", methods=["POST"])
def api_pick():
    """Native file dialog, so we get real paths (work folders stay next to the video)."""
    b = request.get_json()
    exts, multi = KINDS[b["kind"]], bool(b.get("multi"))
    pattern = ";".join("*" + e for e in exts)
    if WINDOW is not None:
        import webview
        mode = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        mode = webview.OPEN_DIALOG if mode is None else mode
        res = WINDOW.create_file_dialog(mode, allow_multiple=multi,
                                        file_types=(f"{b['kind']} ({pattern})", "All files (*.*)"))
        return jsonify(paths=list(res or []))
    code = ("import sys,json,tkinter as tk\nfrom tkinter import filedialog as fd\nr=tk.Tk();r.withdraw()\n"
            "r.attributes('-topmost',True)\nft=[(sys.argv[1],sys.argv[2].replace(';',' ')),('All','*.*')]\n"
            "p=fd.askopenfilenames(filetypes=ft) if sys.argv[3]=='1' else [fd.askopenfilename(filetypes=ft)]\n"
            "print(json.dumps([x for x in p if x]))")
    if FROZEN:
        return jsonify(error="@err_dialog"), 400
    p = subprocess.run([sys.executable, "-c", code, b["kind"], pattern, "1" if multi else "0"],
                       capture_output=True, text=True, creationflags=NOWIN)
    if p.returncode:
        return jsonify(error="@err_dialog"), 400
    return jsonify(paths=json.loads(p.stdout or "[]"))


@app.route("/api/info", methods=["POST"])
def api_info():
    """Thumbnail / duration for the files the user chose."""
    out = []
    for path in request.get_json()["paths"]:
        if os.path.isfile(path):
            item = {"path": path, "name": os.path.basename(path), "url": serve_url(path)}
            if path.lower().endswith(KINDS["audio"]):
                need_ffmpeg()
                item["duration"] = media_duration(path)
            out.append(item)
    return jsonify(files=out)


@app.route("/api/add", methods=["POST"])
def api_add():
    b = request.get_json()
    kind, p = b["type"], b["params"]
    need_ffmpeg()
    if kind == "upscale":
        videos = p.pop("videos", [])
        if not videos:
            raise UserError("err_novideo")
        for v in videos:
            need_file(v)
        load_workflow("upscale", p["workflow"])
        tag = ""
        if p.get("seedvr2"):
            load_workflow("seedvr2")
            tag = f"  (SeedVR2 {seed_scale(p):g}x)"
        for v in videos:
            Q.add("upscale", os.path.basename(v) + tag, {**p, "video": v})
    elif kind == "animate":
        if not p["photos"]:
            raise UserError("err_nophoto")
        if not p["clips"]:
            raise UserError("err_noaudio")
        for f in p["photos"] + [c["audio"] for c in p["clips"]]:
            need_file(f)
        for c in p["clips"]:
            tpl = (p["templates"].get(c["mode"]) or "").strip() or default_templates().get(c["mode"], "")
            for key, required, _d in MODES[c["mode"]]:
                if required and "{" + key + "}" in tpl and not (c["values"].get(key) or "").strip():
                    raise UserError("err_req_" + key)
        load_workflow("animate", p["workflow"])
        names = ", ".join(os.path.basename(c["audio"]) for c in p["clips"])
        Q.add("animate", names[:80], p)
    elif kind == "swap":
        if not p.get("video"):
            raise UserError("err_novideo")
        if not p.get("image"):
            raise UserError("err_noimage")
        _v, cfg, _i = swap_config(p, "")
        if not cfg["track_drv"] or not cfg["track_ref"]:
            raise UserError("err_track")
        test = int(p.get("max_segments", 0))
        Q.add("swap", os.path.basename(p["video"]) + (f"  (test {test})" if test else ""), p,
              b.get("key", ""))
    else:
        abort(400)
    return jsonify(ok=True)


@app.route("/api/jobs")
def api_jobs():
    with Q.lock:
        jobs = [{**{k: j[k] for k in ("id", "type", "title", "status", "progress", "text")},
                 "elapsed": j.get("elapsed", 0), "started": j.get("started"),
                 "log": j["log"][-40:],
                 "outputs": [{"path": o, "name": os.path.basename(o), "url": serve_url(o)}
                             for o in j["outputs"] if os.path.isfile(o)]}
                for j in Q.jobs]
        return jsonify(jobs=jobs, paused=Q.paused)


@app.route("/api/queue", methods=["POST"])
def api_queue():
    b = request.get_json()
    action, jid = b["action"], b.get("id")
    with Q.lock:
        job = Q.find(jid)
        if action == "stop":
            Q.stop_current()
        elif action == "start":
            Q.paused = False
        elif action == "retry" and job and job["status"] in ("stopped", "error"):
            job.update(status="waiting", text="")
            Q.paused = False
        elif action == "remove" and job and job["status"] != "running":
            Q.jobs.remove(job)
        elif action == "clear":
            Q.jobs[:] = [j for j in Q.jobs if j["status"] != "done"]
        Q.save()
    return jsonify(ok=True)


def with_gpu(fn):
    if not Q.gpu.acquire(blocking=False):
        raise UserError("err_busy")
    try:
        Q.stop_evt.clear()
        return fn()
    finally:
        Q.gpu.release()


def helper_job(params):
    return {"id": "helper", "params": params, "log": [], "progress": 0, "text": ""}


@app.route("/api/swap/preview", methods=["POST"])
def api_preview():
    """First video frame and character image exactly the way the model will receive them."""
    p = request.get_json()
    need_ffmpeg()
    video, cfg, info = swap_config(p, "")
    w, h = cfg["width"], cfg["height"]
    d = DATA / "preview"
    d.mkdir(parents=True, exist_ok=True)
    out = {"width": w, "height": h, "images": [], "warn": []}
    crop, _axis = scail2.crop_percent(info["width"], info["height"], w, h)
    if crop:
        out["warn"].append({"key": "warn_crop_video", "pct": crop})
    for name, src in (("video", video), ("ref", cfg["ref_image"])):
        if not src or not os.path.isfile(src):
            continue
        if name == "ref" and p["ref_fit"] == "pad":
            vf = scail2.fit_filter("pad", w, h, scail2.corner_color(src), p["ref_zoom"])
        else:
            vf = scail2.fit_filter("crop", w, h)
        dest = d / f"{name}.png"
        scail2.run_ff(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-vf",
                       vf + ",scale=320:320:force_original_aspect_ratio=decrease", "-frames:v", "1", str(dest)])
        out["images"].append(serve_url(dest) + f"&r={uuid.uuid4().hex[:6]}")
        if name == "ref" and p["ref_fit"] == "crop":
            crop, _axis = scail2.crop_percent(*scail2.image_size(src), w, h)
            if crop:
                out["warn"].append({"key": "warn_crop_ref", "pct": crop})
    return jsonify(out)


@app.route("/api/swap/people", methods=["POST"])
def api_people():
    p = request.get_json()
    need_ffmpeg()

    def go():
        job = helper_job(p)
        host = settings()["comfy_url"].rstrip("/")
        sink = run_engine_swap(Q, job, host, "pick")
        if not sink.pick:
            raise RuntimeError(job["log"][-1] if job["log"] else "ComfyUI error")
        return jsonify(people=[serve_url(t) for t in sink.pick[0]])
    return with_gpu(go)


@app.route("/api/swap/segments", methods=["POST"])
def api_segments():
    b = request.get_json()
    p, action = b["params"], b["action"]
    video = need_file(p.get("video"))
    if action in ("plan", "fill"):
        need_ffmpeg()

        def go():
            job = helper_job(p)
            sink = run_engine_swap(Q, job, settings()["comfy_url"].rstrip("/"),
                                   "plan" if action == "plan" else "prompts", b.get("key", ""))
            if not sink.ok:
                raise RuntimeError(job["log"][-1] if job["log"] else "error")
        with_gpu(go)
    elif action == "save":
        path = os.path.join(work_folder(video, "swap"), "prompts.json")
        if os.path.isdir(work_folder(video, "swap")):
            data = scail2.load_prompts(path)
            data["actions"][str(int(b["index"]))] = b["text"].strip()
            scail2.save_prompts(path, data)
    elif action == "redo":
        with_gpu(lambda: redo_from(video, int(b["index"])))
    return jsonify(segments=read_segments(video))


# ------------------------------------------------------------------ window
def bind_drop(window):
    """Drag & drop with real file paths (only works inside the desktop window)."""
    try:
        from webview.dom import DOMEventHandler

        def on_drop(e):
            files = (e.get("dataTransfer") or {}).get("files") or []
            paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
            if paths:
                window.evaluate_js(f"dropped({json.dumps(paths)})")
        window.dom.document.events.dragover += DOMEventHandler(lambda e: None, True, True)
        window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
    except Exception as e:  # noqa: BLE001
        print("drag & drop not available:", e)


def main():
    global WINDOW
    from werkzeug.serving import make_server
    DATA.mkdir(exist_ok=True)
    try:
        srv = make_server("127.0.0.1", 7870, app, threaded=True)
    except (OSError, SystemExit):
        srv = make_server("127.0.0.1", 0, app, threaded=True)
    url = f"http://127.0.0.1:{srv.server_port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=Q.loop, daemon=True).start()

    try:
        if os.environ.get("STUDIO_BROWSER"):
            raise ImportError
        import webview
    except ImportError:
        import webbrowser
        print("Video Studio:", url)
        webbrowser.open(url)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        return

    WINDOW = webview.create_window("Video Studio", url, width=1100, height=820, min_size=(820, 600))
    webview.start(bind_drop, WINDOW)
    # window closed: RelayVSR / SCAIL chunks already in ComfyUI are picked up again on resume
    with Q.lock:
        running = next((j for j in Q.jobs if j["status"] == "running"), None)
    if running and running["type"] == "animate":
        Q.stop_current()
        time.sleep(3)
    Q.save()
    srv.shutdown()


if __name__ == "__main__":
    main()

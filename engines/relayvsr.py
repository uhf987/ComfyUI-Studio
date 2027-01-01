# Engine from the original project (Tkinter window removed), plus an optional SeedVR2 first stage.
"""
RelayVSR Batch Upscaler - a small GUI around ComfyUI

- Splits a video into chunks (ffmpeg, frame accurate)
- Every chunk also contains a few frames of the PREVIOUS chunk (overlap)
- Sends the chunks to a running ComfyUI instance one by one
- Downloads the results and merges them with a cross-fade over the overlap,
  so the transition between chunks is smooth instead of a hard cut
- Saves progress in state.json so an interrupted job can be resumed

Requirements: Python 3.8+, requests, numpy, ffmpeg + ffprobe (in PATH or next to this script/exe)
Optional    : tkinterdnd2  ->  drag & drop a video onto the window
"""
import copy
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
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
        ctypes.windll.user32.MessageBoxW(0, err[-1500:], "RelayVSR - startup error", 0x10)
    except Exception:
        print(err, file=sys.stderr)


import requests
import numpy as np

BUNDLE = getattr(sys, "_MEIPASS", BASE)  # files embedded into the exe
WF_NAME = "utility_relayvsr_video_x4_upscale.json"

# Use ffmpeg.exe placed next to the program, if present
if os.path.isfile(os.path.join(BASE, "ffmpeg.exe")):
    os.environ["PATH"] = BASE + os.pathsep + os.environ.get("PATH", "")

CONFIG_FILE = os.path.join(BASE, "relayvsr_gui_config.json")
VIDEO_EXT = (".mp4", ".mov", ".mkv", ".webm", ".avi")
# formats accepted as input (ffmpeg reads them all); VIDEO_EXT is for ComfyUI outputs
SRC_EXT = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".ts", ".m2ts", ".mts", ".mpg", ".mpeg",
           ".vob", ".m4v", ".wmv", ".flv", ".3gp")
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

DEFAULTS = {
    "comfy_url": "http://127.0.0.1:8188",
    "workflow": os.path.join(BASE, WF_NAME) if os.path.isfile(os.path.join(BASE, WF_NAME))
    else os.path.join(BUNDLE, WF_NAME),
    "chunk_sec": 10,
    "overlap_sec": 0.5,
    "scene_thresh": 0.3,
    # optional pre-step: downscale the video first (same settings as convert_480p.bat)
    "pre480": False,
    "pre_w": 854,        # 0 = automatic width (keeps aspect ratio)
    "pre_h": 480,
    "pre_crf": 10,       # lower = better quality (0 = lossless)
    "pre_preset": "slow",
    "pre_cas": 0.4,      # sharpening (0 = off)
    "pre_fps": 25,       # 0 = keep the source frame rate
    # optional first stage: SeedVR2 on every chunk, then RelayVSR on its result
    "seed_workflow": "",  # empty = off
    "seed_scale": 1.25,
}

STATE_VERSION = 2
CHUNK_CRF = 8     # near-lossless intermediate chunks sent to ComfyUI (lower = better/bigger)
FINAL_CRF = 12    # quality of the final merged video


class Stop(Exception):
    """Raised when the user presses Stop."""


def load_cfg():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def save_cfg(cfg):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def safe_name(s):
    return re.sub(r"[^\w\-]+", "_", s, flags=re.UNICODE).strip("_") or "video"


class Worker:
    def __init__(self, cfg, video, ui_q, stop_evt):
        self.cfg, self.video, self.q, self.stop = cfg, video, ui_q, stop_evt
        self.stem = os.path.splitext(os.path.basename(video))[0]
        self.key = safe_name(self.stem)
        vdir = os.path.dirname(video)
        self.work = os.path.join(vdir, f"{self.stem}_work")
        self.parts_dir = os.path.join(self.work, "parts")
        self.out_dir = os.path.join(self.work, "output")
        self.state_path = os.path.join(self.work, "state.json")
        self.final = os.path.join(vdir, f"{self.stem}_upscaled.mp4")
        self.pre_dir = os.path.join(self.work, "pre")
        self.proc_video = video   # the file that is actually split (original or downscaled copy)
        self.comfy = cfg["comfy_url"].rstrip("/")
        self.durations = []
        self.seed_dir = os.path.join(self.work, "seedvr2")
        self.seed_scale = float(cfg["seed_scale"]) if cfg.get("seed_workflow") else None
        if self.seed_scale:       # keep the plain result, so the two can be compared
            self.final = os.path.join(vdir, f"{self.stem}_seedvr2_upscaled.mp4")
        self.stage = None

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

    def run_cmd(self, cmd):
        p = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", creationflags=NOWIN)
        if p.returncode != 0:
            raise RuntimeError(f"ffmpeg error:\n{p.stderr[-800:]}")

    # ---------- main flow ----------
    def run(self):
        try:
            self._run()
        except Stop:
            self.log("Stopped. Select the same video and press Start to resume.")
            self.q.put(("done", False))
        except Exception as e:
            self.log(f"ERROR: {e}")
            self.q.put(("done", False))

    def _run(self):
        os.makedirs(self.work, exist_ok=True)
        os.makedirs(self.out_dir, exist_ok=True)

        if os.path.exists(self.state_path):
            with open(self.state_path, encoding="utf-8") as f:
                self.state = json.load(f)
            if self.state.get("version") != STATE_VERSION:
                raise RuntimeError(f"'{os.path.basename(self.work)}' was created by an older version "
                                   "(no overlap support). Delete that folder and start again.")
            self.log("Previous job found, resuming.")
            if self.state.get("seed") != self.seed_scale:
                self._reset_results()
            any_done = any("done" in (c["status"], c.get("seed_status"))
                           for c in self.state["chunks"].values())
            changed = (self.state.get("chunk_sec") != self.cfg["chunk_sec"]
                       or self.state.get("overlap_sec") != self.cfg["overlap_sec"]
                       or self.state.get("scene_thresh") != self.cfg["scene_thresh"]
                       or self.state.get("pre") != self._pre_cfg())
            if changed:
                if any_done:
                    self.log("Note: chunk/overlap length differs from the saved job and some chunks are "
                             f"finished, so the saved values are kept. Delete '{os.path.basename(self.work)}' "
                             "to start over with new values.")
                else:
                    self.log("Chunk/overlap length changed, splitting the video again.")
                    self.state = self._new_state()
                    self.save_state()
        else:
            self.state = self._new_state()
            self.save_state()

        relay = self._load_stage(self.cfg["workflow"])
        seed = self._load_stage(self.cfg["seed_workflow"]) if self.seed_scale else None
        if seed and not any(n.get("class_type") == "ResizeImageMaskNode"
                            and "resize_type.multiplier" in n.get("inputs", {}) for n in seed["wf"].values()):
            raise RuntimeError("The SeedVR2 workflow has no 'scale by multiplier' resize node.")

        # 0) optional: downscale the source first
        self.pre = self.state.get("pre")
        if self.pre:
            self.pre_file = os.path.join(self.pre_dir, f"{self.stem}_{self.pre[1]}p.mp4")
            if not (self.state.get("pre_done") and os.path.exists(self.pre_file)):
                self.downscale()
            self.proc_video = self.pre_file

        # 1) split
        if not self.state["split_done"]:
            self.split()
        names = sorted(self.state["chunks"].keys())
        total = len(names)
        self.log(f"{total} chunks in total.")

        # 2) process chunks. With SeedVR2, all chunks go through it first, so the two models
        #    are not swapped in GPU memory for every chunk.
        relay.update(src=self.parts_dir, out=self.out_dir, status="status", pid="prompt_id", ver="v",
                     prefix="RelayVSR", label="", base=0.0, span=0.95)
        if seed:
            os.makedirs(self.seed_dir, exist_ok=True)
            seed.update(src=self.parts_dir, out=self.seed_dir, status="seed_status", pid="seed_prompt_id",
                        ver="seed_v", prefix="SeedVR2", label="SeedVR2 (1/2)  ", base=0.0, span=0.475)
            relay.update(src=self.seed_dir, label="RelayVSR (2/2)  ", base=0.475, span=0.475)
            todo = [(i, n) for i, n in enumerate(names)
                    if not self._is_done(n, relay) and not self._is_done(n, seed)]
            if todo:
                self.log(f"Stage 1/2: SeedVR2 (scale x{self.seed_scale:g})")
                self._run_stage(seed, todo, total)
                self._free_memory()
            self.log("Stage 2/2: RelayVSR")
        self._run_stage(relay, [(i, n) for i, n in enumerate(names) if not self._is_done(n, relay)], total)

        # 3) merge
        self.check_stop()
        self.merge(names)
        self.progress(1.0, "Finished: 100%")
        self.log(f"DONE: {self.final}")
        self.q.put(("done", True))

    # ---------- stages ----------
    def _load_stage(self, path):
        with open(path, encoding="utf-8") as f:
            wf = json.load(f)
        return {"wf": wf, "save_ids": self.validate_workflow(wf)}

    def _is_done(self, name, stage):
        c = self.state["chunks"][name]
        # version 2 marks a verified download
        return (c.get(stage["status"]) == "done" and c.get(stage["ver"]) == 2
                and os.path.exists(os.path.join(stage["out"], name)))

    def _run_stage(self, stage, todo, total):
        self.stage, self.durations = stage, []
        for i, name in todo:
            self.check_stop()
            self.process_chunk(name, i, total)

    def _free_memory(self):
        """Ask ComfyUI to unload SeedVR2 before RelayVSR is loaded."""
        try:
            requests.post(f"{self.comfy}/free", json={"unload_models": True, "free_memory": True}, timeout=10)
        except requests.RequestException:
            pass

    def _reset_results(self):
        """The SeedVR2 scale changed: the split chunks stay, everything made from them is redone."""
        self.log("SeedVR2 scale changed, upscaling all chunks again.")
        for c in self.state["chunks"].values():
            for k in ("v", "seed_status", "seed_prompt_id", "seed_v"):
                c.pop(k, None)
            c["status"], c["prompt_id"] = "pending", None
        for d in (self.seed_dir, self.out_dir):
            shutil.rmtree(d, ignore_errors=True)
            os.makedirs(d, exist_ok=True)
        self.state["seed"] = self.seed_scale
        self.state["merged"] = False
        self.save_state()

    def _new_state(self):
        return {"version": STATE_VERSION, "video": self.video, "seed": self.seed_scale,
                "chunk_sec": self.cfg["chunk_sec"], "overlap_sec": self.cfg["overlap_sec"],
                "scene_thresh": self.cfg["scene_thresh"],
                "pre": self._pre_cfg(), "pre_done": False,
                "split_done": False, "chunks": {}, "merged": False}

    # ---------- optional downscale (same as convert_480p.bat) ----------
    def _pre_cfg(self):
        """None when the downscale step is off, else [w, h, crf, preset, cas, fps]."""
        c = self.cfg
        if not c.get("pre480"):
            return None
        return [int(c["pre_w"]), int(c["pre_h"]), int(c["pre_crf"]), str(c["pre_preset"]),
                float(c["pre_cas"]), float(c["pre_fps"])]

    def downscale(self):
        w, h, crf, preset, cas, fps = self.pre
        os.makedirs(self.pre_dir, exist_ok=True)
        out = self.pre_file
        tmp = out + ".part.mp4"
        vf = [f"scale={w if w > 0 else -2}:{h}:flags=lanczos+accurate_rnd+full_chroma_int"]
        if cas > 0:
            vf.append(f"cas={cas:g}")
        vf.append("setsar=1")
        if fps > 0:
            vf.append(f"fps={fps:g}")
        vf.append("format=yuv420p")
        self.log(f"Downscaling to {'auto' if w <= 0 else w}x{h} (CRF {crf}, preset {preset}, "
                 f"sharpen {cas:g}) before upscaling...")
        self.progress(0, "Downscaling...")
        dur = 0.0
        try:
            p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                "-of", "default=nw=1:nk=1", self.video], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", creationflags=NOWIN)
            dur = float(p.stdout.strip())
        except Exception:
            pass
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1",
               "-y", "-i", self.video, "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn",
               "-vf", ",".join(vf),
               "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
               "-c:a", "aac", "-b:a", "192k", tmp]
        logp = os.path.join(self.work, "downscale_ffmpeg.log")
        with open(logp, "w", encoding="utf-8") as logf:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=logf, text=True, encoding="utf-8", errors="replace",
                                    creationflags=NOWIN)
            try:
                for line in proc.stdout:
                    self.check_stop()
                    if dur > 0 and line.startswith("out_time_us="):
                        try:
                            t = int(line.split("=", 1)[1]) / 1e6
                        except ValueError:
                            continue
                        frac = max(0.0, min(1.0, t / dur))
                        self.progress(frac, f"Downscaling: {int(frac * 100)}%")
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
            raise RuntimeError(f"Downscale failed (see {logp}).")
        os.replace(tmp, out)
        self.state["pre_done"] = True
        self.save_state()
        self.log(f"Downscaled copy: {out}")

    # ---------- ffprobe ----------
    def probe_video(self, path, count=False):
        cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0"]
        if count:
            cmd.append("-count_packets")
        cmd += ["-show_entries",
                "stream=width,height,avg_frame_rate,r_frame_rate,nb_read_packets,"
                "color_space,color_range,color_primaries,color_transfer",
                "-of", "json", path]
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=NOWIN)
        if p.returncode != 0 or not json.loads(p.stdout or "{}").get("streams"):
            raise RuntimeError(f"ffprobe error ({os.path.basename(path)}):\n{p.stderr[-500:]}")
        st = json.loads(p.stdout)["streams"][0]

        def fr(x):
            try:
                f = Fraction(x)
                return f if f > 0 else None
            except (ValueError, ZeroDivisionError, TypeError):
                return None
        fps = fr(st.get("avg_frame_rate")) or fr(st.get("r_frame_rate"))
        if not fps:
            raise RuntimeError("Could not read the frame rate of the video.")
        info = {"width": int(st["width"]), "height": int(st["height"]), "fps": fps,
                "frames": int(st["nb_read_packets"]) if count and st.get("nb_read_packets") else None}
        for k in ("color_space", "color_range", "color_primaries", "color_transfer"):
            info[k] = st.get(k)
        return info

    def video_offsets(self, path):
        """(pts of the first video frame, container start_time) in seconds"""
        try:
            p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                "-read_intervals", "%+#1",
                                "-show_entries", "frame=pts_time,best_effort_timestamp_time:format=start_time",
                                "-of", "json", path],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", creationflags=NOWIN)
            j = json.loads(p.stdout)
            fr = j["frames"][0]
            first = float(fr.get("pts_time") or fr.get("best_effort_timestamp_time"))
            start = float(j.get("format", {}).get("start_time") or 0.0)
            return first, start
        except Exception:
            return 0.0, 0.0

    def first_frame_time(self, path):
        """pts of the first frame as ffmpeg's filters see it (differs from container offsets,
        e.g. in .ts/.mpg files). Seeking and scene-cut times must use this same timeline."""
        try:
            p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-map", "0:v:0",
                                "-an", "-frames:v", "1", "-vf", "showinfo", "-f", "null", "-"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               creationflags=NOWIN)
            return float(re.search(r"pts_time:\s*(-?[0-9.]+)", p.stderr).group(1))
        except Exception:
            return 0.0

    def detect_cuts(self, fps, total, first_pts, thresh):
        """Frame numbers (first frame of the new shot) where a scene cut occurs."""
        self.log(f"Detecting scene cuts (threshold {thresh}); this reads the whole video once...")
        p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", self.proc_video, "-map", "0:v:0", "-an",
                            "-vf", f"scale=320:-2,select='gt(scene,{thresh})',showinfo",
                            "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=NOWIN)
        if p.returncode != 0:
            raise RuntimeError(f"Scene detection failed:\n{p.stderr[-500:]}")
        cuts = set()
        for m in re.finditer(r"pts_time:\s*(-?[0-9.]+)", p.stderr):
            f = int(round((float(m.group(1)) - first_pts) * float(fps)))
            if 0 < f < total:
                cuts.add(f)
        return sorted(cuts)

    # ---------- splitting ----------
    def split(self):
        """Frame-accurate split. Chunk i covers frames [start-overlap, end) of the source:
        its first `head` frames are shared with the end of chunk i-1."""
        self.log("Analyzing video...")
        self.progress(0, "Analyzing...")
        info = self.probe_video(self.proc_video, count=True)
        fps, total = info["fps"], info["frames"]
        if not total:
            raise RuntimeError("Could not determine the number of frames.")
        L = max(1, int(round(self.cfg["chunk_sec"] * float(fps))))
        O = int(round(self.cfg["overlap_sec"] * float(fps)))
        O = max(0, min(O, L - 1))
        first_pts = self.first_frame_time(self.proc_video)
        thresh = float(self.cfg.get("scene_thresh", 0) or 0)
        cuts = self.detect_cuts(fps, total, first_pts, thresh) if thresh > 0 else []
        if thresh > 0:
            self.log(f"{len(cuts)} scene cuts found.")
        # Choose chunk starts. A chunk is at most L frames and at least m frames.
        # Prefer ending a chunk exactly at a scene cut (no overlap needed there);
        # otherwise cut at L frames and use overlap + cross-fade.
        m = max(1, L // 2)
        starts, softs = [0], [False]
        s_cur = 0
        while total - s_cur > L:
            cand = [c for c in cuts if s_cur + m <= c <= s_cur + L and total - c >= m]
            if cand:
                nxt, soft = max(cand), False
            else:
                nxt, soft = s_cur + L, True
                if total - nxt < m:
                    nxt = total - m
            starts.append(nxt)
            softs.append(soft)
            s_cur = nxt
        n_cut = softs.count(False) - 1
        self.log(f"{total} frames @ {float(fps):.3f} fps -> max {L} frames per chunk, overlap {O} frames. "
                 f"{len(starts)} chunks: {n_cut} boundaries on scene cuts, "
                 f"{len(starts) - 1 - n_cut} with cross-fade.")

        if os.path.isdir(self.parts_dir):
            shutil.rmtree(self.parts_dir)
        os.makedirs(self.parts_dir)
        chunks = {}
        for i, s0 in enumerate(starts):
            self.check_stop()
            e0 = starts[i + 1] if i + 1 < len(starts) else total
            a0 = max(0, s0 - O) if softs[i] else s0
            n = e0 - a0
            name = f"part_{i:04d}.mp4"
            out = os.path.join(self.parts_dir, name)
            ffps = float(fps)
            t_sel = first_pts + (a0 - 0.5) / ffps      # keep frames at/after this time
            t_first = first_pts + a0 / ffps             # time frame a0 must have

            def cut(fast):
                if fast:
                    # coarse seek 1.5 s early, then drop frames by timestamp
                    seek = ["-ss", f"{max(0.0, a0 / ffps - 1.5):.6f}", "-i", self.proc_video]
                    sel = f"select=gte(t\\,{t_sel:.6f}),showinfo,"
                else:
                    # exact: decode from the start and pick by frame number
                    seek = ["-i", self.proc_video]
                    sel = f"select=gte(n\\,{a0}),"
                p = subprocess.run(
                    ["ffmpeg", "-hide_banner", "-nostats", "-y"] + seek + [
                     "-map", "0:v:0", "-an", "-sn", "-dn",
                     # drop chapters/metadata: otherwise the source's chapter track
                     # (full video length) is copied into every chunk and the chunk
                     # shows the whole video's duration
                     "-map_chapters", "-1", "-map_metadata", "-1",
                     "-frames:v", str(n),
                     "-vf", sel + f"setpts=N/{ffps:.6f}/TB,crop=trunc(iw/2)*2:trunc(ih/2)*2",
                     "-c:v", "libx264", "-crf", str(CHUNK_CRF), "-preset", "veryfast",
                     "-pix_fmt", "yuv420p", out],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    creationflags=NOWIN)
                if p.returncode != 0:
                    raise RuntimeError(f"ffmpeg error:\n{p.stderr[-800:]}")
                if fast:
                    m = re.search(r"pts_time:\s*(-?[0-9.]+)", p.stderr)
                    # the first kept frame must be exactly frame a0, otherwise the seek missed
                    if not m or abs(float(m.group(1)) - t_first) > 0.25 / ffps:
                        return None
                try:
                    return self.probe_video(out, count=True)["frames"]
                except RuntimeError:
                    return None
            # fast seek first; some sources (e.g. .ts with very few keyframes) give an
            # empty/misaligned result, then fall back to the slower but exact method
            got = cut(True)
            if got != n:
                got = cut(False)
            if got != n:
                raise RuntimeError(f"{name}: expected {n} frames but got {got}. "
                                   "The source may have a variable frame rate.")
            chunks[name] = {"status": "pending", "prompt_id": None,
                            "start": s0, "end": e0, "head": s0 - a0}
            self.progress((i + 1) / len(starts) * 0.02, f"Splitting {i + 1}/{len(starts)}")
        self.state["chunks"] = chunks
        self.state["fps"] = [fps.numerator, fps.denominator]
        self.state["total_frames"] = total
        self.state["cuts"] = cuts
        self.state["split_done"] = True
        self.save_state()
        self.log(f"Created {len(chunks)} chunks: {self.parts_dir}")

    # ---------- ComfyUI ----------
    def validate_workflow(self, wf):
        """Returns the ids of the SaveVideo nodes."""
        if "nodes" in wf and "links" in wf:
            raise RuntimeError("This workflow is in UI format. In ComfyUI use "
                               "'Export (API)' to save it in API format.")
        save_ids = {k for k, v in wf.items()
                         if isinstance(v, dict) and v.get("class_type") == "SaveVideo"}
        has_load = any(isinstance(v, dict) and v.get("class_type") == "LoadVideo" for v in wf.values())
        if not has_load or not save_ids:
            raise RuntimeError("The workflow must contain a LoadVideo and a SaveVideo node.")
        return save_ids

    def upload_chunk(self, name):
        """Send the chunk to ComfyUI's input folder through its API.
        Returns the value to use in the LoadVideo node."""
        src = os.path.join(self.stage["src"], name)
        sub = f"videos/{self.key}"
        if self.seed_scale:                      # parts and SeedVR2 results share their file names
            sub += "_seedvr2_in" if self.stage["src"] == self.seed_dir else "_parts"
        with open(src, "rb") as fh:
            r = requests.post(f"{self.comfy}/upload/image",
                              files={"image": (name, fh, "video/mp4")},
                              data={"subfolder": sub, "type": "input", "overwrite": "true"},
                              timeout=300)
        if r.status_code == 200:
            j = r.json()
            s = j.get("subfolder") or ""
            return f"{s}/{j['name']}" if s else j["name"]
        raise RuntimeError(f"Uploading {name} to ComfyUI failed (HTTP {r.status_code}): "
                           f"{r.text[:300]}")

    def submit(self, name):
        file_value = self.upload_chunk(name)
        wf = copy.deepcopy(self.stage["wf"])
        stem = os.path.splitext(name)[0]
        for node in wf.values():
            if not isinstance(node, dict):
                continue
            if node.get("class_type") == "LoadVideo":
                node["inputs"]["file"] = file_value
            elif node.get("class_type") == "SaveVideo":
                node["inputs"]["filename_prefix"] = f"video/{self.stage['prefix']}_{self.key}_{stem}"
            elif node.get("class_type") == "ResizeImageMaskNode" and self.seed_scale \
                    and self.stage["prefix"] == "SeedVR2":
                node["inputs"]["resize_type.multiplier"] = self.seed_scale
        r = requests.post(f"{self.comfy}/prompt", json={"prompt": wf}, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"ComfyUI rejected the request ({r.status_code}): {r.text[:500]}")
        return r.json()["prompt_id"]

    def prompt_status(self, pid):
        """Returns ('done', outputs) | ('error', msg) | ('running', None) | ('missing', None)"""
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

    def download_output(self, outputs, dest):
        cands = []
        for node_id, node_out in outputs.items():
            if not isinstance(node_out, dict):
                continue
            for lst in node_out.values():
                if not isinstance(lst, list):
                    continue
                for f in lst:
                    if isinstance(f, dict) and str(f.get("filename", "")).lower().endswith(VIDEO_EXT):
                        cands.append((str(node_id), f))
        # only real outputs; skip input/preview files (e.g. from LoadVideo)
        cands = [(n, f) for n, f in cands if f.get("type", "output") == "output"]
        if not cands:
            raise RuntimeError("No saved video found in the ComfyUI output.")
        # prefer the SaveVideo node
        cands.sort(key=lambda x: 0 if x[0] in self.stage["save_ids"] else 1)
        f = cands[0][1]
        params = {"filename": f["filename"], "subfolder": f.get("subfolder", ""),
                  "type": f.get("type", "output")}
        self.log(f"Downloading: {f.get('subfolder', '')}/{f['filename']}")
        with requests.get(f"{self.comfy}/view", params=params, stream=True, timeout=60) as r:
            r.raise_for_status()
            tmp = dest + ".part"
            with open(tmp, "wb") as fh:
                for chunk in r.iter_content(1 << 20):
                    fh.write(chunk)
        os.replace(tmp, dest)

    def process_chunk(self, name, idx, total):
        c = self.state["chunks"][name]
        st_key, pid_key, stage = self.stage["status"], self.stage["pid"], self.stage
        pid = c.get(pid_key)
        t0 = time.time()
        no_conn = "Cannot connect to ComfyUI. Is it running?"

        if pid:  # may be left over from a previous session
            try:
                st, _ = self.prompt_status(pid)
            except requests.RequestException:
                raise RuntimeError(no_conn)
            if st in ("missing", "error"):
                pid = None

        if not pid:
            self.log(f"[{idx+1}/{total}] Sending {name}...")
            try:
                pid = self.submit(name)
            except requests.RequestException:
                raise RuntimeError(no_conn)
            c[st_key], c[pid_key] = "submitted", pid
            self.save_state()
        else:
            self.log(f"[{idx+1}/{total}] {name} is already in ComfyUI, tracking it.")

        while True:
            self.check_stop()
            try:
                st, data = self.prompt_status(pid)
            except requests.RequestException:
                raise RuntimeError("Lost connection to ComfyUI. Start it again and press Start to resume.")
            if st == "error":
                raise RuntimeError(f"ComfyUI failed on {name}: {data}")
            if st == "missing":
                self.log(f"{name} was not found in the queue, sending again.")
                pid = self.submit(name)
                c[pid_key] = pid
                self.save_state()
            if st == "done":
                dest = os.path.join(stage["out"], name)
                self.download_output(data, dest)
                expect = c["end"] - c["start"] + c["head"]
                got = self.probe_video(dest, count=True)["frames"]
                if got != expect:
                    os.remove(dest)
                    raise RuntimeError(f"{name}: ComfyUI returned {got} frames, expected {expect}. "
                                       "Overlap blending needs identical frame counts; "
                                       "try a different chunk/overlap length.")
                c[st_key] = "done"
                c[stage["ver"]] = 2
                self.save_state()
                self.durations.append(time.time() - t0)
                break
            # estimated progress inside the current chunk
            frac_in = 0.0
            if self.durations:
                avg = sum(self.durations) / len(self.durations)
                frac_in = min(0.95, (time.time() - t0) / avg)
            frac = (idx + frac_in) / total
            self.progress(stage["base"] + frac * stage["span"], self._eta_text(idx, total, frac_in))
            time.sleep(2)

        self.progress(stage["base"] + (idx + 1) / total * stage["span"], self._eta_text(idx + 1, total, 0))
        self.log(f"[{idx+1}/{total}] {name} done.")

    def _eta_text(self, done, total, frac_in):
        pct = int((self.stage["base"] + (done + frac_in) / total * self.stage["span"]) * 100)
        txt = f"{self.stage['label']}{pct}%  ({done}/{total} chunks)"
        if self.durations:
            avg = sum(self.durations) / len(self.durations)
            remain = max(0, (total - done - frac_in) * avg)
            m, s = divmod(int(remain), 60)
            h, m = divmod(m, 60)
            txt += f"  -  about {h}h {m}m left" if h else f"  -  about {m}m {s}s left"
        return txt

    # ---------- merging ----------
    @staticmethod
    def _mix(a, b, w):
        """Cross-fade two raw yuv420p frames: (1-w)*a + w*b"""
        x = np.frombuffer(a, np.uint8).astype(np.float32)
        y = np.frombuffer(b, np.uint8).astype(np.float32)
        return (x * (1.0 - w) + y * w + 0.5).astype(np.uint8).tobytes()

    @staticmethod
    def _frames(path, fsize):
        p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-map", "0:v:0",
                              "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NOWIN)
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

    def merge(self, names):
        self.log("Merging chunks with cross-fade over the overlap...")
        self.progress(0.96, "Merging...")
        chunks = self.state["chunks"]
        info = self.probe_video(os.path.join(self.out_dir, names[0]))
        W, H = info["width"], info["height"]
        fsize = W * H * 3 // 2
        fps = Fraction(*self.state["fps"])
        tmp = self.final + ".tmp.mp4"
        enc = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p",
               "-s", f"{W}x{H}", "-framerate", str(fps), "-i", "-",
               "-c:v", "libx264", "-crf", str(FINAL_CRF), "-preset", "medium", "-pix_fmt", "yuv420p"]
        for key, opt in (("color_range", "-color_range"), ("color_space", "-colorspace"),
                         ("color_primaries", "-color_primaries"), ("color_transfer", "-color_trc")):
            v = info.get(key)
            if v and v not in ("unknown", "unspecified"):
                enc += [opt, v]
        enc.append(tmp)
        logf = open(os.path.join(self.work, "merge_ffmpeg.log"), "w", encoding="utf-8")
        proc = subprocess.Popen(enc, stdin=subprocess.PIPE, stderr=logf, creationflags=NOWIN)
        try:
            tail = []
            for i, name in enumerate(names):
                self.check_stop()
                c = chunks[name]
                head = c["head"]
                tail_len = chunks[names[i + 1]]["head"] if i + 1 < len(names) else 0
                n_body = (c["end"] - c["start"]) - tail_len
                if len(tail) != head:
                    raise RuntimeError(f"Internal error: overlap mismatch at {name}.")
                gen = self._frames(os.path.join(self.out_dir, name), fsize)
                try:
                    for k in range(head):            # cross-fade zone
                        f = next(gen, None)
                        if f is None:
                            raise RuntimeError(f"{name} is shorter than expected.")
                        w = (k + 1) / (head + 1)
                        proc.stdin.write(self._mix(tail[k], f, w))
                    tail = []
                    for k in range(n_body + tail_len):
                        f = next(gen, None)
                        if f is None:
                            raise RuntimeError(f"{name} is shorter than expected.")
                        if k < n_body:
                            proc.stdin.write(f)
                        else:
                            tail.append(f)           # kept for the next chunk's cross-fade
                finally:
                    gen.close()
                self.progress(0.96 + 0.035 * (i + 1) / len(names), f"Merging {i + 1}/{len(names)}")
            proc.stdin.close()
            if proc.wait() != 0:
                raise RuntimeError("ffmpeg failed while encoding the merged video "
                                   f"(see {os.path.join(self.work, 'merge_ffmpeg.log')}).")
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

        # add the original audio (if any)
        self.progress(0.995, "Adding audio...")
        mux = ["ffmpeg", "-y", "-i", tmp, "-i", self.video, "-map", "0:v:0", "-map", "1:a?",
               "-map_chapters", "-1", "-map_metadata", "-1",
               "-c:v", "copy", "-movflags", "+faststart"]
        try:
            self.run_cmd(mux + ["-c:a", "copy", self.final])
        except RuntimeError:
            self.run_cmd(mux + ["-c:a", "aac", "-b:a", "256k", self.final])
        os.remove(tmp)
        self.state["merged"] = True
        self.save_state()

# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gensong pack)
"""노래 굽기 — acestep.cpp `ace-synth` (2026-11-25 · 설계 §3 · §7-2 · §7-3).

11-25 밤 실측에서 정한 것(설계 문서 3-2 ~ 3-13):
- **가사 모델(ace-lm)을 건너뛰고 바로 합성**(audio_codes 빈 칸) — 가사 모델은 길이를 제멋대로 정했다(요청 150초 → 9~170초 · n=11).
  건너뛰면 요청 길이 그대로(n 다수) · 한 곡 15~20초(3060 · Vulkan · turbo Q8).
- turbo 8걸음 · 지도 세기 1.0 · shift 3.0(대표가 고른 곡이 다 이 설정). 정식(sft) 모델은 지도 세기 1 로 구우면 썩는다(원본 권장 7) — 안 쓴다.
- 씨앗 + 설정이 같으면 파일 지문까지 같은 곡(3060 · Vulkan · n=1) → 요청 json 을 남겨 곡을 되살리고 구간만 다시 그린다(repaint).
- 귀 숫자(소리 흐름)는 「보여 주는 순서」일 뿐 버리는 데 쓰지 않는다(대표가 좋아한 r6020 을 귀는 3순위로 매겼다).
- 음색 참조(--ref-audio)는 쓰지 않는다 — 남의 목소리 복제를 열지 않는다(설계 §2).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
EXE_NAMES = ("ace-synth.exe", "ace-synth")
#: 역할 → 파일 이름(모델 폴더 아래 두 칸까지).
FILES = {"dit": "acestep-v15-turbo-Q8_0.gguf", "text": "Qwen3-Embedding-0.6B-Q8_0.gguf", "vae": "vae-BF16.gguf"}
STEPS, GUIDANCE, SHIFT = 8, 1.0, 3.0
DURATION_MIN, DURATION_MAX = 10, 240
LENGTH_TOL = 1.0
MAX_SEEDS = 8
TIMEOUT_SEC = 900
LOUD_DB = -12.0


class GenSongError(RuntimeError):
    pass


def find_exe(bin_dirs: list[Path]) -> Path | None:
    for folder in bin_dirs:
        for name in EXE_NAMES:
            for path in (Path(folder) / name, *Path(folder).glob(f"*/{name}")):
                if path.is_file():
                    return path
    return None


def find_files(model_roots: list[Path]) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for role, name in FILES.items():
        for root in model_roots:
            root = Path(root)
            if not root.is_dir():
                continue
            hit = next((p for p in [root / name, *root.glob(f"*/{name}")] if p.is_file()), None)
            if hit is not None:
                found[role] = hit
                break
    return found


def make_request(*, caption: str, lyrics: str, duration: float, bpm: int, keyscale: str, timesignature: int,
                 language: str, seed: int, model_name: str, repaint: tuple[float, float] | None = None) -> dict[str, Any]:
    """요청 json(순수 함수) — 11-25 대표가 고른 곡 r6040 과 같은 칸 · 같은 값."""
    caption = " ".join(str(caption or "").split())
    if len(caption) < 10:
        raise GenSongError("caption(스타일 글)이 너무 짧다 — 목소리 · 장르 · 악기 · 만듦새 순으로")
    lyrics = str(lyrics or "").strip()
    if not lyrics:
        raise GenSongError("lyrics 가 비었다 — 반주만이면 [Instrumental] 만 적는다")
    if not DURATION_MIN <= float(duration) <= DURATION_MAX:
        raise GenSongError(f"duration 은 {DURATION_MIN}~{DURATION_MAX}초")
    if not 40 <= int(bpm) <= 220:
        raise GenSongError("bpm 은 40~220")
    if int(timesignature) not in (2, 3, 4, 6):
        raise GenSongError("timesignature 는 2 · 3 · 4 · 6")
    request: dict[str, Any] = {
        "caption": caption, "lyrics": lyrics, "duration": float(duration), "bpm": int(bpm), "vocal_language": str(language or "ko"),
        "keyscale": str(keyscale or ""), "timesignature": str(int(timesignature)), "inference_steps": STEPS,
        "guidance_scale": GUIDANCE, "shift": SHIFT, "output_format": "wav16", "synth_model": model_name,
        "audio_codes": "", "seed": int(seed), "lm_seed": int(seed),
    }
    if repaint is not None:
        start, end = float(repaint[0]), float(repaint[1])
        if not 0 <= start < end <= float(duration):
            raise GenSongError("repaint 구간은 0 ≤ 시작 < 끝 ≤ 길이")
        request.update({"task_type": "repaint", "repainting_start": start, "repainting_end": end})
    return request


def wav_seconds(path: Path) -> float | None:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:  # noqa: BLE001
        return None


def ear_numbers(path: Path) -> dict[str, Any]:
    """소리 흐름(1초마다 가장 큰 칸 대비 dB) — 11-25 귀 표와 같은 칸. 모델 없음."""
    try:
        with wave.open(str(path), "rb") as w:
            rate, chans, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
            raw = w.readframes(w.getnframes())
    except Exception:  # noqa: BLE001
        return {}
    if width != 2 or not raw:
        return {}
    y = np.frombuffer(raw, dtype=np.int16).astype(np.float64).reshape(-1, chans).mean(axis=1) / 32768.0
    count = len(y) // rate
    if count < 4:
        return {}
    rms = np.sqrt((y[: count * rate].reshape(count, rate) ** 2).mean(axis=1)) + 1e-9
    db = 20 * np.log10(rms / rms.max())
    jumps = np.diff(db)
    loud = np.where(db > LOUD_DB)[0]
    return {"first_8s_mean_db": round(float(db[:8].mean()), 1), "first_loud_sec": int(loud[0]) if loud.size else None,
            "biggest_jump_sec": int(np.argmax(jumps) + 1), "biggest_jump_db": round(float(jumps.max()), 1),
            "loud_share": round(float((db > LOUD_DB).mean()), 2), "db_per_sec": [round(float(v), 1) for v in db]}


class SongRunner:
    """노래 판 — 씨앗마다 차례로 굽는다. 판마다 폴더 하나 · job.json."""

    def __init__(self, out_root: Path, bin_dirs: list[Path], model_roots: list[Path], *, device: str = "",
                 run: Callable[..., Any] = subprocess.run) -> None:
        self.out_root = Path(out_root)
        self.bin_dirs = [Path(p) for p in bin_dirs]
        self.model_roots = [Path(p) for p in model_roots]
        self.device = str(device or "")
        self._run = run
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        #: 판이 끝나면(모든 씨앗을 굽고 나서) 부르는 문 — 판 번호 하나. 도구가 「그 대화에 결과 붙이기」를 꽂는다(11-27 · `pack_attach`).
        self.on_finished: Callable[[str], Any] | None = None

    def _finished(self, job_id: str) -> None:
        callback = self.on_finished
        if callback is not None:
            try:
                callback(job_id)
            except Exception:  # noqa: BLE001, S110 — 붙이기가 실패해도 곡 · job.json 은 그대로다
                pass

    def ready(self) -> dict[str, Any]:
        exe, files = find_exe(self.bin_dirs), find_files(self.model_roots)
        problems = []
        if exe is None:
            problems.append("노래 실행기(ace-synth)가 없다 — 팩을 켜면 받는다")
        missing = [FILES[r] for r in FILES if r not in files]
        if missing:
            problems.append("모델 파일이 없다: " + ", ".join(missing))
        return {"ok": not problems, "problems": problems, "exe": str(exe) if exe else None,
                "files": {k: str(v) for k, v in files.items()}, "device": self.device or "자동(가장 좋은 카드)"}

    def models_dir(self) -> Path:
        """ace-synth --models 는 한 폴더만 본다. 팩은 무게마다 폴더를 따로 받으니(파일마다 해시 확인) 같은 드라이브에 하드링크로 한 폴더를 만든다."""
        files = find_files(self.model_roots)
        if len(files) < len(FILES):
            raise GenSongError("not_ready: 모델 파일이 모자란다")
        parents = {p.parent for p in files.values()}
        if len(parents) == 1:
            return next(iter(parents))
        view = next(iter(files.values())).parent.parent / "_view"
        view.mkdir(parents=True, exist_ok=True)
        for path in files.values():
            target = view / path.name
            if target.exists() and target.stat().st_size == path.stat().st_size:
                continue
            if target.exists():
                target.unlink()
            try:
                os.link(path, target)  # 같은 드라이브 — 복사 없이 같은 파일
            except OSError as exc:
                raise GenSongError(f"모델 폴더를 하나로 못 묶었다({path.name}: {exc}) — 모델 셋을 한 폴더에 두면 된다") from exc
        return view

    # ── 판 ────────────────────────────────────────────────────────────
    def submit(self, requests: list[dict[str, Any]], *, kind: str = "batch", src_audio: Path | None = None,
               title: str = "", plan: dict[str, Any] | None = None) -> str:
        state = self.ready()
        if not state["ok"]:
            raise GenSongError("not_ready: " + " · ".join(state["problems"]))
        job_id = time.strftime("gs_%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
        folder = self.out_root / job_id
        folder.mkdir(parents=True, exist_ok=True)
        job = {"job_id": job_id, "kind": kind, "title": title, "state": "running", "folder": str(folder), "started": time.time(),
               "src_audio": str(src_audio) if src_audio else None,
               "songs": [{"seed": r["seed"], "state": "queued", "request": r} for r in requests]}
        if plan:
            job["plan"] = plan
        with self._lock:
            self._jobs[job_id] = job
        self._save(job)
        threading.Thread(target=self._bake, args=(job,), name=f"gen-song-{job_id}", daemon=True).start()
        return job_id

    def _save(self, job: dict[str, Any]) -> None:
        path = Path(job["folder"]) / "job.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(job, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        tmp.replace(path)

    def _bake(self, job: dict[str, Any]) -> None:
        from ..pack_ram import heavy_slot, heavy_work

        state = self.ready()
        exe = Path(state["exe"])
        try:
            models = self.models_dir()
        except GenSongError as exc:
            for song in job["songs"]:
                song.update(state="failed", error=str(exc))
            job.update(state="done", sec=0.0)
            self._save(job)
            self._finished(job["job_id"])
            return
        folder = Path(job["folder"])
        for song in job["songs"]:
            song["state"] = "running"
            self._save(job)
            name = f"s{song['seed']}"
            req_path = folder / f"{name}.json"
            req_path.write_text(json.dumps(song["request"], ensure_ascii=False, indent=1), encoding="utf-8")
            cmd = [str(exe), "--models", str(models), "--request", str(req_path)]
            if self.device:
                cmd += ["--device", self.device]
            if job.get("src_audio"):
                cmd += ["--src-audio", str(job["src_audio"])]
            started = time.time()
            try:
                with heavy_work(), heavy_slot("노래 굽기", wait=True):
                    done = self._run(cmd, cwd=str(exe.parent), capture_output=True, text=True, encoding="utf-8",
                                     errors="replace", timeout=TIMEOUT_SEC, creationflags=_NO_WINDOW, check=False)
                rc = getattr(done, "returncode", 1)
                log = (getattr(done, "stdout", "") or "") + (getattr(done, "stderr", "") or "")
            except subprocess.TimeoutExpired:
                rc, log = -1, f"timeout: {TIMEOUT_SEC}초"
            except Exception as exc:  # noqa: BLE001 — 한 곡이 안 돼도 다음 씨앗은 간다
                rc, log = -1, str(exc)
            (folder / f"{name}.log").write_text(log, encoding="utf-8", errors="replace")
            out = next((p for p in (folder / f"{name}0.wav", folder / f"{name}.wav") if p.is_file()), None)
            song["sec"] = round(time.time() - started, 1)
            if rc != 0 or out is None:
                song.update(state="failed", error=f"ace_synth_failed: 종료 {rc} · {log.strip()[-400:]}")
            else:
                seconds = wav_seconds(out)
                want = float(song["request"]["duration"])
                ear = ear_numbers(out)
                if len(job["songs"]) > 1:
                    ear.pop("db_per_sec", None)  # 후보가 여럿이면 초마다 줄은 길다 — 요약 숫자만
                song.update(state="done", file=str(out), seconds=round(seconds, 2) if seconds else None,
                            length_ok=bool(seconds and abs(seconds - want) <= LENGTH_TOL), ear=ear)
            self._save(job)
        job["state"] = "done"
        job["sec"] = round(time.time() - job["started"], 1)
        self._save(job)
        self._finished(job["job_id"])

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            if not job_id or any(ch in job_id for ch in "/\\") or ".." in job_id:
                return None
            path = self.out_root / job_id / "job.json"
            if not path.is_file():
                return None
            job = json.loads(path.read_text(encoding="utf-8"))
        return json.loads(json.dumps(job, default=str))


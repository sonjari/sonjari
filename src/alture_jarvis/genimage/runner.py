"""그림 한 장 굽기 — 바로 끝나는 일(14~28초)이라 판(job) 없이 영수증을 돌려준다.

- 한 줄 잠금 `pack_ram.heavy_slot`(3D · 영상 굽기와 한 줄) · 굽는 동안 `heavy_work`(앞부분 데우기가 글 모델을 도로 올리지 않게).
- 카드가 하나면(글 모델과 같은 카드) 굽기 전에 글 모델을 내린다 — 영상 팩과 같은 판정(`pack_ram.should_unload`).
- 카드가 여럿이면 남는 메모리가 가장 큰 카드(영상 팩 `_pick_card` 와 같음).
- 모델 · 실행기 자리 판정은 `locate` 한 곳(11-26 밤 개발 PC: 러너는 찾고 받기 카드는 「없다」 — 판정이 두 군데서 갈렸다).
  받기 카드(`fetch.configured_finder`)도 같은 함수 · 같은 자리 목록 · 같은 믿음 판정(`trusted`)을 쓴다.
- 실행기는 본체의 낮은 순위(CPU 아래 · 메모리 2 · 디스크 1)를 물려받지 않게 「보통」으로 올린다(`pack_ram.lift_to_normal`) —
  11-26 밤 실물: 본체 자식으로 띄운 판은 첫 걸음까지 280초(손으로 띄운 11-24 같은 줄은 한 장 14~28초 · 영상 팩 11-17 과 같은 뿌리 후보).
- 진행 없음 감시(`STALL_SEC`): 표준 출력 · 미리보기 · CPU 시간 · 디스크 읽기가 모두 그만큼 안 움직이면 멈춤으로 보고 끝낸다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..gen3d.memory import gpu_list
from ..genvideo.commands import find_exe
from . import commands

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
#: 전체 상한(뒷받침). 멈춤은 `STALL_SEC` 가 먼저 잡는다 — 11-26 밤 300초 상한은 느리게 올라온 판을 그림 풀기 도중에 죽였다(걸음 넷 끝 6초 뒤).
TIMEOUT_SEC = 900
#: 이만큼 아무것도 안 움직이면 멈춤(출력 · 미리보기 · CPU · 디스크 읽기 넷 다). 정상 판의 가장 긴 조용한 틈 = 그림 풀기 약 11초(11-26 실측).
STALL_SEC = 120.0
STALL_POLL_SEC = 1.0
#: 「움직였다」로 치는 최소 변화 — CPU 0.2초 · 디스크 읽기 1MB(작은 확인 읽기를 진행으로 세지 않게).
STALL_CPU_SEC = 0.2
STALL_IO_BYTES = 1 << 20
#: 그림 한 장에 드는 일반 메모리(오프로드 · 4B Q8 + 글 읽기 4B Q8) — 11-24 실측 전 짐작치. 재면 바꾼다.
IMAGE_NEED_MIB = 9000


class GenImageError(RuntimeError):
    pass


#: 미리보기 파일 이름 무늬(`commands.build(preview=…)` 의 `%03d`) — 0 부터 차례로. 걸음 n = 번호 + 1.
PREVIEW_NAME = "step_%03d.png"
PREVIEW_POLL_SEC = 0.25


class PreviewWatch:
    """sd-cli 가 걸음마다 쓰는 미리보기 파일을 지켜보다가 **다 쓰인 것만** 한 걸음으로 알린다(11-26 무대 「현상」).

    다 쓰였나 = 크기가 0 보다 크고 두 번 연달아 같다(반쯤 쓴 PNG 를 화면이 읽지 않게 · 설계 §6-1).
    번호는 차례로만 — 3 이 먼저 보여도 2 를 알리기 전에는 알리지 않는다. 멈출 때(프로세스 끝) 남은 것은 다 쓰인 것으로 친다.
    """

    def __init__(self, folder: Path, on_step: Callable[[int, str], None], *, poll_sec: float = PREVIEW_POLL_SEC) -> None:
        self.folder = Path(folder)
        self.on_step = on_step
        self.poll_sec = poll_sec
        self.reported = 0
        self._sizes: dict[int, int] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _path(self, index: int) -> Path:
        return self.folder / (PREVIEW_NAME % index)

    def poll(self, *, final: bool = False) -> None:
        while True:
            path = self._path(self.reported)
            try:
                size = path.stat().st_size if path.is_file() else 0
            except OSError:
                size = 0
            if size <= 0:
                return
            settled = final or self._sizes.get(self.reported) == size
            self._sizes[self.reported] = size
            if not settled:
                return
            self.reported += 1
            try:
                self.on_step(self.reported, path.name)
            except Exception:  # noqa: BLE001 — 알림이 실패해도 굽기는 계속한다
                pass

    def _loop(self) -> None:
        while not self._stop.wait(self.poll_sec):
            self.poll()

    def start(self) -> "PreviewWatch":
        self._thread = threading.Thread(target=self._loop, name="genimage-preview", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self.poll(final=True)


def _always(_path: Path) -> bool:
    return True


def find_files(roots: list[Path], depth: int = 2, *, trusted: Callable[[Path], bool] | None = None, patterns=None) -> dict[str, Path]:
    """역할 → 파일. `trusted` 가 False 인 파일은 건너뛴다(받는 중 · 해시 대조 전 파일 — `fetch.trust_filter`)."""
    import fnmatch

    ok = trusted or _always
    found: dict[str, Path] = {}
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        candidates = [p for p in root.rglob("*") if p.is_file() and len(p.relative_to(root).parts) <= depth + 1 and ok(p)]
        for role, pats in (patterns or commands.FILE_PATTERNS).items():
            if role in found:
                continue
            hit = sorted(p for p in candidates if any(fnmatch.fnmatch(p.name.lower(), pat.lower()) for pat in pats))
            if hit:
                found[role] = hit[0]
    return found


def find_cudart(bin_dirs: list[Path], exe: Path | None = None, *, trusted: Callable[[Path], bool] | None = None) -> Path | None:
    """CUDA 런타임(cudart64_*.dll)이 든 폴더 — 실행기 옆 · 실행기 폴더들 · 한 칸 아래."""
    ok = trusted or _always
    places = ([exe.parent] if exe is not None else []) + [Path(b) for b in bin_dirs if b]
    for place in places:
        if not place.is_dir():
            continue
        for dll in (*sorted(place.glob("cudart64_*.dll")), *sorted(place.glob("*/cudart64_*.dll"))):
            if dll.is_file() and ok(dll):
                return dll.parent
    return None


def find_trusted_exe(bin_dirs: list[Path], name: str | None = None, *,
                     trusted: Callable[[Path], bool] | None = None) -> Path | None:
    """`find_exe` 와 같은 차례로 — 믿지 못할 자리(받는 중)의 실행기는 건너뛴다."""
    ok = trusted or _always
    for bin_dir in bin_dirs:
        exe = find_exe([bin_dir], name)
        if exe is not None and ok(exe):
            return exe
    return None


def locate(bin_dirs: list[Path], model_roots: list[Path], *, trusted: Callable[[Path], bool] | None = None,
           exe_name: str | None = None, need_cudart: bool = False, prefer_flux3: bool = False) -> dict[str, Any]:
    """그림 기능이 「있다」를 가르는 **한 곳**(11-26 밤). 러너 · 받기 카드 · 도구 목록이 다 이것을 본다.

    돌려주는 값: {exe, files(역할 → 파일), cudart(폴더 · need_cudart 일 때만 찾음), missing(사람 말 목록)}.
    자리 목록은 앞에서부터 — 같은 역할이 두 자리에 있으면 앞의 것 하나만 쓴다(남는 벌은 지우지 않는다 · 지우기는 사람에게 묻는다).
    """
    exe = find_trusted_exe(bin_dirs, exe_name, trusted=trusted)
    files = find_files(model_roots, trusted=trusted)
    if prefer_flux3:
        roots=list(model_roots)
        if os.environ.get("SONJARI_FLUX3_KLEIN_DIR"):
            roots.insert(0,Path(os.environ["SONJARI_FLUX3_KLEIN_DIR"]))
        if os.name=="nt":
            roots.append(Path("D:/models/flux3_klein"))
        third=find_files(roots,trusted=trusted,patterns={
            "klein":("flux3-image-klein*.gguf",),"klein_text":("qwen3vl-4b-instruct*.gguf",)})
        if len(third)==2 and "klein_vae" in files:
            files.update(third)
    cudart = find_cudart(bin_dirs, exe, trusted=trusted) if need_cudart else None
    missing: list[str] = []
    if exe is None:
        missing.append("실행기(sd-cli)가 없다 — 그림 모델 받기에서 받는다")
    if need_cudart and cudart is None:
        missing.append("CUDA 런타임(cudart64_*.dll)이 없다 — 그림 모델 받기에서 받는다")
    lack = commands.missing(files)
    if lack:
        missing.append("그림 모델 파일이 없다: " + ", ".join(lack))
    return {"exe": exe, "files": files, "cudart": cudart, "missing": missing}


def _activity(pid: int) -> tuple[float, int] | None:
    """(CPU 초, 읽은 바이트) — 못 재면 None(그러면 침묵만으로 끊지 않는다)."""
    try:
        import psutil  # noqa: PLC0415

        proc = psutil.Process(int(pid))
        times = proc.cpu_times()
        try:
            read = int(proc.io_counters().read_bytes)
        except Exception:  # noqa: BLE001
            read = 0
        return float(times.user + times.system), read
    except Exception:  # noqa: BLE001
        return None


class ImageRunner:
    def __init__(self, out_root: Path, bin_dirs: list[Path], model_roots: list[Path], *, text_models: Any = None,
                 gpus: Callable[[], list[dict]] = gpu_list, run: Callable[..., Any] | None = None,
                 memory_probe: Callable[[], dict[str, Any]] | None = None, gpu_pin: int | None = None,
                 trusted: Callable[[Path], bool] | None = None, need_cudart: bool = False,
                 popen: Callable[..., Any] = subprocess.Popen,
                 activity: Callable[[int], tuple[float, int] | None] = _activity,
                 stall_sec: float = STALL_SEC, clock: Callable[[], float] = time.monotonic) -> None:
        self.out_root = Path(out_root)
        self.bin_dirs = [Path(p) for p in bin_dirs]
        self.model_roots = [Path(p) for p in model_roots]
        self.text_models = text_models
        self._gpus = gpus
        #: 시험의 가짜 실행(한 번에 끝나는 함수). 없으면 진짜 `Popen` + 순위 올리기 + 진행 없음 감시(`_watched`).
        self._run = run
        self._popen = popen
        self._activity = activity
        self.stall_sec = float(stall_sec)
        self._clock = clock
        self._memory_probe = memory_probe
        self.gpu_pin = gpu_pin
        #: 받는 중 · 해시 대조 전 파일을 「있음」으로 치지 않는 판정(`fetch.trust_filter`) — 받기 카드와 같은 것.
        self.trusted = trusted
        #: 윈도우 CUDA 실행기는 CUDA 런타임이 있어야 뜬다 — 받기 카드도 이 칸을 따로 센다(`GenImageTools` 가 켠다).
        self.need_cudart = need_cudart
        self.prefer_flux3 = False

    # ── 되나 ─────────────────────────────────────────────────────────
    def locate(self) -> dict[str, Any]:
        return locate(self.bin_dirs, self.model_roots, trusted=self.trusted, need_cudart=self.need_cudart, prefer_flux3=self.prefer_flux3)

    def exe(self) -> Path | None:
        return self.locate()["exe"]

    def files(self) -> dict[str, Path]:
        return self.locate()["files"]

    def ready(self) -> dict[str, Any]:
        found = self.locate()
        lack = commands.missing(found["files"])
        return {"ok": not found["missing"], "problems": list(found["missing"]),
                "model": commands.model_block(found["files"]) if not lack else None}

    # ── 굽기 ─────────────────────────────────────────────────────────
    def _pick_card(self) -> dict[str, Any] | None:
        cards = self._gpus() or []
        if self.gpu_pin is not None:
            found = next((c for c in cards if int(c["index"]) == int(self.gpu_pin)), None)
            return {**(found or {"index": int(self.gpu_pin)}), "auto": False, "count": len(cards)}
        if not cards:
            return None
        best = max(cards, key=lambda c: c.get("free_mib") or 0)
        return {**best, "auto": True, "count": len(cards)}

    def _maybe_unload(self, card_count: int) -> dict[str, Any]:
        from ..pack_ram import memory_status, note_unloaded, should_unload, unload_disabled

        try:
            status = dict((self._memory_probe or memory_status)())
        except Exception:  # noqa: BLE001
            status = {"free_mib": None}
        ram_unload, why = should_unload(IMAGE_NEED_MIB, status, disabled=unload_disabled())
        out = {"ram": status, "need_mib": IMAGE_NEED_MIB, "why": why, "unloaded": []}
        if self.text_models is None or (card_count != 1 and not ram_unload):
            return out
        try:
            names = [row["name"] for row in self.text_models.loaded()]
            left = list(self.text_models.unload(names)) if names else []
        except Exception:  # noqa: BLE001
            names, left = [], []
        out["unloaded"] = [n for n in names if n not in left]
        out["reason"] = "card" if card_count == 1 else "ram"
        if out["unloaded"]:
            note_unloaded()
        return out

    def _watched(self, line: list[str], *, cwd: str, env: dict[str, str], preview_dir: Path | None,
                 info: dict[str, Any]) -> Any:
        """진짜 실행 — 띄우고, 순위를 「보통」으로 올리고, 진행 없음을 지켜본다. 돌려주는 꼴은 `subprocess.run` 과 같다."""
        from types import SimpleNamespace

        from ..pack_ram import lift_to_normal

        proc = self._popen(line, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                           encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
        info["lifted"] = lift_to_normal(proc)
        chunks: dict[str, list[str]] = {"out": [], "err": []}
        sizes = {"out": 0, "err": 0}
        lock = threading.Lock()

        def pump(name: str, stream: Any) -> None:
            if stream is None:
                return
            try:
                for piece in iter(lambda: stream.read(256), ""):
                    with lock:
                        chunks[name].append(piece)
                        sizes[name] += len(piece)
            except (OSError, ValueError):
                pass

        readers = [threading.Thread(target=pump, args=(name, getattr(proc, "stdout" if name == "out" else "stderr", None)),
                                    name=f"genimage-{name}", daemon=True) for name in ("out", "err")]
        for reader in readers:
            reader.start()

        def signal() -> tuple[int, int, tuple[float, int] | None]:
            with lock:
                said = sizes["out"] + sizes["err"]
            shots = len(list(preview_dir.glob("*.png"))) if preview_dir is not None and preview_dir.is_dir() else 0
            return said, shots, self._activity(int(getattr(proc, "pid", 0) or 0))

        started = self._clock()
        moved_at = started
        said, shots, act = signal()
        stalled: str | None = None
        while True:
            try:
                code = proc.wait(timeout=STALL_POLL_SEC)
                break
            except subprocess.TimeoutExpired:
                pass
            now = self._clock()
            new_said, new_shots, new_act = signal()
            moved = new_said != said or new_shots != shots
            if new_act is not None and act is not None:
                moved = moved or new_act[0] - act[0] >= STALL_CPU_SEC or new_act[1] - act[1] >= STALL_IO_BYTES
            if moved:
                moved_at = now
                said, shots = new_said, new_shots
            if new_act is not None and (moved or act is None):
                act = new_act
            if now - started > TIMEOUT_SEC:
                proc.kill()
                proc.wait()
                raise subprocess.TimeoutExpired(line, TIMEOUT_SEC)
            # CPU · 디스크를 못 재는 기계에서는 침묵만으로 끊지 않는다(느린 올리기를 멈춤으로 오인하지 않게).
            if act is not None and now - moved_at >= self.stall_sec:
                stalled = (f"stalled: 그림 실행기가 {int(now - moved_at)}초 동안 아무 진행이 없어 멈췄습니다"
                           "(화면 출력 · 미리보기 · CPU · 디스크 읽기가 모두 그대로). 그래픽카드를 다른 프로그램이 잡고 있거나 "
                           "모델 파일을 읽지 못하는 중일 수 있습니다. 잠시 뒤 다시 해 보시고, 또 멈추면 PC 를 다시 켠 뒤 해 보세요.")
                proc.kill()
                proc.wait()
                break
        for reader in readers:
            reader.join(timeout=2)
        with lock:
            out, err = "".join(chunks["out"]), "".join(chunks["err"])
        if stalled:
            raise GenImageError(stalled)
        return SimpleNamespace(returncode=code, stdout=out, stderr=err)

    def generate(self, prompt: str, *, purpose: str = "plain", refs: list[Path] | None = None, seed: int | None = None,
                 size: int = 1024, name: str = "", dims: tuple[int, int] | None = None,
                 on_progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        """한 장 굽기. on_progress 를 주면 걸음마다 미리보기(`--preview proj`)를 켜고 무대 알림 모양으로 부른다
        (`state` loading → drawing(걸음마다) → done | failed). 알림이 실패해도 굽기는 계속한다."""
        from ..pack_ram import heavy_slot, heavy_work

        text = commands.prompt_for(prompt, purpose)
        found = self.locate()
        exe, files = found["exe"], found["files"]
        if found["missing"] or exe is None:
            raise GenImageError("not_ready: " + " · ".join(found["missing"]))
        seed = int(seed) if seed is not None else int.from_bytes(os.urandom(2), "big")
        stamp = time.strftime("%Y%m%d_%H%M%S")
        folder = self.out_root / f"img_{stamp}_{seed}"
        folder.mkdir(parents=True, exist_ok=True)
        safe = "".join(ch for ch in name if ch.isalnum() or ch in "-_")[:40] or "image"
        out = folder / f"{safe}_s{seed}.png"
        width, height = (int(dims[0]), int(dims[1])) if dims else (int(size), int(size))
        preview_dir = folder / "preview" if on_progress is not None else None
        if preview_dir is not None:
            preview_dir.mkdir(exist_ok=True)
        cmd = commands.build(exe, files, prompt=text, out=out, size=size, seed=seed, refs=refs, dims=dims,
                             preview=preview_dir / PREVIEW_NAME if preview_dir is not None else None)
        started = time.time()
        preview_on = preview_dir is not None
        model_info = commands.model_block(files)
        total_steps = model_info["steps"]
        label = "FLUX 3 Klein" if model_info["name"].lower().startswith("flux3-") else commands.MODEL_LABEL
        last: dict[str, Any] = {"step": 0, "preview": None}

        def tell(state: str, **extra: Any) -> None:
            if on_progress is None:
                return
            row = {"gen_id": folder.name, "state": state, "prompt": prompt, "step": last["step"], "total": total_steps,
                   "sec": round(time.time() - started, 1), "width": width, "height": height, "seed": seed,
                   "model": label, "preview": last["preview"], "preview_on": preview_on}
            row.update(extra)
            try:
                on_progress(row)
            except Exception:  # noqa: BLE001
                pass

        marks: dict[str, float] = {}

        def on_step(step: int, preview_name: str) -> None:
            last["step"], last["preview"] = min(step, total_steps), preview_name
            marks.setdefault("first_step", time.time())
            marks["last_step"] = time.time()
            tell("drawing")

        tell("loading")
        with heavy_work(), heavy_slot("그림 굽기", wait=True) as slot:
            card = self._pick_card()
            unload = self._maybe_unload(int(card["count"]) if card else 1)
            env = dict(os.environ)
            if card is not None:
                env["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
                env["CUDA_VISIBLE_DEVICES"] = str(card["index"])
            env["PATH"] = os.pathsep.join([*dict.fromkeys([str(exe.parent), *[str(p) for p in self.bin_dirs if p.is_dir()]]),
                                           env.get("PATH", "")])
            gen_started = time.time()
            priority: dict[str, Any] = {}

            def bake(line: list[str]) -> Any:
                watch = PreviewWatch(preview_dir, on_step).start() if preview_dir is not None and "--preview" in line else None
                try:
                    if self._run is not None:   # 시험의 가짜 실행
                        return self._run(line, cwd=str(exe.parent), env=env, capture_output=True, text=True, encoding="utf-8",
                                         errors="replace", timeout=TIMEOUT_SEC, creationflags=_NO_WINDOW, check=False)
                    return self._watched(line, cwd=str(exe.parent), env=env, preview_dir=preview_dir, info=priority)
                except subprocess.TimeoutExpired as exc:
                    tell("failed", error=f"timeout: {TIMEOUT_SEC}초")
                    raise GenImageError(f"timeout: {TIMEOUT_SEC}초 넘게 걸려 멈췄다") from exc
                except GenImageError as exc:
                    tell("failed", error=str(exc))
                    raise
                finally:
                    if watch is not None:
                        watch.stop()

            done = bake(cmd)
            # 미리보기를 모르는 옛 sd-cli 는 사용법을 찍고 종료 1(11-26 실측) — 그림 없이 끝났으면 미리보기 없이 한 번 더(설계 §6-2).
            said = (getattr(done, "stdout", "") or "") + (getattr(done, "stderr", "") or "")
            if preview_on and getattr(done, "returncode", 1) != 0 and not out.is_file() and "Usage:" in said:
                preview_on = False
                last["step"], last["preview"] = 0, None
                cmd = commands.build(exe, files, prompt=text, out=out, size=size, seed=seed, refs=refs, dims=dims)
                tell("loading")
                done = bake(cmd)
            gen_sec = time.time() - gen_started
        ok = getattr(done, "returncode", 1) == 0 and out.is_file()
        receipt = {"ok": ok, "image": str(out) if ok else None, "purpose": purpose, "prompt_given": prompt,
                   "prompt_used": text, "seed": seed, "size": list(dims) if dims else size, "refs": [str(r) for r in (refs or [])],
                   "sec": round(time.time() - started, 1), "gen_sec": round(gen_sec, 1),
                   "slot_wait_sec": slot.get("busy_wait_sec") if isinstance(slot, dict) else None,
                   "card": {k: card.get(k) for k in ("index", "name", "free_mib", "auto")} if card else None,
                   "text_model": unload, "model": model_info,
                   # 실행기 순위(올린 뒤) — 본체의 낮은 순위를 물려받았나를 영수증으로 본다(11-26 밤 280초 판).
                   "priority": priority.get("lifted"),
                   # 나눠 잰 시간(미리보기가 켜졌을 때만): 올리기 = 첫 걸음까지 · 걸음 · 마무리(그림 풀기 + 쓰기).
                   "phases": ({"load_sec": round(marks["first_step"] - gen_started, 1),
                               "steps_sec": round(marks["last_step"] - marks["first_step"], 1),
                               "finish_sec": round(gen_started + gen_sec - marks["last_step"], 1)}
                              if "first_step" in marks else None)}
        if not ok:
            tail = (getattr(done, "stdout", "") or "")[-600:] + (getattr(done, "stderr", "") or "")[-600:]
            receipt["error"] = f"sd_cli_failed: 종료 {getattr(done, 'returncode', '?')} · {tail.strip()[-500:]}"
        receipt["gen_id"] = folder.name
        receipt["preview"] = commands.PREVIEW_METHOD if preview_on else None
        (folder / "receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=1), encoding="utf-8")
        if ok:
            last["step"] = total_steps
            tell("done", image=out.name, sec=receipt["sec"])
        else:
            tell("failed", error=receipt.get("error") or "sd_cli_failed")
        return receipt

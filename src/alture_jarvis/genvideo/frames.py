# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""뮤비 장면 첫 그림 — 크게 그리기 · 출연진 설명 붙이기 · 뒷모습 막기 · 사람 수 세기 (2026-11-25 · 설계 §7-2 · §7-3).

11-25 손으로 뮤비 그림 47장을 그리며 실제로 걸린 것을 코드로 박는다:
- 832×480 으로 그려 넓은 장면 얼굴이 뭉개졌다 → 기본 1664×960(16:9) · 영상 굽기가 832×480 으로 줄여 넣는다.
- 「뒤에서 본」 글 + 앞모습 단체 사진 = 180도 꺾임(P8 뒤통수 + 몸은 앞 · F7 주인공만 돌아섬). 혼자 사진만 준 뒷모습은 괜찮았다(2 대 2)
  → 단체 사진 참조와 뒷모습 글이 같이 오면 **막는다**(대표 11-25 「막기」).
- 단체 장면에서 키보디스트가 단발 여자로 · 머리가 바뀜 → 출연진 설명(머리 · 옷 · 성별)을 장면 글에 자동으로 붙인다.
- 크게 그리면 사람 수가 틀어진다(F7 드러머 둘 · 보컬 둘) → 씨앗 여럿 · 얼굴 수가 맞는 판을 고른다.
  얼굴 수 눈금 양방향(맞는 7장 7/7 · 틀린 3장 3/3) · 한계: 관객 얼굴이 섞임 · 실루엣 · 뒷모습은 0 → 그런 장면은 people 을 비운다.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

#: 카메라가 사람 뒤에 있다는 말만(11-25 실제 장면 글 141개로 맞춤). 「behind him」 · 「behind the band」(배경 · 조명이 뒤에 있다) ·
#   「lit from behind」(역광) · backlight · background · backstage 는 카메라 위치가 아니라 걸지 않는다.
BACK_VIEW = re.compile(
    r"\b((seen|shot|viewed|filmed|photographed) from (behind|the back)|view from (behind|the back)|back view|rear view|"
    r"back of (his|her|their) heads?|backs? (turned )?to the camera|facing away from the camera)\b",
    re.IGNORECASE,
)
#: 영상 생성 크기(16:9 · 9:16 · 1:1) → 첫 그림 크기(두 배쯤 · 16 배수).
FRAME_SIZES: dict[str, tuple[int, int]] = {"16:9": (1664, 960), "9:16": (960, 1664), "1:1": (1024, 1024)}
#: 넓은 장면 연출(대표 11-25 「합성보다 연출로」 · 설계 §7-3) — 뒷사람 · 관객 얼굴을 숨긴다.
WIDE_STAGING = ("the people in front are in sharp focus, people further back are softly out of focus, strong backlight and haze, "
                "the audience only as dark silhouettes seen from behind")
MAX_REFS = 3
#: 출연진 사진 틀(11-25 손 출연진 그림과 같은 결). 실존 인물을 닮게 그리지 않는다(초상권 · 11-25 결정).
PORTRAIT_TEMPLATE = ("Studio portrait photo of {desc}, the {role} of {band}, an original fictional person who does not resemble "
                     "any real celebrity, looking at the camera, head and shoulders, dark background with soft blue rim light, "
                     "85mm lens, realistic, high detail")
MAX_MEMBERS = 6


class FramesError(ValueError):
    pass


def back_view_conflict(prompt: str, ref_kinds: list[str]) -> str | None:
    """뒷모습 글 + 단체 사진 참조면 까닭(순수 함수). ref_kinds = 참조마다 「group」 · 「person」 · 「thing」."""
    hit = BACK_VIEW.search(prompt or "")
    if hit and "group" in ref_kinds:
        return (f"「{hit.group(0)}」(뒤에서 본 구도)에 앞모습 단체 사진을 같이 주면 머리만 돌아가거나 한 사람만 돌아선다(11-25 둘 다 겪음) — "
                "앞 · 옆 구도로 바꾸거나, 뒷모습은 한 사람 사진만 참조로 준다")
    return None


def expand_prompt(prompt: str, cast: dict[str, dict[str, Any]], refs: list[str], *, wide: bool = False) -> str:
    """{이름} 자리를 「the <역할> from the reference photo (<설명>)」로 · 안 쓴 참조 인물은 끝에 붙임 · 넓은 장면 연출(순수 함수)."""
    text = " ".join(str(prompt or "").split())
    if not text:
        raise FramesError("prompt 가 비었다")
    used: set[str] = set()

    def sub(match: re.Match[str]) -> str:
        name = match.group(1)
        person = cast.get(name)
        if person is None:
            raise FramesError(f"출연진에 없는 이름: {{{name}}}")
        used.add(name)
        return _describe(name, person)

    text = re.sub(r"\{([A-Za-z0-9_\-]+)\}", sub, text)
    extra = [_describe(name, cast[name]) for name in refs
             if name not in used and cast.get(name, {}).get("kind", "person") == "person"]
    if extra:
        text += " Also in the picture: " + "; ".join(extra) + "."
    if wide:
        text += " " + WIDE_STAGING[0].upper() + WIDE_STAGING[1:] + "."
    return text


def _describe(name: str, person: dict[str, Any]) -> str:
    role = str(person.get("role") or name)
    desc = str(person.get("desc") or "").strip()
    if person.get("kind") == "group":
        return f"exactly the {person.get('count') or ''} people from the group reference photo and nobody else".replace("  ", " ")
    return f"the {role} from the reference photo ({desc})" if desc else f"the {role} from the reference photo"


def count_faces(image_path: Path, detector_path: Path | None) -> int | None:
    """얼굴 수(YuNet) · 눈금이 없으면 None. 11-25 양방향: 맞는 판 7/7 · 틀린 판 3/3 · 관객 얼굴이 섞일 수 있음."""
    if detector_path is None or not Path(detector_path).is_file():
        return None
    try:
        import cv2

        image = cv2.imread(str(image_path))
        if image is None:
            return None
        height, width = image.shape[:2]
        detector = cv2.FaceDetectorYN.create(str(detector_path), "", (width, height), 0.7, 0.3, 5000)
        _, faces = detector.detect(image)
        return 0 if faces is None else int(len(faces))
    except Exception:  # noqa: BLE001 — 눈금이 못 돌면 「못 셈」이지 실패가 아니다
        return None


def choose(results: list[dict[str, Any]], people: int | None) -> dict[str, Any] | None:
    """씨앗 판 가운데 고를 것(순수 함수): 얼굴 수 == people 인 첫 판 · 없으면 None(사람이 본다). people 이 없으면 첫 성공 판."""
    done = [r for r in results if r.get("ok")]
    if not done:
        return None
    if people is None:
        return done[0]
    for r in done:
        if r.get("faces") == people:
            return r
    return None


# ── 뒤에서 그리는 판(job) ────────────────────────────────────────────

DEFAULT_SEEDS = (7, 42, 21)
MAX_IMAGES = 36


def validate_spec(cast: dict[str, dict[str, Any]], shots: list[dict[str, Any]], *, aspect: str = "16:9") -> dict[str, Any]:
    """도구가 받은 출연진 · 장면 목록 검사(순수 함수 · 경로는 이미 확인된 것) → {"errors", "jobs"}. 뒷모습 + 단체는 errors."""
    errors: list[str] = []
    if aspect not in FRAME_SIZES:
        errors.append(f"aspect 는 {list(FRAME_SIZES)} 가운데")
    if not shots:
        errors.append("shots 가 비었다")
    work: list[dict[str, Any]] = []
    seen: set[str] = set()
    total = 0
    for index, shot in enumerate(shots or []):
        name = str(shot.get("shot") or "").strip()
        if not name:
            errors.append(f"shots[{index}] 에 shot 이 없다")
            continue
        if name in seen:
            errors.append(f"같은 장면 두 번: {name}")
        seen.add(name)
        refs = [str(r) for r in (shot.get("refs") or [])]
        unknown = [r for r in refs if r not in cast]
        if unknown:
            errors.append(f"{name}: 출연진에 없는 참조 {unknown}")
            continue
        if len(refs) > MAX_REFS:
            errors.append(f"{name}: 참조는 {MAX_REFS}장까지")
        prompt = str(shot.get("prompt") or "")
        why = back_view_conflict(prompt, [str(cast[r].get("kind") or "person") for r in refs])  # 연출 문구를 붙이기 전 글로 본다
        if why:
            errors.append(f"{name}: {why}")
        try:
            text = expand_prompt(prompt, cast, refs, wide=bool(shot.get("wide")))
        except FramesError as exc:
            errors.append(f"{name}: {exc}")
            continue
        people = shot.get("people")
        people = int(people) if people not in (None, "") else None
        seeds = [int(s) for s in (shot.get("seeds") or DEFAULT_SEEDS)][:6]
        total += len(seeds)
        work.append({"shot": name, "prompt_given": prompt, "prompt": text, "refs": refs, "people": people,
                     "seeds": seeds, "wide": bool(shot.get("wide"))})
    if total > MAX_IMAGES:
        errors.append(f"그림이 {total}장 — 한 판은 {MAX_IMAGES}장까지(장면을 나눠 맡긴다)")
    return {"errors": errors, "jobs": work, "images": total}


class FramesJobs:
    """장면마다 씨앗을 차례로 그리고 얼굴 수가 맞으면 멈춘다. 판은 폴더 하나 · job.json 에 적는다."""

    def __init__(self, out_root: Path, generate: Callable[..., dict[str, Any]], detector: Callable[[], Path | None]) -> None:
        self.out_root = Path(out_root)
        self._generate = generate
        self._detector = detector
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def submit(self, work: list[dict[str, Any]], cast: dict[str, dict[str, Any]], aspect: str, *, kind: str = "frames",
               finish: Callable[[dict[str, Any]], None] | None = None) -> str:
        job_id = time.strftime("mvf_%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
        folder = self.out_root / job_id
        folder.mkdir(parents=True, exist_ok=True)
        job = {"job_id": job_id, "kind": kind, "state": "running", "aspect": aspect, "size": list(FRAME_SIZES[aspect]),
               "shots": [{**w, "results": [], "chosen": None, "state": "queued"} for w in work],
               "started": time.time(), "folder": str(folder)}
        with self._lock:
            self._jobs[job_id] = job
        self._save(job)
        threading.Thread(target=self._run, args=(job, cast, finish), name=f"mv-frames-{job_id}", daemon=True).start()
        return job_id

    def _save(self, job: dict[str, Any]) -> None:
        path = Path(job["folder"]) / "job.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(job, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        tmp.replace(path)

    def _run(self, job: dict[str, Any], cast: dict[str, dict[str, Any]],
             finish: Callable[[dict[str, Any]], None] | None = None) -> None:
        detector = self._detector()
        dims = tuple(job["size"])
        for shot in job["shots"]:
            shot["state"] = "running"
            self._save(job)
            refs = [Path(cast[r]["image"]) for r in shot["refs"]]
            for seed in shot["seeds"]:
                try:
                    receipt = self._generate(shot["prompt"], refs=refs, seed=seed, dims=dims, name=shot["shot"])
                except Exception as exc:  # noqa: BLE001 — 한 장이 안 돼도 다음 씨앗 · 장면은 간다
                    receipt = {"ok": False, "error": str(exc)[:400], "seed": seed}
                faces = count_faces(Path(receipt["image"]), detector) if receipt.get("ok") else None
                shot["results"].append({"seed": seed, "ok": bool(receipt.get("ok")), "image": receipt.get("image"),
                                        "faces": faces, "gen_sec": receipt.get("gen_sec"), "error": receipt.get("error")})
                self._save(job)
                if shot["people"] is not None and faces == shot["people"]:
                    break  # 맞는 판이 나왔으면 남은 씨앗은 안 그린다
            target = shot["people"] if detector is not None else None  # 못 세면 첫 성공 판(사람이 본다고 why 에 적음)
            chosen = choose(shot["results"], target)
            shot["chosen"] = chosen["image"] if chosen else None
            shot["state"] = "done" if chosen else "needs_person"
            if not chosen and target is not None and any(r["ok"] for r in shot["results"]):
                shot["why"] = (f"얼굴 수가 {shot['people']} 인 판이 없다(씨앗 {[r['seed'] for r in shot['results']]} → "
                               f"{[r['faces'] for r in shot['results']]}) — 관객 얼굴이 섞였을 수도 · 판을 보고 사람이 고른다")
            if detector is None and shot["people"] is not None:
                shot["state"] = "needs_person" if chosen is None else "unchecked"
                shot["why"] = "얼굴 세기 무게가 이 PC 에 없어 사람 수를 못 셌다 — 첫 판을 골랐고 사람이 봐야 한다"
            self._save(job)
        if finish is not None:
            try:
                finish(job)
            except Exception as exc:  # noqa: BLE001 — 붙이기가 안 돼도 그린 것은 남긴다
                job["finish_error"] = str(exc)[:300]
        job["state"] = "done"
        job["sec"] = round(time.time() - job["started"], 1)
        self._save(job)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            path = self.out_root / str(job_id) / "job.json"
            if "/" in job_id or "\\" in job_id or ".." in job_id or not path.is_file():
                return None
            job = json.loads(path.read_text(encoding="utf-8"))
        return json.loads(json.dumps(job, default=str))


# ── 출연진(mv_cast) ─────────────────────────────────────────────────
def cast_shots(members: list[dict[str, Any]], *, band: str = "an indie rock band",
               seeds: list[int] | None = None) -> dict[str, Any]:
    """멤버 목록 → 출연진 사진 판(순수 함수) · {"errors", "jobs"}. 얼굴 1개인 판을 고른다."""
    errors: list[str] = []
    if not members:
        errors.append("members 가 비었다")
    if len(members or []) > MAX_MEMBERS:
        errors.append(f"멤버는 {MAX_MEMBERS}명까지")
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, member in enumerate(members or []):
        name = str(member.get("name") or "").strip()
        desc = " ".join(str(member.get("desc") or "").split())
        role = " ".join(str(member.get("role") or "member").split())
        if not name or not re.fullmatch(r"[A-Za-z0-9_\-]+", name):
            errors.append(f"members[{index}].name 은 영문 · 숫자 · _ -")
            continue
        if name in seen:
            errors.append(f"같은 이름 두 번: {name}")
        seen.add(name)
        if len(desc) < 12:
            errors.append(f"{name}: desc 가 너무 짧다 — 나이 · 성별 · 머리 · 옷을 적어야 장면마다 같은 사람이 된다")
            continue
        prompt = PORTRAIT_TEMPLATE.format(desc=desc, role=role, band=band)
        jobs.append({"shot": name, "prompt_given": desc, "prompt": prompt, "refs": [], "people": 1,
                     "seeds": [int(s) for s in (seeds or [7, 42])][:4], "wide": False, "role": role, "desc": desc})
    return {"errors": errors, "jobs": jobs}


def montage(images: list[Path], out: Path, *, cell: int = 512) -> Path:
    """고른 사진 → 한 장(2열 · 4명이면 2×2 — 단체 참조 사진 cast/all4 와 같은 꼴)."""
    from PIL import Image

    count = len(images)
    if count < 2:
        raise FramesError("단체 사진은 두 명 이상")
    cols = 2 if count <= 4 else 3
    rows = (count + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell, rows * cell), (12, 12, 14))
    for i, path in enumerate(images):
        with Image.open(path) as im:
            sheet.paste(im.convert("RGB").resize((cell, cell), Image.LANCZOS), ((i % cols) * cell, (i // cols) * cell))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out


def finish_cast(job: dict[str, Any]) -> None:
    """출연진 판이 끝나면: 모두 골랐으면 단체 사진을 붙이고, mv_frames 에 넘길 cast 꼴을 만든다."""
    chosen = [(s["shot"], s.get("chosen"), s) for s in job["shots"]]
    cast = {name: {"image": path, "role": s.get("role"), "desc": s.get("desc"), "kind": "person"}
            for name, path, s in chosen if path}
    job["cast"] = cast
    missing = [name for name, path, _ in chosen if not path]
    if missing:
        job["group_why"] = f"사진을 못 고른 멤버가 있어 단체 사진을 안 붙였다: {missing} — 판을 보고 고른 뒤 다시"
        return
    if len(chosen) >= 2:
        group = montage([Path(p) for _, p, _ in chosen], Path(job["folder"]) / "group.png")
        job["cast"]["group"] = {"image": str(group), "kind": "group", "count": len(chosen)}

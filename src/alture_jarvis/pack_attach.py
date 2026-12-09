"""뒤에서 오래 도는 팩 판(영상 · 노래)의 결과를 **맡긴 대화에** 저절로 붙이는 문 (2026-11-27 · 3D 방식 28a4754c 를 넓힘).

3D(`Gen3DTools`)와 같은 결:
- 손자리 판(대화 한 턴)이 맡긴 팩 판만 주인이 있다(`__job_id` · 도구 등록의 `needs_job_context`). 클로드가 MCP 로 바로 부른 판은
  주인이 없어 아무것도 안 붙인다 — 클로드가 상태 도구로 직접 받는다.
- 끝난 판(done · failed)마다 **한 번만** `on_finished(주인 판, 팩 판, 끝난 상태)` 를 부른다. runtime 이 「그 대화에 영수증 글 붙이기」를 꽂는다.
- 글은 언어 모델 없이 영수증으로만 만든다(카드 한 장 — 굽는 동안 글 모델을 다시 올리지 않는다 · 11-26 대표 결정).
- 주인 판 목록은 메모리에만 있다 — 굽는 중에 손자리를 다시 켜면 그 판의 결과는 안 붙는다(3D 와 같음 · 상태 도구로는 받는다).
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import PurePath, PureWindowsPath
from typing import Any

#: (주인 판, 팩 판, 끝난 상태 · 영수증)
FinishedCallback = Callable[[str, str, dict[str, Any]], Any]


class ResultAttach:
    def __init__(self, done_states: frozenset[str] = frozenset({"done", "failed"})) -> None:
        self.on_finished: FinishedCallback | None = None
        self._done_states = done_states
        self._owners: dict[str, str] = {}
        self._sent: set[str] = set()
        self._lock = threading.Lock()

    def own(self, job_id: str, owner: str) -> None:
        if job_id and owner:
            with self._lock:
                self._owners[job_id] = owner

    def owner(self, job_id: str) -> str:
        return self._owners.get(job_id, "")

    def attaches(self, job_id: str) -> bool:
        """이 판의 결과가 끝나면 그 대화에 저절로 붙는가 — 주인 판이 있고 붙이는 문이 꽂혀 있을 때만 참."""
        return bool(self.on_finished is not None and self._owners.get(job_id))

    def maybe_finished(self, job_id: str, found: dict[str, Any] | None) -> bool:
        """끝난 판이면 주인에게 한 번 넘긴다. 넘겼으면 True."""
        if not found or str(found.get("state") or "") not in self._done_states:
            return False
        callback = self.on_finished
        with self._lock:
            owner = self._owners.get(job_id)
            if not owner or callback is None or job_id in self._sent:
                return False
            self._sent.add(job_id)
        try:
            callback(owner, job_id, found)
        except Exception:  # noqa: BLE001, S110 — 붙이기가 실패해도 팩 판 · 무대 알림은 그대로 간다
            pass
        return True


#: 맡긴 도구의 답에 싣는 말 — 판이 기다리지 않게(agent `_pack_handoff` 가 첫 「굽는 중」 확인 뒤 판을 접는다).
ATTACH_INSTRUCTION = ("뒤에서 돈다. 끝나면 결과(파일 · 영수증)가 이 대화에 저절로 붙는다 — 기다리거나 상태를 거듭 묻지 말고, "
                      "맡겼다는 것만 답해라. 걸릴 시간을 짐작해 쓰지 마라.")


#: 팩이 파일을 **만들어 돌려주는** 도구 — 걸음 장부(`agent._step_evidence`) · 계획 대조(`plan._ARTIFACT_TOOLS`) · 「만든 것」 서랍이 같이 쓴다.
#
# ★ 11-27 PC 운영 판 bd51df44 · 5b2a36e2: gen_image 로 PNG 2장을 실제로 만들었는데 대조표가 「❌ 실제 산출물 파일 만들기 — 열 수 있는
#   산출물 없음 · partial」이었다. 산출물은 파일 쓰기 도구가 선언한 경로만 셌고, 그림 경로(`image`)는 그 표 밖이었다. 그래서 「파일 만들
#   차례」가 걸려 자기가 만든 그림 보기(local_view_image)가 `not_this_stage` 로 막히고, 모델은 PNG 를 문서 도구로 쓰려다
#   `format_not_writable:png` 를 다섯 번 되풀이했다. 뒤에서 도는 팩(3D · 영상 · 노래)은 상태 도구가 「끝남」을 돌려줄 때 영수증의 파일이 산출물이다.
_DIRECT_FILES = {
    "gen_image": ("image",), "gen_3d_prep": ("image", "grid", "zoom"), "gen_3d_views": ("file", "files"),
    "gen_3d_print": ("files",), "gen_3d_finish": ("files",), "gen_3d_export": ("files",),
    "gen_3d_render": ("files",), "gen_3d_part": ("files",), "gen_3d_fit_test": ("files",),
    "gen_3d_split": ("files",), "mv_assemble": ("path",), "anim_pose_sheet": ("sheet",),
    "anim_blender_block": ("saved",), "anim_blender_fix": ("saved",),
}
PACK_MADE_TOOLS = frozenset(_DIRECT_FILES) | {"gen_3d_status", "gen_video_status", "gen_song_status", "mv_frames_status"}

#: 뒤에서 오래 도는 팩 일 — (맡기는 도구 → 상태 도구). 맡긴 결과가 끝나면 그 대화에 저절로 붙는 것만 넣는다(`result_attaches`).
#  agent `_pack_handoff`(판을 접는 문)와 plan `check`(산출물 대조)가 **같은 표**를 본다 — 둘이 갈라서면 판은 접었는데 대조표는 「파일 없음」이 된다.
PACK_HANDOFF_TOOLS = {
    "gen_3d": "gen_3d_status",
    # 11-27: 영상 · 노래 팩도 같은 결(`ResultAttach`) — 시안 · 본판 · 곡 · 구간 다시.
    "gen_video_batch": "gen_video_status", "gen_video_finish": "gen_video_status",
    "gen_song_batch": "gen_song_status", "gen_song_repaint": "gen_song_status",
}

#: 맡긴 일이 끝나면 돌려줄 파일 형식(계획의 「만들 형식」이 이 안에 있을 때만 맡김이 그 요구의 이행 중으로 선다 — 3D 를 맡겼다고 .docx 요구가 채워지지 않는다).
_HANDOFF_SUFFIXES = {
    "gen_3d": frozenset({".glb", ".stl", ".3mf", ".gcode", ".png", ".webp"}),
    "gen_video_batch": frozenset({".webm", ".png"}),
    "gen_song_batch": frozenset({".wav"}),
}
_HANDOFF_SUFFIXES["gen_video_finish"] = _HANDOFF_SUFFIXES["gen_video_batch"]
_HANDOFF_SUFFIXES["gen_song_repaint"] = _HANDOFF_SUFFIXES["gen_song_batch"]

#: 상태 도구가 이 값을 돌려주면 그 일은 끝났다(또는 끝내 못 했다) — 더는 「뒤에서 만드는 중」이 아니다.
_HANDOFF_ENDED_STATES = frozenset({"done", "failed", "cancelled", "canceled", "error"})


def pending_handoffs(steps: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """이 판이 맡겨 **지금 뒤에서 도는 중**인 팩 일 — `(맡긴 도구, 팩 판 id)`.

    11-28: 3D 를 맡기고 판을 접었는데(`agent._pack_handoff`) 대조표가 「❌ 실제 산출물 파일 만들기 · partial」이었다. 파일은 끝난 뒤 그 대화에
    코드가 붙인다(`ResultAttach`) — 그 순간 없는 것이 당연하다. 세는 조건은 셋(모두 걸음 기록의 도구 값이다 — 모델 말이 아니다):
    맡긴 걸음이 성공이고 · 도구가 `result_attaches`(저절로 붙는다)와 판 id 를 줬고 · 그 판의 상태 걸음이 끝남(done · failed …)을 돌려주지 않았다.
    맡김 자체가 실패한 판 · 끝내 실패한 판은 안 센다(그것은 진짜 실패다). 끝나 파일이 나온 판은 `made_files` 가 센다.
    """
    # 같은 id도 어느 팩의 상태를 조회했는지 구분한다.
    handed: dict[tuple[str, str], str] = {}
    for step in steps:
        evidence = step.get("evidence")
        evidence = evidence if isinstance(evidence, dict) else {}
        tool = str(step.get("tool") or "")
        job = str(evidence.get("job_id") or "")
        ok = step.get("ok") and evidence.get("ok") is not False
        if tool in PACK_HANDOFF_TOOLS and ok and evidence.get("result_attaches") and job:
            handed[PACK_HANDOFF_TOOLS[tool], job] = tool
        elif tool in PACK_HANDOFF_TOOLS.values():
            if ok and str(evidence.get("state") or "").lower() in _HANDOFF_ENDED_STATES:
                handed.pop((tool, job), None)
            elif not ok:
                error = str(evidence.get("error") or step.get("error") or "")
                code, _, missing_id = error.partition(":")
                if code.strip() in {"job_not_found", "not_found"}:
                    # 노래 상태는 오류 코드만 돌려준다. 조회한 id는 그 걸음의 호출 기록에 있다.
                    args = step.get("arguments") or {}
                    job = job or missing_id.strip() or str(args.get("job_id") or "")
                    handed.pop((tool, job), None)
    return [(tool, job) for (_, job), tool in handed.items()]


def pending_handoff_for(steps: list[dict[str, Any]], extensions: tuple[str, ...] = ()) -> tuple[str, str] | None:
    """`pending_handoffs` 중 **요구한 형식**(`extensions`)을 돌려줄 첫 일. 형식을 안 정했으면(빈 값) 아무 맡김이나."""
    wanted = {str(suffix).lower() for suffix in extensions or ()}
    for tool, job in pending_handoffs(steps):
        if not wanted or wanted & _HANDOFF_SUFFIXES.get(tool, frozenset()):
            return tool, job
    return None


#: 영수증 `files` 가운데 산출물이 아닌 칸(실행 기록).
_NOT_MADE_KEYS = frozenset({"log", "logs"})


def made_files(tool: str, result: Any) -> list[str]:
    """팩 도구의 결과에서 **실제로 만든 파일** 경로 — 도구가 돌려준 값만(디렉터리를 훑지 않는다). 없으면 빈 목록.

    - gen_image: 바로 그린 그림(`image`).
    - 상태 도구: 판이 `done` 일 때만 영수증 `files` 의 값(3D glb · 보기 그림 · 영상 클립 · 고르기 판)과 노래 `songs[].file`.
      영상 고르기 판처럼 이름만 적힌 값은 상태 답의 `folder` 기준으로 푼다.
    """
    if tool not in PACK_MADE_TOOLS or not isinstance(result, dict) or result.get("ok") is False:
        return []
    raw: list[Any] = []
    if result.get("cached") or result.get("skipped"):
        return []
    if tool in _DIRECT_FILES:
        for key in _DIRECT_FILES[tool]:
            value = result.get(key)
            if isinstance(value, dict):
                for label, paths in value.items():
                    if label not in _NOT_MADE_KEYS:
                        raw.extend(paths if isinstance(paths, (list, tuple)) else [paths])
            else:
                raw.extend(value if isinstance(value, (list, tuple)) else [value])
    elif tool == "mv_frames_status" and result.get("state") == "done":
        for shot in result.get("shots") or []:
            raw.extend(row.get("image") for row in shot.get("results", []) if row.get("ok"))
        raw.append(((result.get("cast") or {}).get("group") or {}).get("image"))
    elif str(result.get("state") or "") == "done":
        receipt = result.get("receipt")
        files = receipt.get("files") if isinstance(receipt, dict) else None
        if isinstance(files, dict):
            for key, value in files.items():
                if str(key).lower() in _NOT_MADE_KEYS:
                    continue
                raw.extend(value if isinstance(value, (list, tuple)) else [value])
        for song in result.get("songs") or []:
            if isinstance(song, dict) and str(song.get("state") or "done") == "done":
                raw.append(song.get("file"))
    folder = str(result.get("folder") or "").strip()
    out: list[str] = []
    for value in raw:
        if not isinstance(value, str) or not value.strip():
            continue
        text = value.strip()
        # 맥 경로(/Users/…)는 윈도우에서 PurePath 로는 절대가 아니다 — 빗금으로 시작하면 절대로 본다.
        if folder and not text.startswith(("/", "\\")) and not PureWindowsPath(text).is_absolute():
            text = str(PurePath(folder) / text)
        if text not in out:
            out.append(text)
    return out

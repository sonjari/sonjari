"""요청한 제작 도구군. 라우터와 모델의 도구 목록이 같은 판정을 사용한다."""
from __future__ import annotations

import re
from collections.abc import Collection

from .genimage import IMAGE_REQUEST
from .plan import unity_work_asked

PACK_OFF = "Settings > Packs: turn on"
PREFIXES = {
    "gen3d": ("gen_3d",), "genvideo": ("gen_video_", "mv_"), "gensong": ("gen_song_",),
    "animator": ("anim_",), "game": ("unity_",), "video": ("video_read",),
}
_SUBJECTS = {
    "gen3d": r"3\s*d|입체\s*모델|피규어|3D\s*프린트|GLB|STL",
    "genvideo": r"뮤직\s*비디오|뮤비|동영상|영상|쇼츠|비디오|music video|video|clip",
    "gensong": r"노래|음악|곡|song|music track|soundtrack",
    "animator": r"애니메이션|애니메이터|포즈\s*시트|바이페드|모션|블로킹|animation|pose sheet|biped|motion",
    "game": r"유니티|\bunity\b|게임|\bgame\b|프리팹",
}
_ACTION_RE = re.compile(r"만들|만드|생성|제작|편집|수정|변환|뽑아|구워|굽기|조립|합성|렌더|내보내|입혀|찍어|점검|확인해|찾아|작곡|다시\s*그려"
           r"|모델링|블로킹|배치해|추가해|실행해|\b(?:create|make|generate|edit|render|animate|compose|assemble|export|inspect|check|apply)\b", re.I)
_SUBJECT_RE = {key: re.compile(subject, re.I) for key, subject in _SUBJECTS.items()}
_REFERENCE = re.compile(r"^(?:에서|(?:을|를)?\s*(?:참조|참고|기반|바탕)|(?:으?로)\s+(?!(?:만들|생성|변환|편집)))")
_FILE = re.compile(r'(?:[A-Za-z]:[\\/]|~/|/)[^\n"<>|]*?\.[a-z0-9]{1,8}(?![a-z0-9])', re.I)
_TOOL = re.compile(r"(?<![\w.])(?:gen_image|gen_3d\w*|gen_video_\w+|gen_song_\w+|mv_\w+|anim_\w+|unity_\w+|video_read)\b", re.I)
_NEGATIVE = re.compile(r"(?:하지\s*말\s*것|금지\s*사항)\s*[:：][^\n]*|[^.,;()\n]*(?:쓰지\s*않|만들지\s*마|하지\s*마|말고|제외하고)")
_DISCUSSION = re.compile(r"(?:하는|만드는|편집하는)\s*(?:방법|법)|편집\s*(?:프로그램|도구)\s*추천|이란|이 뭐야|\bhow (?:do I|to)\b", re.I)
_FILE_EDIT = re.compile(r"^(?:[`'\"])?(?:을|를)?\s*(?:편집해|수정해|고쳐)")
_FILE_TYPES = {"genimage": {"png", "jpg", "jpeg", "webp", "bmp"}, "genvideo": {"mp4", "webm", "mov"},
               "gensong": {"wav", "mp3"}, "gen3d": {"glb", "stl", "obj", "3mf"}, "animator": {"bip", "blend"}}
_READ_VIDEO = re.compile(r"(?:영상|동영상|비디오|video).{0,24}(?:읽어|분석해|요약해|살펴봐)|\b(?:read|analyze|summarize) (?:this |the )?video", re.I)


def requested_families(prompt: str) -> frozenset[str]:
    request = _NEGATIVE.sub(" ", prompt or "")
    text = _FILE.sub(" ", request)
    families = {"genimage"} if IMAGE_REQUEST.search(text) and not _DISCUSSION.search(text) else set()
    if not _DISCUSSION.search(request):
        for path in _FILE.finditer(request):
            if _FILE_EDIT.match(request[path.end():]) or re.search(r"\bedit\s+[`'\"]?$", request[:path.start()], re.I):
                extension = path[0].rsplit(".", 1)[-1].lower()
                families.update(key for key, exts in _FILE_TYPES.items() if extension in exts)
    for match in _TOOL.finditer(text):
        name = match[0].lower()
        if name == "gen_image":
            families.add("genimage")
        families.update(key for key, prefixes in PREFIXES.items() if name.startswith(prefixes))
    if unity_work_asked(text):
        families.add("game")
    if _READ_VIDEO.search(text):
        families.add("video")
    if re.search(r"(?:사진|그림|이미지|이거|이것)(?:을|를)?\s*(?:입체|3\s*d)\s*로(?:\s*[.!?]|\s*$)", text, re.I):
        families.add("gen3d")
    for clause in re.split(r"[.!?;\n]", text):
        if not _ACTION_RE.search(clause) or _DISCUSSION.search(clause):
            continue
        for family, subject in _SUBJECT_RE.items():
            for hit in subject.finditer(clause):
                tail = clause[hit.end():]
                if re.search(r"\b(?:from|using|based on|reference)\s+(?:(?:a|an|the|this|that|my|reference)\s+)*$", clause[:hit.start()], re.I):
                    continue
                if _REFERENCE.match(tail) or re.match(r"\s*(?:틀|용\s*장난감|모델로\s*그려)", tail):
                    continue
                if _ACTION_RE.search(tail[:48]) or _ACTION_RE.search(clause[max(0, hit.start()-48):hit.start()]):
                    families.add(family)
                    break
    return frozenset(families)


_DENIES_PACK = re.compile(
    r"(?:팩|기능|도구)(?:이|가|은|는)?\s*(?:(?:현재|아직|이 PC에|설치된 목록에)\s*)*(?:설치되어 있지|설치되지|미설치|등록되어 있지|"
    r"없습니다|없어서|없어 |꺼져|비활성)|\b(?:pack|tool|feature)\s+(?:is\s+|isn't\s+)?(?:not\s+)?(?:unavailable|disabled|not installed|not enabled|not available)"
    r"|\b(?:pack|tool|feature)\s+isn't\s+(?:installed|enabled|available)\b"
    r"|(?:cannot|can't|could not) (?:draw|generate|create).{0,50}(?:pack|tool)", re.I,
)


def correct_pack_denial(answer: str, families: frozenset[str], available: Collection[str]) -> str:
    if not families or not _DENIES_PACK.search(answer):
        return answer
    tools = sorted(name for name in available if
                   ("genimage" in families and name == "gen_image") or
                   any(name.startswith(PREFIXES[key]) for key in families if key in PREFIXES))
    if not tools:
        if families == {"genimage"}:
            return "그림 생성은 기본 도구 gen_image가 담당합니다. 이 작업에서는 그림 도구를 실행할 수 없었습니다."
        return "요청한 팩은 켜져 있습니다. 이 작업에서 사용할 도구를 확인하지 못했습니다."
    return f"이 작업에서 쓸 수 있는 도구는 {', '.join(tools)}입니다. 요청한 작업의 완료를 확인하지 못했습니다."

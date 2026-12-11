"""판이 바뀌어도 표본이 살아남게 — 축별 지문.

## 무엇이 문제였나

`build_id` 는 패키지의 **모든** `.py` 를 해시한다. 그래서 화면 코드 한 줄만 고쳐도
조사(L2) 표본이 통째로 리셋된다.

실측(2026-08-21): 3일치 잡 128건이 **판 29종**에 흩어져 있었다. 판 하나당 평균 4건.
「지금 판만」 칸이 늘 "표본 부족"이라 **좋아졌는지를 영영 못 재는** 상태였다.

그런데 조사 성능은 `browser.py`·`agent.py` 가 안 바뀐 동안 유효하다. 축이 의존하는
파일만 해시하면 표본이 훨씬 오래 산다.

## ★ 이 파일이 지키는 것

목록이 낡으면 **조용히 틀린다.** 새 파일이 생겼는데 어느 축에도 안 넣으면, 그
파일을 고쳐도 축 지문이 안 바뀌어 **고치기 전과 후가 한 표에 섞인다.**
그게 이 눈금이 처음부터 없애려던 바로 그 병이다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from alture_jarvis.config import axis_build_ids, axis_files, build_id

_PACKAGE = Path(__file__).resolve().parents[1] / "src" / "alture_jarvis"

# 어느 축에도 안 들어가는 것이 **정상인** 파일. 도구나 판단을 담지 않는다.
# 여기 넣을 때는 왜 안 넣는지 한 줄 적는다 — 그래야 다음 사람이 판단할 수 있다.
_NOT_AN_AXIS = {
    "__init__.py",
    "__main__.py",
    "extension_check.py",     # 설치 전 폴더의 정적 미리보기와 잠금 지문만 만든다.
    "extension_license.py",   # 확장 미리보기에서 라이선스 선언과 증빙을 대조한다.
    "extension_manifest.py",  # 미리보기용 선언 문서의 형식과 잠긴 상대 경로를 검증한다.
    "extension_metadata.py",  # 미리보기 스냅샷에서 의존성의 라이선스 선언을 읽는다.
    "extension_streams.py",   # 미리보기 대상 파일과 폴더의 윈도우 추가 스트림을 검사한다.
    "extension_jail.py",      # 확장을 AppContainer+Job 상자에서만 띄우고 이 PC 탐침으로 막힘을 잰다(12-03).
    "extension_run_api.py",   # 가두개 측정 · 가둔 시험 · 사람 클릭 허용 문(12-03).
    "extension_tool.py",      # 허용된 확장 부르기 — 증명 ∧ 허용 ∧ 같은 지문일 때만(12-03).
    "extension_model_check.py",  # 그 PC 모델로 N번 — 확장 실제 호출 ∧ 기대 글자 수만 센다(12-03).
    "hermes_connect.py",      # 외부 호스트의 연결 설정을 미리 보고 적용하거나 복구한다.
    "hermes_model.py",        # 외부 호스트가 사용할 로컬 모델의 설정값을 읽고 바꾼다.
    "stage_timing.py",        # 판과 도구의 단계별 경과 시간을 기록한다.
    "ollama_storage.py",      # 설정 화면의 받아 둔 모델 지우기 — 사람이 누를 때만 · 판의 도구가 아니다(12-07).
    "openrouter_login.py",    # 설정 화면의 오픈라우터 로그인으로 키 받기 — 사람이 누를 때만 · 판의 도구가 아니다(12-07).
    "file_browser.py",        # 손자리의 컴퓨터 「폴더」 갈래의 목록 · 미리보기 — 사람 화면 전용 · 판의 도구가 아니다(12-07).
    "run_api.py",           # 답 속 명령 「▶ 지금 실행」 · 설정 열기 칩 — 사람이 누를 때만 · 판의 도구가 아니다(12-07).
    "config.py",          # 지문을 만드는 쪽. 자기를 세면 순환이다
    # 화면 언어(2026-10-02) — 백엔드 글을 **나가는 순간** 영어로 바꾼다. 판이 하는 일·모델이 받는 말은 그대로다.
    # 영어 화면에서 프롬프트의 「생각 언어」 한 줄을 바꾸는 것은 agent.py(`_voice_and_manner`)에 있어 그쪽 지문이 잡는다.
    "ui_i18n.py",
    # 위성을 새 판으로 갈아치우는 쪽. 조사/쓰기/위임 **어느 것도 아니다** —
    # 자비스가 바깥에 대고 하는 일이 아니라 자기 설치본을 관리하는 일이다.
    # (자기 성적에 영향을 줄 수는 있다. 새 판을 깔면 다음 표본이 그 판 것이 되니까.
    #  그건 `build_id` 가 이미 담는다.)
    "updater.py",
    # 맥 자동 업데이트(2026-11-16 · 설계_맥업데이트) — `updater.py` 와 같은 자리: 자기 설치본을 서명 확인 뒤 갈아치운다.
    "mac_update.py",
    "update_sign.py",
    # 첫 실행 — PC 재기·모델 목록·받기/적용(전략안 §43). `updater.py` 와 같은 설치 쪽이다.
    # 판이 하는 일(조사·쓰기·위임)의 길이 아니라 **어떤 모델로 돌지**를 정한다. 그 결정의
    # 효과는 모델이 바뀐 뒤의 벤치가 잰다 — 이 파일들의 코드가 판 결과를 바꾸지는 않는다.
    "model_catalog.py",
    "ollama_qwen4.py",   # 고정된 GGUF를 Ollama 저장소에 등록하는 설치 경로다.
    "engine_http.py",   # 엔진·Ollama의 HTTP 연결과 프록시만 처리한다. 조사·쓰기·위임의 판단은 호출자가 맡는다.
    "setup_profile.py",
    "model_setup.py",
    # 허깅페이스에서 모델·양자화 고르기와 코드 일 추천(2026-10-01 밤) — 어떤 모델로 돌지 고르는 쪽, model_setup 과 같은 자리.
    "hf_catalog.py",
    # 모델이 그래픽카드 밖으로 새면 빠른 모델로 넘기기(2026-10-30 · 대표 결정) — **어떤 모델로 돌지**를 판 시작에 바꾼다.
    # 조사/쓰기/위임의 길은 그대로다. 그 효과는 바뀐 모델의 벤치가 잰다(model_setup 과 같은 자리).
    "model_fallback.py",
    # 그래픽카드를 같이 쓰는 무거운 프로그램(3ds Max · 유니티 …) 알아보기(2026-10-30 · 대표) — 위와 같은 자리:
    # 켜져 있으면 판 시작에 빠른 모델로 넘기는 근거, 깔려 있으면 마법사에서 같이 받아 두기를 권하는 근거다.
    "heavy_apps.py",
    # 램 부스트(2026-11-11 · 대표) — 같은 자리: 모델이 **어디에(카드/램) 올라가는지**를 바꾼다. 조사/쓰기/위임 길은 그대로.
    "ram_boost.py",
    # 무거운 팩 일 전 램 비우기(2026-11-17 · 대표) — 같은 자리: 3D · 영상 굽기 동안 언어 모델을 **램에서 잠시 내린다**. 조사/쓰기/위임 길은 그대로.
    "pack_ram.py",
    "gpu_mode.py",
    # 첫 실행 P4 — 다른 도구의 지침 가져오기와 그 비밀 걷어 내기. 설치 쪽이다: 넣고·보이고·
    # 지우기까지만 하고 **아직 어떤 프롬프트에도 안 실린다**(전용 표, 회상·learned_block 밖).
    # 가져온 지침을 대답에 쓰기 시작하는 날 이 판단을 다시 한다 — 그때는 판 결과를 바꾼다.
    "instruction_import.py",
    "secret_scrub.py",
    # ★ 2026-10-18 위 「다시 판단」을 했다: 가져온 지침은 여전히 통째로는 안 실린다. 사람이 고른 줄만 「나에 대한 지침」
    #   파일(`profile.py` 가 읽는 그 파일)에 **사용자 글로** 더해진다 — 사람이 메모장으로 써 넣은 것과 같은 자리다.
    #   about_me.py 는 그 파일을 고치는 화면 쪽 문(카드 답 → 줄, 원문 저장, 골라 올리기)이라 판의 걸음을 바꾸지 않는다.
    #   판 결과를 바꾸는 것은 파일 **내용**(데이터)이고, 그 자리는 이미 면제된 `profile.py` 와 같다.
    "about_me.py",
    # 목소리 서버를 켜는 쪽(2026-09-18). 조사·쓰기·위임 어느 것도 아니다 — 말을 만드는 것은 그 서버고,
    # 이 파일은 그 서버가 떠 있게만 한다. 판의 답을 바꾸지 않는다(음성이 없어도 화면 답은 그대로 나간다).
    "tts_server.py",
    # P5 — 다른 도구의 MCP 설정에 자비스를 잇는 설치 쪽. 판이 하는 일을 바꾸지 않는다.
    "mcp_connect.py",
    # 「쓰는 법」 쇼를 봤는지(2026-10-27) — 화면이 소개를 한 번 띄울지만 적는 기록(`usage_show_seen.json`).
    # 판의 걸음 · 모델이 받는 말 · 답에 아무것도 안 닿는다(`whats_new.py` 와 달리 대화로 답하는 글도 없다).
    "usage_show.py",
    # H1 (2026-09-16) — 바깥 Claude 가 잡을 넣고 결과를 요약해 받는 문, 그리고 그 사용법 스킬 파일을 만드는 쪽.
    # 잡 안의 걸음(조사·쓰기)은 지금과 같은 에이전트가 돈다 — 이 파일들은 판 결과를 바꾸지 않고 **읽어서 요약**만 한다.
    "delegation.py",
    "guide_skill.py",
    # 기능 카드(2026-11-12) — 부모 에이전트가 손자리 기능을 찾는 문서를 **읽어서** 돌려주고, 가이드 옆에 복사만 한다.
    #   판 안의 걸음 · 답 · 판정을 바꾸지 않는다 — guide_skill.py 와 같은 자리.
    "capability_cards.py",
    # 그림자 기록(2026-10-09) — 판이 끝난 뒤 사람 요청의 일곱 칸을 낱말 규칙과 모델로 나란히 **읽어서** 적는 것.
    # 판 결과를 바꾸지 않는다(기록만 붙인다) — delegation.py 와 같은 면제 목록에 이유를 함께 적어 둔다.
    "intent_shadow.py",
    # 영수증(2026-10-21) — 끝난 판의 기록을 **읽어서** 한 주 숫자로 모으고, 화면이 그린 PNG 를 결과물 폴더에 둔다.
    # 판 안의 걸음 · 답 · 판정을 바꾸지 않는다 — delegation.py 와 같은 자리.
    "receipt.py",
    # 원격 입구(2026-10-21) — 같은 MCP 다리를 HTTP 로 여는 문 · 열쇠 · 서기 카드 전달. 판 안의 걸음과 판정은 바꾸지 않는다
    # (원격 판의 코드 일 거절은 판에 들어가기 전, 문에서 끝난다).
    "remote_gateway.py",
    # 첫 글자 전 기다림 표시(2026-10-21) — 모델 부르기가 길 때 마지막 걸음 줄의 글만 잠깐 바꿨다 되돌린다.
    # 모델에게 가는 말 · 걸음 · 답 · 판정을 바꾸지 않는다 — 화면에 보이는 진행 한 줄뿐.
    "first_token_wait.py",
    # 읽기 진행률(2026-11-18) — 이 기기 Ollama 서버 기록에서 진행 줄만 읽어 위 기다림 줄에 붙인다. 모델에게 가는 말 · 판정은 안 바꾼다.
    "prefill_progress.py",
    # 서기 훅(2026-10-22) — 클로드 코드가 띄우는 훅 본체와, 서기를 켜고 끌 때 그 훅을 클로드 코드 설정에 넣고 빼는 쪽.
    # 손자리 판 안의 걸음 · 답 · 판정을 바꾸지 않는다 — 서기 카드를 클로드 쪽으로 다시 넣는 문(remote_gateway.py 와 같은 자리).
    "claude_hooks.py",
    "scribe_hooks.py",
    # 맡긴 코드 일이 일할 **자리**(git 가지·작업 폴더)를 판 앞에 만들고 판 뒤에 커밋하는 쪽(2026-10-09).
    # 판 안의 걸음과 끝의 판정(확인 명령)은 agent.py · code_runtime.py 에 있다 — 이 파일은 그것을 바꾸지 않는다.
    "delegated_branch.py",
    # 끝내기 문 「시작점 대비 새로 깬 시험 0」(2026-10-28) — 시작점 시험 결과 대조만 한다. 판의 걸음 · 모델에게 가는 말은 agent.py 가 부르는 자리에 있다.
    "regression_vs_start.py",
    # DB 를 누가 열 수 있는가 — 판의 결과가 아니라 여는 문이다.
    "store_owner.py",
    # W1·W2 (2026-09-15) — 스토어 패키지·깔리는 제품 쪽. 판이 하는 일(조사·쓰기·위임)을 바꾸지 않는다:
    # 패키지 경로 풀기, 기억 복제 폴더, 첫 실행 표시, Ollama 받기·켜기.
    "msix.py",
    # 만든 파일을 띄우는 자리 하나(2026-10-05). 판이 끝난 **뒤** 무엇으로 열지만 정한다 — 조사·쓰기·위임의 걸음을 안 바꾼다.
    "file_open.py",
    # 받은 프로그램의 서명을 확인하고 들이는 자리 하나(2026-11-08). 도구 실행부라 판의 걸음 · 판정을 안 바꾼다.
    "app_install.py",
    # 깃허브 연결 1단계(2026-11-12) — 설정 화면의 gh 받기 · 로그인. 판의 걸음을 안 바꾼다.
    #   2단계(저장소 받기 · PR 도구)가 붙으면 위임 축으로 옮긴다.
    "github_link.py",
    "strata_runtime.py",  # 11-13 Strata 를 켜 두는 바탕 장치(모델을 고르는 축이 아니다)
    "backup.py",
    "setup_state.py",
    "ollama_install.py",
    "pack_hints.py",    # 2026-11-16 이 PC 에 맞는 팩 판정(화면 · 클로드에 권하기만 · 켜지 않음 · 판의 걸음을 안 바꾼다)
    "pack_models.py",   # 2026-11-14 팩을 켤 때 모델 · 실행기를 받는 장치(ollama_install 과 같은 설치 쪽 · 판의 걸음을 안 바꾼다)
    "pack_places.py",   # 2026-11-16 팩 모델이 설정한 자리에 이미 있나(받기 쪽 판정 · 판의 걸음을 안 바꾼다)
    # HTTPS 검사를 윈도우에 맡기는 기동 한 줄(2026-09-24). 판단·걸음을 안 바꾸고, 초기화한 PC 에서
    # 인증서로 죽던 받기(Ollama 등)를 살린다 — ollama_install 과 같은 설치 쪽.
    "os_trust.py",
    # 가장 새 C++ 런타임을 먼저 올리는 기동 한 줄(2026-09-24). winrt 의 옛 msvcp140 때문에 음성에서 백엔드가 죽었다.
    "msvc_runtime.py",
    "pairing.py",         # 2026-11-03 짝짓기(6자리 코드 · 기기 토큰 · 모델 빌려 주기). model_place 와 같은 설치 쪽
    "pair_door.py",       # 2026-11-04 짝짓기 전용 문(8092) — 집 PC 가 바깥에 내놓는 유일한 문
    "host_guard.py",      # 2026-11-13 주소 이름(Host) 거름 — DNS 리바인딩 막기(api 문지기 · 축 아님)
    "tailnet.py",         # 2026-11-04 밖에서도 쓰기 — 테일스케일 CLI 를 부르는 유일한 곳(체크 목록 · 짝짓기 문 serve)
    "model_place.py",     # 2026-11-03 모델 자리 이 맥 / 집 PC(설계_짝짓기_모델자리). model_setup 과 같은 설치 쪽
    "macos.py",           # 2026-11-03 맥판 OS 층(프로세스 목록 · 열기 · 알림 · 창 숨김). msvc_runtime 과 같은 기동 · OS 쪽
    # 기동 때 이 프로세스가 볼 GPU 를 정하는 한 줄(2026-09-28). 판단·걸음을 안 바꾸고, 기동 경로에 따라 음성·비전이
    # 모델 전용 카드로 새던 것을 막는다 — os_trust·msvc_runtime 과 같은 기동 쪽.
    "gpu_policy.py",
    # 스토어 설치에 새 버전이 있다고 **알리기만** 하는 쪽(2026-09-18). 갱신은 윈도우가 한다.
    "store_update.py",
    # 「문제 보내기」(2026-09-29) — 보여 주고 동의받은 진단을 서버로 보내는 쪽. 판이 하는 일(조사·쓰기·위임)을 안 바꾼다.
    "problem_report.py",
    # 상표 정리(2026-09-15) — 제품 이름 상수뿐. 이름을 알아듣는 규칙은 그것을 쓰는 runtime·task_contract 쪽 지문에 잡힌다.
    "brand.py",
    # 누가 API 에 닿을 수 있나. 조사/쓰기/위임이 아니라 **문지기**다.
    "peer_guard.py",
    # 대화에서 사실을 뽑는 쪽. 조사/쓰기/위임이 아니라 **기억**이다.
    "fact_extract.py",
    # 컨텍스트 감시(2026-09-23) — 모델 카드에 붙은 프로그램 목록을 **보기만** 한다(nvidia-smi). 모델을 건드리지 않고
    # 판이 하는 일(조사·쓰기·위임)을 바꾸지 않는다. 상한 재기(`model_setup.py`)와 같은 설치 쪽이다.
    "context_watch.py",
    # 모델 올리기 막대(2026-10-01) — 카드 메모리를 **보기만** 해서 화면에 진행률을 준다. 모델을 올리지도 내리지도 않고
    # 판이 하는 일을 안 바꾼다(context_watch.py 와 같은 자리).
    "load_progress.py",
    # 그래픽카드가 모자란 때 알아보기(2026-10-27) — `nvidia-smi` 로 카드 남은 메모리를 **보기만** 하고, 평소 앞부분 읽기 속도를 기록에서 센다.
    # 진행 줄에 한 줄 알릴 뿐 모델에게 가는 말 · 걸음 · 답 · 판정을 바꾸지 않는다(context_watch.py 와 같은 자리).
    "gpu_pressure.py",
    "jobs.py",            # 저장소. 실적을 담을 뿐 만들지 않는다
    "sqlite_schema.py",   # DB 에 칸을 더하는 문. 판의 성패를 만들지 않는다
    "events.py",          # 이벤트 버스
    # 중간 소식(2026-11-14) — 읽은 걸음의 결과에서 한 줄을 만들어 진행에만 싣는다. 모델에게 가는 말 · 걸음 · 답 · 판정을 안 바꾼다
    # (live_progress.py 와 같은 자리).
    "interim_news.py",
    "live_progress.py",   # 진행 이벤트의 최신 값만 들고 있다가 호스트 채팅에 「지금 하는 일」을 보여 준다. 판이 하는 일을 안 바꾼다(events.py 와 같은 자리)
    "api.py",             # HTTP 껍데기
    "models.py",
    "memory.py",          # 대화 기억
    "conversation_title.py",  # 2026-10-26 대화 목록 제목 짓기(판이 끝난 뒤 · 쉴 때). 판이 하는 일을 바꾸지 않는다
    "state_machine.py",
    "transcript.py",
    "presentation.py",    # 표현 방식(음성/화면)
    # 사고 원문을 화면용으로 한국어로 옮기는 쪽. 조사/쓰기/위임이 **아니다** —
    # 모델의 일을 바꾸지 않고 보여 주는 말만 바꾼다. 실패해도 원문이 그대로 남고
    # 판의 결과는 한 글자도 달라지지 않는다. `presentation.py` 와 같은 자리다.
    "thinking_ko.py",
    # 문서를 만드는 손이지 축이 아니다 — local_computer 가 부르는 순수 함수 모음.
    "documents.py",
    "tts.py",
    "voice.py",
    "mac_voice.py",       # 맥 음성(say · 애플 받아쓰기) — voice/tts 의 맥 판, 축이 아니다
    "notifications.py",
    "clock.py",
    "profile.py",
    "media.py",
    "screen_capture.py",
    "vision.py",
    "face_identity.py",
    "osmo_ble.py",
    "android_bridge.py",
    "mcp_server.py",      # 바깥으로 내보내는 문. 도구 자체는 각 모듈에 있다
    "mcp_language.py",    # 그 문이 쓰는 언어 고르기(2026-10-19) — 문의 일부다
    # 아껴 준 양 영수증(2026-10-19) — 끝난 판 기록을 **읽기 전용으로** 모아 하한을 더할 뿐이다. 판이 하는 일을 바꾸지 않는다
    # (delegation.py 의 요약과 같은 자리 — 그 함수를 그대로 불러 쓴다).
    "savings_receipt.py",
    # 이 PC 에서 재 보기(2026-10-13) — 손자리에게 과제를 **시키고 채점하는** 쪽이다. 판이 하는 일을 바꾸지 않는다.
    "measure_kit.py",
    "self_care.py",       # 자기 점검. 세 축 중 어디에도 안 속한다
    "shell_probe.py",     # 읽기 전용 셸. 조사 성공률의 분모가 아니다
    "ask_user.py",        # 사람에게 선택지로 묻는 문(2026-09-30). 조사·쓰기·위임 어느 실적도 아니다
    "skills.py",          # 답변 품질 쪽이지 조사·쓰기·위임의 길이 아니다
    "skill_domains.py",   # W4 — 스킬 후보를 분야로 좁힌다. skills.py 와 같은 자리
    "skill_hygiene.py",   # W4 — 스킬 본문의 승인 건너뛰기 문장을 걷는다. skills.py 와 같은 자리
    "settings.py",        # W3 — 설정 화면 값의 저장 층. config.py 와 같은 설치·설정 쪽
    "diagnostics.py",     # W3 — 진단 파일 만들기. 판이 하는 일을 바꾸지 않는다
    "winapi.py",  # 2026-11-03 — 윈도우 API 값 크기를 한 곳에서 정한다(백엔드 0xc0000005 사고). 판이 하는 일을 바꾸지 않는다
    "process_census.py",  # 2026-10-14 — 프로세스가 쥔 것을 센다(읽기만). 판이 하는 일을 바꾸지 않는다
    "observations.py",
    "watch.py",
    "ollama.py",
}


def test_every_axis_file_exists() -> None:
    """목록에 적힌 파일이 사라지면 그 축은 조용히 다른 것을 재기 시작한다."""
    missing: list[str] = []
    for axis, names in axis_files().items():
        for name in names:
            if not (_PACKAGE / name).is_file():
                missing.append(f"{axis}/{name}")
    assert not missing, f"축 목록에 있는데 파일이 없다: {missing}"


def test_no_module_is_silently_unclassified() -> None:
    """★ 이 파일에서 가장 중요한 검사.

    새 모듈이 생겼는데 어느 축에도 안 넣고 면제 목록에도 안 적으면 여기서 걸린다.
    **판단을 안 한 채로 지나가는 것**을 막는 자리다.
    """
    in_axes = {name for names in axis_files().values() for name in names}
    on_disk = {p.name for p in _PACKAGE.glob("*.py")}

    unjudged = sorted(on_disk - in_axes - _NOT_AN_AXIS)

    assert not unjudged, (
        "어느 축에도 없고 면제 목록에도 없는 모듈이다 — 이대로면 그 파일을 고쳐도\n"
        "축 지문이 안 바뀌어 고치기 전과 후가 한 표에 섞인다:\n"
        + "\n".join(f"  {name}" for name in unjudged)
        + "\n\n조사/쓰기/위임 중 하나에 넣거나, 왜 아닌지를 _NOT_AN_AXIS 에 적을 것."
    )


def test_axis_digests_are_distinct_from_each_other() -> None:
    """축이 셋인데 지문이 같으면 쪼갠 의미가 없다."""
    axes = axis_build_ids()

    assert set(axes) == {"read", "write", "delegate"}
    assert len(set(axes.values())) == 3, f"축 지문이 겹친다: {axes}"


def test_axis_digest_is_narrower_than_the_whole_build() -> None:
    """전체 지문과 달라야 한다 — 같으면 전체를 해시한 것과 다를 바 없다."""
    whole = build_id()

    assert all(digest != whole for digest in axis_build_ids().values())


@pytest.mark.parametrize(
    ("axis", "must_have"),
    [
        ("read", "browser.py"),
        ("write", "browser.py"),
        ("delegate", "agent.py"),
        ("delegate", "plan.py"),
    ],
)
def test_the_obvious_files_are_in_the_right_axis(axis: str, must_have: str) -> None:
    """축의 핵심 파일이 빠지면 그 축은 안 바뀐 척한다."""
    assert must_have in axis_files()[axis]

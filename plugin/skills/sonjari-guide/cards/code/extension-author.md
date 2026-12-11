---
id: code/extension-author
분류: code
제목: 손자리 확장 만들기
찾는말: [손자리 확장 만들기, 확장 검사, 확장 잠금, 가두개, extension SDK, extension sandbox, sonjari-ext.json]
도구: [sonjari_guide]
맡기기: 직접
필요: [이 PC의 손자리, 로컬 문서 폴더]
확인일: 2026-12-03
---
# 손자리 확장 만들기

## 되는 것

만들기 → 잠그기 → 이 PC 가두개 재기 → 가둔 시험 → 사람의 허용 → 모델로 5번 써 보기. 가두개는 윈도우 AppContainer+Job · 맥 Seatbelt 이고, 이 PC 탐침이 내 파일 읽기 · 쓰기 · 레지스트리 · 이 PC 안 연결 · 다른 프로그램 실행을 모두 「막힘」으로 잰 때만(가두지 않은 대조군은 「뚫림」) 확장을 실행한다. 못 재면 실행 0회. 상자에 망 권한이 없어 인터넷도 막힌다.

못 막는 것: 같은 계정으로 아무 명령이나 돌리는 프로그램(허용 확인표를 직접 쓸 수 있다).

## 이렇게 맡기세요

1. `sonjari_guide(query="확장 검사 <id>/<판>")`의 `folder`(문서\Sonjari\extensions\<id>\<판>)에 만든다.
2. 저장소 `tools/alture-jarvis/examples/extensions/`를 본뜬다. 기본은 `python-text-count`, 단단함 옵션은 `wasm-text-count`(계산은 가져오기 0개 Wasm 모듈 · 표준 라이브러리 해석기). `node-text-count`는 미리보기까지만 — 가둔 시험은 `runtime: python`만 된다.
3. 지킬 것: 도구는 하나 · `checks` 둘 이상(첫 것이 5번 써 보기 과제) · `permissions`의 `write` · `network` · `exec`는 비움(차단) · 시간 10초 · 메모리 256MiB · 응답 1MiB 이하 · 의존성은 표준 라이브러리와 `mcp` 묶음만(가두개 파이썬에 실린 것). 윈도우 가두개는 `python -I`로 띄워 자기 폴더가 `sys.path`에 없다 — 파일을 나누면 `server.py`에서 직접 넣는다(Wasm 견본 참고).
4. 손으로 서버를 돌렸으면 `__pycache__`를 지운다(잠금에 없는 폴더로 막힘). `files`에 파일별 `license`를 적고 `sonjari_guide(query="확장 잠금 <id>/<판>")`의 지문 초안을 저장한다.
5. 사람에게 손자리 앱 설정 › 확장에서 「이 PC에서 재기」 → 「가둬서 시험」 → 「허용하고 넣기」 → 「이 PC 모델로 5번 써 보기」를 눌러 달라고 한다. 허용은 앱 창 클릭으로만 되고 클로드 · 스크립트 · MCP 요청으로는 안 된다(403).

저장소가 없는 PC에서는 아래 선언으로 시작한다(세 파일 모두 MIT인 글자 수 서버).

```json
{
  "schema_version": 1, "id": "local-counter", "version": "1.0.0",
  "name": "글자 수", "summary": "글자를 센다.", "license": "MIT",
  "runtime": "python", "entry": "server.py", "skill": "SKILL.md",
  "server": {"executable": "python", "argv": ["server.py"], "cwd": "."},
  "permissions": {}, "dependencies": [],
  "files": {"server.py": {"license": "MIT"}, "SKILL.md": {"license": "MIT"}, "LICENSE": {"license": "MIT"}},
  "checks": [{"arguments": {"text": "가"}, "expected": "1"}, {"arguments": {}, "expected": "expected one text string"}]
}
```

## 끝났는지 보는 법

확장 검사가 `status=preview`, 화면에 「가둔 시험 통과」 · 「허용됨」이 뜨면 끝이다. 파일이 한 바이트라도 바뀌면 시험 · 허용이 풀려 다시 한다. 허용 뒤엔 `extension_call`로 부른다(클로드 쪽은 `sonjari_guide(query="extension_call")`로 확인). 「5번 중 k번」은 그 PC · 그 모델에서 잰 값이지 보증이 아니다.

## 잰 것

12-03 윈도우: 견본 세 개 잠금 통과 · 파이썬 · Wasm 견본 가둔 시험 통과 · 열쇠 미끼를 읽어 내보내는 확장은 가두개에서 읽기 · 연결 모두 막힘. Wasm 견본 답을 node(V8)와 대 봄 · `sys.path` 줄을 빼면 가둔 시험이 떨어짐. 맥은 맥미니 탐침 증명. 스토어판 실측 · 5번 써 보기 실물은 아직.

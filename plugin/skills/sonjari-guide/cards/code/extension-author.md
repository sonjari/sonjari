---
id: code/extension-author
분류: code
제목: 손자리 확장 만들기
찾는말: [손자리 확장 만들기, 확장 검사, 확장 잠금, extension SDK, extension preview, sonjari-ext.json]
도구: [sonjari_guide]
맡기기: 직접
필요: [이 PC의 손자리, 로컬 문서 폴더]
확인일: 2026-12-01
---
# 손자리 확장 만들기

## 되는 것

이 OS는 지금 정적 미리보기까지만 지원한다. 허용은 사람만 결정하며, 격리 증명 전에는 허용할 수 없다.

## 이렇게 맡기세요

1. `sonjari_guide(query="확장 검사 local-counter/1.0.0")`의 `folder`가 이 PC의 `documents_dir/extensions/<id>/<판>`이다. 만들려는 소문자 ID와 SemVer로 바꿔 조회한다.
2. 저장소 `tools/alture-jarvis/examples/extensions/`의 `python-text-count/1.0.0` 또는 `node-text-count/1.0.0`을 본뜬다. 새 폴더에 `sonjari-ext.json`, MCP 서버(`server.py` 또는 `server.mjs`), `SKILL.md`, 라이선스 고지를 쓴다. 선언의 ID·판은 폴더와 맞추고 서버 엔트리, 의존성, 정상·오류 입력과 기대값을 적는다.
3. `permissions`는 요청이다. `read`는 잠긴 파일의 상대경로, `write`는 쓰기, `network`는 망 목적지, `exec`는 추가 실행이다. 뒤 세 배열은 비워 둔다. 부여되는 권한은 없다.
4. `files`에 manifest를 제외한 모든 파일의 상대경로와 파일별 `license`를 적는다. 동봉 GPL·AGPL은 차단, LGPL은 경고다. `sonjari_guide(query="확장 잠금 local-counter/1.0.0")`이 SHA-256을 채운 `manifest` 초안을 돌려준다. 확인한 뒤 작성자가 JSON을 저장한다.

저장소가 없는 PC에서는 아래 선언으로 시작할 수 있다. 예시는 세 파일 모두 MIT인 글자 수 서버다.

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

같은 ID·판으로 확장 검사를 다시 부른다. `errors`에 적힌 까닭을 고치고 파일을 바꿨으면 다시 잠근다. `status=preview`이면 끝이다. `author_quotes`는 작성자의 인용문이다.

## 잰 것

합성 확장에서 지문 오류를 고쳐 재검사했다. 서버 실행·import·MCP 목록 조회 0회.

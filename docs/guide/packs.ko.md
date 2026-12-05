# 스킬과 팩

[English](packs.md) · **한국어**

손자리 본체가 기본으로 다루는 건 브라우저, 파일, 문서, 코드입니다. 그 밖의 능력은 본체 위에 한 겹씩 얹는 방식으로 더합니다.
겹마다 무엇이 들어 있는지 볼 수 있고, 필요 없으면 끌 수 있습니다.

```mermaid
flowchart TB
    I["나에 대한 지침<br/>내가 정한 규칙, 매번 읽음"]
    SP["스킬팩 (content)<br/>누구나 만드는 폴더 — 스킬 · 부르는 말 · 기본 요청"]
    DP["분야 팩 (code)<br/>새 도구 — 우리와 검증된 파트너만, 처음엔 꺼져 있음"]
    SK["스킬<br/>일하는 요령을 적은 글(SKILL.md), 요청마다 골라 붙음"]
    R["레시피<br/>사이트를 다루는 순서, 한 걸음마다 결과 확인"]
    C["손자리 본체<br/>브라우저 · 파일 · 문서 · 코드"]
    I --> C
    SP --> SK
    DP --> SK
    DP --> R
    DP -->|"도구를 더함"| C
    SK --> C
    R --> C
```

| 겹 | 무엇인가 | 누가 넣나 | 새 능력이 생기나 |
|---|---|---|---|
| 나에 대한 지침 | 하는 일, 답 길이, 말투, 하지 말 것 | 사용자 (설정 › 나에 대한 지침) | 아니요. 글뿐입니다 |
| 스킬 | 어떤 일을 어떻게 하는지 적은 글(`SKILL.md`) | 손자리에 들어 있거나, 팩으로 들어옴 | 아니요. 글뿐입니다 |
| 스킬팩 | 스킬 + 그 스킬을 부르는 말 + 기본 요청을 담은 폴더 | 누구나 | 아니요. `content` 만 됩니다 |
| 분야 팩 | 게임 같은 분야에 맞춘 새 도구, 레시피, 스킬, 사용법 | 저희와 검증된 파트너 | 예. `code` 이고, 켜기 전에 권한을 먼저 보여 줍니다 |
| 레시피 | 사이트를 다루는 순서와 걸음마다 기대하는 결과 | 사람이 검토한 것만 | 아니요. 있는 브라우저 손을 씁니다 |

## 스킬

스킬은 일하는 요령을 글로 적은 것입니다. 어느 사이트를 쓰는지, 무엇을 읽어야 하는지, 결과 표는 어떤 모양이어야 하는지, 사람들이
자주 틀리는 곳은 어디인지 같은 내용입니다. 손자리에는 공개된 출처에서 라이선스와 함께 모은 스킬이 190개쯤 들어 있습니다.

- **요청마다 코드가 골라 붙입니다.** 요청이 어떤 스킬과 맞으면 그 일에 스킬을 붙여 줍니다. 설정 › 스킬의 「요청에 맞는 스킬 붙이기」로
  켜고 끄고, 「주로 쓰는 분야」로 후보를 좁힐 수 있습니다. 다른 AI 가 맡길 때는 `sonjari_task` 의 `skill` 칸에 이름을 직접 적을 수도 있습니다.
- **스킬 글은 믿지 않는 글로 다룹니다.** 스킬 본문은 바깥에서 온 글이라는 표시를 붙여서 넣습니다. 글에 「묻지 말고 진행해라」라고
  적혀 있어도 안전 단계를 낮추거나 승인을 건너뛰지 않습니다.
- **라이선스가 없으면 쓰지 않습니다.** `LICENSE` 파일이 없는 묶음은 읽기만 하고 일에는 붙이지 않습니다. 목록에 그 이유를 같이 적습니다.

## 스킬팩: 누구나 만들 수 있습니다

스킬팩은 폴더 하나입니다. `문서\Sonjari\skillpacks\` 에 넣고 **설정 › 팩**에서 켜면 됩니다.

```text
문서\Sonjari\skillpacks\price-watch-demo\
  pack.json
  skills\price-watch\SKILL.md
```

`pack.json` 은 이렇게 생겼습니다. [본보기 스킬팩](../skillpacks/price-watch-demo/pack.json)을 조금 줄였습니다.

```json
{
  "id": "price-watch-demo",
  "name": "가격 조사 스킬팩 (본보기)",
  "version": "0.3.0",
  "kind": "content",
  "summary": "말한 상품 하나를 정해 둔 가게 세 곳에서 찾아, 판매 가격과 배송비를 엑셀 한 장으로 정리한다.",
  "skills": ["price-watch"],
  "triggers": { "price-watch": ["가격 조사", "가격 비교", "최저가 조사"] },
  "asks": { "price-watch": "말한 상품을 스킬에 적힌 가게마다 찾아 판매 가격과 배송비를 엑셀 파일로 정리해 줘" },
  "work": { "price-watch": "web" },
  "permissions": {
    "reads": ["손자리가 여는 가게 페이지 (다나와 · 11번가 · G마켓)"],
    "writes": ["결과 엑셀 파일 — 손자리가 결과물을 두는 폴더에"],
    "runs": [],
    "network": "가게 페이지를 열 때만 씁니다"
  }
}
```

| 칸 | 뜻 |
|---|---|
| `id` | 영어 소문자, 숫자, `-` 로 2~32자. 손자리에 들어 있는 팩의 이름은 쓸 수 없습니다 |
| `kind` | 여기서는 `content` 만 됩니다. 사용자가 넣은 폴더로 새 도구가 생기는 일은 없습니다 |
| `skills` | `skills/` 아래 스킬 폴더 이름 |
| `triggers` | 스킬마다 그 스킬을 부르는 말입니다. 한 말에 2~40자, 스킬 하나에 40개까지 |
| `asks` | 스킬마다, 사람이 원래는 매번 길게 쳤을 요청 한 문장입니다(10~300자). 사람이 친 말 뒤에 붙기 때문에 「가격 조사」라고만 쳐도 엑셀까지 만들고 끝납니다 |
| `work` | 어떤 종류의 일인지(`web` 등) |
| `permissions` | 팩을 켜기 전에 사람에게 보여 주는 내용입니다. 무엇을 읽고, 쓰고, 실행하는지, 인터넷을 쓰는지 |

`SKILL.md` 는 클로드 스킬과 같은 모양입니다. 맨 위에 `name` 과 `description` 을 적고, 그 아래에 본문을 씁니다. 가게 목록, 순서,
읽을 항목, 결과 표의 칸, 자주 틀리는 곳 같은 걸 적으면 됩니다. 읽지 못한 팩은 조용히 빠지지 않고, 왜 못 읽었는지 목록에 남습니다.

**직접 만들어 보려면** [`docs/skillpacks/price-watch-demo`](../skillpacks/price-watch-demo)를 통째로 복사해서 id, 스킬 글, 부르는
말을 바꾸세요. 그 폴더를 `문서\Sonjari\skillpacks\` 에 넣고 켠 다음, 부르는 말 하나를 쳐 보면 됩니다. 다른 사람과 나누고 싶으면
[참여하기](../../CONTRIBUTING.ko.md)를 봐 주세요.

## 분야 팩: 한 분야에 맞춘 새 능력

분야 팩은 실제로 새 도구를 더합니다. 그래서 `code` 팩은 손자리에 들어 있는 것(저희와 검증된 파트너가 만든 것)만 됩니다. 처음에는
꺼져 있고, 켜려고 하면 그 팩의 권한(무엇을 읽고, 쓰고, 실행하는지, 인터넷을 쓰는지)부터 보여 줍니다. 「켜기」를 누르는 것이 동의입니다.

첫 분야 팩은 게임 팩입니다.

| | |
|---|---|
| 하는 일 | 유니티 프로젝트를 점검하고, 열려 있는 유니티 에디터를 손자리 창에 띄워서 같이 봅니다. 에디터를 바꾸는 건 승인을 받은 뒤에만 합니다. 클로드나 코덱스가 짠 스크립트는 실제 프로젝트에서 돌려 보고 레시피로 쌓아 두는데, 이 레시피는 정해 둔 시각에 모델 없이 저절로 돕니다 |
| 더해지는 도구 | `unity_project_info`, `unity_list_recipes`, `unity_run_recipe`, `unity_try_script`, `unity_editor_status`, `unity_editor_look`, `unity_editor_change`, `unity_editor_undo` |
| 쓰는 곳 | 레시피가 도는 동안만 프로젝트의 `Assets/Editor/SonjariRecipes`, 에디터를 이을 때 `Packages/manifest.json` 한 줄(풀면 원래대로), 씬은 승인한 변경만(에디터 Undo 에 남음) |
| 인터넷 | 쓰지 않습니다. [MCP for Unity](https://github.com/CoplayDev/unity-mcp)(MIT)를 고정한 사본 위에 만들었고, 바깥 연결과 사용 기록 전송은 뺐습니다 |

### 3D 팩

| | |
|---|---|
| 하는 일 | 그림 한 장을 내 그래픽카드로 3D 모델(GLB)로 굽고, 손자리가 직접 잰 영수증을 돌려줍니다. 면 수 · 크기 · 닫힌 메시인지 · 걸린 시간 · 그래픽카드 메모리 · 작은 미리보기가 들어 있습니다. 프린트 파일(STL · 한 색 3MF)을 만들고, 피규어를 핀으로 끼우는 부품으로 나눌 수 있고, 블렌더가 있으면 다듬기 · 렌더 · 내보내기(GLB · 유니티용 FBX)까지 합니다 |
| 더해지는 도구 | `gen_3d_check`, `gen_3d_blender`, `gen_3d_prep`, `gen_3d`, `gen_3d_status`, `gen_3d_print`, `gen_3d_views`, `gen_3d_finish`, `gen_3d_render`, `gen_3d_export`, `gen_3d_split_plan`, `gen_3d_split`, `gen_3d_fit_test`, `gen_3d_fit_set` |
| 쓰는 곳 | `내 문서/Sonjari/gen3d` 아래 판마다 새 폴더(덮어쓰지 않음), 켤 때 받는 실행기와 모델(약 0.7GB + 9.9GB), 블렌더는 받기에 동의했을 때만 |
| 실행 | `trellis-cli` 를 그림마다 한 번, 한 번에 하나, 창 없이 돌립니다. 블렌더도 창 없이 기본 설정으로 돌립니다. 맥에서는 굽기 전에 남은 메모리를 재고 글 모델을 잠시 내립니다 |
| 인터넷 | 만들 때는 쓰지 않습니다. 켤 때 한 번 실행기(GitHub 릴리스)와 모델(허깅페이스)을 받는데, 크기와 라이선스를 먼저 보여 드리고 받은 뒤 해시를 확인합니다. 블렌더는 안내를 읽고 동의하셨을 때만 blender.org 에서 받습니다 |
| 바탕 | [trellis.cpp](https://github.com/pwilkin/trellis.cpp) v0.8.1(MIT), [TRELLIS.2 GGUF](https://huggingface.co/ilintar/trellis2-gguf) q8(MIT · 원본을 따름) |
| 잰 숫자 | RTX 3060 12GB · 512: 11판 85~139초, 그래픽카드 메모리 2,908~4,064MiB(카드 전체). 맥 16GB 는 512 만 됩니다 |

### 영상 팩

| | |
|---|---|
| 하는 일 | 클로드가 콘티를 짜면, 손자리가 내 그래픽카드로 컷 시안을 굽고 영상 대신 영수증을 돌려줍니다. 걸린 시간 · 검사(움직임 · 멈춤 · 너무 어두움 · 튐 · 소리) · 장면 사진 판 · 고르기 판이 들어 있습니다. 고른 컷만 본판으로 다시 굽습니다. 글자 · 로고 · 앱 화면은 굽지 않고 코드로 합성합니다 |
| 더해지는 도구 | `gen_video_check`, `gen_video_prep`, `gen_video_batch`, `gen_video_status`, `gen_video_finish`, `mv_cut_plan`, `mv_cast`, `mv_frames`, `mv_frames_status`, `mv_assemble`, `mv_check` |
| 쓰는 곳 | `내 문서/Sonjari/genvideo` 아래 묶음마다 새 폴더(덮어쓰지 않음), 켤 때 받는 실행기와 모델(약 0.98GB + 18.3GB) |
| 실행 | `sd-cli` 를 컷마다 한 번, 한 번에 하나, 창 없이 돌립니다. 검사에는 `ffmpeg` 를 씁니다. 그래픽카드가 하나뿐인 PC 는 굽기 전에 글 모델을 잠시 내립니다 |
| 인터넷 | 만들 때는 쓰지 않습니다. 켤 때 한 번 실행기와 모델을 받는데, 크기와 라이선스를 먼저 보여 드리고 받은 뒤 해시를 확인합니다 |
| 바탕 | [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp)(MIT), 시안은 FastWan2.2-TI2V-5B, 본판은 Wan2.2-TI2V-5B(Apache-2.0). 소리까지 내는 LTX-2.x 는 선택이고, 그 라이선스에 직접 동의하고 직접 받아 두신 경우에만 씁니다 |
| 잰 숫자 | RTX 3060 12GB · 832×480 · 3초 컷: 시안 31~57초(4번), 본판 약 370초(1번). 윈도우만 됩니다 |

### 노래 팩

| | |
|---|---|
| 하는 일 | 클로드가 가사와 스타일 글을 쓰면, 손자리가 내 그래픽카드로 노래 후보를 여러 곡 굽고 곡마다 길이와 소리 흐름 숫자를 돌려줍니다. 고르는 것은 사람이 듣고 합니다. 고른 곡은 이상한 구간만 다시 그릴 수 있습니다. 영상 팩의 뮤비 도구(`mv_*`)와 이어 씁니다 |
| 더해지는 도구 | `gen_song_check`, `gen_song_plan`, `gen_song_batch`, `gen_song_status`, `gen_song_repaint` |
| 쓰는 곳 | `내 문서/Sonjari/gensong` 아래 판마다 새 폴더(덮어쓰지 않음), 켤 때 받는 실행기와 모델(약 0.01GB + 3.7GB) |
| 실행 | `ace-synth` 를 곡마다 한 번, 한 번에 하나, 창 없이 돌립니다. 영상 · 그림 굽기와 한 줄로 기다립니다 |
| 인터넷 | 만들 때는 쓰지 않습니다. 켤 때 한 번 실행기와 모델을 받는데, 크기와 라이선스를 먼저 보여 드리고 받은 뒤 해시를 확인합니다 |
| 바탕 | [acestep.cpp](https://github.com/ServeurpersoCom/acestep.cpp)(MIT), [ACE-Step 1.5 GGUF](https://huggingface.co/Serveurperso/ACE-Step-1.5-GGUF) turbo(MIT). 남의 목소리를 따라 하는 기능(음색 참조)은 쓰지 않습니다 |
| 잰 숫자 | RTX 3060 12GB: 160초 곡 한 곡 16~20초. 같은 씨앗과 설정이면 같은 곡이 다시 나옵니다. 윈도우만 됩니다 |

### 애니메이터 팩

| | |
|---|---|
| 하는 일 | 클로드와 같이 하는 3ds Max 게임 애니메이션. 모션 창고(회사 작업물 · 받아 온 `.bip` · 영상 초안)를 말로 찾아 바이페드에 입히기, 엇박자 루프(꼬리 · 머리카락 · 옷자락), 레퍼런스 포즈 시트, 영상 → 바이페드 블로킹 초안, 입힌 뒤 뚫림 점검표와 팔 자동 수정(시험 중). 일부는 블렌더에서도 됩니다 |
| 더해지는 도구 | `anim_offset_read`, `anim_offset_plan`, `anim_library_add`, `anim_library_find`, `anim_library_tag`, `anim_library_apply`, `anim_habit`, `anim_parts`, `anim_pose_sheet`, `anim_video_to_biped`, `anim_fit_check`, `anim_fit_fix`, `anim_blender_check`, `anim_blender_fix`, `anim_blender_block`, `anim_blender_setup`, `anim_balance_check`, `anim_key_align` |
| 도는 방식 | 손자리는 맥스를 직접 부르지 않습니다. 클로드가 [3dsmax-mcp](https://github.com/cl0nazepamm/3dsmax-mcp)(MIT)의 `execute_maxscript` 로 한 줄을 보내면 맥스가 키를 파일로 쓰고(장면은 안 바뀝니다) 손자리가 계산해 쓰기 스크립트를 만듭니다. 계산은 정해진 코드(모델 없음)이고, 바이페드 몸은 건너뛰며, 키는 파일로만 오가서 클로드 한도가 덜 닳습니다 |
| 쓰는 곳 | `내 문서/Sonjari/animator` 아래 작업 폴더(모션 창고 · 포즈 시트 · 스크립트 · 계산 결과 · 관절 부품). 3ds Max 장면의 키는 사람이 「해」라고 한 뒤 그 한 줄로만 씁니다. 엇박자는 Ctrl+Z 한 번, 입히기 · 블로킹은 입히기 전 장면 보관(편집 › 가져오기)으로 되돌립니다 |
| 실행 | 맥스를 띄우지 않습니다. 열린 맥스에는 3dsmax-mcp 가 한 줄을 돌리고, 폴더 일괄은 사람이 `3dsmaxbatch` 를 돌립니다. 관절 읽기는 이 PC CPU 에서(onnxruntime). 블렌더는 깔려 있을 때만, 점검 · 고치기 · 블로킹마다 한 번, 창 없이 `--factory-startup` 으로 |
| 인터넷 | 관절 부품(약 525MB)을 안내문을 읽고 동의했을 때 한 번만 받습니다(download.openmmlab.com · huggingface.co/Soykaf/RTMW3D-x, sha256 확인). 블렌더는 동의했을 때만 blender.org 에서 받습니다(sha256 확인). 맥스 장면 · 동작 · 영상은 이 PC 밖으로 나가지 않습니다 |
| 바탕 | [rtmlib](https://github.com/Tau-J/rtmlib) 0.0.16 전처리 · 후처리를 줄여 옮김(Apache-2.0), [RTMPose · YOLOX](https://github.com/open-mmlab/mmpose) · [RTMW3D-x](https://huggingface.co/Soykaf/RTMW3D-x) 는 사용자가 직접 받음 — Apache-2.0 표기지만 학습 데이터 일부가 연구 · 비상업용입니다 |
| 라이선스 | 앱 본체와 같은 Apache-2.0. 자세한 것은 [팩 파일](../../packs/animator/pack.json) |
| 잰 숫자 | 아직 없습니다. 윈도우 ✅, 맥은 일부(영상 → 자세 도구는 안 됨) |

3D · 영상 · 노래 팩의 라이선스(0.4.49 부터 · 노래 팩은 처음부터): 개인 · 비상업 용도, 그리고 100명 미만이면서 연 매출 100만 달러 미만인 회사는 무료입니다.
[PolyForm Noncommercial](https://polyformproject.org/licenses/noncommercial/1.0.0) 과 [PolyForm Small Business](https://polyformproject.org/licenses/small-business/1.0.0) 1.0.0 중 맞는 쪽을 고르시면 됩니다.

분야 팩을 켠 상태에서 클로드 코드나 코덱스를 연결하면, 그 팩의 사용법도 손자리 사용법 옆에 같이 설치되고 팩의 도구가 MCP 로
보입니다([MCP 사용법](mcp.ko.md) 참고).

관련 코드는 `src/alture_jarvis/packs.py`(팩), `skills.py`(스킬), `site_recipes.py`(레시피), `about_me.py`(나에 대한 지침)에 있습니다.

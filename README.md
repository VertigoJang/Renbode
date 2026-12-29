# Renbode

무료·오픈소스 국제 분쟁 뉴스 앱. 지구본 위에 분쟁 보도를 표시하고, AI 브리핑을 10개 언어(영어·한국어·독일어·일본어·프랑스어·중국어·러시아어·스페인어·포르투갈어·아랍어)의 글과 음성으로 제공한다.

이름은 네덜란드어 renbode(급한 소식을 빨리 전하려고 보내는 급행 전령)에서 왔다.

- 라이선스: AGPL-3.0-only (`LICENSE`)
- 데이터 출처와 표기 의무: `DATA-ATTRIBUTION.md`
- 상태: v0.1. 2026-12-29에 GitHub 실행 서버에서 실제 데이터로 점검함(피드 10개, 군용기, AI 분류, 10개 언어 브리핑). 가정용 서버 설치와 음성 파일 생성은 아직 확인 전.

## 구조

```
pipeline/   서버에서 주기적으로 도는 Python 프로그램 (표준 라이브러리만 사용)
  renbode_pipeline/
    fetch.py        RSS/Atom 수집
    classify.py     분쟁 관련 기사 선별, 국가 찾기, 같은 사건 묶기
    ai_classify.py  새 기사만 AI에 보내 분쟁 여부·국가·긴급도·어느 사건의 보도인지 판정 (답은 검증 후 사용)
    credibility.py  뒷받침 점수 (매체 등급 + 독립 언론사 수 + 공식 출처)
    aircraft.py     군용기 위치 (adsb.lol)
    briefing.py     AI 브리핑 작성과 10개 언어 번역
    tts.py          음성 파일 생성 (설정된 언어만)
    run.py          실행 명령
  data/             feeds.json(매체 목록) conflicts.json(분쟁 목록 초안) tts.json(음성 엔진)
  deploy/           설치·점검·제거 스크립트와 systemd·웹 서버 설정
  tests/            네트워크 없이 도는 테스트
  tools/            점검용 출력 도구 (실행 결과 요약, 쓸 수 있는 모델 목록)
web/        PWA 웹앱 (Vite + React + MapLibre). pipeline이 만든 data/*.json만 읽는다.
.github/workflows/fallback-pages.yml   서버를 못 돌릴 때의 GitHub 대체 경로 (수동 실행)
.github/workflows/probe.yml            실제 데이터 점검 (수동 실행, 아무것도 게시하지 않음)
```

웹앱에는 서버 프로그램이 따로 없다. pipeline이 JSON과 음성 파일을 만들어 두면 웹앱이 화면이 켜져 있는 동안 30초마다 다시 읽는다(바뀌지 않은 파일은 내려받지 않는다).

## 갱신 주기

| 항목 | 주기 | 비고 |
|---|---|---|
| 웹앱 재확인 | 30초 | 화면이 꺼지면 멈춤 |
| 뉴스 | 3분 | 바뀐 피드만 내려받음(조건부 요청) |
| 군용기 | 1분 | adsb.lol |
| 브리핑 | 3시간 + 새 고우선 속보 때 즉시 1회 | 속보 브리핑은 30분 간격 제한, 하루 AI 브리핑 상한 12회(`RENBODE_MAX_BRIEFINGS_PER_DAY`), 주요 기사가 그대로면 건너뜀 |

작업용 파일(피드 캐시, 횟수, 브리핑 요청)은 `--state` 폴더에 두며 웹으로 제공하지 않는다.

## 로컬에서 샘플로 실행

```bash
cd pipeline
python3 -m unittest discover -s tests
python3 -m renbode_pipeline.run all --out ../web/public/data --fixtures tests/fixtures --sample
cd ../web
npm install
npm run dev
```

## 실제 데이터로 실행

```bash
cd pipeline
python3 -m renbode_pipeline.run news     --out /var/lib/renbode/data
python3 -m renbode_pipeline.run aircraft --out /var/lib/renbode/data
python3 -m renbode_pipeline.run briefing --out /var/lib/renbode/data
```

AI 브리핑은 OpenAI 호환 주소면 어느 것이든 쓴다. 환경 변수 3개를 설정한다(`pipeline/deploy/env.example`).

| 변수 | 뜻 |
|---|---|
| `RENBODE_LLM_BASE_URL` | 예: `https://generativelanguage.googleapis.com/v1beta/openai` |
| `RENBODE_LLM_API_KEY` | 발급받은 키 |
| `RENBODE_LLM_MODEL` | 모델 이름(모든 작업 공통). 자주 바뀌므로 제공사 페이지에서 현재 무료 모델명을 확인해 넣는다 |
| `RENBODE_LLM_MODEL_CLASSIFY` | (선택) 기사 판정용 모델. 가벼운 모델 권장 |
| `RENBODE_LLM_MODEL_BRIEFING` | (선택) 브리핑 작성용 모델. 문장 품질이 좋은 모델 권장 |
| `RENBODE_LLM_MODEL_TRANSLATE` | (선택) 브리핑 번역용 모델. 브리핑 1회의 10번 호출 중 9번이 번역이라, 작성용 모델의 하루 허용량이 작을 때 따로 지정한다. 비우면 브리핑용 모델을 쓴다. 작성용 모델이 실패하면 이 모델이 작성도 대신한다 |
| `RENBODE_CLASSIFY_PAUSE` | (선택) 한 번의 실행 안에서 판정 호출 사이에 쉬는 초. 분당 허용량이 작은 모델용. 기본 0 |
| `RENBODE_CLASSIFY_TIME_BUDGET` | (선택) 한 번의 실행에서 판정에 쓸 수 있는 초. 넘으면 남은 기사는 다음 실행으로 넘긴다. 기본 150 |

키가 없으면 AI 없이 주요 제목 목록만 영어로 보여주고, 기사 선별과 묶기는 단어 규칙(정확도 낮음)으로 대신한다.

AI는 이 장비에서 돌지 않는다. 장비는 글자를 AI 제공사에 보내고 답을 받기만 하므로 그래픽 카드가 필요 없다. 기사 하나는 한 번만 보내고 판정을 기억한다. AI 답이 형식에 안 맞거나 하루 상한(`RENBODE_MAX_CLASSIFY_CALLS_PER_DAY`, 기본 400)을 넘으면 해당 기사는 단어 규칙으로 처리하며, 기사마다 `classified_by`에 `ai`/`rule`이 남는다.

### 기사를 묶는 방식

- 화면의 카드 하나는 사건 하나다. 사건은 특정한 일 하나(공습 한 번, 발표 하나, 회담 하나)와 그 일을 직접 다룬 보도 전부(후속, 반응, 해설, 생중계)를 뜻한다. 같은 전쟁 안의 다른 날·다른 곳의 일은 다른 사건이다.
- 카드의 뒷받침 점수는 그 사건을 보도한 독립 언론사 수와 매체 등급으로 계산한다. 카드 안의 개별 주장 하나하나가 검증됐다는 뜻이 아니다.
- AI가 "같은 사건"이라고 답해도 그대로 믿지 않는다. 그 사건 보도들에 흔한 단어(지명, 인명)를 하나도 공유하지 않고 나라 구성도 다르면 묶지 않는다.
- 보도가 3건 이상인 사건 둘이 같은 두 나라를 다루면, 같은 사건인지 AI에 한 번 더 물어 합친다. 답은 기억해 두고 다시 묻지 않는다.
- 카드 제목은 AI가 "지금 일어난 일 자체"로 표시한 보도 중 가장 전형적인 제목을 쓴다. 생중계·사진 모음 제목은 쓰지 않고, 언론사 보도를 공식 기관 성명보다 앞에 둔다.
- AI가 아직 답하지 못한 새 기사는 15분 동안 보류했다가, 그래도 답이 없으면 단어 규칙으로 처리한다.

### 분쟁 탭의 자동 항목

- 손으로 적은 목록(`pipeline/data/conflicts.json`)에 없는 나라가 뉴스에 많이 나오면 분쟁 탭 맨 위에 자동으로 올린다.
- 기준은 보도량뿐이다. 어느 목록 항목에도 속하지 않는 사건들을 가장 많이 언급된 두 나라로 모으고, 최근 48시간 안에 보도 10건 이상이면서 서로 다른 매체 4곳 이상이면 올린다(`config.py`의 `auto_conflict_*`).
- 이름은 나라 이름만 쓴다(예: "쿠바 – 미국", 나라 코드 순). "전쟁" 같은 규정은 붙이지 않고, 화면에 "자동"과 "사람이 검토하지 않음"을 표시한다.
- 한 번 올라온 항목은 기준에 마지막으로 든 날부터 7일 동안 남는다.

### 실제 데이터 점검

GitHub 저장소의 Actions에서 `probe-real-data`를 수동 실행하면 실제 피드와 군용기 자료로 한 번 돌리고 결과를 기록에 출력한다. 아무것도 게시하지 않는다. AI까지 시험하려면 저장소 Secrets에 `RENBODE_LLM_API_KEY`, `RENBODE_LLM_BASE_URL`, `RENBODE_LLM_MODEL_CLASSIFY`, `RENBODE_LLM_MODEL_BRIEFING`, `RENBODE_LLM_MODEL_TRANSLATE`를 넣는다.

## 서버에 설치하기

`pipeline/deploy/`의 스크립트로 설치한다. 데비안 13(systemd 257, Python 3.13, caddy 2.6.2)에서 설치·재부팅·제거까지 자동 점검했다(`install-test` 워크플로). 실제 가정용 서버에서는 아직 돌려 보지 않았다.

- `install.sh`: 사용자 `renbode`, 폴더, 일정(뉴스 3분·군용기 1분·브리핑 3시간), 웹 서버를 설치한다. 패키지는 설치하지 않고 방화벽도 건드리지 않는다. 다시 실행해도 설정과 자료는 유지된다.
- `check.sh`: 설치 상태를 점검한다. 아무것도 바꾸지 않는다.
- `uninstall.sh`: 되돌린다. `--purge`를 붙이면 자료·설정·사용자까지 지운다.
- 웹 서버는 127.0.0.1:8787에서만 듣는다. 다른 컴퓨터에서 보려면 `ssh -L 8787:127.0.0.1:8787 <서버>` 뒤 `http://localhost:8787`을 연다. 공개는 나중에 터널이 이 포트로 전달하는 방식으로 하며 공유기 포트는 열지 않는다.
- AI 키는 `/etc/renbode/env`(root만 읽음)에 넣는다. 작업 프로세스는 이 파일을 읽을 수 없고 systemd가 환경 변수로만 넘긴다.
- 웹앱은 미리 빌드한 묶음(`site.tar.gz`)으로 넣는다. `web/scripts/pack-site.sh`가 만든다.

## 음성

`pipeline/data/tts.json`에 언어별 명령을 넣으면 서버가 음성 파일을 만든다. 명령이 없는 언어는 듣는 사람 기기의 내장 음성으로 읽는다.

## 아직 안 된 것

- 가정용 서버(예시 설정)에서의 실제 가동, 서버 음성 파일 생성은 확인 전
- 묶기와 분쟁 여부 판정은 가벼운 AI 모델의 판단이라 틀릴 수 있다. 같은 입력도 실행마다 조금 다르게 묶인다(운영 중에는 판정을 기억하므로 흔들리지 않는다)
- 번역문은 사람이 검수하지 않는다. 점검에서 원문에 없는 표현이 덧붙은 사례가 한 번 있었다
- 무료 등급 AI는 일시적으로 응답하지 않을 때가 있다(HTTP 503). 그때는 번역용 모델이 브리핑을 대신 쓴다
- 분쟁 목록의 손으로 적은 항목은 초안이며 당사자·배경은 비어 있다. 자동 추가 항목은 보도량만 보고 만들기 때문에 무력 분쟁이 아닌 일이 올라올 수 있다
- 연합뉴스 피드는 종합 뉴스라 분쟁과 무관한 기사가 대부분이다(AI가 걸러 냄)
- 앱이 닫혀 있을 때의 푸시 알림(현재는 앱이 열려 있을 때만 알림)
- 서버 음성 엔진 선정(특히 한국어·일본어)
- 통신사(Reuters, AP 등)는 공개 RSS가 없어 빠져 있음
- 각 매체 RSS 이용 조건은 확인하지 않았다

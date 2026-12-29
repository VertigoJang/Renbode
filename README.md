# Renbode

무료·오픈소스 국제 분쟁 뉴스 앱. 지구본 위에 분쟁 보도를 표시하고, AI 브리핑을 10개 언어(영어·한국어·독일어·일본어·프랑스어·중국어·러시아어·스페인어·포르투갈어·아랍어)의 글과 음성으로 제공한다.

이름은 네덜란드어 renbode(급한 소식을 빨리 전하려고 보내는 급행 전령)에서 왔다. 조선의 파발(擺撥)과 같은 뜻이다.

- 라이선스: AGPL-3.0-only (`LICENSE`)
- 데이터 출처와 표기 의무: `DATA-ATTRIBUTION.md`
- 상태: v0.1 뼈대. 샘플 데이터로만 동작 확인됨. 실제 뉴스 수집은 서버에서 첫 실행 후 확인 필요.

## 구조

```
pipeline/   서버에서 주기적으로 도는 Python 프로그램 (표준 라이브러리만 사용)
  renbode_pipeline/
    fetch.py        RSS/Atom 수집
    classify.py     분쟁 관련 기사 선별, 국가 찾기, 같은 사건 묶기
    ai_classify.py  새 기사만 AI에 보내 분쟁 여부·국가·긴급도·같은 사건 묶기를 판정 (답은 검증 후 사용)
    credibility.py  뒷받침 점수 (매체 등급 + 독립 언론사 수 + 공식 출처)
    aircraft.py     군용기 위치 (adsb.lol)
    briefing.py     AI 브리핑 작성과 10개 언어 번역
    tts.py          음성 파일 생성 (설정된 언어만)
    run.py          실행 명령
  data/             feeds.json(매체 목록) conflicts.json(분쟁 목록 초안) tts.json(음성 엔진)
  deploy/           systemd 예시 (자동 설치 안 됨)
  tests/            네트워크 없이 도는 테스트
web/        PWA 웹앱 (Vite + React + MapLibre). pipeline이 만든 data/*.json만 읽는다.
.github/workflows/fallback-pages.yml   서버를 못 돌릴 때의 GitHub 대체 경로 (수동 실행)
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
| `RENBODE_LLM_MODEL_TRANSLATE` | (선택) 브리핑 번역용 모델. 브리핑 1회의 10번 호출 중 9번이 번역이라, 작성용 모델의 하루 허용량이 작을 때 따로 지정한다. 비우면 브리핑용 모델을 쓴다 |

키가 없으면 AI 없이 주요 제목 목록만 영어로 보여주고, 기사 선별과 묶기는 단어 규칙(정확도 낮음)으로 대신한다.

AI는 이 장비에서 돌지 않는다. 장비는 글자를 AI 제공사에 보내고 답을 받기만 하므로 그래픽 카드가 필요 없다. 기사 하나는 한 번만 보내고 판정을 기억한다. AI 답이 형식에 안 맞거나 하루 상한(`RENBODE_MAX_CLASSIFY_CALLS_PER_DAY`, 기본 300)을 넘으면 해당 기사는 단어 규칙으로 처리하며, 기사마다 `classified_by`에 `ai`/`rule`이 남는다.

## 서버에서 제공하기 (예시, 미적용)

`pipeline/deploy/`에 예시가 있다. 자동으로 설치되는 것은 없다.

- `renbode@.service`, `renbode-*.timer`, `renbode-briefing.path`: 단계별 실행과 일정
- `Caddyfile.example`: 127.0.0.1:8787에서만 웹앱과 데이터를 제공. 공개는 터널 서비스가 이 포트로 전달하는 방식으로 하며 공유기 포트는 열지 않는다.
- `env.example`: AI 키 설정

## 음성

`pipeline/data/tts.json`에 언어별 명령을 넣으면 서버가 음성 파일을 만든다. 명령이 없는 언어는 듣는 사람 기기의 내장 음성으로 읽는다.

## 아직 안 된 것

- 실제 RSS 주소 10개 중 8개는 미확인(`feeds.json`의 `verified`)
- 분쟁 목록은 초안이며 당사자·배경은 비어 있음
- 앱이 닫혀 있을 때의 푸시 알림(현재는 앱이 열려 있을 때만 알림)
- 서버 음성 엔진 선정(특히 한국어·일본어)
- 통신사(Reuters, AP 등)는 공개 RSS가 없어 빠져 있음

QA 검증 및 반복 실행 가이드

검증일: 2026-11-25 (Asia/Seoul)
판정: 개발 서버와 주요 계정 기능은 작동한다. 기존 회귀 테스트 7개가 실패하므로 전체 정상 또는 공개 배포 준비 완료로 판정하지 않는다. 제품 비즈니스 로직은 수정하지 않았다.

프로젝트 분석

- 실제 연구 앱: Python, FastAPI/Uvicorn, SQLite, 서버 제공 HTML/JavaScript UI(ui/static/index.html).
- 연구 로직: agents/, 모델 연결: models/, 저장소: memory/, 외부 자료·실험 도구: tools/.
- 공개 사이트: web/, React 19, TypeScript, Vite 8, Tailwind 4, pnpm 잠금 파일 사용.
- 배포: 루트 Dockerfile은 Python 앱을 패키징한다. web/는 별도 정적 빌드다.
- 작업 시작 때부터 존재한 미추적 backend/, frontend/는 기준 소스·패키지로 사용하거나 변경하지 않았다.
- 기존 pytest 테스트와 임시 저장소/네트워크 차단 fixture를 유지했다. 기존 비동기 HTTP 클라이언트까지 모든 네트워크 경로를 차단한다고 보장하지는 않는다.
- 로컬 검증 환경은 Python 3.13, Node 24.10.0, pnpm 11.18.0이다. CI는 Dockerfile에 맞춰 Python 3.12와 Node 24를 사용하도록 구성했다. CI의 원격 실행 결과는 아직 없다.

환경변수와 테스트 격리

- 실제 배포에서 확인할 주요 변수: DATA_DIR, EXPERIMENTS_DIR, HOSTED, UI_TOKEN, ALLOW_SIGNUP, API_KEY_ENCRYPTION_KEY, ALLOWED_HOSTS, FORWARDED_ALLOW_IPS, PUBLIC_APP_URL, SMTP_* 또는 RESEND_API_KEY, 모델 제공자 API 키.
- 테스트 실행기는 별도의 임시 DATA_DIR/EXPERIMENTS_DIR을 만들고 모델 API 호출, 생성 코드 실행, 자동 패키지 설치를 끈다.
- conftest.py는 config 임포트 이전에도 임시 저장 경로를 지정한다. 이후 각 테스트는 기존 fixture로 다시 개별 임시 경로를 사용한다.
- 기본 pytest 실행에서는 real_data/real_network/real_model 표시 테스트를 제외한다. 실제 서비스 DB를 사용하는 테스트는 자동 실행하지 않는다.
- 브라우저 서버도 별도 임시 DB를 만들고 종료 시 정리한다. 소유자 계정은 테스트 전용이며 이메일 발송만 메모리 메일함으로 대체한다. 인증·쿠키·SQLite·HTTP 흐름은 실제 구현을 사용한다.
- 메일함 조회 경로는 scripts/e2e_server.py가 생성하는 로컬 테스트 앱에만 추가하며 소유자 인증이 필요하다. 제품 ui/app.py에는 테스트 경로를 추가하지 않았다.
- 검증 출력은 .qa-results/에 저장하고 Git 및 CI 밖의 공개 배포 대상에서 제외해야 한다. 로그와 trace에는 테스트 토큰이 들어갈 수 있다.

설치

프로젝트 루트에서 실행한다. 기존 .venv가 없다면 먼저 생성한다.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
pnpm --dir web install --frozen-lockfile
pnpm --dir web exec playwright install chromium
```

Linux CI에서는 Chromium 설치 명령에 --with-deps를 추가한다. Python 테스트 도구 버전과 Playwright 버전을 고정했다. 기존 런타임 requirements.txt의 범위 의존성은 유지했으므로 Python 전체 의존성 잠금까지 완성된 환경은 아니다.

실행 명령

```sh
.venv/bin/python scripts/verify.py all
.venv/bin/python scripts/verify.py deps
.venv/bin/python scripts/verify.py lint
.venv/bin/python scripts/verify.py typecheck
.venv/bin/python scripts/verify.py build
.venv/bin/python scripts/verify.py dev
.venv/bin/python scripts/verify.py smoke
.venv/bin/python scripts/verify.py unit
.venv/bin/python scripts/verify.py integration
.venv/bin/python scripts/verify.py regression
.venv/bin/python scripts/verify.py performance
.venv/bin/python scripts/verify.py e2e
```

all은 의존성·Lint·TypeScript·빌드·개발 서버·Smoke·전체 회귀·성능·E2E를 순서대로 실행한다. 회귀에 Unit/Integration이 포함되므로 중복 실행하지 않는다. 중간 실패가 있어도 다음 검사를 진행하며, 하나라도 실패하면 최종 종료 코드는 1이다. 포트 바인딩과 브라우저 실행이 가능한 환경이 필요하다. 별도 실행은 같은 결과 파일을 덮어쓰므로 같은 종류의 검사를 동시에 실행하지 않는다.

개발 서버 검사 포트는 8786/5174, E2E 포트는 8765/4173이다. 실행 중인 실제 서비스에 테스트를 연결하지 않는다. E2E는 기존 서버 재사용을 금지한다.

기본 pytest 직접 실행도 임시 저장소를 사용한다. 실모델 테스트가 필요하면 별도 환경에서 RA_REAL_MODEL=1을 지정하고 명시적으로 real_model 표시를 선택한다. 통합 실행기는 유료 API/실모델 검증을 수행하지 않는다.

검증 결과

| 검사 | 결과 | 근거/범위 |
|---|---|---|
| 의존성 | 통과 | 개발 도구 설치, 전체 requirements 만족 확인, pip check 충돌 없음 |
| Python Lint | 통과 | Ruff E9/F821/F822/F823: 구문·정의되지 않은 이름 등 오류 중심 |
| TypeScript | 통과 | 실제 web 소스와 Playwright 설정/테스트 모두 검사 |
| 프런트엔드 빌드 | 통과 | Vite 프로덕션 빌드 |
| 개발 서버 | 2개 통과 | 실제 run_ui.py /health DB 응답, Vite dev의 TSX 변환 응답 |
| Smoke | 3 통과 | DB health, HTML/초기 상태, 없는 연구 404 |
| Unit | 609 통과 / 7 실패 | 기존 회귀의 자동 복구 영역 실패 포함 |
| Integration | 163 통과 | 기존 API/DB/권한·키·복구·연구 단계 연동 활용 |
| Regression | 772 통과 / 7 실패 | 779개 실행, 실환경 표시 테스트 2개 제외 |
| Performance | 1 통과 | in-process health 30회, p95 1.324ms, 기준 500ms |
| Chromium E2E | 4 통과 | 실제 브라우저, 임시 서버/DB |
| 원격 CI/OCI | 미실행 | 워크플로 구성만 완료, OCI 배포 환경 없음 |

검사 간 테스트는 중복된다. Unit/Integration 구분은 기존 파일의 역할에 따른 초기 분류이며, Integration에는 일부 저장소 단위 테스트도 포함된다. 순수 Unit이라는 엄격한 분류 또는 모든 경로의 커버리지를 뜻하지 않는다.

Lint는 Python 오류 중심이다. 프런트엔드는 TypeScript 검사와 브라우저 오류 검사를 사용하며 독립적인 ESLint/스타일 규칙은 추가하지 않았다. Python 정적 타입 검사기는 기존 설정이 없으므로 도입하지 않았다.

E2E 시나리오

1. 프로덕션 공개 사이트가 실제 렌더링되고 pageerror가 없는지 확인.
2. 로그인 → 새로고침 후 인증 유지 → Billing 화면/구독 없음 확인 → 연구 생성 API → 로그아웃 → 비인증 API 접근 차단.
3. 잘못된 비밀번호 입력 후 오류 표시와 로그인 화면 유지.
4. 브라우저 회원가입 → 테스트 메일의 링크로 이메일 인증 → 로그인 상태 확인 → 다른 사용자의 연구 조회/삭제 404 → 소유자는 계속 조회 가능 → 인증 토큰 재사용 거부.

이메일 전달은 대체했으므로 SMTP/Resend 실제 전달 성공을 검증한 것은 아니다. 연구 생성·권한 확인 일부는 브라우저 세션의 HTTP 요청을 사용하며 전체 연구 작성 UI를 조작한 E2E는 아니다.

발견한 실패와 수정 제안

A. 외부 운영체제 경로의 traceback 해석: 기존 6개 테스트 실패

- tests/test_repair_loop.py:56 — test_the_culprit_is_the_deepest_file_the_project_owns
- tests/test_repair_loop.py:64 — test_a_library_frame_is_never_the_culprit
- tests/test_repair_loop.py:80 — test_two_runs_of_the_same_fault_have_the_same_fingerprint
- tests/test_repair_loop.py:120 — test_the_file_the_traceback_names_is_the_file_that_gets_fixed
- tests/test_repair_loop.py:164 — test_a_root_cause_attempt_is_shown_what_the_file_imports
- tests/test_repair_loop.py:309 — test_the_run_from_the_log_would_now_fix_the_right_file

원인: agents/error_diagnostics.py의 culprit은 Path(...).resolve()로 실행 OS의 경로 규칙을 사용한다. 기존 fixture는 Windows 경로 또는 POSIX 임시 경로를 역슬래시로 바꾼 문자열을 넘긴다. macOS에서 실험 디렉터리 내부 파일로 인식하지 못해 원인 파일을 못 찾거나 train.py로 복구 대상이 대체된다.

이 결과만으로 OCI/Linux의 정상 POSIX traceback도 실패한다고 단정하지 않는다. 추가한 native 경로 테스트 3개는 통과했다. 반대로 다른 OS에서 가져온 로그를 지원해야 한다면 실제 경로 호환성 결함이다.

제안: native 경로 fixture와 외부 OS 로그 요구사항을 분리하고, 외부 로그 지원이 필요하면 PureWindowsPath/PurePosixPath 등을 사용한 정규화를 설계한다. 테스트 기대값을 변경하거나 구현을 고치는 일은 이번 작업에서 하지 않았다.

B. 복구 루프와 패치 보호 정책의 기대값 충돌: 기존 1개 테스트 실패

- tests/test_repair_loop.py:351 — test_a_patch_that_changes_nothing_is_recorded_as_such

원인: 테스트는 같은 오류를 반복한 뒤 "failed after" 예외와 기록을 기대한다. 실제로는 제안된 train.py 변경이 파일의 87%를 제거하여 patch_guard가 먼저 거부하고 "proposed fix was refused" 예외를 낸다. 잘못 선택된 복구 대상 경로도 영향을 줄 수 있다.

제안: A의 대상 파일 해석을 먼저 해결하고 재확인한다. 무변경 복구를 검증할 때는 보호 정책상 허용되는 동일 내용 fixture를 사용하고, 위험한 축약 패치 거부는 별도 테스트로 검증한다. 보호 장치를 완화해 테스트를 통과시키지 않는다.

경고

기존 datetime.utcnow(), FastAPI on_event 사용 등에 폐기 예정 경고가 있다. Ruff는 기존 test_degradation_contract.py의 잘못된 noqa 주석도 경고한다. 테스트 실패와는 구분해 두었다.

커버리지와 미검증 영역

- 측정 범위: agents/, memory/, models/, tools/, ui/, config.py, router.py.
- 문장 커버리지: 11,607 / 15,456 = 75.10%. 실패한 테스트가 실행한 문장도 포함한다.
- 분기 커버리지와 프런트엔드 코드 커버리지는 측정하지 않았다. 통과율이나 기능 완성률을 뜻하지 않는다.
- 결제/정기 구독/환불/웹훅은 현재 미구현이다. E2E는 구독 없음 응답만 확인한다.
- 실제 모델 품질·유료 API·Ollama/GPU·외부 논문 제공자·실제 메일 발송은 미검증이다.
- 생성 코드의 실제 장시간 실행, 보고서의 실제 TeX 환경, 모든 UI 버튼·모바일·접근성·다른 브라우저는 미검증이다.
- 성능 검사는 로컬 health의 가벼운 퇴행 감지다. 인터넷 지연·다중 사용자 부하·동시 연구 처리량·메모리 누수·운영 용량을 검증하지 않는다.
- OCI HTTPS 프록시·WebSocket·방화벽·영구 볼륨·운영 백업 복원·컨테이너 빌드는 미실행이다.

자동화

.github/workflows/qa.yml이 Push/PR마다 새 환경에 의존성/Chromium을 설치하고 동일한 all 명령을 실행한다. 실패하더라도 로그·JUnit·커버리지·브라우저 trace를 artifact로 업로드한다. 현재 알려진 회귀 실패를 숨기지 않으므로 해결 전에는 CI가 실패하는 것이 정상이다. 실제 GitHub에 Push하거나 워크플로를 원격 실행하지 않았다.

생성/수정 파일

- 생성: requirements-dev.txt, pytest.ini, ruff.toml.
- 생성: scripts/verify.py, scripts/dev_smoke.py, scripts/e2e_server.py.
- 생성: tests/qa/test_smoke.py, tests/qa/test_diagnostics_portability.py.
- 생성: web/playwright.config.ts, web/tsconfig.qa.json, web/e2e/core.spec.ts.
- 생성: .github/workflows/qa.yml, docs/QA.md.
- 수정: tests/conftest.py(임포트 전 경로 격리, 테스트 분류), web/package.json 및 pnpm-lock.yaml(개발 테스트 도구/명령), .gitignore(검증 결과 제외).
- 제품 소스와 비즈니스 로직, 기존 실패 테스트의 assertion은 변경하지 않았다.

후속 우선순위

1. P1: 자동 복구의 경로 지원 요구사항을 확정하고 실패 7개를 해결한 뒤 회귀 재검증.
2. P1: OCI 스테이징에서 HTTPS·계정 소유권·영구 볼륨·메일·재시작·WebSocket·백업 복원 검증.
3. P1: 유료 서비스 제공 전에 실제 결제와 서버 측 권한 반영, 중복 웹훅/해지/실패 처리 구현 및 테스트.
4. P2: 독립적인 새 Python 환경 설치 결과와 의존성 잠금, Python 3.12 CI 실실행 확인.
5. P2: 실제 모델/외부 서비스 선택 실행, 연구 전 과정 브라우저 테스트, 동시 사용자 부하 테스트 확장.
6. P3: 폐기 예정 API 정리와 분기/프런트엔드 커버리지, 접근성·모바일·다중 브라우저 검사.

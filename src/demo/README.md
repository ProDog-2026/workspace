# ProDog 시연 영상 제작 소스

`recorder/`는 로컬 데모 화면을 장면별로 녹화하고, `remotion/`은 클립을 이어 자막과 확대 효과를 적용한다. 장면 길이와 자막은 [data.ts](remotion/src/data.ts)에서 편집한다.

## 녹화 준비

1. Node.js, Chrome, FFmpeg를 준비한다. 저장소의 실행 안내에 따라 `127.0.0.1:5173`에서 합성 데이터로 로컬 데모를 실행한다. [워크스페이스 실행 안내](../../README.md)
2. 로컬 데모 세션의 Playwright 상태를 `.local/storage-state.json`에 저장한다. 팀 공유에는 소스와 설정 파일만 사용한다.
3. 파일 검사 장면에는 아래 이름으로 준비한 합성 EML을 `.local/samples/`에 둔다. PDF 장면에 쓰던 합성 EML은 기존 작업 환경의 `artifacts/dynamic-test-samples/`에서 가져올 수 있다.
4. 동적 검사 장면에는 같은 데모 세션에서 조회할 수 있는 완료된 합성 실험을 사용한다. 실행 결과 화면 주소의 `job` 값을 `DEMO_JOB_ID`로 지정한다.

| 장면 | 입력 파일 |
| --- | --- |
| 정상 메일 | `mail-normal.eml` |
| PDF 첨부 메일 | `mail-benign-with-hidden-pdf.eml` |
| 의심 메일 | `mail-suspicious.eml` |

## 녹화와 편집

`src/demo/`에서 PowerShell로 녹화한다.

```powershell
$env:AUTH_STATE = (Resolve-Path '.local/storage-state.json').Path
$env:DEMO_SAMPLE_DIR = (Resolve-Path '.local/samples').Path
$env:DEMO_JOB_ID = '<완료된 합성 실험 ID>'
Set-Location recorder
npm ci
npm run record
```

`npm run record -- landing`처럼 장면 이름을 지정하면 해당 장면만 녹화한다. 장면 이름은 `landing`, `scan`, `dynamic`, `guide`이며, 샘플 경로는 `scan`, 실행 ID는 `dynamic`에 필요하다. 동적 검사 화면은 지정한 실행의 결과를 조회하며, 정적 검사 화면은 준비한 EML을 파일 검사 기능에 전달한다.

녹화 클립과 장면별 메타데이터는 `remotion/public/clips/`에 저장된다. 클립이 준비되면 `remotion/`에서 편집하거나 렌더링한다.

```powershell
npm ci
npm run lint
npm run build
npm run dev
```

편집을 마친 뒤 `npx remotion render src/index.ts ProDogDemo ../out/demo.mp4 --codec=h264`로 영상을 저장한다. 자막의 판정과 수치는 기존 촬영의 결과를 기준으로 하므로, 새 클립을 사용하면 화면에 표시된 결과와 비교한다.

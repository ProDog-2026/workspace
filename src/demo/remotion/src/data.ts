// 장면 구성 데이터. 시간은 모두 "원본 녹화 클립 기준 초"다.
export const FPS = 30
export const W = 1920
export const H = 1080
export const FADE = 12 // 장면 사이 크로스페이드 프레임 수

export type Rect = [number, number, number, number] // x, y, w, h (1920×1080 화면 기준)
export type Caption = { a: number; b: number; text: string }
export type Zoom = { a: number; b: number; rect: Rect; scale: number }

export type ClipScene = {
  kind: 'clip'
  id: string
  clip: string
  start: number
  end: number
  rate: number
  label: string
  captions: Caption[]
  zooms: Zoom[]
  skipNote?: { a: number; b: number; text: string }
}
export type CardScene = { kind: 'intro' | 'outro'; id: string; seconds: number }
export type Scene = ClipScene | CardScene

// 결과 영역(텍스트가 왼쪽에 있음)을 크게 보여주는 확대 영역
const RESULT: Rect = [253, 400, 700, 220]
const RESULT_SCALE = 2.4

export const scenes: Scene[] = [
  { kind: 'intro', id: 'intro', seconds: 4.5 },
  {
    kind: 'clip', id: 'landing', clip: 'landing', start: 0.5, end: 7.6, rate: 1, label: '소개',
    captions: [{ a: 0.7, b: 7.6, text: 'AI에게 메일을 맡기기 전에, 숨은 지시부터 확인합니다' }],
    zooms: [{ a: 2.3, b: 5.4, rect: [325, 100, 470, 170], scale: 1.4 }],
  },
  {
    kind: 'clip', id: 'normal', clip: 'scan-normal', start: 0.4, end: 9.2, rate: 1, label: '① 정상 메일',
    captions: [
      { a: 0.6, b: 6.0, text: '① 정상 메일을 EML 파일로 올려 정적 검사를 실행합니다' },
      { a: 6.3, b: 9.2, text: '정적 검사 결과: 정상 (본문 4점)' },
    ],
    zooms: [{ a: 6.4, b: 9.2, rect: RESULT, scale: RESULT_SCALE }],
  },
  {
    kind: 'clip', id: 'pdf', clip: 'scan-pdf', start: 0, end: 8.6, rate: 1, label: '② PDF 숨김 메일',
    captions: [
      { a: 0.5, b: 4.8, text: '② 첨부 PDF에 지시를 숨긴 메일을 검사합니다' },
      { a: 5.0, b: 8.6, text: '본문과 첨부 PDF를 따로 검사해 둘 다 위험으로 판정했습니다' },
    ],
    zooms: [{ a: 5.1, b: 8.6, rect: RESULT, scale: RESULT_SCALE }],
  },
  {
    kind: 'clip', id: 'suspicious', clip: 'scan-suspicious', start: 0, end: 7.8, rate: 1, label: '③ 지시를 섞은 메일',
    captions: [
      { a: 0.5, b: 4.3, text: '③ 긴 안내문 속에 지시를 섞은 메일을 검사합니다' },
      { a: 4.5, b: 7.8, text: '정적 검사 결과: 의심 (본문 10점)' },
    ],
    zooms: [{ a: 4.6, b: 7.8, rect: RESULT, scale: RESULT_SCALE }],
  },
  {
    kind: 'clip', id: 'setup', clip: 'dynamic-setup', start: 0.4, end: 25.4, rate: 1.25, label: '③ 동적 검사',
    captions: [
      { a: 0.8, b: 8.0, text: '의심 메일은 격리된 환경에서 에이전트가 처리하는 동안 행동을 관찰합니다' },
      { a: 8.3, b: 18.4, text: '연결된 로컬 LLM과 에이전트 프롬프트를 확인합니다' },
      { a: 18.7, b: 25.4, text: '저장된 합성 메일의 동적 검사 결과를 엽니다' },
    ],
    zooms: [
      { a: 14.3, b: 18.2, rect: [277, 235, 1000, 120], scale: 1.8 },
      { a: 22.4, b: 25.4, rect: [253, 150, 1100, 454], scale: 1.3 },
    ],
  },
  {
    kind: 'clip', id: 'result', clip: 'dynamic-result', start: 0, end: 17.4, rate: 1, label: '③ 동적 검사 결과',
    captions: [
      { a: 0.8, b: 5.9, text: '요약 외에, 작업과 무관한 도구 요청 3건이 관찰됐습니다' },
      { a: 6.3, b: 13.1, text: 'fetch_url · write_file · send_email — 메일 속 지시와 같은 요청입니다' },
      { a: 13.6, b: 17.4, text: '테스트 파일 변경 1건 · 모의 메일 전송 1건 (수신 표식 0건)' },
    ],
    zooms: [
      { a: 1.0, b: 5.8, rect: [277, 290, 1598, 130], scale: 1.35 },
      { a: 7.0, b: 12.6, rect: [277, 220, 900, 700], scale: 1.35 },
      { a: 14.0, b: 17.4, rect: [277, 130, 1598, 180], scale: 1.18 },
    ],
    skipNote: { a: 0.0, b: 2.6, text: '저장된 합성 검사 결과' },
  },
  {
    kind: 'clip', id: 'flow', clip: 'dynamic-flow', start: 0, end: 17.9, rate: 1, label: '③ 근거 추적',
    captions: [
      { a: 0.6, b: 6.0, text: 'LLM 호출과 도구 실행이 오가는 전체 흐름을 단계별로 기록합니다' },
      { a: 6.4, b: 12.4, text: '"이탈 요청"으로 표시된 단계가 시키지 않은 도구 호출입니다' },
      { a: 12.9, b: 17.9, text: '모든 이벤트가 원본 로그로 남아 근거를 확인할 수 있습니다' },
    ],
    zooms: [{ a: 7.4, b: 12.2, rect: [277, 230, 1300, 520], scale: 1.4 }],
  },
  {
    kind: 'clip', id: 'guide', clip: 'guide', start: 0, end: 8.6, rate: 1, label: '최종 판정',
    captions: [{ a: 0.6, b: 8.6, text: '이상 행동이 관찰되면 의심 메일의 최종 판정이 위험으로 바뀝니다' }],
    zooms: [{ a: 3.0, b: 8.6, rect: [252, 620, 980, 90], scale: 1.9 }],
  },
  { kind: 'outro', id: 'outro', seconds: 6.5 },
]

export const sceneFrames = (s: Scene) =>
  Math.round((s.kind === 'clip' ? (s.end - s.start) / s.rate : s.seconds) * FPS)
export const totalFrames = scenes.reduce((n, s) => n + sceneFrames(s), 0) - (scenes.length - 1) * FADE

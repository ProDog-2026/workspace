import { AbsoluteFill, Easing, interpolate, useCurrentFrame } from 'remotion'
import { FPS } from './data'

const FONT = '"Pretendard", "Noto Sans KR", "Malgun Gothic", "Apple SD Gothic Neo", sans-serif'
const out = Easing.out(Easing.cubic)
const fade = (frame: number, from: number, dur = 0.7) =>
  interpolate(frame, [from * FPS, (from + dur) * FPS], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: out })
const rise = (frame: number, from: number) =>
  interpolate(frame, [from * FPS, (from + 0.8) * FPS], [22, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: out })

const Backdrop: React.FC = () => (
  <>
    <AbsoluteFill style={{ background: 'linear-gradient(135deg,#071327 0%,#0b2147 55%,#0a1b33 100%)' }} />
    <AbsoluteFill style={{ background: 'radial-gradient(900px 520px at 78% 30%, rgba(229,72,77,0.20), transparent 70%)' }} />
  </>
)

export const IntroCard: React.FC = () => {
  const frame = useCurrentFrame()
  const lineW = interpolate(frame, [0.5 * FPS, 1.5 * FPS], [0, 220], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: out })
  return (
    <AbsoluteFill style={{ fontFamily: FONT, color: '#fff' }}>
      <Backdrop />
      <AbsoluteFill style={{ justifyContent: 'center', paddingLeft: 220 }}>
        <div style={{ opacity: fade(frame, 0.2), translate: `0 ${rise(frame, 0.2)}px`, fontSize: 150, fontWeight: 800, letterSpacing: '-0.03em', lineHeight: 1 }}>ProDog</div>
        <div style={{ width: lineW, height: 6, borderRadius: 3, background: '#e5484d', margin: '34px 0 30px' }} />
        <div style={{ opacity: fade(frame, 0.9), translate: `0 ${rise(frame, 0.9)}px`, fontSize: 62, fontWeight: 700, letterSpacing: '-0.02em' }}>메일 속 숨은 AI 명령 탐지</div>
        <div style={{ opacity: fade(frame, 1.5), translate: `0 ${rise(frame, 1.5)}px`, marginTop: 26, fontSize: 36, color: '#b6c4dc', fontWeight: 500 }}>정적 검사 · 격리 실행 관찰 · 근거 추적</div>
      </AbsoluteFill>
    </AbsoluteFill>
  )
}

const STEPS = ['정적 검사', '행동 관찰', '근거 확인']

export const OutroCard: React.FC = () => {
  const frame = useCurrentFrame()
  return (
    <AbsoluteFill style={{ fontFamily: FONT, color: '#fff' }}>
      <Backdrop />
      <AbsoluteFill style={{ justifyContent: 'center', alignItems: 'center' }}>
        <div style={{ opacity: fade(frame, 0.1), translate: `0 ${rise(frame, 0.1)}px`, fontSize: 58, fontWeight: 800, letterSpacing: '-0.02em', textAlign: 'center' }}>
          메일을 AI에게 맡기기 전에 먼저 확인하세요
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 26, marginTop: 56 }}>
          {STEPS.map((s, i) => (
            <div key={s} style={{ display: 'flex', alignItems: 'center', gap: 26, opacity: fade(frame, 0.9 + i * 0.35), translate: `0 ${rise(frame, 0.9 + i * 0.35)}px` }}>
              <div style={{ padding: '18px 40px', borderRadius: 999, border: '2px solid rgba(255,255,255,0.35)', background: 'rgba(255,255,255,0.08)', fontSize: 38, fontWeight: 700 }}>{s}</div>
              {i < STEPS.length - 1 && <div style={{ fontSize: 40, color: '#e5484d' }}>→</div>}
            </div>
          ))}
        </div>
        <div style={{ opacity: fade(frame, 2.4), marginTop: 72, fontSize: 34, fontWeight: 600, color: '#dbe5f5' }}>ProDog 캡스톤 팀</div>
        <div style={{ opacity: fade(frame, 3.0), position: 'absolute', bottom: 60, fontSize: 24, color: '#8ea2c4', textAlign: 'center' }}>
          시연에는 합성 샘플 메일을 사용했으며, 메일 전송 도구는 모의 실행입니다.
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  )
}

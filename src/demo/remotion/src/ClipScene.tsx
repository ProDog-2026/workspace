import { AbsoluteFill, Easing, interpolate, staticFile, useCurrentFrame } from 'remotion'
import { Video } from '@remotion/media'
import { ClipScene as ClipData, FPS, H, W } from './data'

const FONT = '"Pretendard", "Noto Sans KR", "Malgun Gothic", "Apple SD Gothic Neo", sans-serif'
const ease = Easing.inOut(Easing.cubic)

// 원본 시간(초)이 a~b 안에 있으면 0→1→0 으로 부드럽게 변하는 값
const windowed = (t: number, a: number, b: number, edge: number) =>
  interpolate(t, [a, a + edge, b - edge, b], [0, 1, 1, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: ease })

export const ClipSceneView: React.FC<{ scene: ClipData }> = ({ scene }) => {
  const frame = useCurrentFrame()
  const sceneSec = frame / FPS
  const srcT = scene.start + sceneSec * scene.rate // 원본 클립 안의 현재 시각

  // 확대: 해당 구간의 중심을 화면 중앙으로 옮기되 가장자리가 비지 않게 제한
  let scale = 1, tx = 0, ty = 0
  for (const z of scene.zooms) {
    const p = windowed(srcT, z.a, z.b, 0.9 * scene.rate)
    if (p <= 0) continue
    const s = 1 + (z.scale - 1) * p
    const cx = z.rect[0] + z.rect[2] / 2, cy = z.rect[1] + z.rect[3] / 2
    scale = s
    tx = Math.min(0, Math.max(W - W * s, W / 2 - cx * s))
    ty = Math.min(0, Math.max(H - H * s, H / 2 - cy * s))
  }

  const caption = scene.captions.find((c) => srcT >= c.a && srcT < c.b)
  const capOpacity = caption
    ? interpolate(srcT, [caption.a, caption.a + 0.35 * scene.rate, caption.b - 0.35 * scene.rate, caption.b], [0, 1, 1, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' })
    : 0
  const capShift = caption ? interpolate(srcT, [caption.a, caption.a + 0.4 * scene.rate], [14, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: Easing.out(Easing.cubic) }) : 0

  const note = scene.skipNote
  const noteOpacity = note ? windowed(sceneSec, note.a, note.b, 0.4) : 0

  return (
    <AbsoluteFill style={{ backgroundColor: '#f1f5f9', fontFamily: FONT }}>
      <AbsoluteFill style={{ transformOrigin: '0 0', translate: `${tx}px ${ty}px`, scale: String(scale) }}>
        <Video
          src={staticFile(`clips/${scene.clip}.mp4`)}
          trimBefore={Math.round(scene.start * FPS)}
          playbackRate={scene.rate}
          muted
          style={{ width: W, height: H }}
        />
      </AbsoluteFill>

      {/* 장면 이름 */}
      <div style={{ position: 'absolute', top: 26, left: '50%', translate: '-50% 0', padding: '8px 22px', borderRadius: 999, background: 'rgba(10,27,51,0.9)', color: '#fff', fontSize: 26, fontWeight: 700, letterSpacing: '-0.01em' }}>
        {scene.label}
      </div>

      {/* 대기 구간 생략 안내 */}
      {note && (
        <div style={{ position: 'absolute', top: 96, left: '50%', translate: '-50% 0', opacity: noteOpacity, padding: '12px 28px', borderRadius: 14, background: 'rgba(255,255,255,0.96)', color: '#0a1b33', border: '2px solid #cbd5e1', fontSize: 30, fontWeight: 700, boxShadow: '0 10px 30px rgba(15,23,42,0.18)' }}>
          ⏱ {note.text}
        </div>
      )}

      {/* 자막 */}
      {caption && (
        <div style={{ position: 'absolute', left: 0, right: 0, bottom: 54, display: 'flex', justifyContent: 'center', opacity: capOpacity, translate: `0 ${capShift}px` }}>
          <div style={{ maxWidth: 1640, padding: '18px 44px', borderRadius: 20, background: 'rgba(10,27,51,0.92)', color: '#fff', fontSize: 42, fontWeight: 700, lineHeight: 1.35, textAlign: 'center', letterSpacing: '-0.015em', wordBreak: 'keep-all', boxShadow: '0 14px 40px rgba(2,6,23,0.35)' }}>
            {caption.text}
          </div>
        </div>
      )}
    </AbsoluteFill>
  )
}

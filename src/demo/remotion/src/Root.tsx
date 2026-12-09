import { AbsoluteFill, Composition } from 'remotion'
import { TransitionSeries, linearTiming } from '@remotion/transitions'
import { fade } from '@remotion/transitions/fade'
import { FADE, FPS, H, W, sceneFrames, scenes, totalFrames } from './data'
import { ClipSceneView } from './ClipScene'
import { IntroCard, OutroCard } from './Cards'

const Demo: React.FC = () => (
  <AbsoluteFill style={{ backgroundColor: '#0a1b33' }}>
    <TransitionSeries>
      {scenes.flatMap((scene, i) => {
        const node = (
          <TransitionSeries.Sequence key={scene.id} name={scene.id} durationInFrames={sceneFrames(scene)}>
            {scene.kind === 'clip' ? <ClipSceneView scene={scene} /> : scene.kind === 'intro' ? <IntroCard /> : <OutroCard />}
          </TransitionSeries.Sequence>
        )
        return i === 0 ? [node] : [
          <TransitionSeries.Transition key={`t${scene.id}`} presentation={fade()} timing={linearTiming({ durationInFrames: FADE })} />,
          node,
        ]
      })}
    </TransitionSeries>
  </AbsoluteFill>
)

export const RemotionRoot: React.FC = () => (
  <Composition id="ProDogDemo" component={Demo} durationInFrames={totalFrames} fps={FPS} width={W} height={H} />
)

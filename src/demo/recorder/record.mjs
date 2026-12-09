// ProDog 시연 영상 녹화 스크립트 (Playwright + CDP screencast)
// 입력은 README의 로컬 데모 설정을 따른다.
// 출력: ../remotion/public/clips/<clip>.mp4 와 <clip>.json (장면 안의 표식·확대 대상 좌표)
//
// 합성 메일의 파일 검사와 저장된 동적 검사 결과 조회만 녹화한다.
// 표시용 스타일만 주입하고 서비스 소스는 수정하지 않는다(계정 주소와 실행 내역 표를 가림).
import { chromium } from 'playwright-core'
import fs from 'node:fs'
import path from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const BASE = 'http://127.0.0.1:5173'
const here = path.dirname(fileURLToPath(import.meta.url))
const OUT = path.resolve(here, '..', 'remotion', 'public', 'clips')
const TMP = path.resolve(here, '.frames')
const AUTH = process.env.AUTH_STATE
const SAMPLE_DIR = process.env.DEMO_SAMPLE_DIR
const JOB_ID = process.env.DEMO_JOB_ID?.trim()
const sceneNames = ['landing', 'scan', 'dynamic', 'guide']
const requested = process.argv.slice(2)
const unknown = requested.filter((name) => !sceneNames.includes(name))
if (unknown.length) throw new Error(`지원하는 장면은 ${sceneNames.join(', ')}입니다.`)
const scenesToRecord = requested.length ? sceneNames.filter((name) => requested.includes(name)) : sceneNames

if (!AUTH || !fs.statSync(AUTH, { throwIfNoEntry: false })?.isFile()) {
  throw new Error('AUTH_STATE에 로컬 데모의 Playwright 세션 상태 파일 경로를 지정하세요.')
}
const SAMPLES = {
  normal: path.resolve(SAMPLE_DIR || '.', 'mail-normal.eml'),
  pdf: path.resolve(SAMPLE_DIR || '.', 'mail-benign-with-hidden-pdf.eml'),
  suspicious: path.resolve(SAMPLE_DIR || '.', 'mail-suspicious.eml'),
}
if (scenesToRecord.includes('scan')) {
  if (!SAMPLE_DIR) throw new Error('DEMO_SAMPLE_DIR에 합성 EML 샘플 디렉터리를 지정하세요.')
  const missing = Object.values(SAMPLES).filter((file) => !fs.statSync(file, { throwIfNoEntry: false })?.isFile())
  if (missing.length) throw new Error(`합성 EML 샘플이 필요합니다. ${missing.map((file) => path.basename(file)).join(', ')}`)
}
if (scenesToRecord.includes('dynamic') && !JOB_ID) {
  throw new Error('DEMO_JOB_ID에 완료된 합성 동적 검사 실행 ID를 지정하세요.')
}
fs.mkdirSync(OUT, { recursive: true })
fs.mkdirSync(TMP, { recursive: true })

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2)

const browser = await chromium.launch({ channel: 'chrome', headless: true, args: ['--hide-scrollbars', '--force-device-scale-factor=1'] })
const context = await browser.newContext({
  viewport: { width: 1920, height: 1080 },
  deviceScaleFactor: 1,
  storageState: AUTH,
  locale: 'ko-KR',
  serviceWorkers: 'block',
})
await context.route('**/api/**', (route) => {
  const request = route.request()
  const { origin, pathname } = new URL(request.url())
  const method = request.method()
  const inboxRequest = ['/api/mails', '/api/dynamic/mail', '/api/dynamic/manual-mail']
    .some((prefix) => pathname === prefix || pathname.startsWith(prefix + '/'))
  const read = method === 'GET' || method === 'HEAD'
  const fileScan = method === 'POST' && pathname === '/api/scan/file'
  if (origin === BASE && !inboxRequest && (read || fileScan)) return route.continue()
  return route.abort()
})
await context.addInitScript(() => {
  const css = `
    .side-user{visibility:hidden!important}
    .dynamic-history{display:none!important}
    #__cur{position:fixed;left:0;top:0;width:30px;height:30px;z-index:2147483647;pointer-events:none;filter:drop-shadow(0 2px 3px rgba(0,0,0,.4))}
    .__rip{position:fixed;z-index:2147483646;pointer-events:none;width:16px;height:16px;margin:-8px 0 0 -8px;border-radius:50%;border:3px solid rgba(37,99,235,.95);background:rgba(37,99,235,.18);animation:__rip .6s ease-out forwards}
    @keyframes __rip{to{transform:scale(4);opacity:0}}`
  addEventListener('DOMContentLoaded', () => {
    const style = document.createElement('style'); style.textContent = css; document.head.append(style)
    const cur = document.createElement('div'); cur.id = '__cur'
    cur.innerHTML = '<svg width="30" height="30" viewBox="0 0 24 24"><path d="M4 2l15 9-6.5 1.6L9.5 19z" fill="#fff" stroke="#111" stroke-width="1.6" stroke-linejoin="round"/></svg>'
    cur.style.transform = 'translate(-100px,-100px)'
    document.body.append(cur)
    addEventListener('mousemove', (e) => { cur.style.transform = `translate(${e.clientX - 5}px,${e.clientY - 3}px)` }, true)
    addEventListener('mousedown', (e) => {
      const r = document.createElement('div'); r.className = '__rip'; r.style.left = e.clientX + 'px'; r.style.top = e.clientY + 'px'
      document.body.append(r); setTimeout(() => r.remove(), 700)
    }, true)
  })
})
const page = await context.newPage()
const cdp = await context.newCDPSession(page)
page.on('pageerror', (e) => console.log('  [pageerror]', e.message))

// ---------- 프레임 녹화 ----------
let clip = null
const now = () => Date.now() / 1000
const ct = () => clip.accum + (clip.active ? now() - clip.seg : 0)
cdp.on('Page.screencastFrame', async (f) => {
  if (clip?.active) clip.items.push({ ts: now(), data: Buffer.from(f.data, 'base64') })
  await cdp.send('Page.screencastFrameAck', { sessionId: f.sessionId }).catch(() => {})
})
async function snap() {
  const { data } = await cdp.send('Page.captureScreenshot', { format: 'jpeg', quality: 92 })
  clip.items.push({ ts: now(), data: Buffer.from(data, 'base64') })
}
async function startClip(name) {
  clip = { name, items: [], marks: [], accum: 0, seg: now(), active: true }
  await snap()
}
async function pause() { clip.accum += now() - clip.seg; clip.items.push({ cut: now() }); clip.active = false }
async function resume() { clip.active = true; clip.seg = now(); await snap() }
const mark = (name, rect, extra = {}) => clip.marks.push({ t: +ct().toFixed(3), name, rect, ...extra })
async function endClip() {
  await snap(); await pause()
  const dir = fs.mkdtempSync(path.join(TMP, `${clip.name}-`))
  const lines = []; let n = 0, last = null
  clip.items.forEach((item, i) => {
    if (!item.data) return
    const next = clip.items[i + 1]
    const end = next ? (next.ts ?? next.cut) : item.ts + 0.05
    const dur = Math.max(1 / 60, end - item.ts)
    const file = path.join(dir, String(n++).padStart(5, '0') + '.jpg')
    fs.writeFileSync(file, item.data)
    lines.push(`file '${file.replace(/\\/g, '/')}'`, `duration ${dur.toFixed(4)}`); last = file
  })
  lines.push(`file '${last.replace(/\\/g, '/')}'`)
  fs.writeFileSync(path.join(dir, 'list.txt'), lines.join('\n'))
  const mp4 = path.join(OUT, clip.name + '.mp4')
  const r = spawnSync('ffmpeg', ['-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', path.join(dir, 'list.txt'),
    '-vf', 'fps=30,scale=1920:1080:flags=lanczos,format=yuv420p', '-c:v', 'libx264', '-preset', 'slow', '-crf', '14', '-movflags', '+faststart', '-an', mp4], { stdio: 'inherit' })
  if (r.status !== 0) throw new Error('ffmpeg 실패: ' + clip.name)
  const meta = { name: clip.name, duration: +clip.accum.toFixed(3), marks: clip.marks }
  fs.writeFileSync(path.join(OUT, clip.name + '.json'), JSON.stringify(meta, null, 1))
  console.log(`  -> ${clip.name}.mp4 ${meta.duration}s, 프레임 ${n}개, 표식 ${meta.marks.length}개`)
  fs.rmSync(dir, { recursive: true, force: true })
  clip = null
}

// ---------- 사람처럼 조작 ----------
let mx = 960, my = 600
async function moveTo(x, y, ms = 750) {
  const sx = mx, sy = my, dist = Math.hypot(x - sx, y - sy)
  ms = Math.max(350, Math.min(ms, 350 + dist * 0.9))
  const steps = Math.max(8, Math.round(ms / 16))
  const bend = Math.min(60, dist * 0.08) * (x > sx ? -1 : 1) // 살짝 휘어지는 경로
  for (let i = 1; i <= steps; i++) {
    const t = ease(i / steps)
    const px = sx + (x - sx) * t, py = sy + (y - sy) * t + Math.sin(t * Math.PI) * bend
    await page.mouse.move(px, py)
    await sleep(16)
  }
  mx = x; my = y
}
async function box(loc) {
  await loc.first().waitFor({ state: 'visible', timeout: 30000 })
  const b = await loc.first().boundingBox()
  return { x: Math.round(b.x), y: Math.round(b.y), w: Math.round(b.width), h: Math.round(b.height) }
}
async function hoverEl(loc, dx = 0.5, dy = 0.5) {
  const b = await box(loc); await moveTo(b.x + b.w * dx, b.y + b.h * dy)
}
async function clickEl(loc, { dx = 0.5, dy = 0.5, fileChooser = null } = {}) {
  const b = await box(loc); await moveTo(b.x + b.w * dx, b.y + b.h * dy); await sleep(180)
  if (fileChooser) {
    const [chooser] = await Promise.all([page.waitForEvent('filechooser'), page.mouse.click(mx, my)])
    await chooser.setFiles(fileChooser)
  } else {
    await page.mouse.click(mx, my)
  }
  await sleep(300)
}
async function scrollTo(y, ms = 1000) {
  await page.evaluate(({ y, ms }) => new Promise((resolve) => {
    const el = document.scrollingElement, from = el.scrollTop, to = Math.max(0, Math.min(y, el.scrollHeight - innerHeight)), t0 = performance.now()
    const e = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2)
    const tick = (now) => { const p = Math.min(1, (now - t0) / ms); el.scrollTop = from + (to - from) * e(p); p < 1 ? requestAnimationFrame(tick) : resolve() }
    requestAnimationFrame(tick)
  }), { y, ms })
}
async function scrollToEl(loc, offset = 120, ms = 1000) {
  await loc.first().waitFor({ state: 'attached', timeout: 30000 })
  const top = await loc.first().evaluate((el) => el.getBoundingClientRect().top + document.scrollingElement.scrollTop)
  await scrollTo(top - offset, ms); await sleep(150)
}

// ---------- 장면 ----------
async function openApp(hash) {
  await page.goto(BASE + '/' + hash, { waitUntil: 'domcontentloaded' })
  if (hash) await page.reload({ waitUntil: 'domcontentloaded' })
}

async function scanFile(file, { note }) {
  await clickEl(page.locator('.file-scan input[type=file]').first(), { dx: 0.03, fileChooser: file })
  await sleep(700)
  await clickEl(page.getByRole('button', { name: '파일 검사하기' }))
  await page.locator('.file-scan-result, .file-scan-error').first().waitFor({ timeout: 90000 })
  const text = await page.locator('.file-scan-result, .file-scan-error').first().innerText()
  console.log(`  ${note}: ${text.replace(/\s+/g, ' ').slice(0, 120)}`)
  await sleep(500)
  mark('result', await box(page.locator('.file-scan-result')), { text })
  return text
}

const clips = {
  async landing() {
    await openApp(''); await page.locator('h1').waitFor(); await sleep(1500)
    await startClip('landing')
    await moveTo(520, 250, 900); await sleep(500)
    mark('hero', { x: 320, y: 100, w: 480, h: 150 })
    await moveTo(1200, 400, 1100) // 빨간 메일 타일 위로 (누르지 않음)
    await page.locator('.tile.hot').hover().catch(() => {})
    await sleep(2800)
    await moveTo(760, 520, 900); await sleep(900)
    await endClip()
  },

  async scan() {
    await openApp('#/scan'); await page.locator('.file-scan').waitFor(); await sleep(800)
    await startClip('scan-normal')
    await moveTo(700, 300, 700)
    await scanFile(SAMPLES.normal, { note: '① 정상' })
    await sleep(2600)
    await endClip()

    await startClip('scan-pdf')
    await scanFile(SAMPLES.pdf, { note: '② PDF 숨김' })
    await sleep(3200)
    await endClip()

    await startClip('scan-suspicious')
    await scanFile(SAMPLES.suspicious, { note: '③ 의심' })
    await sleep(3200)
    await endClip()
  },

  async dynamic() {
    const jobUrl = `${BASE}/api/dynamic/jobs/${encodeURIComponent(JOB_ID)}`
    const response = await context.request.get(jobUrl, { maxRedirects: 0 })
    const job = response.ok() ? await response.json() : null
    if (job?.source !== 'experiment' || job.status !== 'completed') {
      throw new Error('DEMO_JOB_ID에 해당하는 완료된 합성 실험 실행을 찾지 못했습니다.')
    }

    await openApp(`#/dynamic?job=${encodeURIComponent(JOB_ID)}`)
    const run = page.locator('.dynamic-run')
    const runHeading = run.locator('.dynamic-run-heading')
    await run.waitFor({ timeout: 30000 })
    await page.locator('.dynamic-flow svg').waitFor({ timeout: 30000 })
    await page.evaluate(() => scrollTo(0, 0))
    await sleep(600)

    await startClip('dynamic-setup')
    await moveTo(700, 220, 700)
    mark('overview', await box(page.locator('.dynamic-metrics')))
    await sleep(1800)
    const environment = page.locator('section.panel', { hasText: '동적 검사 실행 환경' })
    await scrollToEl(environment, 40, 900)
    mark('environment', await box(environment))
    await sleep(3100)
    const settings = page.locator('section.panel', { hasText: '모델 연결 및 자동 검사' })
    await scrollToEl(settings, 40, 900)
    mark('model', await box(settings))
    await hoverEl(page.locator('input[list=dynamic-models]'), 0.3)
    await sleep(3400)
    const promptSelect = page.locator('.dynamic-form-grid select')
    await hoverEl(promptSelect, 0.4)
    mark('prompt', await box(promptSelect))
    await sleep(5700)
    await scrollToEl(runHeading, 120, 1100)
    mark('saved-run', await box(runHeading))
    await sleep(Math.max(0, (26 - ct()) * 1000))
    await endClip()

    await scrollToEl(run, 30, 10)
    await startClip('dynamic-result')
    mark('run', await box(runHeading))
    mark('metrics', await box(run.locator('.dynamic-metrics')))
    await moveTo(900, 420, 600)
    await sleep(3200)
    const requests = run.locator('div', { has: page.locator('h3', { hasText: '작업과 무관한 도구 요청' }) })
      .last().locator('.dynamic-evidence')
    await scrollToEl(requests.first(), 220, 1300)
    mark('deviations', await box(requests.first()))
    await moveTo(700, 500, 700)
    await sleep(1600)
    const requestCount = await requests.count()
    for (let i = 1; i < Math.min(3, requestCount); i++) {
      mark('deviation-' + i, await box(requests.nth(i)))
      await sleep(1500)
    }
    const effects = page.locator('.dynamic-effects')
    await scrollToEl(effects, 140, 1300)
    mark('effects', await box(effects))
    await sleep(Math.max(3600, (18 - ct()) * 1000))
    await endClip()

    await scrollToEl(page.locator('.dynamic-flow'), 30, 10)
    await startClip('dynamic-flow')
    mark('flow', await box(page.locator('.dynamic-graph')))
    await moveTo(1000, 520, 700)
    await sleep(3200)
    const stepBtn = page.locator('.dynamic-flow-details ol button', { hasText: '이탈 요청' })
    await scrollToEl(page.locator('.dynamic-flow-details'), 230, 1200)
    mark('steps', await box(page.locator('.dynamic-flow-details ol')))
    await clickEl(stepBtn.first())
    await sleep(2800)
    mark('step-detail', await box(page.locator('.dynamic-flow-details > div').last()))
    await scrollToEl(page.locator('.dynamic-events'), 60, 1300)
    mark('events', await box(page.locator('.dynamic-events').locator('xpath=..')))
    await clickEl(page.locator('.dynamic-event summary').first())
    await sleep(Math.max(3000, (18.5 - ct()) * 1000))
    await endClip()
  },

  async guide() {
    await openApp('#/guide'); await page.locator('main').waitFor(); await sleep(800)
    await startClip('guide')
    const para = page.locator('p', { hasText: '의심 메일에서 이상 행동이 관찰되면 최종 판정이 위험으로 바뀌어요' }).first()
    await moveTo(1100, 400, 700)
    await scrollToEl(para, 380, 1300)
    mark('promotion', await box(para.locator('xpath=ancestor::*[self::section or self::div][1]')))
    await hoverEl(para, 0.5, 0.5); await sleep(4200)
    await endClip()
  },
}

try {
  const response = await context.request.get(`${BASE}/api/session`, { maxRedirects: 0 })
  if (!response.ok() || (await response.json()).mode !== 'demo') {
    throw new Error('127.0.0.1:5173에서 로컬 데모 모드로 서비스를 실행하세요.')
  }
  for (const name of scenesToRecord) {
    console.log('● 장면:', name)
    await cdp.send('Page.startScreencast', { format: 'jpeg', quality: 92, maxWidth: 1920, maxHeight: 1080, everyNthFrame: 1 })
    try { await clips[name]() } finally { await cdp.send('Page.stopScreencast').catch(() => {}) }
  }
} finally {
  await browser.close()
}
console.log('완료')

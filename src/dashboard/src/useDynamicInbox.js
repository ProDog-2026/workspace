import { useCallback, useEffect, useRef, useState } from 'react'
import { dynamic, gmail, toExperimentRow } from './api'
import { canStartDynamic, mergeDynamicJob, mergeDynamicJobs, summarizeDynamicJobs } from './dynamicState'
import { createInboxDispatcher } from './inboxDispatcher'

const SUBMISSION_ERRORS = {
  static_not_ready: '정적 검사 결과를 확인하지 못했어요.',
  not_flagged: '본문 또는 PDF 정적 검사에서 의심·위험으로 분류된 메일만 동적 검사해요.',
}

export default function useDynamicInbox(rows, setRows) {
  const [settings, setSettings] = useState(null)
  const [notice, setNotice] = useState('')
  const [progress, setProgress] = useState(null)
  const [experiments, setExperiments] = useState([])
  const [refreshError, setRefreshError] = useState(false)
  const dispatcher = useRef(null)
  const submissions = useRef(new Set())
  const updateSubmission = useCallback((row, submitting, error, job) => {
    setRows((prev) => prev?.map((current) => current.id === row.id && current.body_hash === row.body_hash
      ? { ...mergeDynamicJob(current, job), dynamicSubmitting: submitting, dynamicSubmitError: error }
      : current) ?? prev)
  }, [setRows])

  const request = useCallback(async (row, start = false) => {
    const key = `${row.id}:${row.body_hash}`
    if (submissions.current.has(key)) return
    submissions.current.add(key)
    updateSubmission(row, true, '')
    try {
      return await dynamic(`/mail/${encodeURIComponent(row.id)}${start ? '?start=true' : ''}`, { method: 'POST' })
    } finally {
      submissions.current.delete(key)
    }
  }, [updateSubmission])

  const submitted = useCallback((row, data) => {
    if (!data) return
    const error = !data.job && data.reason !== 'automatic_disabled'
      ? SUBMISSION_ERRORS[data.reason] ?? '동적 검사를 시작하지 못했어요.' : ''
    updateSubmission(row, false, error, data.job)
  }, [updateSubmission])

  const failed = useCallback((error, row, retrying = false) => {
    updateSubmission(row, false, retrying ? `${error.message} 자동으로 다시 시도합니다.` : error.message)
  }, [updateSubmission])

  const startDynamic = async (row) => {
    try { submitted(row, await request(row, true)) }
    catch (error) { failed(error, row) }
  }

  useEffect(() => {
    let active = true
    dispatcher.current = createInboxDispatcher(request, submitted, failed)
    gmail('/api/session').then(() => dynamic('/settings')).then((value) => {
      if (active) setSettings(value)
    }).catch((error) => { if (active) setNotice(error.message) })
    return () => { active = false; dispatcher.current?.close() }
  }, [request, submitted, failed])

  useEffect(() => {
    if (!rows || !settings?.settings.auto_submit) return
    const eligible = rows.filter(canStartDynamic)
    if (eligible.length && !settings.configured) {
      setNotice('의심·위험 메일의 동적 검사를 시작하려면 모델 설정을 저장하세요.')
      return
    }
    dispatcher.current?.add(eligible)
  }, [rows, settings])

  const canRefreshJobs = settings !== null || rows !== null
  useEffect(() => {
    if (!canRefreshJobs) return
    const controller = new AbortController()
    let stopped = false, timer
    const refresh = async () => {
      try {
        const { jobs } = await dynamic('/jobs', { signal: controller.signal })
        if (stopped) return
        const next = summarizeDynamicJobs(jobs)
        const uploaded = jobs.filter((job) => job.source === 'experiment').map(toExperimentRow)
        setExperiments((previous) => uploaded.length === previous.length && uploaded.every((row, i) =>
          row.id === previous[i].id && row.dynamic.updated_at === previous[i].dynamic.updated_at
        ) ? previous : uploaded)
        setProgress((previous) => {
          if (!previous) return next
          const sameCounts = next.running === previous.running && next.waiting === previous.waiting &&
            next.stopping === previous.stopping && next.unreachable === previous.unreachable
          const sameMails = next.runningMails.length === previous.runningMails.length &&
            next.runningMails.every(({ id, subject }, i) => {
              const mail = previous.runningMails[i]
              return mail.id === id && mail.subject === subject
            })
          return sameCounts && sameMails ? previous : next
        })
        setRefreshError(false)
        setRows((prev) => {
          if (!prev?.length) return prev
          const updated = prev.map((row) => mergeDynamicJobs(row, jobs))
          return updated.some((row, i) => row !== prev[i]) ? updated : prev
        })
      } catch { if (!stopped) setRefreshError(true) }
      if (!stopped) timer = setTimeout(refresh, 2000)
    }
    refresh()
    return () => { stopped = true; controller.abort(); clearTimeout(timer) }
  }, [canRefreshJobs, setRows])
  return { notice, progress, experiments, refreshError, startDynamic }
}

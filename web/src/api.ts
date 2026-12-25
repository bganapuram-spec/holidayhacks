import { useEffect, useState } from 'react'
import type { Event, Run } from './types.ts'

export async function api<T>(path: string, body?: object): Promise<T> {
  const r = await fetch(`/api/${path}`, body
    ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-PatchGate': '1' }, body: JSON.stringify(body) } : undefined)
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? `the server answered ${r.status}`)
  return r.json()
}

/** Loads something, and again every `every` milliseconds. */
export function useApi<T>(path: string, every = 0): { data?: T; error?: string; reload: () => void } {
  const [state, set] = useState<{ data?: T; error?: string }>({})
  const [n, again] = useState(0)
  useEffect(() => {
    let on = true
    const load = () => api<T>(path).then(data => on && set({ data }), e => on && set(old => ({ data: old.data, error: e.message })))
    load()
    const timer = every ? setInterval(load, every) : undefined
    return () => { on = false; clearInterval(timer) }
  }, [path, every, n])
  return { ...state, reload: () => again(x => x + 1) }
}

/** A run and its events. While it is running, new events arrive by themselves. */
export function useRun(id: string, version: number): { run?: Run; error?: string } {
  const [state, set] = useState<{ run?: Run; error?: string }>({})
  useEffect(() => {
    let on = true, source: EventSource | undefined
    const giveUp = Date.now() + 20_000
    set({})
    const load = () => api<Run>(`runs/${id}`)
    const go = () => load().then(run => {
      if (!on) return
      set({ run })
      if (!run.summary.running) return
      source = new EventSource(`/api/runs/${id}/stream?after=${run.events.length}`)
      source.onmessage = m => set(s => s.run ? { run: { ...s.run, events: [...s.run.events, JSON.parse(m.data) as Event] } } : s)
      const finish = () => { source?.close(); load().then(run => on && set({ run }), () => {}) }
      source.addEventListener('end', finish)
      source.onerror = () => { source?.close(); if (on) setTimeout(() => on && go(), 2000) }
    }, e => {
      if (!on) return
      // A run that was just started needs a moment to create its folder.
      if (e.message === 'no such run' && Date.now() < giveUp) setTimeout(() => on && go(), 700)
      else set({ error: e.message })
    })
    go()
    return () => { on = false; source?.close() }
  }, [id, version])
  return state
}

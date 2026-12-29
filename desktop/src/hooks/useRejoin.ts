import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createRetries } from '../lib/retries'
import type { LauncherStatus } from '../types/api'
import { type useLiveKit, wait } from './useLiveKit'

type Link = Pick<ReturnType<typeof useLiveKit>, 'status' | 'micOpen' | 'connect' | 'disconnect' | 'leaveWithoutAgent'>

interface Options {
  launch: LauncherStatus | null
  micOn: boolean
  openMic: () => Promise<void>
  onGiveUp: () => void
  onServerBack: () => void
}

export function useRejoin(link: Link, options: Options) {
  const [rejoining, setRejoining] = useState(false)
  const status = rejoining ? 'connecting' : link.status === 'lost' ? 'error' : link.status
  const latest = useRef(options)
  useEffect(() => { latest.current = options })
  const turn = useRef(0)
  const [retries] = useState(() => createRetries())

  const serverOutOfReach = () => {
    const server = latest.current.launch?.health?.server
    return !!server && !server.local && !server.up
  }

  const connect = async (rejoin = status !== 'disconnected') => {
    const connected = await link.connect({ rejoin })
    if (connected) retries.connected()
    return connected
  }

  const disconnect = () => {
    turn.current++
    retries.reset()
    setRejoining(false)
    return link.disconnect()
  }

  const recover = async (rejoin: boolean) => {
    const mine = ++turn.current
    const superseded = () => turn.current !== mine
    const micWasOpen = link.micOpen.current
    setRejoining(true)
    if (!rejoin) await link.disconnect()
    for (let delay = retries.next(); delay !== null; delay = retries.next()) {
      await wait(delay)
      while (!superseded() && serverOutOfReach()) await wait(1000)
      if (superseded()) return
      const connected = await connect(rejoin)
      if (superseded()) return
      if (!connected) continue
      setRejoining(false)
      if (micWasOpen && latest.current.micOn) await latest.current.openMic()
      return
    }
    if (superseded()) return
    setRejoining(false)
    latest.current.onGiveUp()
  }

  const reconnect = () => {
    retries.reset()
    return recover(false)
  }

  useLayoutEffect(() => { if (link.status === 'lost') void recover(true) }, [link.status]) // eslint-disable-line react-hooks/exhaustive-deps

  const health = options.launch?.health
  const healthBefore = useRef(health)
  useEffect(() => {
    const before = healthBefore.current
    healthBefore.current = health
    if (!health) return
    const serverDied = health.server.local && !health.server.up && before?.server.up
    const agentDied = !health.agent.up && before?.agent.ours
    if (serverDied || agentDied) link.leaveWithoutAgent()
    if (health.server.up && !before?.server.up && status === 'error') {
      retries.reset()
      void recover(true).then(() => latest.current.onServerBack())
    }
  }, [health?.server.up, health?.agent.up]) // eslint-disable-line react-hooks/exhaustive-deps

  return { status, connect, disconnect, reconnect }
}

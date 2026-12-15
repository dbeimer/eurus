// The desktop's terminal windows are viewers of Eurus's terminals, which live in the agent
// (eurus-agent/eurus/terminals; contract eurus-agent/docs/terminal.md). The room is in the orb, so
// the orb is the client: it opens a byte stream `terminal/<id>` from the agent while a window
// shows that terminal and feeds the bytes to Rust, which hands them to the window
// (src-tauri/src/app/terminal.rs). Keyboard, size and close go to the agent as RPCs, in order.
import { ParticipantKind, RoomEvent, type Room, type RpcInvocationData } from 'livekit-client'

export function registerTerminalClient(room: Room): () => void {
  const lp = room.localParticipant
  const open = new Map<string, string | null>() // id -> cwd for a new session shell
  let queue: Promise<unknown> = Promise.resolve()

  const agent = () => [...room.remoteParticipants.values()].find((p) => p.kind === ParticipantKind.AGENT)?.identity
  const rpc = async (method: string, payload: object) => {
    const to = agent()
    if (!to) throw new Error('Eurus no está en la sala')
    const reply = JSON.parse(await lp.performRpc({ destinationIdentity: to, method, payload: JSON.stringify(payload) }))
    if (reply?.error) throw new Error(reply.error)
    return reply
  }
  const inOrder = (method: string, payload: object) => {
    queue = queue.then(() => rpc(method, payload)).catch((e) => console.warn(`[terminal] ${method}:`, e))
  }
  const b64 = (bytes: Uint8Array) => {
    let bin = ''
    for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
    return btoa(bin)
  }
  const message = (id: string, text: string) =>
    window.eurus?.terminalFeed(id, b64(new TextEncoder().encode(`\r\n\x1b[2m${text}\x1b[0m\r\n`)))

  const stream = async (id: string) => {
    const topic = `terminal/${id}`
    try { room.unregisterByteStreamHandler(topic) } catch { /* none yet */ }
    room.registerByteStreamHandler(topic, async (reader) => {
      for await (const chunk of reader) window.eurus?.terminalFeed(id, b64(chunk))
    })
    const cwd = open.get(id)
    try {
      await rpc('terminalOpen', cwd ? { id, cwd } : { id })
    } catch (e) {
      message(id, `No se pudo abrir la terminal: ${(e as Error).message}`)
    }
  }

  const offAttach = window.eurus?.onTerminalAttach(({ id, cwd }) => {
    open.set(id, cwd)
    queue = queue.then(() => stream(id)) // before the window's first resize, also queued
  })
  const offDetach = window.eurus?.onTerminalDetach(({ id }) => {
    open.delete(id)
    try { room.unregisterByteStreamHandler(`terminal/${id}`) } catch { /* gone */ }
    inOrder('terminalDetach', { id })
  })
  const offOp = window.eurus?.onTerminalOp(({ method, payload }) => inOrder(method, payload))

  lp.registerRpcMethod('terminalClosed', async (data: RpcInvocationData) => {
    const { id } = JSON.parse(data.payload || '{}')
    open.delete(id)
    window.eurus?.terminalClosed(String(id))
    return '{}'
  })

  // A new agent (reconnection, fresh room): open again what the windows show.
  const onJoined = (p: { kind?: ParticipantKind }) => {
    if (p.kind === ParticipantKind.AGENT) for (const id of open.keys()) queue = queue.then(() => stream(id))
  }
  room.on(RoomEvent.ParticipantConnected, onJoined)

  return () => {
    offAttach?.()
    offDetach?.()
    offOp?.()
    room.off(RoomEvent.ParticipantConnected, onJoined)
    lp.unregisterRpcMethod('terminalClosed')
    for (const id of open.keys()) {
      try { room.unregisterByteStreamHandler(`terminal/${id}`) } catch { /* gone */ }
    }
  }
}

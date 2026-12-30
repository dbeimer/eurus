export type Reply = { ok?: boolean; code?: string; rpcError?: string }

export async function agentRpc<T = any>(method: string, payload: object = {}): Promise<(T & Reply) | null> {
  const reply = (await window.eurus?.agentRpc(method, payload).catch(() => null)) as (T & Reply) | null | undefined
  return !reply || reply.rpcError ? null : reply
}

/** 归档借阅全流程专用接口封装。 */
import { request } from './client'

export type FlowPayload = Record<string, any>

async function getJson<T>(path: string): Promise<T> {
  const response = await request(`/api/archive-flow${path}`)
  if (!response.ok) {
    let detail = `接口返回 ${response.status}`
    try {
      const data = await response.json()
      detail = data?.detail || data?.message || detail
    } catch {
      /* 忽略解析失败 */
    }
    throw new Error(detail)
  }
  return (await response.json()) as T
}

async function postJson<T>(path: string, body: FlowPayload = {}): Promise<T> {
  const response = await request(`/api/archive-flow${path}`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    throw new Error(data?.detail || data?.message || `接口返回 ${response.status}`)
  }
  // 后端业务拒绝统一以 HTTP 200 + { ok: false, code, message } 返回
  if (data && typeof data === 'object' && (data as FlowPayload).ok === false) {
    const error = new Error((data as FlowPayload).message || '业务操作未通过') as Error & {
      code?: string
    }
    error.code = (data as FlowPayload).code as string | undefined
    throw error
  }
  return data as T
}

export const archiveFlowApi = {
  state: () => getJson<FlowPayload>('/state'),
  catalog: () => getJson<FlowPayload>('/catalog'),
  reports: () => getJson<FlowPayload>('/reports'),
  report: (reportNo: string) => getJson<FlowPayload>(`/reports/${encodeURIComponent(reportNo)}`),
  tasks: () => getJson<FlowPayload>('/external-tasks'),
  task: (taskRef: string) => getJson<FlowPayload>(`/external-tasks/${encodeURIComponent(taskRef)}`),
  loans: (taskNo?: string) =>
    getJson<FlowPayload>(`/loans${taskNo ? `?task_no=${encodeURIComponent(taskNo)}` : ''}`),
  loan: (loanRef: string) => getJson<FlowPayload>(`/loans/${encodeURIComponent(loanRef)}`),
  createLoan: (body: FlowPayload) => postJson<FlowPayload>('/loans', body),
  claimLoan: (loanRef: string, body: FlowPayload = {}) =>
    postJson<FlowPayload>(`/loans/${encodeURIComponent(loanRef)}/claim`, body),
  returnLoan: (loanRef: string, body: FlowPayload = {}) =>
    postJson<FlowPayload>(`/loans/${encodeURIComponent(loanRef)}/return`, body),
  backups: () => getJson<FlowPayload>('/backups'),
  applyBackup: (body: FlowPayload) => postJson<FlowPayload>('/backups', body),
  completeBackup: (backupNo: string, body: FlowPayload = {}) =>
    postJson<FlowPayload>(`/backups/${encodeURIComponent(backupNo)}/complete`, body),
  confirmations: () => getJson<FlowPayload>('/confirmations'),
  deliverConfirmation: (confirmNo: string, body: FlowPayload = {}) =>
    postJson<FlowPayload>(`/confirmations/${encodeURIComponent(confirmNo)}/deliver`, body),
  setBlockConfirmation: (blocked: boolean) =>
    postJson<FlowPayload>('/controls/confirmation-block', { blocked }),
  releaseVersion: (reportNo: string, version: string, body: FlowPayload = {}) =>
    postJson<FlowPayload>(
      `/reports/${encodeURIComponent(reportNo)}/versions/${encodeURIComponent(version)}/release`,
      body,
    ),
  sendFromReport: (reportNo: string, body: FlowPayload) =>
    postJson<FlowPayload>(`/reports/${encodeURIComponent(reportNo)}/send`, body),
  sendOrders: () => getJson<FlowPayload>('/send-orders'),
  retrySend: (sendNo: string, body: FlowPayload = {}) =>
    postJson<FlowPayload>(`/send-orders/${encodeURIComponent(sendNo)}/retry`, body),
  deliveries: () => getJson<FlowPayload>('/deliveries'),
}

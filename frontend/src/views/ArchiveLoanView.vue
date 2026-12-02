<template>
  <section class="page archive-loan-page" data-testid="archive-loan-page">
    <header class="page-head">
      <div>
        <h2>归档借阅单 · 备份回执与外检补发</h2>
        <p class="page-desc">
          归档员分别办理<strong>归档备份</strong>与<strong>借阅登记</strong>，凭归档备份回执核对完整副本；
          报告室按版本核对回执后批准发布，第四张图作为同一外检任务的补充材料发往同一收件方；
          旧版三张图的借阅与新版补发分别办理、互不改写。
        </p>
      </div>
      <div class="page-actions">
        <label class="auto-refresh">
          <input type="checkbox" v-model="autoRefresh" data-testid="auto-refresh" />
          3 秒自动刷新
        </label>
        <button class="btn" data-testid="reload-state" type="button" :disabled="loading" @click="reload()">
          {{ loading ? '刷新中…' : '刷新状态' }}
        </button>
        <button class="btn primary" data-testid="open-loan-create" type="button" @click="openCreateLoan">
          新增借阅登记
        </button>
      </div>
    </header>

    <p v-if="error" class="banner error" role="alert" data-testid="page-error">{{ error }}</p>
    <p v-if="notice" class="banner" :class="notice.ok ? 'ok' : 'warn'" role="status" data-testid="action-notice">
      {{ notice.text }}
      <button class="banner-close" type="button" aria-label="关闭提示" @click="notice = null">×</button>
    </p>

    <!-- 指标卡 -->
    <div class="stat-row">
      <article class="stat-card" data-testid="stat-loans">
        <span class="stat-label">归档借阅单</span>
        <strong class="stat-value">{{ state?.loans?.length ?? 0 }}</strong>
      </article>
      <article class="stat-card" data-testid="stat-borrowing">
        <span class="stat-label">借阅中（已领用未还）</span>
        <strong class="stat-value">{{ borrowingCount }}</strong>
      </article>
      <article class="stat-card" data-testid="stat-returned">
        <span class="stat-label">已归还</span>
        <strong class="stat-value">{{ returnedCount }}</strong>
      </article>
      <article class="stat-card" data-testid="stat-receipts">
        <span class="stat-label">归档备份回执</span>
        <strong class="stat-value">{{ completedBackups.length }}</strong>
      </article>
      <article class="stat-card" data-testid="stat-pending-sends">
        <span class="stat-label">待交付发送单</span>
        <strong class="stat-value">{{ pendingSends.length }}</strong>
      </article>
      <article class="stat-card" data-testid="stat-d4-received">
        <span class="stat-label">外检已收第四张图</span>
        <strong class="stat-value">{{ d4Deliveries.length }}</strong>
      </article>
    </div>

    <!-- 业务链路指引 -->
    <div class="flow-strip" data-testid="flow-strip">
      <span class="flow-node">① A4 旧版三张图已备份出回执</span>
      <span class="flow-arrow">→</span>
      <span class="flow-node">② 外检登记旧版借阅单 · 凭原单领用 · 还件</span>
      <span class="flow-arrow">→</span>
      <span class="flow-node">③ 归档员申请并办妥 A5 新版备份（四张图+回执）</span>
      <span class="flow-arrow">→</span>
      <span class="flow-node">④ 报告室核对本版回执批准发布</span>
      <span class="flow-arrow">→</span>
      <span class="flow-node">⑤ 第四张图发送同一外检收件方（幂等/可重试）</span>
      <span class="flow-arrow">→</span>
      <span class="flow-node">⑥ 补送接入确认 · 报告端对齐</span>
    </div>

    <div class="console-grid">
      <!-- 左列：报告版本/备份/发布发送 + 借阅单 -->
      <div class="console-main">
        <!-- 报告版本与归档备份 -->
        <section class="panel" data-testid="backup-panel">
          <div class="panel-head">
            <h3>勘察报告版本 · 归档备份回执 · 发布核对</h3>
            <span class="panel-sub">{{ report?.report_no }}《{{ report?.report_title }}》</span>
          </div>

          <div v-for="card in versionCards" :key="card.ver.version" class="version-card"
               :data-testid="`version-card-${card.ver.version}`" :data-version="card.ver.version">
            <div class="version-head">
              <div>
                <strong>{{ card.ver.version_label }}</strong>
                <span class="badge" :class="badgeClass(card.ver.status)">{{ card.ver.status }}</span>
                <span v-if="card.ver.release_check?.receipt_no" class="check-line">
                  发布核对回执 {{ card.ver.release_check.receipt_no }}
                </span>
              </div>
              <div class="version-actions">
                <button v-if="!card.backup || card.backup?.status === '备份中'"
                        class="btn small" type="button"
                        :data-testid="`apply-backup-${card.ver.version}`"
                        :disabled="busyKey === `apply-${card.ver.version}`"
                        @click="applyBackup(card.ver.version)">
                  {{ card.backup ? '备份处理中（重复申请不新建）' : '归档员申请备份新版' }}
                </button>
                <button v-if="card.backup && card.backup.status === '备份中'"
                        class="btn primary small" type="button"
                        :data-testid="`complete-backup-${card.backup.backup_no}`"
                        :disabled="busyKey === `complete-${card.backup.backup_no}`"
                        @click="completeBackup(card.backup)">
                  办理备份完成 · 出归档回执
                </button>
                <button class="btn accent small" type="button"
                        :data-testid="`release-${card.ver.version}`"
                        :disabled="busyKey === `release-${card.ver.version}`"
                        @click="releaseVersion(card.ver)">
                  {{ card.ver.released ? '已批准发布（重复核对）' : '批准发布（核对本版回执）' }}
                </button>
              </div>
            </div>

            <div class="drawing-chips" data-testid="drawing-list">
              <span v-for="d in card.ver.drawings" :key="d.drawing_id"
                    class="drawing-chip" :class="{ new: d.is_new }"
                    :data-testid="`drawing-${d.drawing_id}`">
                {{ d.drawing_no }} {{ d.name }}
                <em v-if="d.is_new">新增第四张</em>
              </span>
            </div>

            <div class="backup-meta">
              <template v-if="card.backup">
                <span>备份单：<code>{{ card.backup.backup_no }}</code></span>
                <span>备份状态：
                  <span class="badge" :class="badgeClass(card.backup.status)">
                    {{ card.backup.status }}
                  </span>
                </span>
                <span v-if="card.backup.receipt_no" data-testid="backup-receipt">
                  归档备份回执：<code class="receipt-no">{{ card.backup.receipt_no }}</code>
                  （{{ card.backup.archive_detail?.drawing_count }} 张图）
                </span>
                <span v-else class="muted">尚无回执：处理中的申请不能放行发送/发布</span>
              </template>
              <span v-else class="muted">该版本尚无备份记录</span>
              <span class="access-line">
                报告端接入：
                <span class="badge"
                      :class="card.access === '已接入' ? 'badge-done' : 'badge-pending'"
                      :data-testid="`access-${card.ver.version}`">
                  {{ card.access }}
                </span>
                <template v-if="card.confirmation">
                  （确认单 {{ card.confirmation.confirm_no }} ·
                  {{ card.confirmation.status }}）
                  <button v-if="card.confirmation.status !== '已送达'"
                          class="link" type="button"
                          :data-testid="`deliver-confirm-${card.confirmation.confirm_no}`"
                          @click="deliverConfirmation(card.confirmation)">
                    补送原接入确认
                  </button>
                </template>
              </span>
            </div>
          </div>

          <!-- 通道拦截控制 + 发布详情发送 -->
          <div class="send-box" data-testid="send-box">
            <label class="block-switch">
              <input type="checkbox" data-testid="block-confirmation"
                     :checked="!!state?.controls?.confirmation_channel_blocked"
                     @change="toggleBlock(($event.target as HTMLInputElement).checked)" />
              <span>拦截报告端接入确认通道（制造“归档已完成 / 报告端仍待备份”的冲突；之后可原样补送）</span>
            </label>

            <h4>发布详情 · 提交第四张图外检发送（报告员同一个发送动作）</h4>
            <div class="analysis-form">
              <label>外检任务
                <select v-model="sendForm.task_no" data-testid="send-task">
                  <option v-for="t in state?.external_tasks ?? []" :key="t.task_no" :value="t.task_no">
                    {{ t.task_no }} · {{ t.task_name }}
                  </option>
                </select>
              </label>
              <label>发布版本
                <select v-model="sendForm.version" data-testid="send-version"
                        @change="onSendVersionChange">
                  <option v-for="v in report?.versions ?? []" :key="v.version" :value="v.version">
                    {{ v.version }}（{{ v.drawings.length }} 张图）
                  </option>
                </select>
              </label>
              <label>发送图纸
                <select v-model="sendForm.drawing_id" data-testid="send-drawing">
                  <option v-for="d in sendDrawings" :key="d.drawing_id" :value="d.drawing_id">
                    {{ d.drawing_no }} {{ d.name }}<template v-if="d.is_new">（第四张）</template>
                  </option>
                </select>
              </label>
              <label>报告员
                <input v-model="sendForm.actor" data-testid="send-actor" placeholder="报告员" />
              </label>
              <button class="btn primary" type="button" data-testid="submit-send-d4"
                      :disabled="busyKey === 'send'" @click="submitSend">
                提交外检发送
              </button>
            </div>
            <p class="hint">
              发送接口会直接向归档查验<strong>同一发布版本已办妥</strong>的备份回执：
              旧备份或处理中申请一律拒绝；备份齐备时实际把图纸与新版编号交到该任务的收件记录，
              并在发送回执上关联实际使用的备份。重复点击/重试按同一发送编号幂等。
            </p>
          </div>
        </section>

        <!-- 归档借阅单列表 -->
        <section class="panel" data-testid="loan-panel">
          <div class="panel-head">
            <h3>归档借阅单（借阅登记列表）</h3>
            <span class="panel-sub">登记与备份分别办理；重投同一登记不另开单</span>
          </div>
          <div class="loan-list" data-testid="loan-list">
            <article v-for="loan in state?.loans ?? []" :key="loan.loan_no" class="loan-card"
                     :data-testid="`loan-row-${loan.loan_no}`" :data-status="loan.status">
              <div class="loan-card-head">
                <strong class="loan-no">{{ loan.loan_no }}</strong>
                <span class="badge" :class="badgeClass(loan.status)">{{ loan.status }}</span>
                <span class="muted">{{ loan.created_at }}</span>
              </div>
              <div class="loan-grid">
                <span><label>外检任务</label>{{ loan.task_no }}（{{ loan.recipient_name }}）</span>
                <span><label>报告版本</label>{{ loan.report_no }} · {{ loan.version }} 旧版整套</span>
                <span><label>图纸</label>{{ loan.drawing_count }} 张：{{ loan.drawing_nos.join('、') }}</span>
                <span><label>登记申请人</label>{{ loan.applicant }}</span>
                <span><label>实际借阅人</label>{{ loan.borrower || '—（待领用）' }}</span>
                <span><label>领用单</label>{{ loan.claim?.pickup_no || '—' }}</span>
                <span><label>还件单</label>{{ loan.return_record?.return_no || '—' }}</span>
                <span><label>备份回执</label>
                  {{ loan.backup_receipts?.map((r: any) => r.receipt_no).join('、') || loan.claim?.backup_receipt_no || '—' }}
                </span>
              </div>
              <div class="loan-actions">
                <button class="link" type="button" :data-testid="`loan-detail-${loan.loan_no}`"
                        @click="openDetail(loan)">查看详情 / 回执核对</button>
                <button v-if="loan.status === '已登记'" class="btn small primary" type="button"
                        :data-testid="`claim-${loan.loan_no}`"
                        @click="openClaim(loan)">凭原单领用</button>
                <button v-if="loan.status === '已领用'" class="btn small" type="button"
                        :data-testid="`return-${loan.loan_no}`"
                        :disabled="busyKey === `return-${loan.loan_no}`"
                        @click="returnLoan(loan)">办理还件（仅结束本次借阅）</button>
                <span v-if="loan.status === '已归还'" class="muted">已还件，借阅人与图纸/两版回执仍可查</span>
              </div>
            </article>
            <p v-if="!(state?.loans?.length)" class="empty-state">
              暂无借阅单 —— 点击右上角「新增借阅登记」，从借阅登记列表申请 A4 旧版三张图。
            </p>
          </div>
        </section>
      </div>

      <!-- 右列：外检收件 / 发送台账 / 确认台账 / 审计 -->
      <div class="console-side">
        <section class="panel" data-testid="task-inbox-panel">
          <div class="panel-head"><h3>外检任务收件记录</h3></div>
          <div v-for="task in state?.external_tasks ?? []" :key="task.task_no" class="task-card"
               data-testid="task-inbox">
            <div class="task-title"><strong>{{ task.task_no }}</strong> {{ task.task_name }}</div>
            <div class="recipient-box">
              <div><label>同一收件方</label>{{ task.recipient.name }}（{{ task.recipient.role }}）</div>
              <div>{{ task.recipient.org }} · {{ task.recipient.contact }}</div>
              <div class="muted">{{ task.recipient.address }}</div>
            </div>
            <table class="mini-table" data-testid="inbox-table">
              <thead><tr><th>交付单/发送编号</th><th>版本·图纸</th><th>关联备份回执</th><th>送达时间</th></tr></thead>
              <tbody>
                <tr v-for="d in task.inbox" :key="d.delivery_no"
                    :data-testid="`delivery-${d.delivery_no}`">
                  <td>
                    <code>{{ d.delivery_no }}</code><br />
                    <span class="muted">{{ d.send_no }} → {{ d.recipient_name }}</span>
                  </td>
                  <td>{{ d.version }}<br />{{ d.drawing_nos.join('、') }}</td>
                  <td><code class="receipt-no">{{ d.receipt_no }}</code></td>
                  <td>{{ d.delivered_at }}</td>
                </tr>
                <tr v-if="!task.inbox.length">
                  <td colspan="4" class="empty-state">材料待交付时，收件方读不到第四张图</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section class="panel" data-testid="send-orders-panel">
          <div class="panel-head"><h3>外检发送单台账</h3></div>
          <table class="mini-table">
            <thead><tr><th>发送编号</th><th>版本/图纸</th><th>状态</th><th>备份回执</th><th>操作</th></tr></thead>
            <tbody>
              <tr v-for="o in state?.send_orders ?? []" :key="o.send_no"
                  :data-testid="`send-row-${o.send_no}`">
                <td><code>{{ o.send_no }}</code><br /><span class="muted">重试 {{ o.retry_count }} 次</span></td>
                <td>{{ o.version }}<br />{{ o.drawing_no }}</td>
                <td><span class="badge" :class="badgeClass(o.status)">{{ o.status }}</span>
                    <div v-if="o.last_message" class="err-mini">{{ o.last_message }}</div></td>
                <td><code>{{ o.gate?.receipt_no || '—' }}</code><br />
                    <span v-if="o.delivery_no" class="muted">交付 {{ o.delivery_no }}</span></td>
                <td>
                  <button class="link" type="button"
                          :data-testid="`retry-send-${o.send_no}`"
                          :disabled="busyKey === `retry-${o.send_no}`"
                          @click="retrySend(o)">同编号重试</button>
                </td>
              </tr>
              <tr v-if="!(state?.send_orders?.length)">
                <td colspan="5" class="empty-state">尚未提交外检发送</td>
              </tr>
            </tbody>
          </table>
        </section>

        <section class="panel" data-testid="confirmations-panel">
          <div class="panel-head"><h3>报告端接入确认</h3></div>
          <table class="mini-table">
            <thead><tr><th>确认编号/版本</th><th>状态/报告端</th><th>操作</th></tr></thead>
            <tbody>
              <tr v-for="c in state?.confirmations ?? []" :key="c.confirm_no"
                  :data-testid="`confirm-row-${c.confirm_no}`">
                <td><code>{{ c.confirm_no }}</code><br />{{ c.version }} ·
                    <code class="receipt-no">{{ c.receipt_no }}</code></td>
                <td>
                  <span class="badge" :class="badgeClass(c.status)">{{ c.status }}</span><br />
                  <span class="muted">报告端：{{ accessStatus(c.version) }}</span>
                </td>
                <td>
                  <button v-if="c.status !== '已送达'" class="link" type="button"
                          :data-testid="`deliver-confirm-side-${c.confirm_no}`"
                          @click="deliverConfirmation(c)">补送确认</button>
                  <span v-else class="muted">已送达</span>
                </td>
              </tr>
            </tbody>
          </table>
        </section>

        <section class="panel" data-testid="audit-panel">
          <div class="panel-head"><h3>办理审计轨迹</h3></div>
          <ul class="audit-list">
            <li v-for="(a, i) in state?.audit_log ?? []" :key="i">
              <span class="audit-at">{{ a.at }}</span>
              <span class="audit-action">{{ a.action }}</span>
              <span class="audit-detail">{{ a.detail }}</span>
            </li>
          </ul>
        </section>
      </div>
    </div>

    <!-- 新增借阅登记弹窗 -->
    <div v-if="showLoanCreate" class="modal-backdrop" data-testid="loan-create-modal">
      <form class="modal wide-modal" @submit.prevent="submitLoan">
        <h3>新增归档借阅登记（申请 A4 旧版整套图纸）</h3>
        <div class="form-grid">
          <label class="create-field"><span>外检任务</span>
            <select v-model="loanForm.task_no" data-testid="loan-field-task">
              <option v-for="t in state?.external_tasks ?? []" :key="t.task_no" :value="t.task_no">
                {{ t.task_no }} · 收件方 {{ t.recipient.name }}
              </option>
            </select>
          </label>
          <label class="create-field"><span>报告编号</span>
            <select v-model="loanForm.report_no" data-testid="loan-field-report">
              <option v-for="r in state?.reports ?? []" :key="r.report_no" :value="r.report_no">
                {{ r.report_no }} {{ r.report_title }}
              </option>
            </select>
          </label>
          <label class="create-field"><span>借阅版本（旧版三张图）</span>
            <select v-model="loanForm.version" data-testid="loan-field-version">
              <option v-for="v in (state?.reports?.[0]?.versions ?? [])" :key="v.version" :value="v.version">
                {{ v.version }} · {{ v.drawings.length }} 张
              </option>
            </select>
          </label>
          <label class="create-field"><span>借阅申请人（外检人员）</span>
            <input v-model="loanForm.applicant" data-testid="loan-field-applicant" required />
          </label>
        </div>
        <p class="hint">同一任务/报告/版本/申请人重复提交将合并为同一个借阅单；领用与还件在列表行办理。</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showLoanCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-loan" type="submit" :disabled="busyKey === 'create-loan'">
            {{ busyKey === 'create-loan' ? '提交中…' : '提交借阅登记' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 领用弹窗 -->
    <div v-if="claimTarget" class="modal-backdrop" data-testid="claim-modal" @click.self="claimTarget = null">
      <form class="modal" @submit.prevent="confirmClaim">
        <h3>凭原单领用 —— {{ claimTarget.loan_no }}</h3>
        <p class="hint">
          系统将核验 {{ claimTarget.report_no }} {{ claimTarget.version }} 整套
          {{ claimTarget.drawing_count }} 张图纸与归档备份回执一致后发出领用单；重复领用返回同一领用单。
        </p>
        <label class="create-field"><span>实际借阅人</span>
          <input v-model="claimBorrower" data-testid="claim-borrower" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="claimTarget = null">取消</button>
          <button class="btn primary" data-testid="confirm-claim" type="submit"
                  :disabled="busyKey === `claim-${claimTarget.loan_no}`">确认领用</button>
        </div>
      </form>
    </div>

    <!-- 借阅单详情弹窗 -->
    <div v-if="detailLoan" class="modal-backdrop" data-testid="loan-detail-modal" @click.self="detailLoan = null">
      <div class="modal wide-modal">
        <h3>归档借阅单详情 —— {{ detailLoan.loan_no }}</h3>
        <div class="detail-grid">
          <div class="detail-field"><label>状态</label><span class="badge" :class="badgeClass(detailLoan.status)">{{ detailLoan.status }}</span></div>
          <div class="detail-field"><label>外检任务 / 收件方</label>
            <span>{{ detailLoan.task_no }} · {{ detailLoan.recipient_name }}（{{ detailLoan.recipient_snapshot?.org }}）</span></div>
          <div class="detail-field"><label>报告 / 版本</label><span>{{ detailLoan.report_no }} · {{ detailLoan.version_label }}</span></div>
          <div class="detail-field"><label>申请人 / 实际借阅人</label>
            <span>{{ detailLoan.applicant }} / {{ detailLoan.borrower || '—' }}</span></div>
          <div class="detail-field"><label>领用单</label><span>{{ detailLoan.claim?.pickup_no || '—' }}（{{ detailLoan.claim?.claimed_at || '' }}）</span></div>
          <div class="detail-field"><label>还件单</label><span>{{ detailLoan.return_record?.return_no || '—' }}（{{ detailLoan.return_record?.returned_at || '' }}）</span></div>
        </div>
        <h4>本单冻结的图纸清单（登记版本整套，不跨版本拼图）</h4>
        <div class="drawing-chips">
          <span v-for="d in detailLoan.drawings" :key="d.drawing_id" class="drawing-chip">
            {{ d.drawing_no }} {{ d.name }}
          </span>
        </div>
        <div v-if="detailLoan.claim?.copy_check" class="copy-check" data-testid="copy-check">
          <strong>完整副本核验：</strong>{{ detailLoan.claim.copy_check }}
        </div>
        <h4>两版归档备份回执（还件后仍可查实际报告编号与包含图纸）</h4>
        <table class="mini-table">
          <thead><tr><th>版本</th><th>备份单</th><th>回执编号</th><th>图纸数</th><th>图纸</th></tr></thead>
          <tbody>
            <tr v-for="r in detailLoan.backup_receipts ?? []" :key="r.backup_no">
              <td>{{ r.version }}（{{ r.version_label }}）</td>
              <td><code>{{ r.backup_no }}</code></td>
              <td><code class="receipt-no">{{ r.receipt_no }}</code></td>
              <td>{{ r.drawing_count }}</td>
              <td>{{ (r.drawing_nos ?? []).join('、') }}</td>
            </tr>
          </tbody>
        </table>
        <h4>办理轨迹</h4>
        <ul class="history-list">
          <li v-for="(h, i) in detailLoan.history ?? []" :key="i">
            <span class="audit-at">{{ h.at }}</span> <strong>{{ h.action }}</strong>：{{ h.detail }}
          </li>
        </ul>
        <div class="page-actions">
          <button class="btn" type="button" @click="detailLoan = null">关闭</button>
        </div>
      </div>
    </div>

    <footer class="page-foot">
      <span>归档借阅全流程控制台 · 数据持久化于后端流程文档，重启后编号与收件方保持</span>
      <span v-if="loading" class="muted">加载中…</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { archiveFlowApi } from '@/api/archive-flow'

type Doc = Record<string, any>

const state = ref<Doc | null>(null)
const loading = ref(false)
const error = ref('')
const notice = ref<{ ok: boolean; text: string } | null>(null)
const autoRefresh = ref(true)
const busyKey = ref('')
let timer: ReturnType<typeof setInterval> | undefined

const showLoanCreate = ref(false)
const loanForm = ref({
  task_no: 'WJ-2026-031',
  report_no: 'KC-2026-018',
  version: 'A4',
  applicant: '陈外检（外检人员）',
})

const claimTarget = ref<Doc | null>(null)
const claimBorrower = ref('李借阅（借阅员）')
const detailLoan = ref<Doc | null>(null)

const sendForm = ref({
  task_no: 'WJ-2026-031',
  version: 'A5',
  drawing_id: 'A5-TU-04',
  actor: '报告员-王报告',
})

const report = computed<Doc | null>(() => state.value?.reports?.[0] ?? null)

const completedBackups = computed<Doc[]>(() =>
  (state.value?.backups ?? []).filter((b: Doc) => b.status === '已完成' && b.receipt_no),
)
const pendingSends = computed<Doc[]>(() =>
  (state.value?.send_orders ?? []).filter((o: Doc) => o.status !== '已交付'),
)
const d4Deliveries = computed<Doc[]>(() =>
  (state.value?.deliveries ?? []).filter((d: Doc) => (d.drawing_ids ?? []).includes('A5-TU-04')),
)
const borrowingCount = computed(() =>
  (state.value?.loans ?? []).filter((l: Doc) => l.status === '已领用').length,
)
const returnedCount = computed(() =>
  (state.value?.loans ?? []).filter((l: Doc) => l.status === '已归还').length,
)
const sendDrawings = computed<Doc[]>(() => {
  const ver = (report.value?.versions ?? []).find((v: Doc) => v.version === sendForm.value.version)
  return ver?.drawings ?? []
})

const versionCards = computed(() =>
  (report.value?.versions ?? []).map((ver: Doc) => ({
    ver,
    backup: backupOf(ver.version),
    confirmation: confirmationOf(ver.version),
    access: accessStatus(ver.version),
  })),
)

function badgeClass(status: string): string {
  const map: Record<string, string> = {
    已发布: 'badge-done',
    已完成: 'badge-done',
    已送达: 'badge-done',
    已归还: 'badge-done',
    已领用: 'badge-active',
    已登记: 'badge-pending',
    备份中: 'badge-progress',
    待核验: 'badge-pending',
    待交付: 'badge-pending',
    拦截未送达: 'badge-abnormal',
    待备份: 'badge-pending',
  }
  return map[status] ?? 'badge-pending'
}

function backupOf(version: string): Doc | null {
  return (state.value?.backups ?? [])
    .filter((b: Doc) => b.version === version)
    .sort((a: Doc, b: Doc) => (b.applied_at || '').localeCompare(a.applied_at || ''))[0] ?? null
}

function confirmationOf(version: string): Doc | null {
  return (state.value?.confirmations ?? [])
    .filter((c: Doc) => c.version === version)
    .sort((a: Doc, b: Doc) => (b.created_at || '').localeCompare(a.created_at || ''))[0] ?? null
}

function accessStatus(version: string): string {
  return state.value?.report_access?.[report.value?.report_no]?.[version]?.access_status ?? '待备份'
}

async function reload(silent = false): Promise<void> {
  if (!silent) loading.value = true
  error.value = ''
  try {
    state.value = await archiveFlowApi.state()
    if (detailLoan.value) {
      const fresh = await archiveFlowApi.loan(detailLoan.value.loan_no).catch(() => null)
      if (fresh?.item) detailLoan.value = fresh.item
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '流程状态读取失败'
  } finally {
    loading.value = false
  }
}

async function runAction(key: string, fn: () => Promise<Doc>, successText?: string): Promise<void> {
  busyKey.value = key
  error.value = ''
  try {
    const result = await fn()
    notice.value = { ok: true, text: successText || result?.message || '操作已完成' }
    await reload(true)
  } catch (e) {
    const text = e instanceof Error ? e.message : '操作失败'
    notice.value = { ok: false, text }
  } finally {
    busyKey.value = ''
  }
}

function openCreateLoan(): void {
  loanForm.value = {
    task_no: state.value?.external_tasks?.[0]?.task_no ?? 'WJ-2026-031',
    report_no: report.value?.report_no ?? 'KC-2026-018',
    version: 'A4',
    applicant: '陈外检（外检人员）',
  }
  showLoanCreate.value = true
}

async function submitLoan(): Promise<void> {
  await runAction('create-loan', async () => {
    const r = await archiveFlowApi.createLoan({ ...loanForm.value })
    showLoanCreate.value = false
    return r
  }, '借阅登记已提交：重投同一登记会合并为同一个借阅单')
}

function openClaim(loan: Doc): void {
  claimTarget.value = loan
  claimBorrower.value = '李借阅（借阅员）'
}

async function confirmClaim(): Promise<void> {
  if (!claimTarget.value) return
  const loanNo = claimTarget.value.loan_no
  await runAction(`claim-${loanNo}`, async () => {
    const r = await archiveFlowApi.claimLoan(loanNo, { claimed_by: claimBorrower.value })
    claimTarget.value = null
    return r
  }, '领用完成：已核验实际完整副本并发出领用单')
}

async function returnLoan(loan: Doc): Promise<void> {
  await runAction(`return-${loan.loan_no}`, () =>
    archiveFlowApi.returnLoan(loan.loan_no, { returned_by: '李借阅（借阅员）' }),
  '还件完成：仅结束本次借阅，备份回执与借阅记录保留可查')
}

async function openDetail(loan: Doc): Promise<void> {
  detailLoan.value = loan
  const fresh = await archiveFlowApi.loan(loan.loan_no).catch(() => null)
  if (fresh?.item) detailLoan.value = fresh.item
}

async function applyBackup(version: string): Promise<void> {
  await runAction(`apply-${version}`, () =>
    archiveFlowApi.applyBackup({
      report_no: report.value?.report_no,
      version,
      applied_by: '林归档（归档员）',
    }), '备份申请已提交：处理中，完成后才生成归档备份回执')
}

async function completeBackup(backup: Doc): Promise<void> {
  await runAction(`complete-${backup.backup_no}`, () =>
    archiveFlowApi.completeBackup(backup.backup_no), '备份已完成：归档详情可查全部图纸与归档备份回执')
}

async function toggleBlock(blocked: boolean): Promise<void> {
  await runAction('block', () => archiveFlowApi.setBlockConfirmation(blocked),
    blocked ? '接入确认通道已拦截：报告端将保持待备份' : '接入确认通道已恢复')
}

async function deliverConfirmation(c: Doc): Promise<void> {
  await runAction(`confirm-${c.confirm_no}`, () =>
    archiveFlowApi.deliverConfirmation(c.confirm_no), '原接入确认已补送：报告端接入状态已对齐')
}

async function releaseVersion(ver: Doc): Promise<void> {
  await runAction(`release-${ver.version}`, () =>
    archiveFlowApi.releaseVersion(report.value?.report_no as string, ver.version, {
      actor: '勘察报告室-周审定',
    }), `已批准发布 ${ver.version}：发布核对通过本版归档备份回执`)
}

function onSendVersionChange(): void {
  const drawings = sendDrawings.value
  const newest = drawings.find((d: Doc) => d.is_new) ?? drawings[drawings.length - 1]
  if (newest) sendForm.value.drawing_id = newest.drawing_id
}

async function submitSend(): Promise<void> {
  busyKey.value = 'send'
  error.value = ''
  try {
    const result = await archiveFlowApi.sendFromReport(report.value?.report_no as string, {
      task_no: sendForm.value.task_no,
      version: sendForm.value.version,
      drawing_id: sendForm.value.drawing_id,
      actor: sendForm.value.actor,
    })
    notice.value = { ok: true, text: result.message || '第四张图已发送并进入外检收件记录' }
  } catch (e) {
    notice.value = { ok: false, text: e instanceof Error ? e.message : '发送失败' }
  } finally {
    busyKey.value = ''
    await reload(true)
  }
}

async function retrySend(order: Doc): Promise<void> {
  await runAction(`retry-${order.send_no}`, () => archiveFlowApi.retrySend(order.send_no),
    '同编号重试完成：幂等，不会另开交付')
}

onMounted(() => {
  void reload()
  timer = setInterval(() => {
    if (autoRefresh.value) void reload(true)
  }, 3000)
})

onUnmounted(() => {
  if (timer) clearInterval(timer)
})
</script>

<style scoped>
.archive-loan-page { max-width: 1560px; }
.auto-refresh { display: flex; align-items: center; gap: 6px; font-size: 13px; color: var(--muted); }
.banner { padding: 10px 14px; border-radius: 8px; font-size: 13px; display: flex; justify-content: space-between; gap: 12px; align-items: center; }
.banner.ok { background: #e7f6ec; border: 1px solid #b7e0c4; color: #166534; }
.banner.warn, .banner.error { background: #fdecec; border: 1px solid #f3c2c2; color: #b42318; }
.banner-close { border: none; background: transparent; font-size: 18px; cursor: pointer; color: inherit; }
.flow-strip { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; margin: 14px 0; font-size: 12.5px; color: #344e40; }
.flow-node { background: #e6ede7; border-radius: 999px; padding: 5px 12px; white-space: nowrap; }
.flow-arrow { color: #708c70; font-weight: 700; }
.console-grid { display: grid; grid-template-columns: minmax(0, 1.55fr) minmax(360px, 1fr); gap: 14px; align-items: start; }
.console-main, .console-side { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.panel { background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }
.panel-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; margin-bottom: 10px; flex-wrap: wrap; }
.panel-head h3 { margin: 0; font-size: 16px; color: #193e32; }
.panel-sub { font-size: 12px; color: var(--muted); }
.version-card { border: 1px solid var(--border); border-radius: 10px; padding: 12px; margin-bottom: 12px; background: #fbfdfb; }
.version-card:last-child { margin-bottom: 0; }
.version-head { display: flex; justify-content: space-between; gap: 10px; align-items: flex-start; flex-wrap: wrap; }
.version-head strong { font-size: 14px; margin-right: 8px; }
.version-actions { display: flex; gap: 6px; flex-wrap: wrap; }
.btn.small { min-height: 32px; padding: 4px 10px; font-size: 12.5px; }
.btn.accent { background: #175849; border-color: #175849; color: #fff; }
.check-line { font-size: 12px; color: #166534; margin-left: 8px; }
.drawing-chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 10px 0; }
.drawing-chip { font-size: 12px; background: #eef3ef; border: 1px solid #cfdbd5; border-radius: 6px; padding: 4px 8px; color: #234; }
.drawing-chip.new { background: #fff4e0; border-color: #e0b36b; color: #8a5a12; font-weight: 600; }
.drawing-chip em { font-style: normal; margin-left: 6px; background: #d97706; color: #fff; border-radius: 4px; padding: 0 5px; font-size: 10px; }
.backup-meta { display: flex; flex-wrap: wrap; gap: 6px 16px; font-size: 12.5px; color: #374151; align-items: center; }
.backup-meta label, .loan-grid label, .recipient-box label, .detail-field label { display: block; font-size: 11px; color: var(--muted); }
.receipt-no { color: #166534; font-weight: 700; }
.access-line { display: inline-flex; align-items: center; gap: 6px; }
.send-box { margin-top: 12px; border-top: 1px dashed var(--border); padding-top: 12px; }
.send-box h4 { margin: 10px 0 8px; font-size: 14px; color: #193e32; }
.block-switch { display: flex; gap: 8px; align-items: flex-start; font-size: 12.5px; color: #7a4a12; background: #fff7e8; border: 1px solid #ecd9ae; border-radius: 8px; padding: 8px 10px; margin-bottom: 10px; }
.hint { font-size: 12px; color: var(--muted); line-height: 1.7; margin: 8px 0 0; }
.loan-list { display: flex; flex-direction: column; gap: 10px; }
.loan-card { border: 1px solid var(--border); border-radius: 10px; padding: 12px; background: #fbfdfb; }
.loan-card[data-status='已归还'] { background: #f6f8f6; }
.loan-card-head { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; flex-wrap: wrap; }
.loan-no { font-family: 'IBM Plex Mono', monospace; font-size: 14px; color: #173c32; }
.loan-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 6px 14px; font-size: 12.5px; color: #374151; }
.loan-actions { margin-top: 10px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.task-card { border: 1px solid var(--border); border-radius: 10px; padding: 10px; margin-bottom: 10px; }
.task-title { font-size: 14px; margin-bottom: 8px; }
.recipient-box { background: #f1f5f2; border-radius: 8px; padding: 8px 10px; font-size: 12.5px; line-height: 1.7; margin-bottom: 8px; }
.mini-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.mini-table th, .mini-table td { border-bottom: 1px solid var(--border); padding: 7px 6px; text-align: left; vertical-align: top; }
.mini-table th { background: #e6ede7; color: #344e40; white-space: nowrap; }
.err-mini { color: #b42318; font-size: 11px; margin-top: 3px; max-width: 220px; }
.audit-list { list-style: none; margin: 0; padding: 0; max-height: 320px; overflow-y: auto; display: flex; flex-direction: column; gap: 6px; }
.audit-list li { font-size: 12px; line-height: 1.6; border-left: 3px solid #708c70; padding-left: 8px; }
.audit-at { font-family: monospace; color: var(--muted); margin-right: 6px; }
.audit-action { font-weight: 700; color: #173c32; margin-right: 6px; }
.audit-detail { color: #4b5563; }
.badge { padding: 1px 9px; border-radius: 999px; font-size: 11px; font-weight: 600; white-space: nowrap; }
.badge-done { background: #dcfce7; color: #166534; }
.badge-active { background: #dbeafe; color: #1e40af; }
.badge-pending { background: #fef3c7; color: #92400e; }
.badge-progress { background: #e0e7ff; color: #3730a3; }
.badge-abnormal { background: #fee2e2; color: #991b1b; }
.muted { color: var(--muted); font-size: 12px; }
.form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0 14px; }
.wide-modal { width: min(760px, 100%); }
.detail-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 12px 0; }
.detail-field { display: flex; flex-direction: column; gap: 2px; font-size: 13px; }
.detail-field label { font-size: 11px; color: #9ca3af; }
.copy-check { background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 8px; padding: 10px; font-size: 12.5px; color: #166534; line-height: 1.7; margin: 10px 0; }
.history-list { margin: 8px 0; padding-left: 18px; font-size: 12.5px; color: #374151; line-height: 1.8; }
@media (max-width: 1100px) {
  .console-grid { grid-template-columns: 1fr; }
  .form-grid, .detail-grid { grid-template-columns: 1fr; }
}
</style>

# 岩土工程勘察数据管理系统

岩土工程师、钻探技师和试验员共同管理勘察钻孔数据，记录岩土样品试验结果，核验地层分层后按勘察规范编制报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              业务模块配置（18 个通用模块 + 归档借阅全流程模块）
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 项目登记 | `project_register` | 勘察项目 | 项目编号、项目名称、工程地点 |
| 钻孔记录 | `borehole_record` | 钻孔档案 | 钻孔编号、所属项目、钻孔深度 |
| 地层划分 | `stratum_layer` | 地层记录 | 所属钻孔、层序编号、层底深度 |
| 土样采集 | `soil_sample` | 土样档案 | 样品编号、取样钻孔、取样深度 |
| 室内试验 | `lab_test` | 试验记录 | 试验编号、样品编号、试验项目 |
| 原位测试 | `in_situ_test` | 测试记录 | 测试编号、测试钻孔、测试类型 |
| 岩样鉴定 | `rock_sample` | 岩样档案 | 岩样编号、取样钻孔、岩石名称 |
| 水文观测 | `groundwater_obs` | 水文记录 | 钻孔编号、初见水位、稳定水位 |
| 钻探日志 | `drilling_log` | 钻探记录 | 钻孔编号、钻进回次、进尺深度 |
| 测绘布点 | `survey_point` | 测点档案 | 测点编号、所属项目、坐标X |
| 剖面图编绘 | `profile_section` | 剖面资料 | 剖面编号、所属项目、剖面起点 |
| 承载力分析 | `bearing_capacity` | 分析结果 | 分析对象、持力层深度、承载力特征值 |
| 物探测试 | `seismic_survey` | 物探数据 | 测线编号、测试方法、测线长度 |
| 参数统计 | `parameter_stat` | 统计成果 | 统计范围、参数名称、样本数量 |
| 勘察报告 | `survey_report` | 报告编制 | 报告编号、所属项目、报告章节 |
| 质量审查 | `quality_check` | 审查记录 | 审查对象、审查类型、审查标准 |
| 仪器标定 | `equipment_calib` | 标定记录 | 仪器名称、仪器编号、标定日期 |
| 数据归档 | `data_archive` | 归档档案 | 归档对象、归档类型、数据量 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 归档借阅全流程（新增）

针对“数据归档把已备份和已借阅当成同一状态先后写、缺少还件与备份状态核对”的问题，
新增独立的**归档借阅单**业务，并把“版本备份回执 → 借阅登记/领用/还件 → 换版第四张图
外检补发 → 报告端接入确认”做成一套幂等、可重启的 Saga。

- 前端控制台：侧边栏「归档借阅单」→ `/archive-loan`
  （`frontend/src/views/ArchiveLoanView.vue`，接口封装 `frontend/src/api/archive-flow.ts`）。
- 领域引擎：`backend/app/flow_domain.py`（场景种子 + 全部状态机与幂等规则）；
  耐久文档：`backend/app/flow_store.py`（`backend/runtime/archive_flow_saga.json`，
  进程锁 + `fcntl` + 原子替换，重启后编号/收件方保持；可用 `ARCHIVE_FLOW_STORE` 改路径）。
- 专用路由：`backend/app/routers/archive_flow.py`，同时挂载在
  `/api/archive-flow`、`/api/archive-loan`、`/api/archive` 三个前缀下。
- 通用资源契约同步新增模块：`archive_loan`（借阅单：登记/领用/归还）、
  `archive_backup`（备份：申请/提交备份出回执）、`archive_send`（发送单：提交/同编号重试）、
  `archive_confirmation`（接入确认：补送）、`external_inspection`（外检任务收件，只读）；
  别名键 `archive`、`archive_borrow`、`loan_order` 等也分派到同一借阅单服务。
  勘察报告 `KC-2026-018` 的通用「批准发布」动作会核对本版归档备份回执。

### 预置场景坐标

| 对象 | 编号 / 值 |
| --- | --- |
| 勘察报告（实际报告编号） | `KC-2026-018`《滨江大道东侧地块岩土工程勘察报告》 |
| A4 旧版 | 三张图 `A4-TU-01/02/03`，已发布、已备份，回执 `HB-AR-20260920-A4-001` |
| A5 新版 | 四张图 `A5-TU-01..04`，第四张 `A5-TU-04`《基坑支护设计建议图》为新增 |
| 外检任务 / 同一收件方 | `WJ-2026-031` / 陈外检（华检岩土工程外检有限公司） |

### 关键规则（均有断言覆盖）

1. 借阅登记按 `任务+报告+版本+申请人+收件方`（或客户端幂等键）去重：重投仍是同一借阅单；
   领用按单幂等，重复领用返回同一领用单，不产生第二个独立领用单。
2. 借阅单冻结登记版本的完整图纸快照；A5 补发第四张图绝不改写 A4 旧借阅的图纸，
   借阅员始终拿到同一版本整套，不能跨版本拼图。
3. 还件只结束本次借阅；归还后仍可查实际借阅人、图纸清单，以及该报告 A4/A5 两版的
   备份回执（实际报告编号 + 图纸数）。
4. 新版备份只有「已完成且带回执」才算办妥；`备份中` 申请与 A4 旧回执都不能放行 A5 发送/发布。
   发布动作核对本版回执；发送接口每次都直接向归档查验同一发布版本的已完成备份。
5. 第四张图发送按 `任务+报告+版本+图纸` 交付幂等：外检任务收件记录只收一次；
   发送回执关联实际使用的备份回执；同一发送编号重试、接入确认续跑、并发相遇都不另开交付。
6. 备份完成生成原接入确认（同一确认编号），默认停在「待送达」、报告端保持「待备份」；
   可用 `POST /api/archive-flow/controls/confirmation-block {"blocked": true}` 模拟通道拦截
   （确认变为「拦截未送达」）。`POST /api/archive-flow/confirmations/{confirm_no}/deliver`
   补送原确认后报告端翻「已接入」，并续跑此前保存为「待交付」的同一发送动作。

### 端到端验证脚本

```bash
python3 scripts/verify_archive_flow.py
```

脚本用标准库自行拉起三个临时后端（独立 SQLite 与流程文档、端口 8131/8132/8136），
按题目叙述逐笔断言 81 项不变量，包含服务重启后同编号重试、补送确认与重试并发相遇、
两条发送路径（直接查验归档发送 / 待交付后由接入确认续跑）、确认默认待送达与补送，
以及通用模块动作契约。

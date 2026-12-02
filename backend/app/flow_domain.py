"""归档借阅业务 Saga 领域引擎。

把题目中的业务链路固化为一套可重放、可重启、幂等的状态机：

  勘察报告版本（A4 旧版三张图 / A5 新版四张图）
    ├─ 归档备份申请 → 办理完成 → 归档备份回执（按“报告编号 + 版本”精确对应）
    │     └─ 接入确认（归档 → 报告端），可被拦截，之后原样补送
    ├─ 归档借阅单（外检人员按 A4 旧版登记 → 凭原单领用完整三张图 → 还件）
    │     └─ 登记/领用均幂等：重投仍是同一借阅单、同一领用单
    └─ 第四张图外检补充发送（报告员在发布详情提交同一个发送动作）
          └─ 发送前必须现场查验“同一发布版本已办妥”的备份回执
          └─ 发送单按发送编号重试、重启后保持同一收件方与编号
          └─ 交付按 (任务, 报告, 版本, 图纸) 幂等：外检任务只收一次第四张图
          └─ 补送接入确认与发送重试相遇也不会另开交付

所有状态保存在 ``JsonDocStore`` 的同一份文档里，读改写在锁内完成。
"""
from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

from app.flow_store import JsonDocStore


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    return datetime.now().strftime("%Y%m%d")


class FlowError(Exception):
    """业务规则拒绝：code 用于程序化判断，message 用于界面/测试阅读。"""

    def __init__(self, code: str, message: str, *, http_status: int = 200):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


# ---------------------------------------------------------------------------
# 初始场景：A4 旧版三张图已完成归档备份、可以借阅；A5 新版含第四张图待备份/发布
# ---------------------------------------------------------------------------

def _drawing(drawing_id: str, no: str, name: str, sheet: str, added: str, is_new: bool = False) -> dict[str, Any]:
    return {
        "drawing_id": drawing_id,
        "drawing_no": no,
        "name": name,
        "sheet_no": sheet,
        "added_in_version": added,
        "is_new": is_new,
    }


def build_seed_doc() -> dict[str, Any]:
    a4_drawings = [
        _drawing("A4-TU-01", "A4-图1", "钻孔平面布置图", "第1张", "A4"),
        _drawing("A4-TU-02", "A4-图2", "工程地质剖面图", "第2张", "A4"),
        _drawing("A4-TU-03", "A4-图3", "岩土参数与钻孔柱状图", "第3张", "A4"),
    ]
    a5_drawings = [
        _drawing("A5-TU-01", "A5-图1", "钻孔平面布置图（换版）", "第1张", "A4"),
        _drawing("A5-TU-02", "A5-图2", "工程地质剖面图（换版）", "第2张", "A4"),
        _drawing("A5-TU-03", "A5-图3", "岩土参数与钻孔柱状图（换版）", "第3张", "A4"),
        _drawing("A5-TU-04", "A5-图4", "基坑支护设计建议图（新增第四张图）", "第4张", "A5", is_new=True),
    ]
    recipient = {
        "recipient_id": "RCPT-WJ-031",
        "name": "陈外检",
        "role": "外检负责人",
        "org": "华检岩土工程外检有限公司",
        "contact": "138-0571-2266",
        "address": "杭州市滨江区江南大道1288号 外检任务收件室",
    }
    a4_receipt = "HB-AR-20260920-A4-001"
    a4_backup_no = "BK-A4-20260918-001"
    return {
        "schema_version": 1,
        "created_at": "2026-12-02 09:00:00",
        "controls": {
            # 置 True 后，备份完成时产生的接入确认会被通道拦下、停在“拦截未送达”。
            "confirmation_channel_blocked": False,
        },
        "counters": {"loan": 0, "pickup": 0, "return": 0, "backup": 0, "receipt": 0,
                     "confirm": 0, "send": 0, "delivery": 0},
        "reports": [
            {
                "report_no": "KC-2026-018",
                "report_title": "滨江大道东侧地块岩土工程勘察报告",
                "project_name": "滨江大道东侧地块工程",
                "report_room": "勘察报告室",
                "current_version": "A4",
                "versions": [
                    {
                        "version": "A4",
                        "version_label": "A4旧版（三张归档图纸）",
                        "stage": "旧版",
                        "status": "已发布",
                        "released": True,
                        "released_at": "2026-09-20 10:30:00",
                        "release_actor": "报告室-周审定",
                        "release_check": {
                            "passed": True,
                            "backup_no": a4_backup_no,
                            "receipt_no": a4_receipt,
                            "checked_at": "2026-09-20 10:30:00",
                        },
                        "drawings": a4_drawings,
                    },
                    {
                        "version": "A5",
                        "version_label": "A5新版（新增第四张图）",
                        "stage": "新版",
                        "status": "待批准发布",
                        "released": False,
                        "released_at": None,
                        "release_actor": None,
                        "release_check": None,
                        "drawings": a5_drawings,
                    },
                ],
            }
        ],
        "external_tasks": [
            {
                "id": 1,
                "task_no": "WJ-2026-031",
                "task_name": "滨江大道东侧地块外检任务",
                "external_org": "华检岩土工程外检有限公司",
                "status": "进行中",
                "recipient": recipient,
                "created_at": "2026-11-28 09:00:00",
                "remark": "本次外检任务的报告与补充材料均送达同一收件方",
            }
        ],
        "backups": [
            {
                "backup_no": a4_backup_no,
                "report_no": "KC-2026-018",
                "version": "A4",
                "status": "已完成",
                "applied_by": "林归档（归档员）",
                "applied_at": "2026-09-18 14:00:00",
                "completed_at": "2026-09-20 09:30:00",
                "archived_by": "林归档（归档员）",
                "receipt_no": a4_receipt,
                "receipt_at": "2026-09-20 09:30:00",
                "receipt_issuer": "档案归档室",
                "archive_detail": {
                    "report_no": "KC-2026-018",
                    "version": "A4",
                    "drawing_count": 3,
                    "drawings": [copy.deepcopy(d) for d in a4_drawings],
                },
                "remark": "A4旧版三张归档图纸全套备份，凭回执核对完成",
            }
        ],
        "confirmations": [
            {
                "confirm_no": "QR-20260920-A4-001",
                "report_no": "KC-2026-018",
                "version": "A4",
                "backup_no": a4_backup_no,
                "receipt_no": a4_receipt,
                "status": "已送达",
                "created_at": "2026-09-20 09:31:00",
                "delivered_at": "2026-09-20 09:31:05",
                "channel": "报告端接入确认",
                "attempts": [
                    {"at": "2026-09-20 09:31:00", "result": "delivered",
                     "detail": "归档备份回执接入报告端，报告侧状态置为已接入"}
                ],
            }
        ],
        "report_access": {
            "KC-2026-018": {
                "A4": {
                    "access_status": "已接入",
                    "confirm_no": "QR-20260920-A4-001",
                    "receipt_no": a4_receipt,
                    "backup_no": a4_backup_no,
                    "updated_at": "2026-09-20 09:31:05",
                },
                "A5": {
                    "access_status": "待备份",
                    "confirm_no": None,
                    "receipt_no": None,
                    "backup_no": None,
                    "updated_at": "2026-12-02 09:00:00",
                },
            }
        },
        "loans": [],
        "send_orders": [],
        "deliveries": [],
        "audit_log": [
            {"at": "2026-09-20 10:30:00", "actor": "系统", "action": "场景就绪",
             "detail": "A4旧版三张图纸已发布并完成归档备份（回执 %s），可办理借阅" % a4_receipt}
        ],
    }


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def _norm(values: dict[str, Any], *keys: str) -> Any:
    """按多个候选键取第一个非空值（兼容英文契约与中文字段）。"""
    for key in keys:
        if key in values and values[key] is not None and str(values[key]).strip() != "":
            return values[key]
    return None


def _ref_id(ref: Any) -> int | None:
    try:
        return int(ref)
    except (TypeError, ValueError):
        return None


class ArchiveFlowEngine:
    """全部流程操作；每个公开方法对应一个用例动作，内部在文档事务中完成。"""

    def __init__(self, store: JsonDocStore | None = None):
        self.store = store or JsonDocStore(seed=build_seed_doc)

    # ---- 读取 -------------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        return self.store.read()

    def state(self) -> dict[str, Any]:
        doc = self.snapshot()
        return {
            "ok": True,
            "controls": doc["controls"],
            "report_access": doc.get("report_access", {}),
            "reports": [self.report_view(r, doc) for r in doc["reports"]],
            "external_tasks": [self.task_view(t, doc) for t in doc["external_tasks"]],
            "backups": list(reversed(doc["backups"])),
            "confirmations": list(reversed(doc["confirmations"])),
            "loans": [self.loan_view(loan, doc) for loan in reversed(doc["loans"])],
            "send_orders": [self.send_view(o, doc) for o in reversed(doc["send_orders"])],
            "deliveries": list(reversed(doc["deliveries"])),
            "audit_log": list(reversed(doc["audit_log"][-50:])),
        }

    def _report(self, doc: dict[str, Any], report_no: str) -> dict[str, Any]:
        report = next((r for r in doc["reports"] if r["report_no"] == str(report_no)), None)
        if report is None:
            raise FlowError("report_not_found", f"勘察报告不存在：{report_no}", http_status=404)
        return report

    def _version(self, report: dict[str, Any], version: str | None) -> dict[str, Any]:
        if not version:
            version = report.get("current_version")
        ver = next((v for v in report["versions"] if v["version"] == str(version)), None)
        if ver is None:
            raise FlowError("version_not_found",
                            f"报告 {report['report_no']} 没有版本 {version}", http_status=404)
        return ver

    def _task(self, doc: dict[str, Any], task_ref: str | int) -> dict[str, Any]:
        tid = _ref_id(task_ref)
        task = next(
            (t for t in doc["external_tasks"]
             if t["task_no"] == str(task_ref) or (tid is not None and t.get("id") == tid)),
            None,
        )
        if task is None:
            raise FlowError("task_not_found", f"外检任务不存在：{task_ref}", http_status=404)
        return task

    def _loan(self, doc: dict[str, Any], loan_ref: str | int) -> dict[str, Any]:
        lid = _ref_id(loan_ref)
        loan = next(
            (l for l in doc["loans"]
             if l["loan_no"] == str(loan_ref) or (lid is not None and l.get("id") == lid)),
            None,
        )
        if loan is None:
            raise FlowError("loan_not_found", f"归档借阅单不存在：{loan_ref}", http_status=404)
        return loan

    def _send(self, doc: dict[str, Any], send_ref: str | int) -> dict[str, Any]:
        sid = _ref_id(send_ref)
        order = next(
            (o for o in doc["send_orders"]
             if o["send_no"] == str(send_ref) or (sid is not None and o.get("id") == sid)),
            None,
        )
        if order is None:
            raise FlowError("send_order_not_found", f"外检发送单不存在：{send_ref}", http_status=404)
        return order

    def _backup(self, doc: dict[str, Any], backup_ref: str | int) -> dict[str, Any]:
        bid = _ref_id(backup_ref)
        backup = next(
            (b for b in doc["backups"]
             if b["backup_no"] == str(backup_ref) or (bid is not None and b.get("id") == bid)),
            None,
        )
        if backup is None:
            raise FlowError("backup_not_found", f"归档备份记录不存在：{backup_ref}", http_status=404)
        return backup

    def _confirmation(self, doc: dict[str, Any], confirm_no: str) -> dict[str, Any]:
        conf = next((c for c in doc["confirmations"] if c["confirm_no"] == str(confirm_no)), None)
        if conf is None:
            raise FlowError("confirmation_not_found", f"接入确认不存在：{confirm_no}", http_status=404)
        return conf

    def _completed_backup(self, doc: dict[str, Any], report_no: str, version: str) -> dict[str, Any] | None:
        """只认真正“已完成且带回执”的本版备份；旧版本、处理中的申请一律不算。"""
        candidates = [
            b for b in doc["backups"]
            if b["report_no"] == report_no and b["version"] == version
            and b["status"] == "已完成" and b.get("receipt_no")
        ]
        return candidates[-1] if candidates else None

    def _next_no(self, doc: dict[str, Any], counter: str, prefix: str) -> str:
        doc["counters"][counter] = int(doc["counters"].get(counter, 0)) + 1
        return f"{prefix}-{today_str()}-{doc['counters'][counter]:04d}"

    def _audit(self, doc: dict[str, Any], actor: str, action: str, detail: str) -> None:
        doc.setdefault("audit_log", []).append(
            {"at": now_str(), "actor": actor or "系统", "action": action, "detail": detail})

    # ---- 视图投影 ---------------------------------------------------------

    def report_view(self, report: dict[str, Any], doc: dict[str, Any] | None = None) -> dict[str, Any]:
        out = copy.deepcopy(report)
        if doc is not None:
            out["backups"] = [
                {k: b.get(k) for k in ("backup_no", "version", "status", "receipt_no",
                                       "applied_by", "applied_at", "completed_at",
                                       "archive_detail", "remark")}
                for b in doc["backups"] if b["report_no"] == report["report_no"]
            ]
            out["report_access"] = doc.get("report_access", {}).get(report["report_no"], {})
            out["send_orders"] = [
                self.send_view(o, doc) for o in doc["send_orders"]
                if o["report_no"] == report["report_no"]
            ]
        return out

    def task_view(self, task: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
        out = copy.deepcopy(task)
        inbox = [copy.deepcopy(d) for d in doc["deliveries"] if d["task_no"] == task["task_no"]]
        inbox.sort(key=lambda d: d.get("delivered_at", ""))
        out["inbox"] = inbox
        out["received_drawing_ids"] = sorted({
            did for d in inbox for did in d.get("drawing_ids", [])
        })
        out["received_count"] = len(inbox)
        out["received_drawing_total"] = sum(len(d.get("drawing_ids", [])) for d in inbox)
        return out

    def loan_view(self, loan: dict[str, Any], doc: dict[str, Any] | None = None) -> dict[str, Any]:
        out = copy.deepcopy(loan)
        out["borrower"] = (loan.get("claim") or {}).get("claimed_by")
        if doc is not None:
            receipts = []
            for b in doc["backups"]:
                if b["report_no"] == loan["report_no"] and b["status"] == "已完成" and b.get("receipt_no"):
                    receipts.append({
                        "backup_no": b["backup_no"],
                        "version": b["version"],
                        "version_label": next(
                            (v["version_label"] for r in doc["reports"]
                             if r["report_no"] == loan["report_no"]
                             for v in r["versions"] if v["version"] == b["version"]),
                            b["version"],
                        ),
                        "receipt_no": b["receipt_no"],
                        "completed_at": b.get("completed_at"),
                        "drawing_count": (b.get("archive_detail") or {}).get("drawing_count"),
                        "drawing_nos": [d.get("drawing_no") for d in
                                         (b.get("archive_detail") or {}).get("drawings", [])],
                    })
            receipts.sort(key=lambda x: x["completed_at"] or "")
            out["backup_receipts"] = receipts
        return out

    def send_view(self, order: dict[str, Any], doc: dict[str, Any] | None = None) -> dict[str, Any]:
        return copy.deepcopy(order)

    # ---- 借阅单：登记 / 领用 / 还件 --------------------------------------

    def register_loan(self, values: dict[str, Any], actor: str | None = None) -> tuple[dict[str, Any], bool, str]:
        task_no = _norm(values, "task_no", "外检任务编号", "任务编号")
        report_no = _norm(values, "report_no", "报告编号")
        version = _norm(values, "version", "版本", "报告版本")
        applicant = _norm(values, "applicant", "借阅申请人", "申请人", "外检人员") or "外检人员"
        actor = actor or _norm(values, "registered_by", "登记人", "归档员") or "归档员工作台"
        client_key = _norm(values, "idempotency_key", "request_key", "dedup_key", "request_id", "幂等键")

        missing = [name for name, val in [("外检任务编号", task_no), ("报告编号", report_no)] if not val]
        if missing:
            raise FlowError("missing_fields", "缺少必填字段：" + "、".join(missing))

        def op(doc: dict[str, Any]) -> tuple[dict[str, Any], bool, str]:
            task = self._task(doc, task_no)
            report = self._report(doc, report_no)
            ver = self._version(report, version)
            backup = self._completed_backup(doc, report["report_no"], ver["version"])
            if backup is None:
                raise FlowError(
                    "loan_version_not_backed_up",
                    f"{report['report_no']} {ver['version_label']} 尚无已完成的归档备份回执，"
                    "该版本图纸暂不可借阅")
            recipient = copy.deepcopy(task["recipient"])
            fingerprint = client_key or (
                f"LOAN|{task['task_no']}|{report['report_no']}|{ver['version']}|"
                f"{applicant}|{recipient['recipient_id']}"
            )
            existing = next(
                (l for l in doc["loans"]
                 if (client_key and l.get("idempotency_key") == client_key)
                 or l.get("fingerprint") == fingerprint),
                None,
            )
            if existing is not None:
                self._audit(doc, actor, "借阅登记重投",
                            f"重投命中同一借阅单 {existing['loan_no']}，不另开借阅单")
                return self.loan_view(existing, doc), False, (
                    f"重复登记已合并：仍是同一归档借阅单 {existing['loan_no']}（状态：{existing['status']}）")

            loan_id = max((int(l.get("id", 0)) for l in doc["loans"]), default=0) + 1
            loan_no = self._next_no(doc, "loan", "JY")
            loan = {
                "id": loan_id,
                "loan_no": loan_no,
                "status": "已登记",
                "task_no": task["task_no"],
                "task_name": task["task_name"],
                "recipient_snapshot": recipient,
                "recipient_name": recipient["name"],
                "report_no": report["report_no"],
                "report_title": report["report_title"],
                "version": ver["version"],
                "version_label": ver["version_label"],
                # 关键：图纸清单按登记时的版本快照冻结，换版补发绝不改写本单
                "drawings": copy.deepcopy(ver["drawings"]),
                "drawing_count": len(ver["drawings"]),
                "drawing_nos": [d["drawing_no"] for d in ver["drawings"]],
                "applicant": str(applicant),
                "applicant_role": "外检人员",
                "registered_by": str(actor),
                "register_channel": _norm(values, "register_channel", "登记渠道") or "借阅登记列表",
                "idempotency_key": client_key,
                "fingerprint": fingerprint,
                "created_at": now_str(),
                "claim": None,
                "return_record": None,
                "history": [{"at": now_str(), "action": "借阅登记", "actor": str(actor),
                             "detail": f"申请借阅 {report['report_no']} {ver['version']} 完整图纸 "
                                        f"{len(ver['drawings'])} 张，关联外检任务 {task['task_no']}、收件方 {recipient['name']}"}],
                "remark": _norm(values, "remark", "备注说明") or "",
            }
            doc["loans"].append(loan)
            self._audit(doc, actor, "借阅登记",
                        f"创建借阅单 {loan_no}：{loan['report_no']} {loan['version']} {loan['drawing_count']}张")
            return self.loan_view(loan, doc), True, f"借阅登记已受理，归档借阅单 {loan_no} 已生成（待领用）"

        return self.store.mutate(op)

    def claim_loan(self, loan_ref: str | int, values: dict[str, Any] | None = None,
                   actor: str | None = None) -> tuple[dict[str, Any], bool, str]:
        values = values or {}
        borrower = _norm(values, "claimed_by", "borrower", "实际借阅人", "借阅人", "领用⼈", "remark")
        actor = actor or _norm(values, "actor") or "归档员"

        def op(doc: dict[str, Any]) -> tuple[dict[str, Any], bool, str]:
            loan = self._loan(doc, loan_ref)
            if loan.get("claim"):
                self._audit(doc, actor, "凭单重复领用",
                            f"{loan['loan_no']} 已有领用单 {loan['claim']['pickup_no']}，原样返回")
                return self.loan_view(loan, doc), True, (
                    f"已凭原单领用：领用单 {loan['claim']['pickup_no']} 有效，不会发出第二个独立领用单")
            if loan["status"] == "已归还":
                raise FlowError("loan_already_returned",
                                f"借阅单 {loan['loan_no']} 已办理还件，本次借阅已经结束")
            backup = self._completed_backup(doc, loan["report_no"], loan["version"])
            if backup is None:
                raise FlowError("copy_backup_missing",
                                f"该单对应版本 {loan['version']} 的归档备份回执缺失，无法核验完整副本")
            snapshot_ids = [d["drawing_id"] for d in loan["drawings"]]
            backup_ids = [d["drawing_id"] for d in (backup.get("archive_detail") or {}).get("drawings", [])]
            copy_ok = sorted(snapshot_ids) == sorted(backup_ids) and loan["drawing_count"] == backup["archive_detail"]["drawing_count"]
            if not copy_ok:
                raise FlowError("copy_mismatch", "领用前核验实际完整副本失败：借阅单图纸快照与归档备份内容不一致")
            borrower_name = str(borrower or loan.get("applicant") or "借阅员")
            pickup_no = self._next_no(doc, "pickup", "LY")
            claim = {
                "pickup_no": pickup_no,
                "claimed_by": borrower_name,
                "claimed_role": _norm(values, "claimed_role", "借阅角色") or "借阅员",
                "claimed_at": now_str(),
                "copy_verified": True,
                "copy_check": (
                    f"领用前核验实际完整副本通过：报告 {loan['report_no']} {loan['version']} 共 "
                    f"{loan['drawing_count']} 张图纸（{'、'.join(loan['drawing_nos'])}），"
                    f"与归档备份回执 {backup['receipt_no']} 记载的图纸清单完全一致；"
                    "只发放本版本整套，不跨版本拼图"
                ),
                "backup_receipt_no": backup["receipt_no"],
                "drawings": copy.deepcopy(loan["drawings"]),
            }
            loan["claim"] = claim
            loan["status"] = "已领用"
            loan["borrower_name"] = borrower_name
            loan["history"].append({"at": now_str(), "action": "凭单领用", "actor": str(actor),
                                    "detail": f"实际借阅人 {borrower_name} 凭借阅单 {loan['loan_no']} "
                                              f"领用 {loan['version']} 完整 {loan['drawing_count']} 张，"
                                              f"领用单 {pickup_no}，副本核验依据回执 {backup['receipt_no']}"})
            self._audit(doc, actor, "借阅领用",
                        f"借阅单 {loan['loan_no']} 发出领用单 {pickup_no}，借阅人 {borrower_name}")
            return self.loan_view(loan, doc), False, (
                f"已凭借阅单 {loan['loan_no']} 领用 {loan['version']} 旧版完整 {loan['drawing_count']} 张图纸，"
                f"领用单 {pickup_no}（副本核验回执 {backup['receipt_no']}）")

        return self.store.mutate(op)

    def return_loan(self, loan_ref: str | int, values: dict[str, Any] | None = None,
                    actor: str | None = None) -> tuple[dict[str, Any], bool, str]:
        values = values or {}
        returned_by = _norm(values, "returned_by", "还件人", "归还人")
        actor = actor or _norm(values, "actor") or "归档员"

        def op(doc: dict[str, Any]) -> tuple[dict[str, Any], bool, str]:
            loan = self._loan(doc, loan_ref)
            if loan.get("return_record"):
                return self.loan_view(loan, doc), True, (
                    f"借阅单 {loan['loan_no']} 已还件（还件单 {loan['return_record']['return_no']}），"
                    "本次借阅已结束，备份回执仍可查")
            if loan["status"] != "已领用" or not loan.get("claim"):
                raise FlowError("loan_not_claimed",
                                f"借阅单 {loan['loan_no']} 尚未领用，不能办理还件")
            return_no = self._next_no(doc, "return", "HJ")
            record = {
                "return_no": return_no,
                "returned_by": str(returned_by or loan["claim"].get("claimed_by") or "借阅员"),
                "received_by": str(actor),
                "returned_at": now_str(),
                "note": _norm(values, "remark", "备注说明") or "图纸整套归还，清点无误",
            }
            loan["return_record"] = record
            loan["status"] = "已归还"
            loan["history"].append({"at": now_str(), "action": "办理还件", "actor": str(actor),
                                    "detail": f"还件单 {return_no}：{record['returned_by']} 归还 "
                                              f"{loan['version']} 图纸 {loan['drawing_count']} 张；"
                                              "仅结束本次借阅，归档备份与回执不受影响"})
            self._audit(doc, actor, "借阅还件",
                        f"借阅单 {loan['loan_no']} 还件 {return_no}，借阅人 {record['returned_by']}")
            return self.loan_view(loan, doc), False, (
                f"还件完成：借阅单 {loan['loan_no']} 本次借阅已结束（还件单 {return_no}）；"
                f"曾借给 {loan['claim']['claimed_by']}、图纸 {loan['drawing_count']} 张及两版备份回执仍可查")

        return self.store.mutate(op)

    # ---- 归档备份：申请 / 办理完成 / 回执 ---------------------------------

    def apply_backup(self, values: dict[str, Any], actor: str | None = None) -> tuple[dict[str, Any], bool, str]:
        report_no = _norm(values, "report_no", "报告编号")
        version = _norm(values, "version", "版本")
        applied_by = _norm(values, "applied_by", "归档人", "申请人") or "林归档（归档员）"
        if not report_no or not version:
            raise FlowError("missing_fields", "缺少必填字段：报告编号、版本")

        def op(doc: dict[str, Any]) -> tuple[dict[str, Any], bool, str]:
            report = self._report(doc, report_no)
            ver = self._version(report, version)
            active = next(
                (b for b in doc["backups"] if b["report_no"] == report_no and b["version"] == ver["version"]
                 and b["status"] in ("备份中", "已完成")),
                None,
            )
            if active is not None:
                return active, False, (
                    f"该版本已有备份记录 {active['backup_no']}（{active['status']}），不重复申请")
            backup_no = self._next_no(doc, "backup", "BK")
            backup = {
                "backup_no": backup_no,
                "report_no": report_no,
                "version": ver["version"],
                "status": "备份中",
                "applied_by": str(applied_by),
                "applied_at": now_str(),
                "completed_at": None,
                "archived_by": None,
                "receipt_no": None,
                "receipt_at": None,
                "receipt_issuer": "档案归档室",
                "archive_detail": None,
                "remark": _norm(values, "remark", "备注说明") or f"申请备份 {ver['version_label']}（含 {len(ver['drawings'])} 张图）",
            }
            doc["backups"].append(backup)
            self._audit(doc, str(actor or applied_by), "申请备份",
                        f"归档员申请 {report_no} {ver['version']} 备份，备份记录 {backup_no}（处理中，尚无回执）")
            return backup, True, f"新版备份申请已提交：备份记录 {backup_no} 处理中，完成后才生成归档备份回执"

        return self.store.mutate(op)

    def complete_backup(self, backup_ref: str | int, actor: str | None = None) -> dict[str, Any]:
        actor = actor or "林归档（归档员）"

        def op(doc: dict[str, Any]) -> dict[str, Any]:
            backup = self._backup(doc, backup_ref)
            report = self._report(doc, backup["report_no"])
            ver = self._version(report, backup["version"])
            if backup["status"] == "已完成" and backup.get("receipt_no"):
                conf = next((c for c in doc["confirmations"]
                             if c["backup_no"] == backup["backup_no"]), None)
                return {"backup": backup, "confirmation": conf,
                        "report_access": doc["report_access"][backup["report_no"]][backup["version"]],
                        "already_completed": True}
            receipt_no = self._next_no(doc, "receipt", "HB-AR")
            backup["status"] = "已完成"
            backup["completed_at"] = now_str()
            backup["archived_by"] = str(actor)
            backup["receipt_no"] = receipt_no
            backup["receipt_at"] = backup["completed_at"]
            backup["archive_detail"] = {
                "report_no": report["report_no"],
                "version": ver["version"],
                "drawing_count": len(ver["drawings"]),
                "drawings": copy.deepcopy([
                    {k: d[k] for k in ("drawing_id", "drawing_no", "name", "sheet_no")}
                    for d in ver["drawings"]
                ]),
            }
            ver["last_backup_no"] = backup["backup_no"]

            # 归档完成后生成“原接入确认”（同一确认单，后续只能原样补送）。
            # 默认停在“待送达”：报告端仍显示待备份，由后续补送动作送达；
            # 通道拦截开关打开时记录为“拦截未送达”，用于复现接入冲突。
            confirm_no = self._next_no(doc, "confirm", "QR")
            blocked = bool(doc.get("controls", {}).get("confirmation_channel_blocked"))
            conf = {
                "confirm_no": confirm_no,
                "report_no": report["report_no"],
                "version": ver["version"],
                "backup_no": backup["backup_no"],
                "receipt_no": receipt_no,
                "status": "拦截未送达" if blocked else "待送达",
                "created_at": now_str(),
                "delivered_at": None,
                "channel": "报告端接入确认",
                "attempts": [],
            }
            # 无论是否拦截，报告端此刻都还是“待备份”，送达/补送确认后才翻“已接入”
            doc["report_access"].setdefault(report["report_no"], {})[ver["version"]] = {
                "access_status": "待备份",
                "confirm_no": confirm_no,
                "receipt_no": None,
                "backup_no": backup["backup_no"],
                "updated_at": now_str(),
            }
            if blocked:
                conf["attempts"].append({"at": now_str(), "result": "blocked",
                                         "detail": "接入通道处于拦截状态，原接入确认未送达报告端"})
            else:
                conf["attempts"].append({"at": now_str(), "result": "queued",
                                         "detail": "接入确认已生成并排队，等待送达/补送报告端"})
            doc["confirmations"].append(conf)
            self._audit(doc, str(actor), "办理备份完成",
                        f"{report['report_no']} {ver['version']} 备份完成，归档详情可查 "
                        f"{len(ver['drawings'])} 张图与回执 {receipt_no}；接入确认 {confirm_no}"
                        f"{'被拦截未送达' if blocked else '待送达（报告端仍待备份）'}")
            return {"backup": self._backup(doc, backup["backup_no"]), "confirmation": conf,
                    "report_access": doc["report_access"][report["report_no"]][ver["version"]],
                    "already_completed": False}

        return self.store.mutate(op)

    def set_confirmation_blocked(self, blocked: bool, actor: str | None = None) -> dict[str, Any]:
        def op(doc: dict[str, Any]) -> dict[str, Any]:
            doc.setdefault("controls", {})["confirmation_channel_blocked"] = bool(blocked)
            self._audit(doc, actor or "测试/运维控制",
                        "拦截接入确认通道" if blocked else "恢复接入确认通道",
                        f"confirmation_channel_blocked={bool(blocked)}")
            return copy.deepcopy(doc["controls"])
        return self.store.mutate(op)

    def deliver_confirmation(self, confirm_no: str, actor: str | None = None) -> dict[str, Any]:
        """补送“原接入确认”：编号/内容不变；送达后报告端翻为已接入，并续跑待交付发送。"""
        actor = actor or "报告端接入通道"

        def op(doc: dict[str, Any]) -> dict[str, Any]:
            conf = self._confirmation(doc, confirm_no)
            resumed: list[str] = []
            already = conf["status"] == "已送达"
            if not already:
                conf["status"] = "已送达"
                conf["delivered_at"] = now_str()
                conf["attempts"].append({"at": now_str(), "result": "delivered",
                                         "detail": "补送原接入确认（同一确认编号与回执依据）"})
                doc["report_access"].setdefault(conf["report_no"], {})[conf["version"]] = {
                    "access_status": "已接入",
                    "confirm_no": conf["confirm_no"],
                    "receipt_no": conf["receipt_no"],
                    "backup_no": conf["backup_no"],
                    "updated_at": now_str(),
                }
                self._audit(doc, str(actor), "补送接入确认",
                            f"原确认 {conf['confirm_no']}（回执 {conf['receipt_no']}）送达报告端")
            # 收到接入确认后继续此前保存为待交付的同一发送动作（幂等，不会另开交付）
            for order in doc["send_orders"]:
                if order["report_no"] == conf["report_no"] and order["version"] == conf["version"] \
                        and order["status"] == "待交付":
                    result = self._process_send(doc, order, reason="confirmation_resume", actor=actor)
                    resumed.append(order["send_no"])
                    if result.get("delivered"):
                        self._audit(doc, str(actor), "确认后续跑发送",
                                    f"接入确认送达后续跑发送单 {order['send_no']} → {order['status']}")
            return {"confirmation": copy.deepcopy(conf), "already_delivered": already,
                    "resumed_send_nos": resumed,
                    "report_access": doc["report_access"].get(conf["report_no"], {}).get(conf["version"])}

        return self.store.mutate(op)

    # ---- 报告发布：核对本版备份回执 ---------------------------------------

    def release_version(self, report_no: str, version: str | None = None,
                        actor: str | None = None) -> tuple[dict[str, Any], bool, str]:
        actor = actor or "勘察报告室"

        def op(doc: dict[str, Any]) -> tuple[dict[str, Any], bool, str]:
            report = self._report(doc, report_no)
            ver = self._version(report, version)
            backup = self._completed_backup(doc, report["report_no"], ver["version"])
            if backup is None:
                raise FlowError(
                    "release_requires_completed_backup",
                    f"批准发布 {report['report_no']} {ver['version_label']} 时核对不到本版已办妥的"
                    "归档备份回执：旧版备份或仍在处理的备份申请不能作为本版放行依据")
            if ver.get("released") and ver.get("release_check") and ver["release_check"].get("receipt_no") == backup["receipt_no"]:
                return self.report_view(report, doc), False, (
                    f"{ver['version']} 已批准发布（核对回执 {backup['receipt_no']}），无需重复发布")
            ver["released"] = True
            ver["status"] = "已发布"
            ver["released_at"] = now_str()
            ver["release_actor"] = str(actor)
            ver["release_check"] = {
                "passed": True,
                "backup_no": backup["backup_no"],
                "receipt_no": backup["receipt_no"],
                "checked_at": now_str(),
                "check": "批准发布时核对本版归档备份回执：报告编号与版本一致、回执有效、图纸清单一致",
            }
            report["current_version"] = ver["version"]
            self._audit(doc, str(actor), "批准发布",
                        f"{report['report_no']} {ver['version']} 批准发布，核对本版回执 {backup['receipt_no']}")
            return self.report_view(report, doc), True, (
                f"已批准发布 {report['report_no']} {ver['version_label']}；发布核对通过："
                f"本版归档备份回执 {backup['receipt_no']}（{backup['archive_detail']['drawing_count']} 张图）")

        return self.store.mutate(op)

    def release_latest_pending(self, report_no: str, actor: str | None = None) -> dict[str, Any]:
        """供通用 survey_report 动作调用：发布该报告当前待批准的最新版本。"""
        doc = self.store.read()
        report = self._report(doc, report_no)
        pending = [v for v in report["versions"] if not v.get("released")]
        target = pending[-1]["version"] if pending else report.get("current_version") or report["versions"][-1]["version"]
        view, _, _ = self.release_version(report_no, target, actor)
        return view

    # ---- 第四张图外检发送：同一个发送动作 + 幂等交付 + 重试 ---------------

    def submit_send(self, values: dict[str, Any], actor: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        report_no = _norm(values, "report_no", "报告编号")
        task_no = _norm(values, "task_no", "外检任务编号", "任务编号")
        version = _norm(values, "version", "版本")
        drawing_id = _norm(values, "drawing_id", "图纸编号", "图号")
        client_key = _norm(values, "idempotency_key", "request_key", "dedup_key", "request_id", "幂等键")
        actor = actor or _norm(values, "requested_by", "提交人", "报告员") or "报告员"
        if not report_no or not task_no:
            raise FlowError("missing_fields", "缺少必填字段：报告编号、外检任务编号")

        def op(doc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            task = self._task(doc, task_no)
            report = self._report(doc, report_no)
            ver = self._version(report, version)
            if drawing_id:
                drawing = next((d for d in ver["drawings"] if d["drawing_id"] == str(drawing_id)
                                or d["drawing_no"] == str(drawing_id)), None)
                if drawing is None:
                    raise FlowError("drawing_not_found",
                                    f"版本 {ver['version']} 中找不到图纸 {drawing_id}", http_status=404)
            else:
                new_ones = [d for d in ver["drawings"] if d.get("is_new")]
                drawing = new_ones[-1] if new_ones else ver["drawings"][-1]
            biz_key = f"{task['task_no']}|{report['report_no']}|{ver['version']}|{drawing['drawing_id']}|supplement"

            existing = None
            if client_key:
                existing = next((o for o in doc["send_orders"] if o.get("idempotency_key") == client_key), None)
            if existing is None and not client_key:
                # 无客户端幂等键的同一发送动作（如同一个“提交发送”按钮重投/重试入口）
                # 按业务键收敛到同一发送单；带独立键的探针请求不与正式发送合并。
                existing = next((o for o in doc["send_orders"]
                                 if o.get("biz_key") == biz_key and not o.get("idempotency_key")), None)
            if existing is not None:
                result = self._process_send(doc, existing, reason="resubmit_same_action", actor=str(actor))
                return self.send_view(existing, doc), result

            order_id = max((int(o.get("id", 0)) for o in doc["send_orders"]), default=0) + 1
            send_no = self._next_no(doc, "send", "FS")
            order = {
                "id": order_id,
                "send_no": send_no,
                "biz_key": biz_key,
                "idempotency_key": client_key,
                "kind": "外检补充材料发送",
                "task_no": task["task_no"],
                "task_name": task["task_name"],
                "recipient_snapshot": copy.deepcopy(task["recipient"]),
                "recipient_name": task["recipient"]["name"],
                "report_no": report["report_no"],
                "report_title": report["report_title"],
                "version": ver["version"],
                "version_label": ver["version_label"],
                "drawing_id": drawing["drawing_id"],
                "drawing_no": drawing["drawing_no"],
                "drawing_name": drawing["name"],
                "material_summary": f"{drawing['drawing_no']}《{drawing['name']}》+ 新版编号 {ver['version']}",
                "requested_by": str(actor),
                "created_at": now_str(),
                "status": "待核验",
                "retry_count": 0,
                "gate": None,
                "delivery_no": None,
                "last_code": None,
                "last_message": None,
                "attempts": [],
            }
            doc["send_orders"].append(order)
            self._audit(doc, str(actor), "提交外检发送",
                        f"发布详情提交发送 {send_no}：{report['report_no']} {ver['version']} "
                        f"{drawing['drawing_no']} → 任务 {task['task_no']} 收件方 {task['recipient']['name']}")
            result = self._process_send(doc, order, reason="submit", actor=str(actor))
            return self.send_view(order, doc), result

        return self.store.mutate(op)

    def retry_send(self, send_ref: str | int, actor: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        actor = actor or "报告员重试"

        def op(doc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            order = self._send(doc, send_ref)
            order["retry_count"] = int(order.get("retry_count", 0)) + 1
            result = self._process_send(doc, order, reason="retry", actor=str(actor))
            self._audit(doc, str(actor), "发送重试",
                        f"按原发送编号 {order['send_no']}、同一收件方 {order['recipient_name']} 重试 "
                        f"第 {order['retry_count']} 次 → {order['status']}")
            return self.send_view(order, doc), result

        return self.store.mutate(op)

    def _process_send(self, doc: dict[str, Any], order: dict[str, Any], *,
                      reason: str, actor: str) -> dict[str, Any]:
        """发送闸门 + 幂等交付。任何路径都复用同一发送编号与收件方快照。"""
        report = self._report(doc, order["report_no"])
        ver = self._version(report, order["version"])
        backup = self._completed_backup(doc, order["report_no"], order["version"])
        released = bool(ver.get("released"))
        gate = {
            "checked_at": now_str(),
            "check_method": "发送接口直接向归档查验同一版本已完成备份（archive_live_query）",
            "version_released": released,
            "backup_completed": backup is not None,
            "backup_no": backup["backup_no"] if backup else None,
            "receipt_no": backup["receipt_no"] if backup else None,
            "backup_drawing_count": (backup.get("archive_detail") or {}).get("drawing_count") if backup else None,
            "rejected_old_or_pending": True,
        }
        order["gate"] = gate

        if backup is None:
            order["status"] = "待交付"
            order["last_code"] = "backup_not_ready"
            order["last_message"] = (
                f"发送被拦截：{order['report_no']} {order['version']} 尚未办妥本版归档备份回执；"
                "不能用旧版本备份或处理中的申请放行")
            order["attempts"].append({"at": now_str(), "reason": reason, "result": "held",
                                      "code": "backup_not_ready", "detail": order["last_message"]})
            return {"delivered": False, "code": "backup_not_ready", "message": order["last_message"],
                    "send_no": order["send_no"]}
        if not released:
            order["status"] = "待交付"
            order["last_code"] = "version_not_released"
            order["last_message"] = f"发送被拦截：版本 {order['version']} 尚未批准发布"
            order["attempts"].append({"at": now_str(), "reason": reason, "result": "held",
                                      "code": "version_not_released", "detail": order["last_message"]})
            return {"delivered": False, "code": "version_not_released", "message": order["last_message"],
                    "send_no": order["send_no"]}

        # 闸门通过：按交付业务键幂等落收件记录（重试/确认续跑/并发相遇都只此一笔）
        delivery_key = (f"{order['task_no']}|{order['report_no']}|{order['version']}|"
                        f"{order['drawing_id']}|delivery")
        existing = next((d for d in doc["deliveries"] if d.get("delivery_biz_key") == delivery_key), None)
        if existing is None and order.get("delivery_no"):
            existing = next((d for d in doc["deliveries"] if d["delivery_no"] == order["delivery_no"]), None)
        if existing is not None:
            order["delivery_no"] = existing["delivery_no"]
            order["status"] = "已交付"
            order["last_code"] = None
            order["last_message"] = None
            order["attempts"].append({"at": now_str(), "reason": reason, "result": "already_delivered",
                                      "delivery_no": existing["delivery_no"],
                                      "detail": f"同一图纸已交付（{existing['delivery_no']}），重试不另开交付"})
            return {"delivered": True, "code": "already_delivered",
                    "message": f"第四张图已在本次外检任务收件记录中（交付单 {existing['delivery_no']}）",
                    "send_no": order["send_no"], "delivery_no": existing["delivery_no"],
                    "receipt_no": existing["receipt_no"]}

        delivery_no = self._next_no(doc, "delivery", "JF")
        drawing = next((d for d in ver["drawings"] if d["drawing_id"] == order["drawing_id"]), None)
        delivery = {
            "delivery_no": delivery_no,
            "delivery_biz_key": delivery_key,
            "send_no": order["send_no"],
            "task_no": order["task_no"],
            "task_name": order.get("task_name"),
            "recipient_snapshot": copy.deepcopy(order["recipient_snapshot"]),
            "recipient_name": order["recipient_name"],
            "report_no": order["report_no"],
            "report_title": order.get("report_title"),
            "version": order["version"],
            "version_label": order["version_label"],
            "drawing_ids": [order["drawing_id"]],
            "drawing_nos": [order["drawing_no"]],
            "drawing_names": [order["drawing_name"]],
            "drawing_count": 1,
            "material_summary": order["material_summary"],
            "backup_no": backup["backup_no"],
            "receipt_no": backup["receipt_no"],
            "backup_drawing_count": (backup.get("archive_detail") or {}).get("drawing_count"),
            "send_receipt_no": delivery_no,
            "delivered_at": now_str(),
            "channel": "外检任务收件记录",
            "kind": "换版补充材料（第四张图）",
        }
        doc["deliveries"].append(delivery)
        order["delivery_no"] = delivery_no
        order["status"] = "已交付"
        order["last_code"] = None
        order["last_message"] = None
        order["attempts"].append({"at": now_str(), "reason": reason, "result": "delivered",
                                  "delivery_no": delivery_no,
                                  "detail": f"已将 {order['drawing_no']} 与新版编号 {order['version']} "
                                            f"交到 {order['task_no']} 收件方 {order['recipient_name']}；"
                                            f"发送回执 {delivery_no} 关联实际备份回执 {backup['receipt_no']}"})
        self._audit(doc, actor, "第四张图送达外检",
                    f"交付单 {delivery_no}：{order['drawing_no']} → {order['task_no']}/"
                    f"{order['recipient_name']}，关联备份 {backup['backup_no']} 回执 {backup['receipt_no']}")
        return {"delivered": True, "code": "delivered",
                "message": f"已发送并送达：{order['drawing_no']}（新版 {order['version']}）已进入外检任务 "
                           f"{order['task_no']} 收件记录，交付单 {delivery_no}，关联备份回执 {backup['receipt_no']}",
                "send_no": order["send_no"], "delivery_no": delivery_no,
                "receipt_no": backup["receipt_no"]}

    # ---- 通用模块行投影（供 /api/<module> 统一资源接口） -------------------

    @staticmethod
    def _paginate(rows: list[dict[str, Any]], filters: dict[str, str] | None,
                  keyword: str | None, status: str | None, page: int, size: int,
                  search_fields: list[str]) -> tuple[list[dict[str, Any]], int]:
        for field, expected in (filters or {}).items():
            if not expected:
                continue
            rows = [r for r in rows if expected.casefold() in str(r.get(field, "")).casefold()]
        if keyword:
            rows = [r for r in rows
                    if any(keyword.casefold() in str(r.get(f, "")).casefold() for f in search_fields)]
        if status:
            rows = [r for r in rows if r.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def loan_row(self, loan: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
        """把借阅单投影成通用模块表格行（中文字段 + 完整嵌套详情）。"""
        view = self.loan_view(loan, doc)
        receipts = view.get("backup_receipts", [])
        return {
            "id": loan["id"],
            "status": loan["status"],
            "pending": loan["status"] != "已归还",
            "abnormal": False,
            "借阅单号": loan["loan_no"],
            "外检任务编号": loan["task_no"],
            "报告编号": loan["report_no"],
            "版本": loan["version"],
            "图纸清单": "、".join(loan.get("drawing_nos", [])),
            "图纸张数": loan["drawing_count"],
            "借阅申请人": loan["applicant"],
            "实际借阅人": (loan.get("claim") or {}).get("claimed_by", ""),
            "收件方": f"{loan['recipient_name']}（{loan['recipient_snapshot'].get('org', '')}）",
            "借阅状态": loan["status"],
            "登记时间": loan["created_at"],
            "领用单号": (loan.get("claim") or {}).get("pickup_no", ""),
            "归还时间": (loan.get("return_record") or {}).get("returned_at", ""),
            "归档备份回执": "、".join(r["receipt_no"] for r in receipts) or (
                (loan.get("claim") or {}).get("backup_receipt_no") or ""),
            "备注说明": loan.get("remark", ""),
            # 嵌套详情，供详情接口/弹窗与校验脚本使用
            "_detail": view,
        }

    def list_loans(self, *, filters: dict[str, str] | None = None, keyword: str | None = None,
                   status: str | None = None, page: int = 1, size: int = 20
                   ) -> tuple[list[dict[str, Any]], int]:
        doc = self.snapshot()
        rows = [self.loan_row(l, doc) for l in doc["loans"]]
        return self._paginate(rows, filters, keyword, status, page, size,
                              ["借阅单号", "外检任务编号", "报告编号", "版本", "借阅申请人"])

    def get_loan_row(self, entry_id: int) -> dict[str, Any] | None:
        doc = self.snapshot()
        loan = next((l for l in doc["loans"] if int(l.get("id", 0)) == int(entry_id)), None)
        return self.loan_row(loan, doc) if loan else None

    def backup_row(self, b: dict[str, Any]) -> dict[str, Any]:
        detail = b.get("archive_detail") or {}
        return {
            "id": b.get("id") or 0,
            "status": b["status"],
            "pending": b["status"] != "已完成",
            "abnormal": False,
            "备份编号": b["backup_no"],
            "报告编号": b["report_no"],
            "版本": b["version"],
            "备份状态": b["status"],
            "图纸张数": detail.get("drawing_count") or (
                len(detail.get("drawings", [])) if detail else 0),
            "备份回执编号": b.get("receipt_no") or "",
            "归档人": b.get("archived_by") or b.get("applied_by") or "",
            "申请时间": b.get("applied_at") or "",
            "完成时间": b.get("completed_at") or "",
            "备注说明": b.get("remark", ""),
            "_detail": copy.deepcopy(b),
        }

    def list_backups(self, *, filters: dict[str, str] | None = None, keyword: str | None = None,
                     status: str | None = None, page: int = 1, size: int = 20
                     ) -> tuple[list[dict[str, Any]], int]:
        doc = self.snapshot()
        rows = []
        for idx, b in enumerate(doc["backups"], start=1):
            row = self.backup_row(b)
            row["id"] = idx
            rows.append(row)
        return self._paginate(rows, filters, keyword, status, page, size,
                              ["备份编号", "报告编号", "版本", "备份回执编号"])

    def get_backup_row(self, entry_id: int) -> dict[str, Any] | None:
        doc = self.snapshot()
        if not (1 <= int(entry_id) <= len(doc["backups"])):
            return None
        return self.backup_row(doc["backups"][int(entry_id) - 1])

    def send_row(self, o: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": o["id"],
            "status": o["status"],
            "pending": o["status"] != "已交付",
            "abnormal": False,
            "发送编号": o["send_no"],
            "外检任务编号": o["task_no"],
            "收件方": o["recipient_name"],
            "报告编号": o["report_no"],
            "版本": o["version"],
            "发送材料": o["material_summary"],
            "图纸编号": o["drawing_no"],
            "发送状态": o["status"],
            "发送回执编号": o.get("delivery_no") or "",
            "使用备份回执": (o.get("gate") or {}).get("receipt_no") or "",
            "提交人": o.get("requested_by", ""),
            "提交时间": o.get("created_at", ""),
            "重试次数": o.get("retry_count", 0),
            "备注说明": o.get("last_message") or "",
            "_detail": copy.deepcopy(o),
        }

    def list_sends(self, *, filters: dict[str, str] | None = None, keyword: str | None = None,
                   status: str | None = None, page: int = 1, size: int = 20
                   ) -> tuple[list[dict[str, Any]], int]:
        doc = self.snapshot()
        rows = [self.send_row(o) for o in doc["send_orders"]]
        return self._paginate(rows, filters, keyword, status, page, size,
                              ["发送编号", "外检任务编号", "报告编号", "版本", "图纸编号"])

    def get_send_row(self, entry_id: int) -> dict[str, Any] | None:
        doc = self.snapshot()
        order = next((o for o in doc["send_orders"] if int(o.get("id", 0)) == int(entry_id)), None)
        return self.send_row(order) if order else None

    def confirmation_row(self, c: dict[str, Any], idx: int) -> dict[str, Any]:
        return {
            "id": idx,
            "status": c["status"],
            "pending": c["status"] != "已送达",
            "abnormal": c["status"] == "拦截未送达",
            "确认编号": c["confirm_no"],
            "报告编号": c["report_no"],
            "版本": c["version"],
            "备份编号": c["backup_no"],
            "备份回执编号": c["receipt_no"],
            "送达状态": c["status"],
            "报告端接入状态": doc_access_status(c),
            "生成时间": c.get("created_at", ""),
            "送达时间": c.get("delivered_at") or "",
            "_detail": copy.deepcopy(c),
        }

    def list_confirmations(self, *, filters: dict[str, str] | None = None, keyword: str | None = None,
                           status: str | None = None, page: int = 1, size: int = 20
                           ) -> tuple[list[dict[str, Any]], int]:
        doc = self.snapshot()
        rows = [self.confirmation_row(c, idx) for idx, c in enumerate(doc["confirmations"], start=1)]
        return self._paginate(rows, filters, keyword, status, page, size,
                              ["确认编号", "报告编号", "版本", "备份回执编号"])

    def get_confirmation_row(self, entry_id: int) -> dict[str, Any] | None:
        doc = self.snapshot()
        if not (1 <= int(entry_id) <= len(doc["confirmations"])):
            return None
        return self.confirmation_row(doc["confirmations"][int(entry_id) - 1], int(entry_id))

    def task_row(self, t: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
        view = self.task_view(t, doc)
        return {
            "id": t["id"],
            "status": t["status"],
            "pending": t["status"] != "已完成",
            "abnormal": False,
            "外检任务编号": t["task_no"],
            "任务名称": t["task_name"],
            "收件方": t["recipient"]["name"],
            "收件单位": t["recipient"]["org"],
            "联系方式": t["recipient"]["contact"],
            "任务状态": t["status"],
            "已收图纸": "、".join(view["received_drawing_ids"]) or "（暂无）",
            "收件记录": f"{view['received_count']} 笔交付 / {view['received_drawing_total']} 张图纸",
            "备注说明": t.get("remark", ""),
            "_detail": view,
        }

    def list_tasks(self, *, filters: dict[str, str] | None = None, keyword: str | None = None,
                    status: str | None = None, page: int = 1, size: int = 20
                    ) -> tuple[list[dict[str, Any]], int]:
        doc = self.snapshot()
        rows = [self.task_row(t, doc) for t in doc["external_tasks"]]
        return self._paginate(rows, filters, keyword, status, page, size,
                              ["外检任务编号", "任务名称", "收件方", "收件单位"])

    def get_task_row(self, entry_id: int) -> dict[str, Any] | None:
        doc = self.snapshot()
        task = next((t for t in doc["external_tasks"] if int(t.get("id", 0)) == int(entry_id)), None)
        return self.task_row(task, doc) if task else None


def doc_access_status(conf: dict[str, Any]) -> str:
    return "已接入" if conf.get("status") == "已送达" else "待备份"


engine = ArchiveFlowEngine()

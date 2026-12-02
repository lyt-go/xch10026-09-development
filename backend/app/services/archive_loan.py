"""归档借阅业务的通用模块适配器。

新的“归档借阅单”等领域对象同时接入统一资源路由（/api/<module>、
/api/<module>/<id>/actions），这样既有的工作台、列表筛选、导出、动作契约
与前端通用页面都能直接办理；真正的状态机与幂等规则在 ``app.flow_domain``。

模块对照：
  archive_loan          归档借阅单（登记 / 领用 / 还件）
  archive_backup        归档备份记录（申请 / 提交完成出回执）
  archive_send          外检补充发送单（提交 / 同编号重试）
  archive_confirmation 报告端接入确认（补送原确认）
  external_inspection   外检任务与收件记录（只读核对）
"""
from __future__ import annotations

from typing import Any

from app.flow_domain import FlowError, engine
from app.schemas import ActionPayload
from app.services.base import BaseModuleService


class _FlowAdapter(BaseModuleService):
    """把通用 CRUD/动作调用转派给流程引擎；数据不在模块 JSON 仓库里。"""

    # 子类必须覆盖
    ENGINE_LIST = "list_loans"
    ENGINE_GET_ROW = "get_loan_row"

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        return getattr(engine, self.ENGINE_LIST)(
            filters=filters, keyword=keyword, status=status, page=page, size=size)

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return getattr(engine, self.ENGINE_GET_ROW)(entry_id)

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        raise NotImplementedError

    def run_action(self, entry_id: int, action: str, payload: ActionPayload | None = None):
        raise NotImplementedError


class ArchiveLoanService(_FlowAdapter):
    MODULE = "archive_loan"
    ENTITY = "归档借阅单"
    ENGINE_LIST = "list_loans"
    ENGINE_GET_ROW = "get_loan_row"
    LIST_FIELDS = ["借阅单号", "外检任务编号", "报告编号", "版本", "图纸清单", "图纸张数",
                   "借阅申请人", "实际借阅人", "收件方", "借阅状态", "登记时间",
                   "领用单号", "归还时间", "归档备份回执"]
    REQUIRED_FIELDS = ["外检任务编号", "报告编号", "版本"]
    STATUS_ORDER = ["已登记", "已领用", "已归还"]
    ACTION_RULES = {}

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        try:
            loan, _created, message = engine.register_loan(values)
            row = engine.loan_row(loan, engine.snapshot())
            row["_message"] = message
            return row, []
        except FlowError as exc:
            if exc.code == "missing_fields":
                missing = [part.replace("缺少必填字段：", "") for part in exc.message.split("、")]
                return None, missing
            return None, [f"biz_error::{exc.code}::{exc.message}"]

    def run_action(self, entry_id: int, action: str, payload: ActionPayload | None = None):
        row = self.get_entry(entry_id)
        if row is None:
            return None, f"归档借阅单 {entry_id} 不存在"
        remark = (payload.remark if payload else None) or None
        action = (action or "").strip()
        try:
            if "领用" in action or "领取" in action or "取件" in action or action == "claim":
                loan, _reused, message = engine.claim_loan(
                    row["借阅单号"], {"claimed_by": remark}, actor="归档员办理领用")
                return engine.loan_row(loan, engine.snapshot()), message
            if "还" in action or action in ("归还", "return"):
                loan, _reused, message = engine.return_loan(
                    row["借阅单号"], {"returned_by": remark}, actor="归档员办理还件")
                return engine.loan_row(loan, engine.snapshot()), message
            return None, f"动作「{action}」不属于归档借阅单可执行范围（可用：领用、归还）"
        except FlowError as exc:
            return None, exc.message


class ArchiveBackupService(_FlowAdapter):
    MODULE = "archive_backup"
    ENTITY = "归档备份记录"
    ENGINE_LIST = "list_backups"
    ENGINE_GET_ROW = "get_backup_row"
    LIST_FIELDS = ["备份编号", "报告编号", "版本", "备份状态", "图纸张数", "备份回执编号",
                   "归档人", "申请时间", "完成时间", "备注说明"]
    REQUIRED_FIELDS = ["报告编号", "版本"]
    STATUS_ORDER = ["备份中", "已完成"]
    ACTION_RULES = {}

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        try:
            backup, _created, message = engine.apply_backup(values)
            row = engine.backup_row(backup)
            row["id"] = self._row_id_for(backup["backup_no"])
            row["_message"] = message
            return row, []
        except FlowError as exc:
            if exc.code == "missing_fields":
                return None, ["报告编号", "版本"]
            return None, [f"biz_error::{exc.code}::{exc.message}"]

    @staticmethod
    def _row_id_for(backup_no: str) -> int:
        doc = engine.snapshot()
        return next((i for i, b in enumerate(doc["backups"], start=1)
                     if b["backup_no"] == backup_no), 0)

    def run_action(self, entry_id: int, action: str, payload: ActionPayload | None = None):
        row = self.get_entry(entry_id)
        if row is None:
            return None, f"归档备份记录 {entry_id} 不存在"
        action = (action or "").strip()
        if any(k in action for k in ("提交备份", "完成备份", "办理备份", "执行备份", "备份完成", "complete")):
            try:
                result = engine.complete_backup(row["备份编号"], actor="归档员办理备份")
                backup = result["backup"]
                new_row = engine.backup_row(backup)
                new_row["id"] = entry_id
                return new_row, (
                    f"备份已完成：{backup['backup_no']} 生成归档备份回执 {backup['receipt_no']}，"
                    f"归档详情可查 {backup['archive_detail']['drawing_count']} 张图纸")
            except FlowError as exc:
                return None, exc.message
        return None, f"动作「{action}」不属于归档备份记录可执行范围（可用：提交备份/办理备份）"


class ArchiveSendService(_FlowAdapter):
    MODULE = "archive_send"
    ENTITY = "外检发送单"
    ENGINE_LIST = "list_sends"
    ENGINE_GET_ROW = "get_send_row"
    LIST_FIELDS = ["发送编号", "外检任务编号", "收件方", "报告编号", "版本", "发送材料",
                   "图纸编号", "发送状态", "发送回执编号", "使用备份回执", "提交人", "提交时间"]
    REQUIRED_FIELDS = ["报告编号", "外检任务编号"]
    STATUS_ORDER = ["待核验", "待交付", "已交付"]
    ACTION_RULES = {}

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        try:
            order, result = engine.submit_send(values)
            row = engine.send_row(order)
            row["_message"] = result.get("message")
            row["_delivered"] = result.get("delivered")
            return row, []
        except FlowError as exc:
            if exc.code == "missing_fields":
                return None, ["报告编号", "外检任务编号"]
            return None, [f"biz_error::{exc.code}::{exc.message}"]

    def run_action(self, entry_id: int, action: str, payload: ActionPayload | None = None):
        row = self.get_entry(entry_id)
        if row is None:
            return None, f"外检发送单 {entry_id} 不存在"
        action = (action or "").strip()
        if "重试" in action or action in ("retry", "重新发送"):
            try:
                order, result = engine.retry_send(row["发送编号"], actor="报告员重试")
                return engine.send_row(order), result.get("message", "重试完成")
            except FlowError as exc:
                return None, exc.message
        return None, f"动作「{action}」不属于外检发送单可执行范围（可用：重试发送）"


class ArchiveConfirmationService(_FlowAdapter):
    MODULE = "archive_confirmation"
    ENTITY = "报告端接入确认"
    ENGINE_LIST = "list_confirmations"
    ENGINE_GET_ROW = "get_confirmation_row"
    LIST_FIELDS = ["确认编号", "报告编号", "版本", "备份编号", "备份回执编号",
                   "送达状态", "报告端接入状态", "生成时间", "送达时间"]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["待送达", "拦截未送达", "已送达"]
    ACTION_RULES = {}

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        return None, ["biz_error::confirmation_readonly::接入确认由归档备份完成时生成，只能补送"]

    def run_action(self, entry_id: int, action: str, payload: ActionPayload | None = None):
        row = self.get_entry(entry_id)
        if row is None:
            return None, f"接入确认 {entry_id} 不存在"
        action = (action or "").strip()
        if "补送" in action or "送达" in action or "确认" in action or action == "deliver":
            try:
                result = engine.deliver_confirmation(row["确认编号"], actor="报告端补送确认")
                conf = result["confirmation"]
                new_row = engine.confirmation_row(conf, entry_id)
                return new_row, (
                    f"原接入确认 {conf['confirm_no']} 已补送，报告端状态置为已接入"
                    + (f"；续跑发送单：{'、'.join(result['resumed_send_nos'])}"
                       if result.get("resumed_send_nos") else ""))
            except FlowError as exc:
                return None, exc.message
        return None, f"动作「{action}」不属于接入确认可执行范围（可用：补送确认）"


class ExternalInspectionService(_FlowAdapter):
    MODULE = "external_inspection"
    ENTITY = "外检任务"
    ENGINE_LIST = "list_tasks"
    ENGINE_GET_ROW = "get_task_row"
    LIST_FIELDS = ["外检任务编号", "任务名称", "收件方", "收件单位", "联系方式",
                   "任务状态", "已收图纸", "收件记录", "备注说明"]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["进行中", "已完成"]
    ACTION_RULES = {}

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        return None, ["biz_error::task_seeded::外检任务为场景主数据，由归档流程维护，不支持手工登记"]

    def run_action(self, entry_id: int, action: str, payload: ActionPayload | None = None):
        return None, f"外检任务为只读核对对象，不支持动作「{action}」"

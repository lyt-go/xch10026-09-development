"""归档借阅全流程专用接口。

路由以相对路径声明，在 ``app.main`` 中同时挂载到多个前缀，便于不同调用方按
业务语义访问：
  /api/archive-flow/*   （主契约）
  /api/archive-loan/*    （归档借阅单语义别名）
  /api/archive/*         （归档域短别名）

通用资源路由 /api/{module} 仍提供 archive_loan 等模块的标准 CRUD/动作接口。
本路由必须先于 resource 路由注册，避免 /api/archive-flow/state 这类两段路径
被 /api/{module}/{entry_id}（entry_id 为 int）抢先匹配。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.flow_domain import FlowError, engine

router = APIRouter(tags=["归档借阅全流程"])


async def _body(request: Request) -> dict[str, Any]:
    try:
        data = await request.json()
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    # 同时兼容通用资源契约的 {"values": {...}} 包裹与直接字段体；顶层字段优先
    nested = data.get("values")
    if isinstance(nested, dict):
        return {**nested, **data}
    return data


def _fail(exc: FlowError) -> JSONResponse:
    if exc.http_status and exc.http_status >= 400:
        raise HTTPException(status_code=exc.http_status, detail=exc.message)
    return JSONResponse(
        status_code=200,
        content={"ok": False, "code": exc.code, "message": exc.message},
    )


def _ok(message: str, **payload: Any) -> dict[str, Any]:
    return {"ok": True, "message": message, **payload}


@router.get("")
def root() -> dict[str, Any]:
    """命名空间根：自描述入口，方便调用方发现状态与接口目录。"""
    return {
        "ok": True,
        "service": "archive-flow",
        "message": "归档借阅全流程：备份回执、借阅单、外检补发、接入确认",
        "state_url": "/api/archive-flow/state",
        "catalog_url": "/api/archive-flow/catalog",
        "scenario": SCENARIO_HINTS,
    }


CATALOG = {
    "state": "GET /api/archive-flow/state",
    "reports": "GET /api/archive-flow/reports",
    "report_detail": "GET /api/archive-flow/reports/{report_no}",
    "release": "POST /api/archive-flow/reports/{report_no}/versions/{version}/release",
    "send_drawing": "POST /api/archive-flow/reports/{report_no}/send",
    "tasks": "GET /api/archive-flow/external-tasks",
    "task_detail_with_inbox": "GET /api/archive-flow/external-tasks/{task_no}",
    "loans": "GET/POST /api/archive-flow/loans",
    "loan_detail": "GET /api/archive-flow/loans/{loan_no}",
    "claim": "POST /api/archive-flow/loans/{loan_no}/claim",
    "return": "POST /api/archive-flow/loans/{loan_no}/return",
    "backups": "GET/POST /api/archive-flow/backups",
    "complete_backup": "POST /api/archive-flow/backups/{backup_no}/complete",
    "confirmations": "GET /api/archive-flow/confirmations",
    "deliver_confirmation": "POST /api/archive-flow/confirmations/{confirm_no}/deliver",
    "block_confirmation_channel": "POST /api/archive-flow/controls/confirmation-block",
    "send_orders": "GET/POST /api/archive-flow/send-orders",
    "retry_send": "POST /api/archive-flow/send-orders/{send_no}/retry",
    "deliveries": "GET /api/archive-flow/deliveries",
    "generic_modules": [
        "GET/POST /api/archive_loan", "POST /api/archive_loan/{id}/actions（领用/归还）",
        "GET/POST /api/archive_backup", "POST /api/archive_backup/{id}/actions（提交备份）",
        "GET/POST /api/archive_send", "POST /api/archive_send/{id}/actions（重试发送）",
        "GET /api/archive_confirmation", "POST /api/archive_confirmation/{id}/actions（补送确认）",
        "GET /api/external_inspection",
    ],
}

SCENARIO_HINTS = {
    "report_no": "KC-2026-018",
    "old_version": "A4",
    "new_version": "A5",
    "new_drawing_id": "A5-TU-04",
    "external_task_no": "WJ-2026-031",
    "recipient_name": "陈外检",
    "old_backup_receipt": "HB-AR-20260920-A4-001",
}


# ---- 总览 / 目录 ----------------------------------------------------------

@router.get("/state")
def get_state() -> dict[str, Any]:
    return engine.state()


@router.get("/catalog")
def get_catalog() -> dict[str, Any]:
    return {"ok": True, "catalog": CATALOG, "scenario": SCENARIO_HINTS}


# ---- 报告与版本 -----------------------------------------------------------

@router.get("/reports")
def list_reports() -> dict[str, Any]:
    doc = engine.snapshot()
    items = [engine.report_view(r, doc) for r in doc["reports"]]
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/reports/{report_no}")
def get_report(report_no: str) -> dict[str, Any]:
    doc = engine.snapshot()
    report = engine._report(doc, report_no)
    view = engine.report_view(report, doc)
    view["loans"] = [engine.loan_view(l, doc) for l in doc["loans"]
                     if l["report_no"] == report_no]
    view["deliveries"] = [d for d in doc["deliveries"] if d["report_no"] == report_no]
    return {"ok": True, "item": view}


@router.post("/reports/{report_no}/versions/{version}/release")
async def release_version(report_no: str, version: str, request: Request) -> Any:
    data = await _body(request)
    actor = data.get("actor") or data.get("operator") or "勘察报告室"
    try:
        view, created, message = engine.release_version(report_no, version, actor=actor)
    except FlowError as exc:
        return _fail(exc)
    return _ok(message, created=created, report=view)


@router.post("/reports/{report_no}/send")
async def send_from_report(report_no: str, request: Request) -> Any:
    data = await _body(request)
    data["report_no"] = report_no
    try:
        order, result = engine.submit_send(data, actor=data.get("actor") or data.get("requested_by"))
    except FlowError as exc:
        return _fail(exc)
    return JSONResponse(status_code=200, content={
        "ok": bool(result.get("delivered")),
        "code": result.get("code"),
        "message": result.get("message"),
        "send_no": result.get("send_no"),
        "delivery_no": result.get("delivery_no"),
        "receipt_no": result.get("receipt_no"),
        "send_order": order,
    })


# ---- 外检任务与收件记录 ----------------------------------------------------

@router.get("/external-tasks")
def list_tasks() -> dict[str, Any]:
    doc = engine.snapshot()
    items = [engine.task_view(t, doc) for t in doc["external_tasks"]]
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/external-tasks/{task_ref}")
def get_task(task_ref: str) -> dict[str, Any]:
    doc = engine.snapshot()
    task = engine._task(doc, task_ref)
    return {"ok": True, "item": engine.task_view(task, doc)}


# ---- 归档借阅单 -----------------------------------------------------------

@router.get("/loans")
def list_loans(task_no: str | None = None, status: str | None = None) -> dict[str, Any]:
    doc = engine.snapshot()
    loans = [engine.loan_view(l, doc) for l in doc["loans"]]
    if task_no:
        loans = [l for l in loans if l["task_no"] == task_no]
    if status:
        loans = [l for l in loans if l["status"] == status]
    return {"ok": True, "items": list(reversed(loans)), "total": len(loans)}


@router.get("/loans/{loan_ref}")
def get_loan(loan_ref: str) -> dict[str, Any]:
    doc = engine.snapshot()
    loan = engine._loan(doc, loan_ref)
    return {"ok": True, "item": engine.loan_view(loan, doc)}


@router.post("/loans")
async def create_loan(request: Request) -> Any:
    data = await _body(request)
    try:
        loan, created, message = engine.register_loan(data, actor=data.get("actor"))
    except FlowError as exc:
        return _fail(exc)
    return _ok(message, created=created, loan=loan, entry=engine.loan_row(loan, engine.snapshot()))


@router.post("/loans/{loan_ref}/claim")
async def claim_loan(loan_ref: str, request: Request) -> Any:
    data = await _body(request)
    try:
        loan, reused, message = engine.claim_loan(
            loan_ref, data, actor=data.get("actor") or "归档员办理领用")
    except FlowError as exc:
        return _fail(exc)
    return _ok(message, reused=reused, loan=loan)


@router.post("/loans/{loan_ref}/return")
async def return_loan(loan_ref: str, request: Request) -> Any:
    data = await _body(request)
    try:
        loan, reused, message = engine.return_loan(
            loan_ref, data, actor=data.get("actor") or "归档员办理还件")
    except FlowError as exc:
        return _fail(exc)
    return _ok(message, reused=reused, loan=loan)


# ---- 归档备份与回执 --------------------------------------------------------

@router.get("/backups")
def list_backups() -> dict[str, Any]:
    doc = engine.snapshot()
    return {"ok": True, "items": list(reversed(doc["backups"])), "total": len(doc["backups"])}


@router.get("/backups/{backup_ref}")
def get_backup(backup_ref: str) -> dict[str, Any]:
    doc = engine.snapshot()
    backup = engine._backup(doc, backup_ref)
    return {"ok": True, "item": backup}


@router.post("/backups")
async def apply_backup(request: Request) -> Any:
    data = await _body(request)
    try:
        backup, created, message = engine.apply_backup(data, actor=data.get("actor"))
    except FlowError as exc:
        return _fail(exc)
    return _ok(message, created=created, backup=backup)


@router.post("/backups/{backup_ref}/complete")
async def complete_backup(backup_ref: str, request: Request) -> Any:
    data = await _body(request)
    try:
        result = engine.complete_backup(backup_ref, actor=data.get("actor") or "归档员办理备份")
    except FlowError as exc:
        return _fail(exc)
    backup = result["backup"]
    if result.get("already_completed"):
        message = f"备份 {backup['backup_no']} 已完成，回执 {backup['receipt_no']}（幂等返回）"
    else:
        conf = result["confirmation"]
        message = (
            f"新版备份已提交成功：{backup['backup_no']} 生成归档备份回执 {backup['receipt_no']}，"
            f"归档详情可查 {backup['archive_detail']['drawing_count']} 张图；"
            f"接入确认 {conf['confirm_no']} 当前状态：{conf['status']}")
    return _ok(message, **result)


# ---- 报告端接入确认与通道控制 ----------------------------------------------

@router.get("/confirmations")
def list_confirmations() -> dict[str, Any]:
    doc = engine.snapshot()
    return {"ok": True, "items": list(reversed(doc["confirmations"])),
            "report_access": doc.get("report_access", {}), "total": len(doc["confirmations"])}


@router.post("/confirmations/{confirm_no}/deliver")
async def deliver_confirmation(confirm_no: str, request: Request) -> Any:
    data = await _body(request)
    try:
        result = engine.deliver_confirmation(confirm_no, actor=data.get("actor"))
    except FlowError as exc:
        return _fail(exc)
    conf = result["confirmation"]
    message = (f"原接入确认 {conf['confirm_no']} 已补送，报告端接入状态："
               f"{result['report_access'] and result['report_access'].get('access_status')}")
    if result.get("resumed_send_nos"):
        message += f"；已续跑待交付发送：{'、'.join(result['resumed_send_nos'])}"
    return _ok(message, **result)


@router.post("/controls/confirmation-block")
async def set_confirmation_block(request: Request) -> Any:
    data = await _body(request)
    blocked = bool(data.get("blocked", data.get("block", False)))
    controls = engine.set_confirmation_blocked(blocked, actor=data.get("actor"))
    return _ok(
        "接入确认通道已拦截：此后完成的备份，其接入确认停在“拦截未送达”，报告端保持待备份"
        if blocked else "接入确认通道已恢复",
        controls=controls)


# ---- 外检发送单与重试 / 交付记录 -------------------------------------------

@router.get("/send-orders")
def list_send_orders() -> dict[str, Any]:
    doc = engine.snapshot()
    return {"ok": True, "items": [engine.send_view(o, doc) for o in reversed(doc["send_orders"])],
            "total": len(doc["send_orders"])}


@router.get("/send-orders/{send_ref}")
def get_send_order(send_ref: str) -> dict[str, Any]:
    doc = engine.snapshot()
    order = engine._send(doc, send_ref)
    return {"ok": True, "item": engine.send_view(order, doc)}


@router.post("/send-orders")
async def create_send_order(request: Request) -> Any:
    data = await _body(request)
    try:
        order, result = engine.submit_send(data, actor=data.get("actor"))
    except FlowError as exc:
        return _fail(exc)
    return JSONResponse(status_code=200, content={
        "ok": bool(result.get("delivered")),
        "code": result.get("code"),
        "message": result.get("message"),
        "send_no": result.get("send_no") or order.get("send_no"),
        "delivery_no": result.get("delivery_no"),
        "receipt_no": result.get("receipt_no"),
        "send_order": order,
    })


@router.post("/send-orders/{send_ref}/retry")
async def retry_send(send_ref: str, request: Request) -> Any:
    data = await _body(request)
    try:
        order, result = engine.retry_send(send_ref, actor=data.get("actor") or "报告员重试")
    except FlowError as exc:
        return _fail(exc)
    return JSONResponse(status_code=200, content={
        "ok": bool(result.get("delivered")),
        "code": result.get("code"),
        "message": result.get("message"),
        "send_no": order["send_no"],
        "recipient_name": order["recipient_name"],
        "retry_count": order.get("retry_count"),
        "delivery_no": result.get("delivery_no") or order.get("delivery_no"),
        "receipt_no": result.get("receipt_no"),
        "send_order": order,
    })


@router.get("/deliveries")
def list_deliveries() -> dict[str, Any]:
    doc = engine.snapshot()
    return {"ok": True, "items": list(reversed(doc["deliveries"])),
            "total": len(doc["deliveries"])}

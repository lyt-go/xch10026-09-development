#!/usr/bin/env python3
"""归档借阅全流程 —— 按题目叙述逐笔验证的端到端脚本（仅用标准库）。

用法：
    python3 scripts/verify_archive_flow.py

脚本会自己用 backend/.venv 的 uvicorn 拉起两个临时后端（独立 DB/流程文件），
跑完叙事 A（主链路：直接查验归档发图 + 重启同编号重试 + 确认/重试相遇 + 还件核对）
与叙事 B（待交付保存 → 接入确认续跑 + 通用模块契约 + 发布回执拦截），
最后关闭服务并以退出码反映成败。
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
UVICORN = BACKEND_DIR / ".venv" / "bin" / "uvicorn"

PASS = 0
FAIL = 0
FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}" + (f" —— {detail}" if detail else ""))
    else:
        FAIL += 1
        FAILURES.append(f"{name} {detail}")
        print(f"  ❌ {name} —— {detail}")


class Server:
    def __init__(self, port: int, workdir: Path):
        self.port = port
        self.workdir = workdir
        self.base = f"http://127.0.0.1:{port}"
        self.proc: subprocess.Popen | None = None
        self.env = os.environ.copy()
        self.env["WORKBENCH_DB"] = str(workdir / "workbench.sqlite3")
        self.env["ARCHIVE_FLOW_STORE"] = str(workdir / "archive_flow_saga.json")
        self.env["PYTHONUNBUFFERED"] = "1"

    def start(self) -> None:
        self.proc = subprocess.Popen(
            [str(UVICORN), "app.main:app", "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=str(BACKEND_DIR), env=self.env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        deadline = time.time() + 40
        while time.time() < deadline:
            if self.proc.poll() is not None:
                out = self.proc.stdout.read() if self.proc.stdout else ""
                raise RuntimeError(f"uvicorn 提前退出:\n{out[-3000:]}")
            try:
                with urllib.request.urlopen(f"{self.base}/api/health", timeout=2) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.5)
        raise RuntimeError("服务启动超时")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)
        self.proc = None

    def restart(self) -> None:
        self.stop()
        time.sleep(1)
        self.start()


def req(server: Server, method: str, path: str, body: dict | None = None,
        timeout: int = 20) -> tuple[int, dict | list | None]:
    url = server.base + path
    data = None
    headers = {"Content-Type": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw) if raw else None
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}
    except Exception as exc:  # 连接问题等
        return 0, {"_connection_error": str(exc)}


def jget(server: Server, path: str) -> dict:
    status, data = req(server, "GET", path)
    assert status == 200 and isinstance(data, dict), f"GET {path} -> {status} {data}"
    return data


def jpost(server: Server, path: str, body: dict | None = None) -> dict:
    status, data = req(server, "POST", path, body or {})
    assert status in (200, 404), f"POST {path} -> {status} {data}"
    return data if isinstance(data, dict) else {}


def section(title: str) -> None:
    print(f"\n{'='*78}\n{title}\n{'='*78}")


# ---------------------------------------------------------------------------
# 叙事 A：主链路（直接查验归档发图 + 重启同编号重试 + 相遇幂等 + 还件核对）
# ---------------------------------------------------------------------------

def scenario_a(port: int, workdir: Path) -> None:
    section("叙事 A：旧版借阅单 + 新版第四张图补发（同一收件方、重启重试、只收一次）")
    srv = Server(port, workdir)
    srv.start()
    try:
        # --- 0. 初始场景就绪 ---
        state = jget(srv, "/api/archive-flow/state")
        report = state["reports"][0]
        check("种子报告编号为实际报告号 KC-2026-018", report["report_no"] == "KC-2026-018",
              report["report_no"])
        versions = {v["version"]: v for v in report["versions"]}
        check("A4 旧版恰有三张归档图纸",
              [d["drawing_id"] for d in versions["A4"]["drawings"]] ==
              ["A4-TU-01", "A4-TU-02", "A4-TU-03"])
        check("A5 新版有四张图且第四张为新增",
              len(versions["A5"]["drawings"]) == 4 and
              versions["A5"]["drawings"][-1]["drawing_id"] == "A5-TU-04" and
              versions["A5"]["drawings"][-1].get("is_new") is True)
        task = state["external_tasks"][0]
        check("外检任务 WJ-2026-031 与固定收件方陈外检已就绪",
              task["task_no"] == "WJ-2026-031" and task["recipient"]["name"] == "陈外检"
              and bool(task["recipient"]["address"]))
        a4_backup = next(b for b in state["backups"] if b["version"] == "A4")
        check("A4 旧版已有完成备份与归档备份回执",
              a4_backup["status"] == "已完成" and a4_backup["receipt_no"] == "HB-AR-20260920-A4-001"
              and a4_backup["archive_detail"]["drawing_count"] == 3)
        check("报告端 A5 初始显示待备份",
              state["report_access"]["KC-2026-018"]["A5"]["access_status"] == "待备份")

        # --- 1. 从借阅登记列表申请 A4 旧版；重投仍是同一借阅单 ---
        loan_body = {"task_no": "WJ-2026-031", "report_no": "KC-2026-018",
                     "version": "A4", "applicant": "陈外检（外检人员）",
                     "idempotency_key": "narrative-a-loan-a4"}
        r1 = jpost(srv, "/api/archive-flow/loans", loan_body)
        check("借阅登记成功", r1.get("ok") is True and r1.get("loan"), r1.get("message", ""))
        loan = r1["loan"]
        loan_no = loan["loan_no"]
        loan_id = loan["id"]
        check("借阅单为 A4 完整三张快照",
              loan["drawing_count"] == 3 and
              [d["drawing_id"] for d in loan["drawings"]] ==
              ["A4-TU-01", "A4-TU-02", "A4-TU-03"])
        r1b = jpost(srv, "/api/archive-flow/loans", loan_body)
        check("重投登记命中同一个借阅单（不另开）",
              r1b.get("loan", {}).get("loan_no") == loan_no and r1b.get("created") is False,
              f"{loan_no} -> {r1b.get('loan', {}).get('loan_no')}")
        detail = jget(srv, f"/api/archive-flow/loans/{loan_no}")["item"]
        check("登记后仅能查到 A4 一版备份回执",
              [r["version"] for r in detail["backup_receipts"]] == ["A4"])

        # --- 2. 通用模块契约：/api/archive_loan 登记 + 重投幂等 ---
        gen_body = {"values": {"外检任务编号": "WJ-2026-031", "报告编号": "KC-2026-018",
                               "版本": "A4", "借阅申请人": "赵外检"}}
        g1 = jpost(srv, "/api/archive_loan", gen_body)
        check("通用 /api/archive_loan 登记成功", g1.get("ok") is True, g1.get("message", ""))
        loan2_no = g1["entry"]["借阅单号"]
        loan2_id = g1["entry"]["id"]
        g2 = jpost(srv, "/api/archive_loan", gen_body)
        check("通用契约重投仍是同一借阅单",
              g2.get("entry", {}).get("借阅单号") == loan2_no)
        listing = jget(srv, "/api/archive_loan?size=200")
        check("借阅列表共两张单（主单 + 通用契约单）", listing["total"] == 2, f"total={listing['total']}")

        # --- 3. 凭原单领用旧版三张图（走通用动作接口），重复领用不发第二张领用单 ---
        c1 = jpost(srv, f"/api/archive_loan/{loan_id}/actions",
                   {"action": "领用", "remark": "李借阅（借阅员）"})
        check("凭原单领用成功", c1.get("ok") is True and c1["entry"]["status"] == "已领用",
              c1.get("message", ""))
        pickup_no = c1["entry"]["领用单号"]
        check("领用单记录实际借阅人", c1["entry"]["实际借阅人"] == "李借阅（借阅员）",
              c1["entry"].get("实际借阅人"))
        c2 = jpost(srv, f"/api/archive_loan/{loan_id}/actions",
                   {"action": "领用", "remark": "李借阅（借阅员）"})
        check("重复领用返回同一领用单、不发两个独立领用单",
              c2["entry"]["领用单号"] == pickup_no and
              "不会发出第二个独立领用单" in c2.get("message", ""),
              c2.get("message", ""))
        detail = jget(srv, f"/api/archive-flow/loans/{loan_no}")["item"]
        check("领用前核验实际完整副本并关联 A4 回执",
              detail["claim"]["copy_verified"] is True and
              detail["claim"]["backup_receipt_no"] == "HB-AR-20260920-A4-001" and
              "3 张图纸" in detail["claim"]["copy_check"],
              detail["claim"].get("copy_check", ""))

        # --- 4. 归档员另外申请备份新版 A5 ---
        ab = jpost(srv, "/api/archive-flow/backups",
                   {"report_no": "KC-2026-018", "version": "A5",
                    "applied_by": "林归档（归档员）"})
        check("新版备份申请已提交（处理中）",
              ab.get("ok") and ab["backup"]["status"] == "备份中" and
              not ab["backup"].get("receipt_no"), ab.get("message", ""))
        bk_no = ab["backup"]["backup_no"]
        ab2 = jpost(srv, "/api/archive-flow/backups",
                    {"report_no": "KC-2026-018", "version": "A5"})
        check("重复申请备份不新建记录", ab2["backup"]["backup_no"] == bk_no)

        # --- 5. 一笔独立请求：新版备份未完成时，外检不能收到第四张图 ---
        probe = jpost(srv, "/api/archive-flow/reports/KC-2026-018/send",
                      {"task_no": "WJ-2026-031", "version": "A5",
                       "drawing_id": "A5-TU-04", "idempotency_key": "independent-probe-d4"})
        check("备份未完成的独立发送请求被拒",
              probe.get("ok") is False and probe.get("code") == "backup_not_ready",
              f"ok={probe.get('ok')} code={probe.get('code')} msg={probe.get('message')}")
        task_now = jget(srv, "/api/archive-flow/external-tasks/WJ-2026-031")["item"]
        check("此时外检任务收件记录读不到第四张图",
              "A5-TU-04" not in task_now["received_drawing_ids"] and task_now["inbox"] == [],
              str(task_now["received_drawing_ids"]))
        sends = jget(srv, "/api/archive_send?size=200")["items"]
        probe_row = next((x for x in sends if x["发送编号"] == probe["send_no"]), None)
        check("被拒请求已保存为待交付发送单（可随后续动作继续）",
              probe_row is not None and probe_row["status"] == "待交付"
              and not probe_row.get("使用备份回执"), str(probe_row and probe_row["status"]))

        # --- 6. 拦住接入确认 → 备份提交成功：归档有四图+回执，报告端仍待备份 ---
        blk = jpost(srv, "/api/archive-flow/controls/confirmation-block", {"blocked": True})
        check("接入确认通道已拦截", blk["controls"]["confirmation_channel_blocked"] is True)
        backups = jget(srv, "/api/archive_backup?size=200")["items"]
        a5_row = next(b for b in backups if b["备份编号"] == bk_no)
        comp = jpost(srv, f"/api/archive_backup/{a5_row['id']}/actions", {"action": "提交备份"})
        check("归档员办理备份成功并出回执",
              comp.get("ok") and comp["entry"]["status"] == "已完成"
              and comp["entry"]["备份回执编号"].startswith("HB-AR-")
              and comp["entry"]["备份回执编号"] != "HB-AR-20260920-A4-001",
              comp.get("message", ""))
        hb_a5 = comp["entry"]["备份回执编号"]
        report_detail = jget(srv, "/api/archive-flow/reports/KC-2026-018")["item"]
        a5_view = next(v for v in report_detail["versions"] if v["version"] == "A5")
        check("归档详情可查到新版四张图", len(a5_view["drawings"]) == 4)
        check("归档详情可查到本版备份回执",
              any(b.get("receipt_no") == hb_a5 and b["version"] == "A5"
                  for b in report_detail["backups"]))
        confs = jget(srv, "/api/archive-flow/confirmations")
        qr_a5 = next(c for c in confs["items"] if c["version"] == "A5"
                     and c["backup_no"] == bk_no)
        check("给报告端的接入确认未送达（拦截未送达）", qr_a5["status"] == "拦截未送达",
              qr_a5["confirm_no"])
        check("报告端仍显示待备份，与归档实际结果冲突",
              confs["report_access"]["KC-2026-018"]["A5"]["access_status"] == "待备份")
        qr_no = qr_a5["confirm_no"]

        # --- 7. 勘察报告室批准发布（通用报告动作），发布核对本版回执 ---
        rel = jpost(srv, "/api/survey_report/4/actions", {"action": "批准发布"})
        check("报告室批准发布成功", rel.get("ok") is True and rel["entry"]["status"] == "已发布",
              rel.get("message", ""))
        report_detail = jget(srv, "/api/archive-flow/reports/KC-2026-018")["item"]
        a5_view = next(v for v in report_detail["versions"] if v["version"] == "A5")
        check("发布详情记录的核对依据正是 A5 本版回执",
              a5_view["released"] is True and a5_view["release_check"]["receipt_no"] == hb_a5
              and a5_view["release_check"]["backup_no"] == bk_no)

        # --- 8. 报告员从发布详情实际提交第四张图外检发送（同一个发送动作） ---
        send_body = {"task_no": "WJ-2026-031", "version": "A5"}  # 默认取新增第四张图
        sd = jpost(srv, "/api/archive-flow/reports/KC-2026-018/send", send_body)
        check("发送接口现场查验归档备份后实际发送成功",
              sd.get("ok") is True and sd.get("code") in ("delivered", "already_delivered"),
              sd.get("message", ""))
        fs_canon = sd["send_no"]
        jf_canon = sd.get("delivery_no")
        check("发送回执关联实际使用的 A5 备份回执（不是旧 A4 备份）",
              sd.get("receipt_no") == hb_a5 and jf_canon, f"receipt={sd.get('receipt_no')}")
        task_now = jget(srv, "/api/archive-flow/external-tasks/WJ-2026-031")["item"]
        check("外检任务收件记录实际收到第四张图",
              len(task_now["inbox"]) == 1 and
              task_now["inbox"][0]["drawing_ids"] == ["A5-TU-04"],
              json.dumps(task_now["inbox"], ensure_ascii=False)[:300])
        delivery = task_now["inbox"][0]
        check("交付材料含第四张图与新版编号 A5，收件方为同一收件方",
              "第四张图" in delivery["drawing_names"][0] and "A5" in delivery["version"]
              and delivery["recipient_name"] == "陈外检"
              and delivery["recipient_snapshot"]["address"] == task["recipient"]["address"],
              delivery["material_summary"])
        check("交付单关联发送编号与实际备份",
              delivery["send_no"] == fs_canon and delivery["receipt_no"] == hb_a5
              and delivery["backup_no"] == bk_no)
        send_detail = jget(srv, f"/api/archive-flow/send-orders/{fs_canon}")["item"]
        check("发送单闸门留痕：直接向归档查验本版已完成备份",
              send_detail["gate"]["backup_completed"] is True and
              send_detail["gate"]["receipt_no"] == hb_a5 and
              send_detail["gate"]["version_released"] is True)
        # 同一发送动作重复提交 → 同一发送单、同一交付
        sd_again = jpost(srv, "/api/archive-flow/reports/KC-2026-018/send", send_body)
        check("重复提交同一发送动作收敛到同一发送编号",
              sd_again["send_no"] == fs_canon and sd_again.get("delivery_no") == jf_canon)

        # --- 9. 重启：同一收件方与发送编号保持 ---
        print("  …… 重启后端服务（同一 DB / 流程文件）")
        srv.restart()
        state2 = jget(srv, "/api/archive-flow/state")
        loans2 = {l["loan_no"]: l for l in state2["loans"]}
        check("重启后借阅单与领用记录仍在",
              loan_no in loans2 and loans2[loan_no]["status"] == "已领用"
              and loans2[loan_no]["claim"]["pickup_no"] == pickup_no)
        so = jget(srv, f"/api/archive-flow/send-orders/{fs_canon}")["item"]
        check("重启后发送编号/收件方/交付保持不变",
              so["send_no"] == fs_canon and so["recipient_name"] == "陈外检"
              and so["delivery_no"] == jf_canon and so["status"] == "已交付")
        check("重启后 A5 回执与被拦截确认状态保持",
              any(b["receipt_no"] == hb_a5 for b in state2["backups"]) and
              state2["controls"]["confirmation_channel_blocked"] is True)
        task_after_restart = jget(srv, "/api/archive-flow/external-tasks/WJ-2026-031")["item"]
        check("重启后外检任务仍只有一笔第四张图收件", len(task_after_restart["inbox"]) == 1)

        # --- 10. 重启后按原发送编号重试 ---
        rt = jpost(srv, f"/api/archive-flow/send-orders/{fs_canon}/retry", {})
        check("重启后同编号重试幂等、不另开交付",
              rt.get("ok") is True and rt.get("code") == "already_delivered"
              and rt["send_no"] == fs_canon and rt["recipient_name"] == "陈外检"
              and rt.get("delivery_no") == jf_canon, rt.get("message", ""))
        task_now = jget(srv, "/api/archive-flow/external-tasks/WJ-2026-031")["item"]
        check("重试后第四张图仍只收一次", len(task_now["inbox"]) == 1)

        # --- 11. 补送原接入确认 与 发送重试 同时相遇 ---
        barrier = threading.Barrier(2)
        results: dict[str, dict] = {}

        def do_deliver() -> None:
            barrier.wait()
            results["confirm"] = jpost(srv, f"/api/archive-flow/confirmations/{qr_no}/deliver", {})

        def do_retry() -> None:
            barrier.wait()
            results["retry"] = jpost(srv, f"/api/archive-flow/send-orders/{fs_canon}/retry", {})

        t1 = threading.Thread(target=do_deliver)
        t2 = threading.Thread(target=do_retry)
        t1.start(); t2.start(); t1.join(); t2.join()
        check("补送确认与重试并发请求均成功",
              results.get("confirm", {}).get("ok") is True and results.get("retry", {}).get("ok") is True)
        conf_after = jget(srv, "/api/archive-flow/confirmations")
        qr_after = next(c for c in conf_after["items"] if c["confirm_no"] == qr_no)
        check("原接入确认补送后报告端翻为已接入",
              qr_after["status"] == "已送达" and
              conf_after["report_access"]["KC-2026-018"]["A5"]["access_status"] == "已接入")
        task_final = jget(srv, "/api/archive-flow/external-tasks/WJ-2026-031")["item"]
        d4 = [d for d in task_final["inbox"] if "A5-TU-04" in d["drawing_ids"]]
        check("相遇后外检任务只能收取一次第四张图", len(d4) == 1 and d4[0]["delivery_no"] == jf_canon,
              f"count={len(d4)}")
        # 被探针挂起的发送单会被确认续跑，但必须落到同一交付
        probe_after = jget(srv, "/api/archive-flow/send-orders/" + probe["send_no"])["item"]
        check("待交付探针单被确认/重试续跑后复用同一笔交付",
              probe_after["status"] == "已交付" and probe_after["delivery_no"] == jf_canon,
              f"status={probe_after['status']} delivery={probe_after.get('delivery_no')}")
        deliveries = jget(srv, "/api/archive-flow/deliveries")["items"]
        d4_all = [d for d in deliveries if "A5-TU-04" in d.get("drawing_ids", [])]
        check("交付台账中第四张图全局只有一笔", len(d4_all) == 1, f"deliveries={len(d4_all)}")
        dc_again = jpost(srv, f"/api/archive-flow/confirmations/{qr_no}/deliver", {})
        check("重复补送同一确认幂等", dc_again.get("already_delivered") is True)

        # --- 12. 新版发送前后这张单都能领用/归还；现在办理还件 ---
        ret = jpost(srv, f"/api/archive_loan/{loan_id}/actions",
                    {"action": "归还", "remark": "李借阅（借阅员）"})
        check("办理还件成功且仅结束本次借阅",
              ret.get("ok") is True and ret["entry"]["status"] == "已归还"
              and bool(ret["entry"]["归还时间"]), ret.get("message", ""))
        final_loan = jget(srv, f"/api/archive-flow/loans/{loan_no}")["item"]
        check("归还后仍可查实际借阅人", final_loan.get("borrower") == "李借阅（借阅员）"
              and final_loan["claim"]["claimed_by"] == "李借阅（借阅员）")
        check("归还后仍可查这套报告用了哪些图纸（A4 三张，未被换版改写）",
              [d["drawing_id"] for d in final_loan["drawings"]] ==
              ["A4-TU-01", "A4-TU-02", "A4-TU-03"] and final_loan["drawing_count"] == 3)
        receipt_versions = {r["version"]: r for r in final_loan["backup_receipts"]}
        check("归还后仍可查两版的备份回执（A4 三张 / A5 四张）",
              set(receipt_versions) == {"A4", "A5"} and
              receipt_versions["A4"]["receipt_no"] == "HB-AR-20260920-A4-001" and
              receipt_versions["A4"]["drawing_count"] == 3 and
              receipt_versions["A5"]["receipt_no"] == hb_a5 and
              receipt_versions["A5"]["drawing_count"] == 4,
              json.dumps([(r["version"], r["receipt_no"], r["drawing_count"])
                          for r in final_loan["backup_receipts"]], ensure_ascii=False))
        ret_again = jpost(srv, f"/api/archive-flow/loans/{loan_no}/return", {})
        check("重复还件不另开还件单",
              ret_again.get("reused") is True and
              ret_again["loan"]["return_record"]["return_no"] == final_loan["return_record"]["return_no"])

        # --- 13. 通用契约登记的第二张单也可完整领用/归还 ---
        cl2 = jpost(srv, f"/api/archive-flow/loans/{loan2_no}/claim",
                    {"claimed_by": "赵外检"})
        check("第二张借阅单可领用", cl2.get("ok") and cl2["loan"]["status"] == "已领用")
        rt2 = jpost(srv, f"/api/archive-flow/loans/{loan2_no}/return", {})
        check("第二张借阅单可归还且回执可查",
              rt2.get("ok") and rt2["loan"]["status"] == "已归还" and
              len(rt2["loan"]["backup_receipts"]) == 2)

        # --- 14. 最终台账核对 ---
        final_state = jget(srv, "/api/archive-flow/state")
        check("最终借阅单 2 张、领用单各 1、交付仅 1 笔",
              len(final_state["loans"]) == 2 and
              all(l["claim"] and l["return_record"] for l in final_state["loans"]) and
              len(final_state["deliveries"]) == 1)
        check("旧三张图从未作为换版补发交付（交付只含第四张）",
              all(set(d["drawing_ids"]) <= {"A5-TU-04"} for d in final_state["deliveries"]))
    finally:
        srv.stop()


# ---------------------------------------------------------------------------
# 叙事 B：发送请求保存为待交付 → 接入确认到达后续跑；发布回执拦截；通用动作契约
# ---------------------------------------------------------------------------

def scenario_b(port: int, workdir: Path) -> None:
    section("叙事 B：待交付保存 + 接入确认续跑（策略二）与发布/备份闸门")
    srv = Server(port, workdir)
    srv.start()
    try:
        # 别名前缀可用
        status, _ = req(srv, "GET", "/api/archive-loan/state")
        check("archive-loan 别名前缀可访问", status == 200)

        # 通用模块申请 A5 备份（处理中）
        b = jpost(srv, "/api/archive_backup",
                  {"values": {"报告编号": "KC-2026-018", "版本": "A5", "归档人": "林归档"}})
        check("通用归档备份登记成功", b.get("ok") is True, b.get("message", ""))
        bk_id = b["entry"]["id"]
        bk_no = b["entry"]["备份编号"]

        # 备份未完成时通过通用发送模块提交 → 保存为待交付
        sd = jpost(srv, "/api/archive_send",
                   {"values": {"报告编号": "KC-2026-018", "外检任务编号": "WJ-2026-031",
                                "版本": "A5", "图纸编号": "A5-TU-04", "提交人": "报告员-王"}})
        check("通用发送登记返回成功但单据待交付",
              sd.get("ok") is True and sd["entry"]["status"] == "待交付", sd.get("message", ""))
        send_id = sd["entry"]["id"]
        send_no = sd["entry"]["发送编号"]
        task = jget(srv, "/api/archive-flow/external-tasks/WJ-2026-031")["item"]
        check("待交付期间收件方读不到第四张图", task["inbox"] == [])

        # 发布核对：本版备份未完成 → 通用报告发布动作被拦
        rel_bad = jpost(srv, "/api/survey_report/4/actions", {"action": "批准发布"})
        check("无本版回执时批准发布被拒",
              rel_bad.get("ok") is False and "回执" in rel_bad.get("message", ""),
              rel_bad.get("message", ""))

        # 拦截确认通道并完成备份
        jpost(srv, "/api/archive-flow/controls/confirmation-block", {"blocked": True})
        comp = jpost(srv, f"/api/archive_backup/{bk_id}/actions", {"action": "提交备份"})
        check("备份完成出回执", comp.get("ok") and comp["entry"]["status"] == "已完成",
              comp.get("message", ""))
        hb = comp["entry"]["备份回执编号"]
        confs = jget(srv, "/api/archive-flow/confirmations")
        qr = next(c for c in confs["items"] if c["version"] == "A5")
        check("确认处于拦截未送达", qr["status"] == "拦截未送达")

        # 备份办妥后，报告室完成批准发布（发布核对本版回执）——发送闸门还要求版本已发布
        rel_ok = jpost(srv, "/api/survey_report/4/actions", {"action": "批准发布"})
        check("备份办妥后批准发布 A5 成功",
              rel_ok.get("ok") is True and rel_ok["entry"]["status"] == "已发布",
              rel_ok.get("message", ""))

        # 报告端补发原接入确认 → 自动续跑待交付发送（同一发送动作，无需另点）
        dl = jpost(srv, f"/api/archive-flow/confirmations/{qr['confirm_no']}/deliver", {})
        check("补送确认成功并续跑待交付单",
              dl.get("ok") and send_no in dl.get("resumed_send_nos", []),
              f"resumed={dl.get('resumed_send_nos')}")
        task = jget(srv, "/api/archive-flow/external-tasks/WJ-2026-031")["item"]
        check("确认到达后第四张图实际进入收件记录（仅一笔）",
              len(task["inbox"]) == 1 and task["inbox"][0]["drawing_ids"] == ["A5-TU-04"]
              and task["inbox"][0]["receipt_no"] == hb,
              json.dumps(task["inbox"], ensure_ascii=False)[:260])

        # 通用发送动作“重试发送”幂等
        rt = jpost(srv, f"/api/archive_send/{send_id}/actions", {"action": "重试发送"})
        check("通用重试动作幂等", rt.get("ok") is True and rt["entry"]["status"] == "已交付",
              rt.get("message", ""))
        task = jget(srv, "/api/archive-flow/external-tasks/WJ-2026-031")["item"]
        check("策略 B 最终也只有一次第四张图交付", len(task["inbox"]) == 1)

        # 别名前缀 POST 借阅单可用
        loan_alias = jpost(srv, "/api/archive-loan/loans",
                           {"task_no": "WJ-2026-031", "report_no": "KC-2026-018",
                            "version": "A4", "applicant": "别名通道测试"})
        check("archive-loan 别名前缀办理借阅登记", loan_alias.get("ok") is True,
              loan_alias.get("message", ""))
    finally:
        srv.stop()


# ---------------------------------------------------------------------------
# 叙事 C：默认通道下确认“待送达” → 发送可直接查验归档 → 补送原确认对齐
# ---------------------------------------------------------------------------

def scenario_c(port: int, workdir: Path) -> None:
    section("叙事 C：接入确认默认待送达，发送直接查验归档，补送后报告端对齐")
    srv = Server(port, workdir)
    srv.start()
    try:
        # 不开启拦截开关：备份完成后确认单应为“待送达”，报告端保持待备份
        ab = jpost(srv, "/api/archive-flow/backups",
                   {"report_no": "KC-2026-018", "version": "A5",
                    "applied_by": "林归档（归档员）"})
        check("A5 备份申请成功", ab.get("ok") is True, ab.get("message", ""))
        bk_no = ab["backup"]["backup_no"]
        comp = jpost(srv, f"/api/archive-flow/backups/{bk_no}/complete", {})
        check("备份完成出回执", comp.get("backup", {}).get("receipt_no"), comp.get("message", ""))
        conf = comp["confirmation"]
        hb = comp["backup"]["receipt_no"]
        check("默认情况下接入确认为待送达（不自动送达）", conf["status"] == "待送达", conf["status"])
        check("备份完成瞬间报告端仍显示待备份（接入状态与归档结果并存冲突）",
              comp["report_access"]["access_status"] == "待备份")

        rel = jpost(srv, "/api/survey_report/4/actions", {"action": "批准发布"})
        check("报告室核对本版回执后批准发布",
              rel.get("ok") is True and rel["entry"]["status"] == "已发布", rel.get("message", ""))

        # 接入确认尚未送达，但发送接口可直接向归档查验已完成备份后发送（策略一）
        sd = jpost(srv, "/api/archive-flow/reports/KC-2026-018/send",
                   {"task_no": "WJ-2026-031", "version": "A5"})
        check("确认未送达不阻断发送：直接查验归档后送达",
              sd.get("ok") is True and sd.get("receipt_no") == hb, sd.get("message", ""))
        task = jget(srv, "/api/archive-flow/external-tasks/WJ-2026-031")["item"]
        check("外检任务收到第四张图且关联本版回执",
              len(task["inbox"]) == 1 and task["inbox"][0]["drawing_ids"] == ["A5-TU-04"]
              and task["inbox"][0]["receipt_no"] == hb)

        # 随后补送“原接入确认”（同一编号），报告端对齐
        dl = jpost(srv, f"/api/archive-flow/confirmations/{conf['confirm_no']}/deliver", {})
        check("补送原接入确认后报告端翻为已接入",
              dl.get("ok") is True and dl["report_access"]["access_status"] == "已接入"
              and dl["confirmation"]["confirm_no"] == conf["confirm_no"],
              str(dl.get("report_access")))
        dl2 = jpost(srv, f"/api/archive-flow/confirmations/{conf['confirm_no']}/deliver", {})
        check("重复补送同一确认幂等", dl2.get("already_delivered") is True)
        task = jget(srv, "/api/archive-flow/external-tasks/WJ-2026-031")["item"]
        check("补送与发送之后第四张图仍只交付一次", len(task["inbox"]) == 1)
    finally:
        srv.stop()


def main() -> int:
    global FAIL
    root = Path(tempfile.mkdtemp(prefix="archive-verify-"))
    dir_a = root / "a"; dir_b = root / "b"; dir_c = root / "c"
    dir_a.mkdir(); dir_b.mkdir(); dir_c.mkdir()
    print(f"临时状态目录：{root}")
    try:
        scenario_a(8131, dir_a)
        scenario_b(8132, dir_b)
        scenario_c(8136, dir_c)
    except Exception:
        import traceback
        traceback.print_exc()
        FAIL += 1
        FAILURES.append("脚本异常中断")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print(f"\n{'#'*78}\n验证结果：通过 {PASS} 项，失败 {FAIL} 项")
    if FAILURES:
        print("失败明细：")
        for item in FAILURES:
            print("  -", item)
        return 1
    print("全部叙事断言通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())

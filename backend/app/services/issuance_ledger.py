"""凭据签发簿领域服务：发证员的核发台账，是"凭据是否签到某笔办理"的唯一权威来源。

分析端是否收到页面回复不作为判断依据；领取、开始分析、提交结果
都必须回到签发簿核实。签发记录只能由核发流程写入，不允许手工登记。
"""
from __future__ import annotations

from datetime import datetime
import re
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class IssuanceLedgerService(BaseModuleService):
    MODULE = "issuance_ledger"
    ENTITY = "签发记录"
    OPERATION_TERM = "核发"
    ACTION_HOLD = None
    LIST_FIELDS = ["核验编号", "办理号", "测试编号", "探头编号", "证书编号",
                   "凭据编号", "核验内容", "核发时间", "备注说明"]
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER = ["已签发"]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """签发簿只由核发流程写入，禁止通过通用登记接口手工录入。"""
        return None, ["issuance_ledger_readonly_签发簿只能由核发流程写入"]

    def _run_action(
        self, entry_id: int, action: str, params: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        return None, "签发簿记录不可变更，核验内容以核发时为准"

    # ------------ 台账查询 ------------

    def find_by_application(self, application_no: str) -> dict[str, Any] | None:
        """按办理号查找签发记录（核实这笔凭据是否确实签到了该办理）。"""
        application_no = str(application_no or "").strip()
        if not application_no:
            return None
        return next(
            (r for r in store.rows(self.MODULE) if r.get("办理号") == application_no),
            None,
        )

    def find_by_verification(self, verify_no: str) -> dict[str, Any] | None:
        """按核验编号查找签发记录。"""
        verify_no = str(verify_no or "").strip()
        if not verify_no:
            return None
        return next(
            (r for r in store.rows(self.MODULE) if r.get("核验编号") == verify_no),
            None,
        )

    # ------------ 核发 ------------

    def issue(
        self,
        *,
        application_no: str,
        test_no: str,
        probe_no: str,
        cert_no: str,
        credential_no: str,
        content: str,
        remark: str = "",
    ) -> dict[str, Any]:
        """把一笔核验凭据签发到指定办理号，写入签发簿并返回签发记录。

        同一办理号只允许核发一次；调用方须先查 find_by_application 保证幂等。
        """
        existing = self.find_by_application(application_no)
        if existing is not None:
            return existing
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            seq = 0
            for row in rows:
                match = re.fullmatch(r"VER-(\d+)", str(row.get("核验编号", "")))
                if match:
                    seq = max(seq, int(match.group(1)))
            entry = {
                "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
                "status": "已签发",
                "pending": False,
                "abnormal": False,
                "核验编号": f"VER-{seq + 1:04d}",
                "办理号": application_no,
                "测试编号": test_no,
                "探头编号": probe_no,
                "证书编号": cert_no,
                "凭据编号": credential_no,
                "核验内容": content,
                "核发时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "备注说明": remark,
            }
            rows.append(entry)
            return entry

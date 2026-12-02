"""标定凭据领域服务：按探头登记证书，管理证书有效期扫描件与复核状态。

凭据的适用期按实测日期核定（有效期起 <= 实测日期 <= 有效期至），
补交日期不参与判定；凭据必须核对实际使用的探头，其他探头的证书不能替用。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class CalibCredentialService(BaseModuleService):
    MODULE = "calib_credential"
    ENTITY = "标定凭据"
    OPERATION_TERM = "送复核"
    ACTION_HOLD = None
    LIST_FIELDS = ["凭据编号", "探头编号", "证书编号", "有效期起", "有效期至",
                   "扫描件状态", "登记人", "登记日期", "备注说明"]
    REQUIRED_FIELDS = ["凭据编号", "探头编号", "证书编号", "有效期起", "有效期至"]
    STATUS_ORDER = ["有效", "复核中", "已复核", "已失效"]
    ACTION_RULES = {"送复核": "复核中", "补齐扫描件": "复核中",
                    "提交复核": "已复核", "标记失效": "已失效"}
    NEGATIVE_ACTIONS = ["标记失效"]

    # ------------ 登记 ------------

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, ["register_missing_" + field for field in missing]
        rows = store.rows(self.MODULE)
        cred_no = str(values.get("凭据编号", "")).strip()
        cert_no = str(values.get("证书编号", "")).strip()
        if any(r.get("凭据编号") == cred_no for r in rows):
            return None, [f"duplicate_凭据编号_{cred_no}"]
        if any(r.get("证书编号") == cert_no for r in rows):
            return None, [f"duplicate_证书编号_{cert_no}"]
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        if not str(entry.get("扫描件状态") or "").strip():
            entry["扫描件状态"] = "完整"
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    # ------------ 复核流转 ------------

    def _run_action(
        self, entry_id: int, action: str, params: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        cert = entry.get("证书编号", "")

        if action == "送复核":
            if entry.get("status") == "复核中":
                return entry, f"证书{cert}已处于复核中"
            if entry.get("status") not in ("有效", "已复核"):
                return None, f"证书{cert}当前状态{entry.get('status')}，不能送复核"
            entry["status"] = "复核中"
            entry["pending"] = True
            return entry, f"证书{cert}已送复核（有效期扫描件缺页）"

        if action == "补齐扫描件":
            if entry.get("status") != "复核中":
                return None, f"证书{cert}不在复核中，无需补齐扫描件"
            entry["扫描件状态"] = "完整"
            return entry, f"证书{cert}的有效期扫描件已补齐"

        if action == "提交复核":
            if entry.get("status") != "复核中":
                return None, f"证书{cert}不在复核中，不能提交复核"
            if entry.get("扫描件状态") != "完整":
                return None, f"缺少证书{cert}的有效期扫描件，无法提交复核"
            entry["status"] = "已复核"
            entry["pending"] = False
            return entry, f"证书{cert}复核通过，恢复可核发状态"

        # 标记失效
        entry["status"] = "已失效"
        entry["pending"] = False
        entry["abnormal"] = True
        return entry, f"证书{cert}已标记失效"

    # ------------ 凭据核查 ------------

    def find_by_cert(self, cert_no: str) -> dict[str, Any] | None:
        """按证书号查找凭据。"""
        return next(
            (r for r in store.rows(self.MODULE) if r.get("证书编号") == cert_no),
            None,
        )

    def find_applicable(self, probe_no: str, test_date: str) -> dict[str, Any] | None:
        """按实测日期核定适用凭据：探头必须一致，实测日期须落在证书有效期内。

        补交日期不参与判定；其他探头同期有效的证书不能替用。
        """
        probe_no = str(probe_no or "").strip()
        test_date = str(test_date or "").strip()
        if not probe_no or not test_date:
            return None
        candidates = []
        for row in store.rows(self.MODULE):
            if row.get("status") == "已失效":
                continue
            if str(row.get("探头编号", "")).strip() != probe_no:
                continue
            start = str(row.get("有效期起", "")).strip()
            end = str(row.get("有效期至", "")).strip()
            if start and end and start <= test_date <= end:
                candidates.append(row)
        if not candidates:
            return None
        # 同一探头多张证书同时覆盖时，取有效期起最近的一张（最新续发）。
        candidates.sort(key=lambda r: str(r.get("有效期起", "")), reverse=True)
        return candidates[0]

    @staticmethod
    def issuable(credential: dict[str, Any]) -> bool:
        """证书当前是否允许核发新凭据（复核期间禁止新核发）。"""
        return credential.get("status") in ("有效", "已复核")

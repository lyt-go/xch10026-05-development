"""承载力分析领域服务：跨模块约束 — 分析基于原位测试数据，提交前需复核。

凭据核查规则（探头 T-7 场景）：
  * 领取凭据、开始分析、提交结果都以签发簿为准，不以页面回复为准；
  * 复核期间，已核发的凭据仍可办理其原来绑定的分析，禁止发给新分析；
  * 新分析不能借用原办理的核验编号通过；
  * 挂起的申请在证书有效期扫描件补齐前，禁止开始计算和提交结果；
  * 提交结果时实际保存测试编号、证书编号和核发时的核验内容快照。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 提交结果时允许随请求写入的计算结果字段
RESULT_FIELDS = ["持力层深度", "承载力特征值", "变形模量", "分析依据", "分析人", "分析日期"]


class BearingCapacityService(BaseModuleService):
    MODULE = "bearing_capacity"
    ENTITY = "分析结果"
    OPERATION_TERM = "开始分析"
    ACTION_HOLD = None
    LIST_FIELDS = ["办理号", "分析对象", "持力层深度", "承载力特征值", "变形模量",
                   "分析依据", "分析人", "分析日期", "证书编号", "核验编号",
                   "核验内容", "备注说明"]
    REQUIRED_FIELDS = ["办理号", "分析对象"]
    STATUS_ORDER = ["待分析", "分析中", "已挂起", "已提交", "已复核"]
    ACTION_RULES = {"领取凭据": "待分析", "开始分析": "分析中", "挂起申请": "已挂起",
                    "恢复申请": "待分析", "提交结果": "已提交", "复核通过": "已复核"}
    NEGATIVE_ACTIONS = []

    # ------------ 登记 ------------

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        application_no = str(values.get("办理号") or "").strip()
        if application_no and self.find_by_application_no(application_no) is not None:
            return None, [f"duplicate_办理号_{application_no}"]
        return super()._create_entry(values)

    def find_by_application_no(self, application_no: str) -> dict[str, Any] | None:
        """按原办理号找回分析申请（承载力列表按办理号检索凭据与结果）。"""
        application_no = str(application_no or "").strip()
        if not application_no:
            return None
        return next(
            (r for r in store.rows(self.MODULE) if r.get("办理号") == application_no),
            None,
        )

    def create_application(
        self,
        *,
        application_no: str,
        test_no: str,
        cert_no: str,
        verify_no: str,
        content: str,
        remark: str = "",
    ) -> dict[str, Any]:
        """补登流程创建承载力办理（状态待分析，已带核发凭据回执）。"""
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            entry = {
                "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
                "status": "待分析",
                "pending": True,
                "abnormal": False,
            }
            entry.update({field: "" for field in self.LIST_FIELDS})
            entry["办理号"] = application_no
            entry["分析对象"] = test_no
            entry["证书编号"] = cert_no
            entry["核验编号"] = verify_no
            entry["核验内容"] = content
            entry["备注说明"] = remark
            rows.append(entry)
            return entry

    def attach_issuance(
        self, application: dict[str, Any], issuance: dict[str, Any]
    ) -> dict[str, Any]:
        """把签发记录回执补写到办理上（重试补登时保持幂等）。"""
        if (
            application.get("核验编号") == issuance.get("核验编号")
            and application.get("证书编号") == issuance.get("证书编号")
            and application.get("核验内容") == issuance.get("核验内容")
        ):
            return application
        with store.edit(self.MODULE):
            row = store.find(self.MODULE, application["id"])
            if row is None:
                return application
            row["核验编号"] = issuance.get("核验编号", "")
            row["证书编号"] = issuance.get("证书编号", "")
            row["核验内容"] = issuance.get("核验内容", "")
            return row

    # ------------ 动作流转 ------------

    def _run_action(
        self, entry_id: int, action: str, params: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if action == "领取凭据":
            return self._claim_credential(entry)
        if action == "挂起申请":
            return self._suspend(entry)
        if action == "恢复申请":
            return self._resume(entry)
        if action == "开始分析":
            return self._start_analysis(entry, params)
        if action == "提交结果":
            return self._submit_result(entry, params)
        # 复核通过：沿用通用流转
        return super()._run_action(entry_id, action, params)

    # ------------ 领取凭据（以签发簿为准） ------------

    def _claim_credential(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        from app.services.calib_credential import CalibCredentialService
        from app.services.issuance_ledger import IssuanceLedgerService

        ledger = IssuanceLedgerService()
        application_no = str(entry.get("办理号", "")).strip()
        if not application_no:
            return None, "办理缺少办理号，无法领取凭据"

        issuance = ledger.find_by_application(application_no)
        if issuance is not None:
            # 签发簿已写入这笔领取：核实确属原分析后直接回执，不重复核发
            claimed = str(entry.get("核验编号") or "").strip()
            if claimed and claimed != issuance.get("核验编号"):
                return None, (
                    f"核验编号{claimed}未签发到办理{application_no}，不能借用同号"
                )
            entry["核验编号"] = issuance.get("核验编号", "")
            entry["证书编号"] = issuance.get("证书编号", "")
            entry["核验内容"] = issuance.get("核验内容", "")
            return entry, (
                f"凭据已核发到本办理：{issuance.get('核验编号')}（签发簿核实，未重复核发）"
            )

        # 签发簿中没有这次领取：需要新核发，先核对测试关联的证书与探头
        claimed = str(entry.get("核验编号") or "").strip()
        if claimed:
            return None, (
                f"签发簿中无办理{application_no}的领取记录，"
                f"核验编号{claimed}不能借用同号"
            )
        test_no = str(entry.get("分析对象", "")).strip()
        test = next(
            (r for r in store.rows("in_situ_test") if r.get("测试编号") == test_no),
            None,
        )
        if test is None:
            return None, f"cross_constraint_bearing_{test_no}_test_not_found"
        cert_no = str(test.get("证书编号", "")).strip()
        calib = CalibCredentialService()
        credential = calib.find_by_cert(cert_no) if cert_no else None
        if credential is None:
            return None, f"测试{test_no}未关联标定凭据，不能领取"
        if str(credential.get("探头编号", "")).strip() != str(test.get("探头编号", "")).strip():
            return None, "凭据探头与实际使用探头不符，不能替用"
        if credential.get("status") == "复核中":
            return None, f"证书{cert_no}复核中，禁止核发新凭据"
        if not CalibCredentialService.issuable(credential):
            return None, f"证书{cert_no}状态{credential.get('status')}，不能核发"

        from app.services.in_situ_test import InSituTestService

        content = InSituTestService._verification_content(
            credential, str(test.get("测试日期", "")).strip()
        )
        issuance = ledger.issue(
            application_no=application_no,
            test_no=test_no,
            probe_no=str(test.get("探头编号", "")).strip(),
            cert_no=cert_no,
            credential_no=str(credential.get("凭据编号", "")).strip(),
            content=content,
            remark=f"办理{application_no}领取核发",
        )
        entry["核验编号"] = issuance.get("核验编号", "")
        entry["证书编号"] = issuance.get("证书编号", "")
        entry["核验内容"] = issuance.get("核验内容", "")
        return entry, f"凭据已核发：{issuance.get('核验编号')}"

    # ------------ 挂起 / 恢复 ------------

    def _suspend(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") == "已挂起":
            return entry, "申请已处于挂起状态"
        if entry.get("status") not in ("待分析", "分析中"):
            return None, f"当前状态{entry.get('status')}不能挂起"
        entry["status"] = "已挂起"
        entry["pending"] = True
        cert = entry.get("证书编号") or "对应证书"
        return entry, f"申请已挂起，待证书{cert}的有效期扫描件补齐后再开始计算"

    def _resume(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") != "已挂起":
            return None, f"当前状态{entry.get('status')}不在挂起中，不能恢复"
        entry["status"] = "待分析"
        entry["pending"] = True
        return entry, "申请已恢复，可重新开始计算"

    # ------------ 开始分析 ------------

    def _ledger_check(
        self,
        entry: dict[str, Any],
        params: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        """核实这笔凭据是否确实签到了本办理（查签发簿，不看页面回复）。"""
        from app.services.issuance_ledger import IssuanceLedgerService

        ledger = IssuanceLedgerService()
        application_no = str(entry.get("办理号", "")).strip()
        issuance = ledger.find_by_application(application_no)
        borrowed = str((params or {}).get("核验编号") or entry.get("核验编号") or "").strip()
        if issuance is None:
            if borrowed:
                return None, (
                    f"签发簿中无办理{application_no}的领取记录，"
                    f"核验编号{borrowed}不能借用同号开始"
                )
            return None, f"签发簿中无办理{application_no}的领取记录，请先领取凭据"
        if borrowed and borrowed != issuance.get("核验编号"):
            return None, (
                f"核验编号{borrowed}未签发到办理{application_no}，不能借用同号开始"
            )
        if issuance.get("测试编号") != entry.get("分析对象"):
            return None, (
                f"凭据绑定的测试{issuance.get('测试编号')}与本办理分析对象不一致"
            )
        # 凭据须核对实际使用的探头
        test = next(
            (r for r in store.rows("in_situ_test")
             if r.get("测试编号") == entry.get("分析对象")),
            None,
        )
        if test is not None:
            issued_probe = str(issuance.get("探头编号", "")).strip()
            test_probe = str(test.get("探头编号", "")).strip()
            if issued_probe and test_probe and issued_probe != test_probe:
                return None, "凭据探头与实际使用探头不符，不能替用"
        return issuance, None

    def _start_analysis(
        self, entry: dict[str, Any], params: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        status = entry.get("status")
        cert = entry.get("证书编号") or "对应证书"
        if status == "已挂起":
            return None, f"申请已挂起：缺少证书{cert}的有效期扫描件，待补齐后才能开始计算"
        if status in ("分析中", "已提交", "已复核"):
            # 重试开始不生成第二笔分析，直接返回原办理
            return entry, f"原办理已受理（{status}），不重复生成分析"
        issuance, err = self._ledger_check(entry, params)
        if err:
            return None, err
        test_no = str(entry.get("分析对象", "")).strip()
        test = next(
            (r for r in store.rows("in_situ_test") if r.get("测试编号") == test_no),
            None,
        )
        if test is None:
            return None, f"cross_constraint_bearing_{test_no}_test_not_found"
        if test.get("status") not in ("已记录", "已测试"):
            return None, f"cross_constraint_bearing_{test_no}_test_not_recorded"
        # 复核期间已核发的凭据仍可办理其原来绑定的分析
        entry["核验编号"] = issuance.get("核验编号", "")
        entry["证书编号"] = issuance.get("证书编号", "")
        entry["核验内容"] = issuance.get("核验内容", "")
        entry["status"] = "分析中"
        entry["pending"] = True
        return entry, f"分析已开始（凭据{issuance.get('核验编号')}，证书{issuance.get('证书编号')}）"

    # ------------ 提交结果 ------------

    def _submit_result(
        self, entry: dict[str, Any], params: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        status = entry.get("status")
        cert = entry.get("证书编号") or "对应证书"
        if status == "已挂起":
            return None, f"结果提交被拦截：缺少证书{cert}的有效期扫描件"
        if status in ("已提交", "已复核"):
            # 重试提交不生成第二笔分析，仍按原保存内容回执
            return entry, f"结果已提交（原办理{entry.get('办理号')}），不重复生成"
        if status != "分析中":
            return None, "请先开始分析，再提交计算结果"
        issuance, err = self._ledger_check(entry, params)
        if err:
            return None, err
        # 计算结果随请求写入
        for field in RESULT_FIELDS:
            value = (params or {}).get(field)
            if value is not None and str(value).strip():
                entry[field] = value
        try:
            fak = float(str(entry.get("承载力特征值", "0")).replace("kPa", "").strip())
        except (ValueError, TypeError):
            fak = 0
        if fak <= 0:
            return None, "cross_constraint_bearing_invalid_kpa"
        # 实际保存：测试编号、证书编号和核发时的核验内容快照
        entry["核验编号"] = issuance.get("核验编号", "")
        entry["证书编号"] = issuance.get("证书编号", "")
        entry["核验内容"] = issuance.get("核验内容", "")
        entry["status"] = "已提交"
        entry["pending"] = True
        return entry, (
            f"结果已提交：测试{entry.get('分析对象')}，"
            f"证书{issuance.get('证书编号')}，凭据{issuance.get('核验编号')}"
        )

    # ------------ 既有约束与联动 ------------

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        """开始分析前：必须有对应的原位测试数据且至少已完成。"""
        if action == "开始分析":
            test_id = entry.get("分析对象", "")
            test_rows = store.rows("in_situ_test")
            test = next((r for r in test_rows if r.get("测试编号") == test_id), None)
            if not test:
                return f"cross_constraint_bearing_{test_id}_test_not_found"
            if test.get("status") not in ("已记录", "已测试"):
                return f"cross_constraint_bearing_{test_id}_test_not_recorded"
        if action == "提交结果":
            try:
                fak = float(str(entry.get("承载力特征值", "0")).replace("kPa", "").strip())
            except (ValueError, TypeError):
                fak = 0
            if fak <= 0:
                return f"cross_constraint_bearing_invalid_kpa"
        return None

    def _propagate_status_change(
        self, entry: dict[str, Any], action: str, target: str
    ) -> None:
        """复核通过后，将分析结果关联到该测试钻孔的数据归档。"""
        if action == "复核通过":
            test_id = entry.get("分析对象", "")
            test_rows = store.rows("in_situ_test")
            test = next((r for r in test_rows if r.get("测试编号") == test_id), None)
            if test:
                borehole_id = test.get("测试钻孔", "")
                with store.edit("borehole_record"):
                    bh_rows = store.rows("borehole_record")
                    for bh in bh_rows:
                        if bh.get("钻孔编号") == borehole_id:
                            bh["pending"] = False
                            break

    def compute_capacity_from_test(
        self, test_id: str, n_value: float | None = None
    ) -> dict[str, Any]:
        """基于标准贯入试验N值计算承载力估算值（Terzaghi简化法）。"""
        result = {"test_id": test_id, "method": "SPT-N值法", "n_value": n_value}
        if n_value is None:
            result["capacity_kpa"] = None
            result["note"] = "缺少N值，无法计算"
            return result
        # 简化公式：fak ≈ 35 * N for N <= 50 (kPa)
        capacity = min(35 * n_value, 2000)
        result["capacity_kpa"] = round(capacity, 1)
        result["bearing_stratum"] = "持力层估值"
        return result

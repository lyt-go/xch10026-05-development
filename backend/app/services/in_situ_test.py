"""原位测试领域服务：跨模块约束 — 测试以钻孔为操作场地，测试数据联动承载力分析。

补登流程（试验员月底补交）：
  补登时不再只看仪器当前标定状态，而是按实测日期核定探头 T-7 适用的标定凭据，
  把测试与证书的关联保存在测试详情里，同时为承载力分析创建办理并核发核验凭据。
  整个补登按测试编号幂等：响应断开后重试原请求，仍只有一条测试记录和一次核发。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class InSituTestService(BaseModuleService):
    MODULE = "in_situ_test"
    ENTITY = "测试记录"
    OPERATION_TERM = "开始测试"
    ACTION_HOLD = None
    LIST_FIELDS = ["测试编号", "测试钻孔", "测试类型", "测试深度", "测试结果", "操作人",
                   "测试日期", "补登日期", "探头编号", "证书编号", "凭据编号", "备注说明"]
    REQUIRED_FIELDS = ["测试编号", "测试钻孔", "测试类型"]
    STATUS_ORDER = ["待测试", "已测试", "已记录", "异常数据"]
    ACTION_RULES = {"开始测试": "已测试", "记录数据": "已记录", "标记异常": "异常数据"}
    NEGATIVE_ACTIONS = []

    SUPPLEMENT_REQUIRED = ["测试编号", "测试钻孔", "测试类型", "测试日期", "探头编号"]

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        """开始测试前钻孔须已钻进；记录数据前设备须已标定。"""
        if action == "开始测试":
            bh_id = entry.get("测试钻孔", "")
            bh_rows = store.rows("borehole_record")
            bh = next((r for r in bh_rows if r.get("钻孔编号") == bh_id), None)
            if not bh:
                return f"cross_constraint_in_situ_{bh_id}_borehole_not_found"
            if bh.get("status") == "待开孔":
                return f"cross_constraint_in_situ_{bh_id}_borehole_not_started"
        if action == "记录数据":
            equip_rows = store.rows("equipment_calib")
            valid_equip = any(
                r.get("status") == "已标定" and not r.get("abnormal")
                for r in equip_rows
            )
            if not valid_equip and equip_rows:
                return f"cross_constraint_in_situ_no_valid_equipment"
        return None

    def _propagate_status_change(
        self, entry: dict[str, Any], action: str, target: str
    ) -> None:
        """标记异常时，联动将钻孔标记为异常。"""
        if action == "标记异常":
            bh_id = entry.get("测试钻孔", "")
            with store.edit("borehole_record"):
                bh_rows = store.rows("borehole_record")
                for bh in bh_rows:
                    if bh.get("钻孔编号") == bh_id:
                        bh["abnormal"] = True
                        break

    def get_tests_for_bearing_capacity(self, borehole_id: str) -> list[dict[str, Any]]:
        """获取可用于承载力分析的测试数据。"""
        rows = store.rows(self.MODULE)
        return [
            r for r in rows
            if r.get("测试钻孔") == borehole_id and r.get("status") == "已记录"
        ]

    # ------------ 补登（幂等） ------------

    @staticmethod
    def application_no_for(test_no: str) -> str:
        """补登测试对应的承载力办理号（确定性生成，保证重试幂等）。"""
        return f"BL-{test_no}"

    def find_by_test_no(self, test_no: str) -> dict[str, Any] | None:
        test_no = str(test_no or "").strip()
        return next(
            (r for r in store.rows(self.MODULE) if r.get("测试编号") == test_no),
            None,
        )

    def supplement(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """试验员补登原位测试：保存测试与证书关联，创建承载力办理并核发凭据。

        幂等键为测试编号：服务端已保存但响应断开时，重试原请求只返回原结果，
        不会生成第二条测试记录，也不会第二次核发。
        """
        from app.services.bearing_capacity import BearingCapacityService
        from app.services.calib_credential import CalibCredentialService
        from app.services.issuance_ledger import IssuanceLedgerService

        missing = [
            field for field in self.SUPPLEMENT_REQUIRED
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, ["supplement_missing_" + field for field in missing]

        test_no = str(values["测试编号"]).strip()
        application_no = self.application_no_for(test_no)
        calib = CalibCredentialService()
        bearing = BearingCapacityService()
        ledger = IssuanceLedgerService()

        created = False
        test = self.find_by_test_no(test_no)
        if test is None:
            # 跨模块引用验证：测试钻孔须存在且未异常
            ref_err = self._validate_parent_reference(values)
            if ref_err:
                return None, [ref_err]
            # 按实测日期核定适用凭据（补交日期不参与判定）
            credential = calib.find_applicable(values["探头编号"], values["测试日期"])
            if credential is None:
                return None, [
                    f"credential_not_found_探头{values['探头编号']}_实测日期{values['测试日期']}"
                ]
            if credential.get("status") == "复核中":
                return None, [
                    f"credential_under_review_证书{credential.get('证书编号')}复核中禁止核发新凭据"
                ]
            if not CalibCredentialService.issuable(credential):
                return None, [
                    f"credential_not_issuable_证书{credential.get('证书编号')}"
                    f"状态{credential.get('status')}"
                ]
            with store.edit(self.MODULE):
                rows = store.rows(self.MODULE)
                test = {
                    "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
                    "status": "已记录",
                    "pending": False,
                    "abnormal": False,
                }
                test.update({field: values.get(field, "") for field in self.LIST_FIELDS})
                test["测试编号"] = test_no
                test["证书编号"] = credential.get("证书编号", "")
                test["凭据编号"] = credential.get("凭据编号", "")
                rows.append(test)
            created = True

        # 以测试记录里保存的关联为准（重试时以原记录为准，不以重试参数为准）
        probe_no = str(test.get("探头编号", "")).strip()
        test_date = str(test.get("测试日期", "")).strip()
        cert_no = str(test.get("证书编号", "")).strip()
        credential_no = str(test.get("凭据编号", "")).strip()

        issuance = ledger.find_by_application(application_no)
        if issuance is None:
            credential = calib.find_by_cert(cert_no) if cert_no else None
            if credential is None:
                credential = calib.find_applicable(probe_no, test_date)
            if credential is None:
                return None, [f"credential_not_found_探头{probe_no}_实测日期{test_date}"]
            if credential.get("status") == "复核中":
                return None, [
                    f"credential_under_review_证书{credential.get('证书编号')}复核中禁止核发新凭据"
                ]
            if not CalibCredentialService.issuable(credential):
                return None, [
                    f"credential_not_issuable_证书{credential.get('证书编号')}"
                    f"状态{credential.get('status')}"
                ]
            cert_no = credential.get("证书编号", cert_no)
            credential_no = credential.get("凭据编号", credential_no)
            content = self._verification_content(credential, test_date)
            issuance = ledger.issue(
                application_no=application_no,
                test_no=test_no,
                probe_no=probe_no,
                cert_no=cert_no,
                credential_no=credential_no,
                content=content,
                remark=f"补登{test_no}核发",
            )

        application = bearing.find_by_application_no(application_no)
        if application is None:
            application = bearing.create_application(
                application_no=application_no,
                test_no=test_no,
                cert_no=cert_no,
                verify_no=issuance.get("核验编号", ""),
                content=issuance.get("核验内容", ""),
                remark=f"补登{test_no}自动创建",
            )
        else:
            application = bearing.attach_issuance(application, issuance)

        return {
            "created": created,
            "test": test,
            "application": application,
            "issuance": issuance,
        }, []

    @staticmethod
    def _verification_content(credential: dict[str, Any], test_date: str) -> str:
        """核发时的核验内容快照：此后补扫描件、复核流转都不改写。"""
        return (
            f"证书{credential.get('证书编号', '')}"
            f"（探头{credential.get('探头编号', '')}）"
            f"有效期{credential.get('有效期起', '')}至{credential.get('有效期至', '')}，"
            f"实测日期{test_date}在有效期内；"
            f"核发时证书状态：{credential.get('status', '')}；"
            f"有效期扫描件：{credential.get('扫描件状态', '')}"
        )

    def credential_review_progress(self, test_no: str) -> dict[str, Any] | None:
        """按原测试编号找回复核进度：测试关联的证书、复核状态与办理凭据。"""
        from app.services.bearing_capacity import BearingCapacityService
        from app.services.calib_credential import CalibCredentialService
        from app.services.issuance_ledger import IssuanceLedgerService

        test = self.find_by_test_no(test_no)
        if test is None:
            return None
        calib = CalibCredentialService()
        bearing = BearingCapacityService()
        ledger = IssuanceLedgerService()
        cert_no = str(test.get("证书编号", "")).strip()
        credential = calib.find_by_cert(cert_no) if cert_no else None
        application_no = self.application_no_for(test_no)
        application = bearing.find_by_application_no(application_no)
        issuance = ledger.find_by_application(application_no)
        return {
            "测试编号": test_no,
            "探头编号": test.get("探头编号", ""),
            "测试日期": test.get("测试日期", ""),
            "证书编号": cert_no,
            "凭据编号": test.get("凭据编号", ""),
            "复核状态": credential.get("status") if credential else None,
            "扫描件状态": credential.get("扫描件状态") if credential else None,
            "有效期起": credential.get("有效期起") if credential else None,
            "有效期至": credential.get("有效期至") if credential else None,
            "办理号": application.get("办理号") if application else None,
            "分析状态": application.get("status") if application else None,
            "核验编号": issuance.get("核验编号") if issuance else None,
            "核验内容": issuance.get("核验内容") if issuance else None,
        }

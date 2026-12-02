"""标定凭据核查端点：原位测试补登（幂等）与按原测试编号找回复核进度。

  POST /api/in_situ_test/supplement                    — 试验员补登原位测试
  GET  /api/in_situ_test/credential-review/{test_no}   — 按原测试编号找回复核进度
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.schemas import ActionResult, EntryPayload
from app.services.in_situ_test import InSituTestService

router = APIRouter(prefix="/api/in_situ_test", tags=["标定凭据核查"])


@router.post("/supplement", response_model=ActionResult)
def supplement_test(payload: EntryPayload) -> ActionResult:
    """试验员补登原位测试：保存测试与证书关联，创建承载力办理并核发凭据。

    按测试编号幂等：服务端已保存但响应断开时，重试原请求只返回原结果，
    不会生成第二条测试记录，也不会第二次核发。
    """
    service = InSituTestService()
    bundle, errors = service.supplement(payload.values)
    if errors:
        return ActionResult(ok=False, message="；".join(errors))
    assert bundle is not None
    application = bundle.get("application") or {}
    issuance = bundle.get("issuance") or {}
    if bundle.get("created"):
        message = (
            f"补登完成：测试{bundle['test'].get('测试编号')}已关联证书"
            f"{bundle['test'].get('证书编号')}，办理号{application.get('办理号')}，"
            f"核验编号{issuance.get('核验编号')}"
        )
    else:
        message = (
            f"原补登记录已存在（幂等返回）：测试{bundle['test'].get('测试编号')}，"
            f"办理号{application.get('办理号')}，核验编号{issuance.get('核验编号')}，"
            "未重复登记、未重复核发"
        )
    return ActionResult(ok=True, message=message, entry=bundle)


@router.get("/credential-review/{test_no}")
def credential_review(test_no: str) -> dict[str, Any]:
    """按原测试编号找回证书复核进度与办理凭据。"""
    service = InSituTestService()
    progress = service.credential_review_progress(test_no)
    if progress is None:
        raise HTTPException(status_code=404, detail=f"测试记录 {test_no} 不存在")
    return progress

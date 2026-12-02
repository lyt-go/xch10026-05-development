"""探头 T-7 标定凭据场景校验：对照需求逐条走查补登、领取、复核、挂起与独立分析。

运行前提：后端已启动且数据库为初始状态（rm -rf runtime 后重启服务）。
用法：.venv/bin/python scripts/t7_scenario_check.py [base_url]
"""
from __future__ import annotations

import json
import sys
import urllib.request
import urllib.error
import urllib.parse

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"

CHECKS = 0
FAILURES: list[str] = []


def api(method: str, path: str, body: dict | None = None) -> dict:
    if "?" in path:
        head, query = path.split("?", 1)
        path = head + "?" + urllib.parse.quote(query, safe="=&")
    req = urllib.request.Request(
        BASE + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return {"ok": False, "message": f"HTTP {exc.code}: {exc.read().decode()}"}


def check(label: str, condition: bool, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {label}" + (f" — {detail}" if detail else ""))
    if not condition:
        FAILURES.append(label)


def create(module: str, values: dict) -> dict:
    return api("POST", f"/api/{module}", {"values": values})


def action(module: str, entry_id: int, act: str, params: dict | None = None) -> dict:
    body: dict = {"action": act}
    if params:
        body["params"] = params
    return api("POST", f"/api/{module}/{entry_id}/actions", body)


def supplement(values: dict) -> dict:
    return api("POST", "/api/in_situ_test/supplement", {"values": values})


print("== 0. 服务健康 ==")
health = api("GET", "/api/health")
check("服务健康", health.get("ok") is True, str(health.get("modules")))

print("== 1. 登记探头 T-7 的标定凭据（证书 A 与月底续发的证书 B） ==")
ra = create("calib_credential", {
    "凭据编号": "CR-T7-A", "探头编号": "T-7", "证书编号": "CERT-T7-A",
    "有效期起": "2025-04-12", "有效期至": "2026-04-12",
    "扫描件状态": "缺页", "登记人": "标定员", "登记日期": "2025-04-12",
})
check("证书 A 凭据登记成功", ra.get("ok") is True, ra.get("message"))
cred_a_id = (ra.get("entry") or {}).get("id")
rb = create("calib_credential", {
    "凭据编号": "CR-T7-B", "探头编号": "T-7", "证书编号": "CERT-T7-B",
    "有效期起": "2026-04-29", "有效期至": "2027-04-28",
    "扫描件状态": "完整", "登记人": "标定员", "登记日期": "2026-04-30",
})
check("证书 B 凭据登记成功", rb.get("ok") is True, rb.get("message"))
rdup = create("calib_credential", {
    "凭据编号": "CR-T7-A", "探头编号": "T-7", "证书编号": "CERT-T7-A2",
    "有效期起": "2025-01-01", "有效期至": "2025-12-31",
})
check("重复凭据编号被拒绝", rdup.get("ok") is False)

print("== 2. 试验员月底补登 4 月 12 日测试（响应断开前服务端已保存） ==")
test_values = {
    "测试编号": "IN_S-T7-0412", "测试钻孔": "BORE-0003", "测试类型": "标准贯入",
    "测试深度": "12.5m", "测试结果": "N=8", "操作人": "试验员",
    "测试日期": "2026-04-12", "补登日期": "2026-04-30", "探头编号": "T-7",
}
s1 = supplement(test_values)
check("补登成功", s1.get("ok") is True, s1.get("message"))
bundle = s1.get("entry") or {}
test_row = bundle.get("test") or {}
app_row = bundle.get("application") or {}
iss_row = bundle.get("issuance") or {}
check("按实测日期核定证书 A（补交日期不参与判定）",
      test_row.get("证书编号") == "CERT-T7-A", str(test_row.get("证书编号")))
check("测试详情保存测试与证书的关联",
      test_row.get("凭据编号") == "CR-T7-A" and test_row.get("探头编号") == "T-7")
check("创建承载力办理（办理号可找回）", app_row.get("办理号") == "BL-IN_S-T7-0412")
check("签发簿写入原核验编号", bool(iss_row.get("核验编号")), str(iss_row.get("核验编号")))
verify_no = iss_row.get("核验编号")
app_id = app_row.get("id")
snapshot = iss_row.get("核验内容") or ""
check("核发时核验内容含证书与实测日期",
      "CERT-T7-A" in snapshot and "2026-04-12" in snapshot)

print("== 3. 响应断开后重试原补登请求（幂等） ==")
s2 = supplement(test_values)
check("重试补登仍成功（幂等返回）", s2.get("ok") is True, s2.get("message"))
check("重试不新建测试", (s2.get("entry") or {}).get("created") is False)
lst = api("GET", "/api/in_situ_test?测试编号=IN_S-T7-0412")
check("仍只有一条测试记录", lst.get("total") == 1, f"total={lst.get('total')}")
led = api("GET", "/api/issuance_ledger?办理号=BL-IN_S-T7-0412")
check("仍只有一次核发", led.get("total") == 1, f"total={led.get('total')}")
check("重试返回同一核验编号",
      ((s2.get("entry") or {}).get("issuance") or {}).get("核验编号") == verify_no)

print("== 4. 按原测试编号找回复核进度 ==")
prog = api("GET", "/api/in_situ_test/credential-review/IN_S-T7-0412")
check("复核进度可按原测试编号找回", prog.get("复核状态") == "有效", str(prog.get("复核状态")))
check("进度含证书与扫描件状态", prog.get("证书编号") == "CERT-T7-A" and prog.get("扫描件状态") == "缺页")

print("== 5. 工程师从原分析重开领取（签发簿核实，不看页面回复） ==")
c1 = action("bearing_capacity", app_id, "领取凭据")
check("重开领取成功", c1.get("ok") is True, c1.get("message"))
check("领取回执即签发簿原核验编号", (c1.get("entry") or {}).get("核验编号") == verify_no)

print("== 6. 标定员因有效期扫描件缺页把证书 A 送复核 ==")
rv = action("calib_credential", cred_a_id, "送复核")
check("证书 A 进入复核", rv.get("ok") is True and (rv.get("entry") or {}).get("status") == "复核中")
prog2 = api("GET", "/api/in_situ_test/credential-review/IN_S-T7-0412")
check("复核进度更新为复核中", prog2.get("复核状态") == "复核中")

print("== 7. 对照例一：确有原领取 —— 复核期间已核发凭据仍可用于原绑定分析 ==")
c2 = action("bearing_capacity", app_id, "领取凭据")
check("复核期间重领仍回执原核验编号",
      c2.get("ok") is True and (c2.get("entry") or {}).get("核验编号") == verify_no,
      c2.get("message"))

print("== 8. 对照例二：只有提交、签发簿中没有这次领取 —— 不能借同号开始 ==")
manual = create("bearing_capacity", {
    "办理号": "BL-MANUAL-T7-01", "分析对象": "IN_S-T7-0412",
    "持力层深度": "12.5m", "承载力特征值": "260",
})
check("新分析申请可提交（仅登记）", manual.get("ok") is True, manual.get("message"))
manual_id = (manual.get("entry") or {}).get("id")
cm = action("bearing_capacity", manual_id, "领取凭据")
check("复核期间禁止向新办理核发", cm.get("ok") is False and "复核中" in cm.get("message", ""),
      cm.get("message"))
sm = action("bearing_capacity", manual_id, "开始分析")
check("无签发记录不能开始", sm.get("ok") is False and "签发簿" in sm.get("message", ""),
      sm.get("message"))
sb = action("bearing_capacity", manual_id, "开始分析", {"核验编号": verify_no})
check("不能借同号开始", sb.get("ok") is False and "借用同号" in sb.get("message", ""),
      sb.get("message"))

print("== 9. 挂起分支：结果提交被拦截并返回缺 A 的有效期扫描件 ==")
hd = action("bearing_capacity", app_id, "挂起申请")
check("原申请可挂起", hd.get("ok") is True and (hd.get("entry") or {}).get("status") == "已挂起",
      hd.get("message"))
sub_h = action("bearing_capacity", app_id, "提交结果", {"承载力特征值": "280"})
check("挂起中提交结果被拦截",
      sub_h.get("ok") is False and "有效期扫描件" in sub_h.get("message", "")
      and "CERT-T7-A" in sub_h.get("message", ""), sub_h.get("message"))
st_h = action("bearing_capacity", app_id, "开始分析")
check("挂起中不能开始计算", st_h.get("ok") is False and "有效期扫描件" in st_h.get("message", ""),
      st_h.get("message"))
rs = action("bearing_capacity", app_id, "恢复申请")
check("恢复申请回到待分析", rs.get("ok") is True and (rs.get("entry") or {}).get("status") == "待分析")

print("== 10. 复核期间原办理开始分析并提交计算结果 ==")
st1 = action("bearing_capacity", app_id, "开始分析")
check("原办理开始分析受理", st1.get("ok") is True
      and (st1.get("entry") or {}).get("status") == "分析中", st1.get("message"))
sub1 = action("bearing_capacity", app_id, "提交结果", {
    "持力层深度": "12.5m", "承载力特征值": "280", "变形模量": "18MPa",
    "分析人": "工程师甲", "分析日期": "2026-04-30",
})
check("结果接口受理", sub1.get("ok") is True, sub1.get("message"))
saved = sub1.get("entry") or {}
check("结果实际保存测试编号", saved.get("分析对象") == "IN_S-T7-0412")
check("结果实际保存证书 A", saved.get("证书编号") == "CERT-T7-A")
check("结果实际保存核发时核验内容", saved.get("核验内容") == snapshot)
check("结果实际保存计算值", saved.get("承载力特征值") == "280")
sm2 = action("bearing_capacity", manual_id, "开始分析")
check("新分析仍不能借原凭据通过", sm2.get("ok") is False, sm2.get("message"))

print("== 11. 标定员补齐 A 的有效期扫描件并提交复核 ==")
bp = action("calib_credential", cred_a_id, "补齐扫描件")
check("补齐扫描件", bp.get("ok") is True and (bp.get("entry") or {}).get("扫描件状态") == "完整")
fj = action("calib_credential", cred_a_id, "提交复核")
check("提交复核通过", fj.get("ok") is True and (fj.get("entry") or {}).get("status") == "已复核",
      fj.get("message"))
prog3 = api("GET", "/api/in_situ_test/credential-review/IN_S-T7-0412")
check("复核进度可按原测试编号找回（已复核）", prog3.get("复核状态") == "已复核")

print("== 12. 从承载力列表按原办理号找回凭据与实际分析结果，重试不生成第二笔 ==")
find_back = api("GET", "/api/bearing_capacity?办理号=BL-IN_S-T7-0412")
check("按原办理号找回唯一办理", find_back.get("total") == 1)
row_back = (find_back.get("items") or [{}])[0]
check("列表回执含凭据（核验编号）", row_back.get("核验编号") == verify_no)
check("列表回执含实际分析结果", row_back.get("承载力特征值") == "280")
before = api("GET", "/api/bearing_capacity").get("total")
st2 = action("bearing_capacity", app_id, "开始分析")
check("重试开始不生成第二笔分析", st2.get("ok") is True and "不重复" in st2.get("message", ""),
      st2.get("message"))
sub2 = action("bearing_capacity", app_id, "提交结果", {"承载力特征值": "280"})
check("重试提交不生成第二笔分析", sub2.get("ok") is True and "不重复" in sub2.get("message", ""),
      sub2.get("message"))
after = api("GET", "/api/bearing_capacity").get("total")
check("办理总数未增加", before == after, f"{before} -> {after}")

print("== 13. 已完成的分析刷新后仍按保存的测试与证书回执展示 ==")
fresh = api("GET", f"/api/bearing_capacity/{app_id}")
check("刷新后仍展示证书 A 回执", fresh.get("证书编号") == "CERT-T7-A")
check("补扫描件不改写签发时核验内容", fresh.get("核验内容") == snapshot
      and "缺页" in (fresh.get("核验内容") or ""))

print("== 14. 单纯重复补登不得给新分析补发旧资格 ==")
s3 = supplement(test_values)
check("重复补登仍幂等", s3.get("ok") is True and (s3.get("entry") or {}).get("created") is False)
led_all = api("GET", "/api/issuance_ledger")
check("签发簿没有新增核发", led_all.get("total") == 1, f"total={led_all.get('total')}")
led_manual = api("GET", "/api/issuance_ledger?办理号=BL-MANUAL-T7-01")
check("新分析未补发旧资格", led_manual.get("total") == 0)

print("== 15. 4 月 29 日同探头新测试用证书 B 独立分析 ==")
s4 = supplement({
    "测试编号": "IN_S-T7-0429", "测试钻孔": "BORE-0003", "测试类型": "标准贯入",
    "测试深度": "15.0m", "测试结果": "N=11", "操作人": "试验员",
    "测试日期": "2026-04-29", "补登日期": "2026-04-30", "探头编号": "T-7",
})
check("4/29 测试补登成功", s4.get("ok") is True, s4.get("message"))
b4 = s4.get("entry") or {}
check("按实测日期核定证书 B", (b4.get("test") or {}).get("证书编号") == "CERT-T7-B")
app2 = b4.get("application") or {}
iss2 = b4.get("issuance") or {}
check("新办理新核验编号", bool(iss2.get("核验编号")) and iss2.get("核验编号") != verify_no,
      str(iss2.get("核验编号")))
st3 = action("bearing_capacity", app2.get("id"), "开始分析")
check("B 凭据测试独立开始分析", st3.get("ok") is True, st3.get("message"))
sub3 = action("bearing_capacity", app2.get("id"), "提交结果", {"承载力特征值": "320"})
check("B 凭据测试独立提交结果", sub3.get("ok") is True
      and (sub3.get("entry") or {}).get("证书编号") == "CERT-T7-B", sub3.get("message"))
fresh1 = api("GET", f"/api/bearing_capacity/{app_id}")
check("A 的复核不改写已留存的使用凭据",
      fresh1.get("核验内容") == snapshot and fresh1.get("证书编号") == "CERT-T7-A")

print("== 16. 凭据须核对实际使用的探头与实测日期 ==")
s5 = supplement({
    "测试编号": "IN_S-T9-0412", "测试钻孔": "BORE-0003", "测试类型": "标准贯入",
    "测试日期": "2026-04-12", "探头编号": "T-9",
})
check("另一支探头同期有效证书不能替用", s5.get("ok") is False
      and "credential_not_found" in s5.get("message", ""), s5.get("message"))
s6 = supplement({
    "测试编号": "IN_S-T7-0420", "测试钻孔": "BORE-0003", "测试类型": "标准贯入",
    "测试日期": "2026-04-20", "探头编号": "T-7",
})
check("实测日期无证书覆盖时不予登记", s6.get("ok") is False
      and "credential_not_found" in s6.get("message", ""), s6.get("message"))

print()
if FAILURES:
    print(f"共 {CHECKS} 项检查，{len(FAILURES)} 项失败：")
    for item in FAILURES:
        print(" -", item)
    sys.exit(1)
print(f"全部 {CHECKS} 项检查通过。")

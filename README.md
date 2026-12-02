# 岩土工程勘察数据管理系统

岩土工程师、钻探技师和试验员共同管理勘察钻孔数据，记录岩土样品试验结果，核验地层分层后按勘察规范编制报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/credentials.py  补登与复核进度端点
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   ├── app/store.py          数据仓库（嵌套跨模块写入并入外层事务）
│   └── scripts/t7_scenario_check.py  探头 T-7 凭据场景端到端校验
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 项目登记 | `project_register` | 勘察项目 | 项目编号、项目名称、工程地点 |
| 钻孔记录 | `borehole_record` | 钻孔档案 | 钻孔编号、所属项目、钻孔深度 |
| 地层划分 | `stratum_layer` | 地层记录 | 所属钻孔、层序编号、层底深度 |
| 土样采集 | `soil_sample` | 土样档案 | 样品编号、取样钻孔、取样深度 |
| 室内试验 | `lab_test` | 试验记录 | 试验编号、样品编号、试验项目 |
| 原位测试 | `in_situ_test` | 测试记录 | 测试编号、测试钻孔、测试类型 |
| 岩样鉴定 | `rock_sample` | 岩样档案 | 岩样编号、取样钻孔、岩石名称 |
| 水文观测 | `groundwater_obs` | 水文记录 | 钻孔编号、初见水位、稳定水位 |
| 钻探日志 | `drilling_log` | 钻探记录 | 钻孔编号、钻进回次、进尺深度 |
| 测绘布点 | `survey_point` | 测点档案 | 测点编号、所属项目、坐标X |
| 剖面图编绘 | `profile_section` | 剖面资料 | 剖面编号、所属项目、剖面起点 |
| 承载力分析 | `bearing_capacity` | 分析结果 | 分析对象、持力层深度、承载力特征值 |
| 物探测试 | `seismic_survey` | 物探数据 | 测线编号、测试方法、测线长度 |
| 参数统计 | `parameter_stat` | 统计成果 | 统计范围、参数名称、样本数量 |
| 勘察报告 | `survey_report` | 报告编制 | 报告编号、所属项目、报告章节 |
| 质量审查 | `quality_check` | 审查记录 | 审查对象、审查类型、审查标准 |
| 仪器标定 | `equipment_calib` | 标定记录 | 仪器名称、仪器编号、标定日期 |
| 标定凭据 | `calib_credential` | 标定凭据 | 凭据编号、探头编号、证书编号 |
| 凭据签发簿 | `issuance_ledger` | 签发记录 | 核验编号、办理号、证书编号 |
| 数据归档 | `data_archive` | 归档档案 | 归档对象、归档类型、数据量 |

## 标定凭据与承载力核查（探头 T-7 流程）

试验员补交原位测试时不再只看仪器当前标定状态，而是按**实测日期**核定探头适用的标定凭据（补交日期不参与判定）：

1. 在**标定凭据**登记探头的证书（含有效期起止、有效期扫描件状态）；证书可经「送复核 → 补齐扫描件 → 提交复核」流转。
2. 在**原位测试**详情用「补登测试」提交补交：系统按实测日期把测试与证书关联保存在测试详情里，同时创建承载力办理（办理号 `BL-<测试编号>`）并把核验凭据写入**凭据签发簿**。补登按测试编号幂等——响应断开后重试原请求，仍只有一条测试记录和一次核发；`GET /api/in_situ_test/credential-review/{测试编号}` 可按原测试编号找回复核进度。
3. 在**承载力分析**列表按原办理号找回凭据与实际分析结果。「领取凭据 / 开始分析 / 提交结果」都以签发簿核实这笔凭据是否确实签到了原办理，不以页面回复为准：
   - 证书复核期间，已核发的凭据仍可办理其原来绑定的分析，禁止发给新分析；新分析不能借用同号通过；
   - 申请可「挂起」等待补齐扫描件，挂起中提交结果会被拦截并提示缺对应证书的有效期扫描件；
   - 提交结果时实际保存测试编号、证书编号和核发时的核验内容快照，之后补扫描件或复核流转都不改写；
   - 重试开始/提交不会生成第二笔分析；单纯重复补登不会给新分析补发旧资格。

端到端场景校验（需先启动后端并使用初始数据库）：

```bash
cd backend
.venv/bin/python scripts/t7_scenario_check.py
```

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

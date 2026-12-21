# 企业审批系统（Flask + SQLite + Docker）
启动：`docker compose up --build` → http://localhost:8000
演示账号（密码均为 password123）：admin / dev1 / devhead / mkt1 / mkthead / fin1 / ceo
流程：dev1 提交采购 → devhead（部门负责人）→ fin1（财务）→ ceo（企业负责人）。
删除策略：user_roles 随用户级联删除；申请、任务、记录、附件、通知均为 RESTRICT，不提供普通用户删除接口。

测试：`python -m unittest tests.test_api -v`；文档见 `docs/`；建表脚本见 `schema.sql`（首次启动自动执行并写入演示数据）。
已有旧数据库时，请先删除 data 目录或 Docker 卷（`docker compose down -v`），以应用新表结构。

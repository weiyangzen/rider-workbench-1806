# 骑手招聘工作台与业务服务（任务 3 / `#1806`）

严格遵循《共用接口契约 v1》的工业级招聘工作台与核心业务服务（FastAPI + PostgreSQL 16 行锁零超卖 + Redis 7.2 + React 18 + TypeScript + Ant Design 5）。

## 核心验收能力（AC 0..7 全覆盖）

- **AC 0 一键启动**：`docker compose up --build` 拉起 PG16 + Redis 7.2 + 双 Worker FastAPI + Nginx Ant Design 5 工作台（端口 `28060`）。
- **AC 1 100 线索导入去重与轮询分配**：支持 JSON/CSV 批量导入，按手机号盲索引令牌自动去重，轮询分配跟进专员。
- **AC 2 全状态对单测覆盖**：覆盖候选人状态机全部 `8 × 8 = 64` 状态对，非法跳转返回 `409 Conflict`。
- **AC 3 50 并发抢 5 名额零超卖**：PostgreSQL 16 `SELECT ... FOR UPDATE` 行锁 + `CHECK (open_quota >= 0)` 约束；随仓压测脚本 `load_and_e2e/load_50v5_concurrency.py` 实测 `5` 成功、`45` `409`、`0` 超卖、余位精确归 `0`。
- **AC 4 Outbox + HMAC-SHA256 幂等事件**：状态变更与预约事务落盘 Outbox 并生成 HMAC-SHA256 签名。
- **AC 5 默认掩码、一次性解敏与强制理由淘汰**：列表默认仅展示掩码手机号；查看完整号码须填写 `>= 4` 字理由，仅弹窗内存展示一次、关闭销毁、浏览器存储零残留；标记不合适强制理由。
- **AC 6 个人防截屏水印与面试日程**：全局叠加 `姓名 · 工号 · 日期` 低干扰防截屏水印，提供日/周面试日程视图。
- **AC 7 OpenAPI 3.1、单测全绿与 VERIFICATION_RECORD**：全套实测证据随仓附带。

## 许可证

**All Rights Reserved + No Claude Exclusion**（`LicenseRef-All-Rights-Reserved-No-Claude`）— 详见 [`LICENSE`](LICENSE)。保留所有权利，且排除 Anthropic, PBC、Claude、Claude Code 及相关爬虫与代理（第三方/上游文件仍受原协议约束）。

# 数据字典 (`DATA-DICTIONARY.md`)

## 1. SQLite WAL 核心表结构 (`water_wal_db.py`)

### 1.1 `water_sops`（现行水厂工艺 SOP 主表）

| 字段 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `sop_id` | `TEXT` | `PRIMARY KEY` | 规程唯一编号，如 `SOP-WP-NORTH-CHL-02` |
| `plant_id` | `TEXT` | `NOT NULL` | 所属水厂代码（`WP-NORTH` / `WP-EAST` / `WP-SOUTH`） |
| `zone_id` | `TEXT` | `NOT NULL` | 所属车间代码（`Z-CHL` / `Z-FLOC` / `Z-O3BAC` / `Z-MEM` / `Z-LAB`） |
| `process_code` | `TEXT` | `NOT NULL` | 工艺工序编码，同厂同工序不允许 `ACTIVE` 时间窗重叠 |
| `title` | `TEXT` | `NOT NULL` | 规程标题 |
| `revision` | `INTEGER` | `NOT NULL` | 乐观锁单调递增版本号 |
| `status` | `TEXT` | `NOT NULL` | 规程状态：`ACTIVE` 或 `DEPRECATED` |
| `valid_from` | `TEXT` | `NOT NULL` | 生效起始 UTC ISO-8601 时间（闭端点） |
| `valid_to` | `TEXT` | `NOT NULL` | 失效截止 UTC ISO-8601 时间（开端点） |
| `required_clearance` | `TEXT` | `NOT NULL` | 最低岗位授权等级 |
| `passages_json` | `TEXT` | `NOT NULL` | 条款段落数组 JSON |
| `updated_at` | `TEXT` | `NOT NULL` | 最近修改 UTC 时间 |
| `updated_by` | `TEXT` | `NOT NULL` | 操作人角色编号 |

### 1.2 `water_sop_revisions`（历史版本快照表）

| 字段 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | 流水主键 |
| `sop_id` | `TEXT` | `NOT NULL` | 规程编号 |
| `revision` | `INTEGER` | `NOT NULL` | 修订版本号，`UNIQUE(sop_id, revision)` |
| `status` | `TEXT` | `NOT NULL` | 该版本状态 |
| `valid_from` / `valid_to` | `TEXT` | `NOT NULL` | 该版本生效区间 |
| `passages_json` | `TEXT` | `NOT NULL` | 该版本条款快照 |
| `config_hash` | `TEXT` | `NOT NULL` | 提交后的全库规范 SHA-256 哈希 |
| `change_summary` | `TEXT` | `NOT NULL` | 变更说明 |
| `changed_by` / `changed_at` | `TEXT` | `NOT NULL` | 变更人员与时间 |

### 1.3 `water_config_state`（全局版本哈希状态表）

| 字段 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY CHECK (id = 1)` | 单行锁表记录 |
| `config_hash` | `TEXT` | `NOT NULL` | 全量有效/历史 SOP 规范 JSON 的 SHA-256 摘要 |
| `version_seq` | `INTEGER` | `NOT NULL` | 版本广播递增序号 |
| `updated_at` | `TEXT` | `NOT NULL` | 最近广播时间 |

### 1.4 `water_evidence_ledger`（处置溯源凭证表）

| 字段 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `receipt_id` | `TEXT` | `PRIMARY KEY` | 凭证编号（`EVD-...`） |
| `session_id` | `TEXT` | `NOT NULL` | 化验员会话编号 |
| `role_id` | `TEXT` | `NOT NULL` | 发起问询的角色编号 |
| `plant_id` | `TEXT` | `NOT NULL` | 目标水厂编号 |
| `query_ts` | `TEXT` | `NOT NULL` | 问询业务时点 |
| `config_hash` | `TEXT` | `NOT NULL` | 本次检索绑定的 SOP 哈希 |
| `status` | `TEXT` | `NOT NULL` | 处置状态（`DISPOSAL_ISSUED` / `OOD_REJECTED` / `EMPTY_CANDIDATES` / `NO_MATCH` / `QUOTE_AUDIT_BLOCKED`） |
| `payload_json` | `TEXT` | `NOT NULL` | 完整凭证载荷（含 ACL 拒绝详情、过期拦截列表与引文审计结论） |
| `created_at` | `TEXT` | `NOT NULL` | 记录生成时间 |

## 2. 实体与参数状态枚举

- **化学实体归一化映射**：`Cl₂ -> Cl2`、`NaClO`、`NH₂Cl -> NH2Cl`、`NH₃-N -> NH3-N`、`O₃ -> O3`、`BrO₃⁻ -> BrO3-`、`ClO₂ -> ClO2`、`ClO₂⁻ -> ClO2-`、`PAC`
- **处置单状态**：`DISPOSAL_ISSUED`（通过忠实度核验并签发）、`OOD_REJECTED`（非水厂问询拒识）、`EMPTY_CANDIDATES`（权限/时间窗裁剪后无候选）、`NO_MATCH`（域内无匹配条款）、`QUOTE_AUDIT_BLOCKED`（引文越权或数值偏移被阻断）

## 3. 引文审计违规码（`quote_fidelity_auditor`）

审计只以**本次检索命中池中的条款原文**为核验基准，处置单逐句产出以下稳定违规码（凭证字段 `audit_verdict_codes`）：

| 违规码 | 触发条件 |
| :--- | :--- |
| `CROSS_PLANT_OR_ACL_LEAK` | 跨水厂或越权车间引文；即使该外部 SOP 已过期，仍优先判为越权并写入台账 |
| `DEPRECATED_OR_EXPIRED_LEAK` | 引用已作废或未生效（半开区间 `[valid_from, valid_to)` 之外）规程 |
| `UNGROUNDED_PASSAGE_ID` | 引文 `passage_id` 不在本次检索命中池中（禁止凭外部副本核验） |
| `DIRECTION_REVERSAL` | 比较方向反转，如原文 `低于 0.40` 被改写为 `高于 0.40`（`低于/小于/不超过` 为 LOW，`高于/大于/超过/不低于` 为 HIGH） |
| `UNIT_MISMATCH` | 同一数值的工程单位被替换（`mg/L -> NTU`）或单位被整体丢弃 |
| `PROHIBITION_DROP` | 漏掉原文禁令（`严禁` / `禁止` / `不得` / `不准` / `切勿` / `请勿`） |
| `RANGE_ENDPOINT_DROP` | 数值区间只引一端，缺少下限或上限（少引一端即核验失败） |
| `RANGE_ENDPOINT_REVERSAL` | 区间上下限顺序颠倒 |
| `FIDELITY_OR_NUMERIC_DRIFT` | 二元组相似度或数值对齐率（阈值 0.999）不足的兜底漂移 |
| `OK` | 引文与原条款数值、单位、方向与语义一致 |

## 4. 值班缩简建议（`duty_advice`）

- `safe_condense_passage` 仅删除话语性填充（如废止声明），保留全部数值端点、工程单位、比较方向与禁令。
- 缩简结果经同一套结构守卫核验；任一条件丢失或存疑时，`is_full_text_fallback=true`，输出**带 `[sop_id|条款号]` 锚点的完整原文**，并在 `fallback_reasons` 记录原因码（如 `RANGE_ENDPOINT_DROP`、`NUMERIC_CONTENT_LOST`）。
- 处置凭证新增 `audit_verdict_codes` 与 `blocked_reason` 字段，随 SQLite WAL 台账与原子 JSON 导出持久化。

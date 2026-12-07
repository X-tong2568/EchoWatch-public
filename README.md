# EchoWatch（留声）v2.15

B站 UP主 互动监测系统 —— 实时发现 UP主 在评论区中的互动行为，通过邮件推送通知。

> 留住UP主的真心与回响

## 功能

### 场景一：自身作品监测
- 监测 UP主 自己发布的动态、视频、专栏评论区
- 捕获 UP主 亲自发的评论和回复（含楼中楼子评论）
- 捕获被标注"UP觉得很赞"的评论
- 有新目标互动时在推送前按需截取原帖截图附在通知邮件中（本批互动都补，单条截不到文本降级；日报发送前对缺失的互动再兜底一次）
- 支持优先监测列表（如置顶动态），**自动发现 API 置顶并跟踪变更**，始终高频轮询
  - priority（日常分享/置顶）通知**不附**原帖内容（截图与文本降级均不附）

### 场景二：话题互动监测
- 监测指定话题下粉丝帖子中 UP主 的互动
- 两阶段轮询：话题列表发现 → 评论区轮询
- 预测窗口机制：根据 UP主 互动规律优化轮询频率


### 场景三：切片视频评论区监测
- 配置多个切片UP主（切片员），监测其投稿视频评论区中目标UP主的评论/回复
- 切片员昵称启动时自动获取，config 只需填 UID
- 原帖截图：推送前按需补截（截图优先，截不到文本降级）

### 场景四：其他UP动态评论区监测
- 配置多个其他UP，监测其**动态/投稿/专栏**评论区中目标UP主的评论/回复
- 填写形式同场景三（`other_up_list`，name 留空启动时自动获取）
- 通知批量合并发送（每3分钟一封），邮件展示其他UP原帖（截图优先）
- 分级与场景三相同：L1（0-24h）→ L2（24-120h）→ 归档，无 priority

### 通知方式

| 互动类型 | 即时 | 批量 | 22:00 日报 |
|---------|------|------|-----------|
| Priority 主评论 | 一条一封 | - | 也汇总 |
| Priority 子评论 | - | 每 3 分钟合并一封（复用场景二模板） | 也汇总 |
| 普通场景一互动 | 一条一封（30s 队列） | - | 也汇总 |
| 场景二互动 | - | 每 3 分钟合并一封 | 也汇总 |
| 场景三互动 | - | 每 3 分钟合并一封 | 也汇总 |
| 场景四互动 | - | 每 3 分钟合并一封 | 也汇总 |

- 日报是每天的最后一道全量汇总，**包含所有已即时/已批量发送过的互动**，不遗漏
- 所有互动邮件同时显示**评论发布时间**（B站 ctime）与**系统发现时间**，老数据无 ctime 时只显示发现时间
- Priority 子评论批量间隔由 `priority_sub_batch_seconds` 配置（默认 180 秒）

### GitHub 互动归档（v2.7）

- 邮件发送成功后，把互动自动归档到与通知归档共用的**私有仓**，形成全息时间线
- 只写 `comments/`、`pinned/_thread/`，以及根 README 归档索引里的「粉丝互动」月份；
  不碰 `dynamics/`、`live/` 和其他索引分类
- 互动按月份归档：`comments/YYYY-MM.md` + `.csv`，与其他归档分组的月度结构一致；
  每次归档后即时刷新根 README 的粉丝互动月份列表
- 置顶重叠以通知归档写的 `_state/pinned_cursor.json` 为准：
  `rpid == pinned_rpid` 的正文只进 `pinned/_thread/`，`comments/` 只留指针
- 幂等键 `interactions.comment_id`；账本 `comments/_state/archived_rpids.json`
- 提交通道 Git Data API，署名可在 `config_github.py` 配置（默认
  `EchoWatch Archive <archive@local>`，不关联账号）；默认 `DRY_RUN=true`，只写
  `data/archive_preview/`，验证后再提交 GitHub
- 配置：`cp config_github.example.py config_github.py`，填入新开的 fine-grained PAT
  （只授该私有仓 `Contents: R/W`）；`config_github.py` 已在 `.gitignore`
- 手动补档：`python echowatch_archive.py --backfill-hours 48 --limit 500`

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
playwright install chromium   # 原帖截图功能需要浏览器内核（首次使用执行一次）
```

### 2. 配置

```bash
cp config.example.yaml config.yaml
```

编辑 `config.yaml`：

```yaml
up_list:
  - uid: "目标UID"
    name: "目标UP主"
    topics: [话题ID]            # 监测的话题ID
    priority_dynamics:         # 优先监测的动态（自动发现置顶，兜底用）
      - "动态ID"               # 可留空，系统自动从API发现置顶


monitor:
  scene1_enabled: true         # 场景一开关
  scene2_enabled: true         # 场景二开关
  scene3_enabled: true         # 场景三开关
  scene4_enabled: true         # 场景四开关

scene3:                        # 场景三：切片视频评论区监测
  target_uid: "目标UP主UID"    # 在切片评论区中匹配这位的评论/回复
  clip_up_list:                # 切片账号列表（可多个，name 留空自动获取）
    - uid: "切片员UID"
      name: ""                # 可留空，启动时自动获取昵称

scene4:                        # 场景四：其他UP动态评论区监测
  target_uid: "目标UP主UID"    # 在其他UP帖子评论区中匹配这位的评论/回复
  other_up_list:               # 其他UP列表（可多个，name 留空自动获取）
    - uid: "其他UP的UID"
      name: ""                # 可留空，启动时自动获取昵称

email:
  sender_email: "your@email.com"
  sender_password: "auth_code"
  receiver_email: "receiver@email.com"
  priority_badge_text: "优先通知"    # priority 通知徽章文案
```

> 完整配置项（轮询间隔、分级阈值、截图批次、补截间隔、风控熔断时长等）见 `config.example.yaml`。

### 3. 运行

```bash
python main.py
```

**无需配置 Cookie！** EchoWatch 使用 B站公开 API + WBI 签名，完全不依赖登录态（零 Cookie 实现原理见 CHANGELOG 与开发者指南第 5 节）。

## 邮件示例

每封邮件包含：
- 场景标签（自身作品 / 话题互动 / 切片视频 / 其他UP动态）
- **原帖内容上下文卡片**（截图优先，截不到降级为文本渲染；场景一/二/三/四通用，priority 除外）
- 评论直达链接（`#reply{rpid}`，支持楼中楼）
- 子评论回复上下文（被回复者昵称 + 原文，**含表情/图片渲染**）
- UP主评论内容（表情 + 图片渲染）
- 随机主题配色（HSL 全色相 + 4种纹理）

> 场景二互动与 Priority 子评论采用**批量合并发送**（默认每3分钟一封），避免频繁收到多封邮件。

![邮件通知示例](邮件通知示例.png)

## 系统架构

![EchoWatch 系统架构](echowatch_architecture_diagram.png)

## 分级策略

| 级别 | 时间范围 | 轮询间隔 | 说明 |
|------|---------|---------|------|
| Priority | 永久 | **1-5s** | 自动发现API置顶动态，变更时自动切换+邮件通知 |
| Level 1 | 0 ~ 24h | 300s | 热点期，高频监测 |
| Level 2 | 24 ~ 120h | 900s | 温期，降频监测 |
| 归档 | > 120h | 停止 | 不再轮询 |

> 轮询间隔以 `config.yaml` 实际配置为准（`intervals.level1_poll_seconds` / `level2_poll_seconds`）。
> 场景四例外（v2.1.1）：发现层按 UP 分级——无动态 UP 18 小时/有动态 UP 30 分钟；L1 评论轮询 30 分钟。

Priority 动态由系统自动从 B站 API 发现（检查 `module_tag.text == "置顶"`），拥有独立的 1-5s 高频轮询通道，不参与降级。每小时检测一次变更，发现更换时自动切换监测目标并发送邮件通知。`priority_dynamics` 仅作兜底（API 失败时降级使用），置顶变更时自动写回 config.yaml。

首次发现的旧内容（发布时间 > 24h）从 Level 2 起步，避免秒归档。

## 项目结构

```
echowatch/
├── main.py                     # 主入口
├── config.py                   # 配置加载
├── config.example.yaml         # 配置模板（不含敏感值）
├── database.py                 # SQLite 异步操作
├── bili_client.py              # B站 API 封装（零Cookie + WBI签名）
├── monitor_scene1.py           # 场景一：自身作品监测
├── monitor_scene2.py           # 场景二：话题互动监测
├── monitor_scene3.py           # 场景三：切片视频评论区监测（目标UP主回复）
├── monitor_scene4.py           # 场景四：其他UP动态评论区监测（目标UP主回复）
├── scheduler.py                # 任务调度器
├── email_notifier.py           # 邮件通知（富媒体渲染 + 随机主题）
├── sub_comment_context.py      # 子评论上下文工具（快照缓存/父评论回查）
├── echowatch_archive.py        # GitHub 互动归档（v2.7：GitData/队列/置顶路由/月归档）
├── screenshotter.py            # Playwright 截图（场景原帖，元素级卡片）
├── pinned_dynamic_monitor.py   # 置顶动态自动发现与变更检测
├── logger_config.py            # 日志系统（logs/目录+轮转+3天清理）
├── retry_decorator.py          # 重试装饰器
├── config_github.example.py    # GitHub 归档配置模板
├── tests/
│   ├── test_archive.py         # 归档离线测试（DRY_RUN）
│   └── test_dynamic_parsing.py # 动态正文/富内容解析测试（opus 兼容）
├── requirements.txt            # 依赖清单
├── CHANGELOG.md                # 版本更新记录
├── bili-api-guide.md           # B站 API 速查表
├── 开发者指南.md               # 开发者指南（API详解 + 实现原理）
└── .gitignore
```

## 免责声明

本项目仅供学习研究使用。使用者应遵守 B站用户协议及相关法律法规，不得用于任何商业或违规用途。项目作者不对使用者的任何行为承担法律责任。

## License

MIT

---

## 版本演进

| 版本 | 日期 | 更新内容 |
|------|------|---------|
| v2.15 | 2026-12-07 | 动态发现 Cookie 兜底 + 评论热点加速 |
| v2.14 | 2026-12-02 | 汇总邮件卡片头部两行布局优化 |
| v2.13 | 2026-12-02 | opus 动态正文与图片解析 |
| v2.12 | 2026-12-01 | 主评论整页30条 + 评论风控冷却与会话重建 |
| v2.11 | 2026-11-26 | 互动邮件显示评论发布时间（ctime） |
| v2.10 | 2026-11-20 | 归档前补截缺失的原帖截图 |
| v2.9 | 2026-11-17 | 子评论原评论快照缓存 + 自动清理 |
| v2.8 | 2026-11-11 | 归档署名改为可配置 |
| v2.7 | 2026-11-10 | 互动归档改为按月，与其他归档分组一致 |
| v2.6 | 2026-11-10 | 根 README 粉丝互动按月索引 |
| v2.5 | 2026-11-10 | GitHub 互动归档 + 置顶旁注 |
| v2.4 | 2026-09-29 | 邮件主题配色随机性优化（放宽色域+主色去重） |
| v2.3 | 2026-09-05 | 评论徽章改发送者昵称+av降级项自动富化动态ID |
| v2.2 | 2026-09-04 | priority 通知卡片徽章（文案可配置） |
| v2.1.1 | 2026-09-02 | 场景四发现分级轮询（无动态18h/有动态30min） |
| v2.1 | 2026-08-29 | 子评论扫查风暴镇压+通知防重+归档级联清理 |
| v2.0 | 2026-08-28 | 截图改推送时按需补截 |
| v1.9.4 | 2026-08-28 | 老帖截图守卫（风控降级历史帖不再截图） |
| v1.9.3 | 2026-08-27 | B站风控熔断节流（-412自动停手30分钟） |
| v1.9.2 | 2026-08-26 | 邮件大图超行限拒发修复（JPEG+换行+2x） |
| v1.9.1 | 2026-08-26 | 历史投稿误推送修复（入库分级+降级跳过+av截图视口） |
| v1.9.0 | 2026-08-26 | 场景四：其他UP动态评论区监测 + 场景三截图策略对齐 |
| v1.8.6 | 2026-08-25 | priority 通知不附原帖内容 |
| v1.8.5 | 2026-08-24 | 场景一非priority互动通知附原帖截图 |
| v1.8.4 | 2026-08-21 | 原帖截图空白/412风控页拦截（4层校验） |
| v1.8.3 | 2026-08-21 | 留档自动清理（邮件截图30天滑动删除） |
| v1.8.2 | 2026-08-20 | 子评论接口确定性错误码补充（12022 评论已删除快速失败） |
| v1.8.1 | 2026-08-20 | 跨场景去重 + 邮件UP名标签 + 发现逻辑修复 |
| v1.8.0 | 2026-08-19 | 场景三：切片视频评论区监测（目标UP主回复）+ 主评论接口 buvid 污染修复 |
| v1.7.0 | 2026-08-16 | 项目整理 |

> 详细更新内容见 [CHANGELOG.md](CHANGELOG.md)

---

## 致谢

本项目 v2.1 的修复经由 work Buddy（腾讯 hy4 preview 模型）的静态代码审查发现，特此致谢。

# config.py
"""EchoWatch 配置加载模块 —— 解析 config.yaml，提供类型化访问"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import yaml


# ============================================================
# 配置数据类
# ============================================================

@dataclass
class UpConfig:
    """单个 UP主 的监测配置"""
    uid: str                              # B站 UID
    name: str                             # 昵称（邮件抬头用）
    topics: list[int] = field(default_factory=list)        # 关注的话题 ID
    priority_dynamics: list[str] = field(default_factory=list)  # 优先监测的动态（兜底用，自动发现失败时使用）


@dataclass
class ClipUpConfig:
    """切片UP主配置（场景三）"""
    uid: str                              # 切片员 B站 UID
    name: str                             # 昵称（日志用）


@dataclass
class Scene3Config:
    """场景三：监测切片UP主投稿评论区中目标UP主的回复"""
    target_uid: str = ""                  # 目标UP主UID（在切片评论区中匹配这位的评论/回复）
    clip_up_list: list[ClipUpConfig] = field(default_factory=list)  # 切片账号列表（可多个）


@dataclass
class OtherUpConfig:
    """其他UP配置（场景四）"""
    uid: str                              # 其他UP B站 UID
    name: str                             # 昵称（日志用，启动时自动获取）


@dataclass
class Scene4Config:
    """场景四：监测其他UP主动态/投稿/专栏评论区中目标UP主的评论/回复"""
    target_uid: str = ""                  # 目标UP主UID（在其他UP帖子评论区中匹配这位的评论/回复）
    other_up_list: list[OtherUpConfig] = field(default_factory=list)  # 其他UP列表（可多个）


@dataclass
class MonitorConfig:
    """场景开关"""
    scene1_enabled: bool = True
    scene2_enabled: bool = True
    scene3_enabled: bool = True
    scene4_enabled: bool = True
    # 兜底登录 Cookie 文件（可选）：空间动态匿名接口被 -412 风控时，
    # 用该登录凭据直连拉取动态列表（实测登录 Cookie + 机房直连不受匿名风控影响）。
    # 文件格式为 JSON 数组 [{"name": "...", "value": "..."}]，留空禁用兜底。
    fallback_cookie_file: str = ""


@dataclass
class IntervalsConfig:
    """轮询间隔配置（秒）"""
    topic_poll_seconds: int = 480
    level1_poll_seconds: int = 120
    level2_poll_seconds: int = 600
    priority_poll_seconds: int = 10
    random_delay_min: int = 1
    random_delay_max: int = 3
    discover_interval: int = 600
    scene2_batch_seconds: int = 180     # 场景二批量发送间隔（3分钟）
    priority_sub_batch_seconds: int = 180  # priority子评论批量发送间隔（3分钟，像场景二合并一封）
    pinned_check_interval: int = 3600   # 置顶动态自动检测间隔（秒），1小时
    sub_sweep_interval: int = 600       # 子评论基线兜底扫查间隔（秒），10分钟
    sub_sweep_max_age: int = 1800       # 基线超过该秒数（默认30分钟）强制重新翻页，防基线误标导致的永久漏检
    # 场景四分级发现间隔（v2.1.1 流量优化，2026-09-02）：58个其他UP的 space feed
    # 是代理流量主体（每10分钟全量拉取 ≈ 0.8~1.5GB/天）。按 UP 活跃度分级——
    # 有 Level 1 帖（24h内有动态）的 UP 30 分钟一次新动态发现，
    # 长期无动态（Level1=0）的 UP 18 小时拉一次（新动态最迟延迟 18h 入库，按 pub_ts 定级不漏检）
    scene4_discover_active_seconds: int = 1800   # 场景四"近期有动态"UP的发现间隔（秒），30分钟
    scene4_discover_idle_seconds: int = 64800    # 场景四"无动态"UP的发现间隔（秒），18小时
    scene4_poll_seconds: int = 1800              # 场景四 L1 评论区轮询间隔（秒），30分钟（原5分钟）
    # 热点加速（2026-12-07）：新帖/近期有互动的帖子单独走高频轮询，
    # 普通 L1 帖只扫首页增量；帖子级有限并发，避免全量并发触发 -412
    hot_poll_seconds: int = 30                   # 热点帖轮询间隔（秒）
    hot_window_hours: float = 24.0               # 热点窗口：发布或最近互动在该时长内
    hot_max_pages: int = 3                       # 热点帖每轮翻页上限
    l1_max_pages: int = 1                        # 普通 L1 帖每轮翻页上限（新评论都在首页）
    poll_concurrency: int = 3                    # 帖子级并发数（评论请求速率控制）
    # 话题跟随窗口（场景二）：只看最新 N 条动态（帖子）；检测到互动后，
    # 从锚点动态向更早方向再取 N 条一起高频跟随（UP 回复按时间线向上推进）。
    # 注意：这里的 N 是动态条数，不是评论条数；评论翻页由 hot_max_pages/l1_max_pages 控制
    topic_follow_window: int = 10
    # 场景四热点间隔单独控制：45 个其他 UP 同时高频会放大评论接口风控，
    # 用较长间隔做慢速跟进（仍远快于原 L1 的 30 分钟）
    scene4_hot_poll_seconds: int = 120


@dataclass
class ThresholdsConfig:
    """分级时间阈值（小时）"""
    level1_hours: int = 24
    level2_hours: int = 120
    archive_hours: int = 168


@dataclass
class RetryConfig:
    """重试策略"""
    max_attempts: int = 3
    retry_wait_seconds: int = 50
    consecutive_fail_limit: int = 5


@dataclass
class BreakerConfig:
    """风控熔断配置（2026-08-27 新增：出口IP被B站-412封禁时自动停手，避免降级风暴空耗资源）"""
    ratelimit_cooldown_seconds: int = 1800   # 风控熔断冷却时长（秒），默认1800=30分钟；期间跳过空间动态轮询


@dataclass
class CommentConfig:
    """评论接口网络通道配置（2026-08-28 新增）"""
    direct: bool = False   # 默认False=评论/子评论走代理。直连实操8/28上线，8/30实测机房IP触发回复接口风控页拦截（单日近10万条-412），已回退，保持关闭勿开启


@dataclass
class EmailConfig:
    """邮件配置"""
    smtp_server: str = "smtp.qq.com"
    smtp_port: int = 587
    use_tls: bool = True
    sender_email: str = ""
    sender_password: str = ""
    receiver_email: str = ""
    priority_badge_text: str = "优先通知"   # priority 通知徽章文案


@dataclass
class NotifyConfig:
    """通知模式"""
    immediate: bool = True
    daily_digest: bool = True
    daily_digest_hour: int = 22
    prediction_idle_minutes: int = 120


@dataclass
class DatabaseConfig:
    """数据库配置"""
    path: str = "monitor.db"


@dataclass
class ScreenshotConfig:
    """截图配置（v2.0 起截图仅在推送前按需补截，入库不再截图）"""
    enabled: bool = True           # 是否启用截图模式
    max_per_batch: int = 5         # v2.0 起仅兼容保留（补截循环限额），已无入库截图
    save_dir: str = "sent_emails"  # 截图保存目录
    retry_interval: int = 600      # 补截循环间隔（秒），v2.0 起无入库标记将自然空闲
    archive_keep_days: int = 30    # 留档截图保留天数，超过自动清理（邮件HTML已内嵌base64，PNG为冗余）


@dataclass
class LoggingConfig:
    """日志配置"""
    level: str = "INFO"
    file: str = "logs/echowatch.log"   # 日志统一放 logs/ 目录，避免散落在项目根目录


# ============================================================
# 配置加载器
# ============================================================

class Config:
    """
    加载 config.yaml，提供类型化属性访问。

    用法:
        config = Config("config.yaml")
        print(config.up_list[0].name)
        print(config.intervals.level1_poll_seconds)
    """

    def __init__(self, config_path: str = "config.yaml"):
        """加载并解析 YAML 配置文件"""
        self._base_dir = Path(config_path).parent.resolve()
        raw = self._load_yaml(config_path)

        # 解析各配置段
        self.up_list = self._parse_up_list(raw.get("up_list", []))
        self.monitor = MonitorConfig(**raw.get("monitor", {}))
        self.scene3 = self._parse_scene3(raw.get("scene3", {}))
        self.scene4 = self._parse_scene4(raw.get("scene4", {}))
        self.intervals = IntervalsConfig(**raw.get("intervals", {}))
        self.thresholds = ThresholdsConfig(**raw.get("thresholds", {}))
        self.retry = RetryConfig(**raw.get("retry", {}))
        self.breaker = BreakerConfig(**raw.get("breaker", {}))
        self.comment = CommentConfig(**raw.get("comment", {}))
        self.email = EmailConfig(**raw.get("email", {}))
        self.notify = NotifyConfig(**raw.get("notify", {}))
        self.database = DatabaseConfig(**raw.get("database", {}))
        self.screenshot = ScreenshotConfig(**raw.get("screenshot", {}))
        self.logging = LoggingConfig(**raw.get("logging", {}))
        # GitHub 归档（v2.5）：保持字典原样，由 echowatch_archive.ArchiveConfig 解析
        self.github_archive = raw.get("github_archive", {}) or {}

        # 数据库路径：相对路径基于 config.yaml 所在目录解析
        db_path = Path(self.database.path)
        if not db_path.is_absolute():
            self.database.path = str(self._base_dir / db_path)

    # ----------------------------------------------------------
    # 私有方法
    # ----------------------------------------------------------

    def _load_yaml(self, path: str) -> dict:
        """读取 YAML 文件，文件不存在时给出明确错误"""
        file_path = Path(path)
        if not file_path.exists():
            raise FileNotFoundError(f"配置文件不存在: {file_path.resolve()}")
        with open(file_path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def _parse_up_list(self, raw_list: list) -> list[UpConfig]:
        """解析 UP主 列表，校验必填字段"""
        result = []
        for i, item in enumerate(raw_list):
            if not isinstance(item, dict):
                raise ValueError(f"up_list[{i}] 必须是字典类型")
            uid = item.get("uid")
            name = item.get("name")
            if not uid:
                raise ValueError(f"up_list[{i}] 缺少必填字段 'uid'")
            if not name:
                raise ValueError(f"up_list[{i}] 缺少必填字段 'name'")
            result.append(UpConfig(
                uid=str(uid),
                name=name,
                topics=[int(t) for t in item.get("topics", [])],
                priority_dynamics=[str(d) for d in item.get("priority_dynamics", [])],
            ))
        return result

    def _parse_scene3(self, raw: dict) -> Scene3Config:
        """解析场景三配置：目标UP主UID + 切片账号列表"""
        clip_list = []
        for i, item in enumerate(raw.get("clip_up_list", [])):
            if not isinstance(item, dict):
                raise ValueError(f"scene3.clip_up_list[{i}] 必须是字典类型")
            uid = item.get("uid")
            name = item.get("name")
            if not uid:
                raise ValueError(f"scene3.clip_up_list[{i}] 缺少必填字段 'uid'")
            clip_list.append(ClipUpConfig(
                uid=str(uid),
                name=name or f"UID:{uid}",
            ))
        return Scene3Config(
            target_uid=str(raw.get("target_uid", "")),
            clip_up_list=clip_list,
        )

    def _parse_scene4(self, raw: dict) -> Scene4Config:
        """解析场景四配置：目标UP主UID + 其他UP列表"""
        other_list = []
        for i, item in enumerate(raw.get("other_up_list", [])):
            if not isinstance(item, dict):
                raise ValueError(f"scene4.other_up_list[{i}] 必须是字典类型")
            uid = item.get("uid")
            name = item.get("name")
            if not uid:
                raise ValueError(f"scene4.other_up_list[{i}] 缺少必填字段 'uid'")
            other_list.append(OtherUpConfig(
                uid=str(uid),
                name=name or f"UID:{uid}",
            ))
        return Scene4Config(
            target_uid=str(raw.get("target_uid", "")),
            other_up_list=other_list,
        )


# ============================================================
# 快速测试入口
# ============================================================

if __name__ == "__main__":
    import sys

    config_path = sys.argv[1] if len(sys.argv) > 1 else "config.example.yaml"
    try:
        cfg = Config(config_path)
        print(f"[OK] 配置加载成功")
        print(f"   UP主数量: {len(cfg.up_list)}")
        for up in cfg.up_list:
            print(f"   - {up.name} (UID: {up.uid}) 话题: {up.topics} 优先动态: {up.priority_dynamics}")
        print(f"   DB路径: {cfg.database.path}")
        print(f"   场景一: {'开' if cfg.monitor.scene1_enabled else '关'}")
        print(f"   场景二: {'开' if cfg.monitor.scene2_enabled else '关'}")
        print(f"   场景三: {'开' if cfg.monitor.scene3_enabled else '关'}")
        if cfg.monitor.scene3_enabled:
            print(f"     目标UP主UID: {cfg.scene3.target_uid}")
            for clip in cfg.scene3.clip_up_list:
                print(f"     切片员: {clip.name} (UID: {clip.uid})")
        print(f"   场景四: {'开' if cfg.monitor.scene4_enabled else '关'}")
        if cfg.monitor.scene4_enabled:
            print(f"     目标UP主UID: {cfg.scene4.target_uid}")
            for other in cfg.scene4.other_up_list:
                print(f"     其他UP: {other.name} (UID: {other.uid})")
        print(f"   Level1间隔: {cfg.intervals.level1_poll_seconds}s / Level2间隔: {cfg.intervals.level2_poll_seconds}s")
    except Exception as e:
        print(f"[FAIL] 配置加载失败: {e}")
        sys.exit(1)

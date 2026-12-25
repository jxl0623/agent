"""
配置加载模块

配置来源约定（各司其职，避免分散）：
- `.env`：应用配置与密钥（LLM、OWNER_QQ、对话、日志）。不提交仓库。
- `config.yaml`：NcatBot 框架配置（QQ 账号、WebSocket、插件）。不提交仓库。
- `*.example`：脱敏模板。

应用代码只通过本模块读取配置；NcatBot 的 YAML 统一由
`load_napcat_config()` 读取，其他模块不要自行解析 config.yaml。
"""
import os
import re
from datetime import time
from pathlib import Path
from typing import Optional

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, TypeAdapter

from src.core.outbox import OutboxPolicy

# 加载 .env 文件（默认不覆盖已存在的环境变量）
load_dotenv()

# 项目根目录
ROOT_DIR = Path(__file__).parent.parent
CONFIG_YAML = ROOT_DIR / "config.yaml"


class OpenAIConfig(BaseModel):
    """OpenAI 兼容接口配置"""
    api_key: str
    base_url: Optional[str] = None
    model: str = "gpt-4"
    temperature: float = 0.8
    max_tokens: int = 1000


class ConversationConfig(BaseModel):
    """对话配置"""
    max_history_turns: int = 10


def _time_setting(name: str, default: str) -> time:
    value = os.getenv(name, default)
    if re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value) is None:
        raise ValueError(f'{name} must use HH:MM')
    return time.fromisoformat(value)


class Config:
    """应用配置（来自 .env）"""

    def __init__(self):
        self.openai = OpenAIConfig(
            api_key=os.getenv('OPENAI_API_KEY', ''),
            base_url=os.getenv('OPENAI_BASE_URL'),
            model=os.getenv('OPENAI_MODEL', 'gpt-4'),
            temperature=float(os.getenv('OPENAI_TEMPERATURE', '0.8')),
            max_tokens=int(os.getenv('OPENAI_MAX_TOKENS', '1000'))
        )
        self.conversation = ConversationConfig(
            max_history_turns=int(os.getenv('MAX_HISTORY_TURNS', '10'))
        )

        self.daily_writing_time = _time_setting('DAILY_WRITING_TIME', '23:30')
        self.daily_dream_time = _time_setting('DAILY_DREAM_TIME', '23:45')
        self.morning_start = _time_setting('MORNING_WINDOW_START', '08:00')
        self.morning_end = _time_setting('MORNING_WINDOW_END', '09:30')
        if self.morning_start < time(8):
            raise ValueError('MORNING_WINDOW_START must be at or after 08:00')
        self.reading_share_enabled = TypeAdapter(bool).validate_python(os.getenv('READING_SHARE_ENABLED', 'false'))
        cap = os.getenv('READING_SHARE_WEEKLY_CAP', '2')
        if isinstance(cap, bool) or not isinstance(cap, (str, int)):
            raise ValueError('READING_SHARE_WEEKLY_CAP must be an integer between 0 and 7')
        self.reading_share_weekly_cap = int(cap)
        self.reading_share_time = _time_setting('READING_SHARE_TIME', '20:00')
        self.outbox = OutboxPolicy(
            social_daily_cap=int(os.getenv('PROACTIVE_DAILY_CAP', '3')),
            reminder_daily_cap=int(os.getenv('REMINDER_DAILY_CAP', '20')),
            reminder_allow_quiet_hours=TypeAdapter(bool).validate_python(
                os.getenv('REMINDER_ALLOW_QUIET_HOURS', 'true')
            ),
            reminder_grace_minutes=int(os.getenv('REMINDER_GRACE_MINUTES', '30')),
            morning_start=self.morning_start, morning_end=self.morning_end,
            reading_share_weekly_cap=self.reading_share_weekly_cap,
        )

        self.reading_enabled = TypeAdapter(bool).validate_python(os.getenv('READING_ENABLED', 'true'))
        self.memory_consolidation_enabled = TypeAdapter(bool).validate_python(
            os.getenv('MEMORY_CONSOLIDATION_ENABLED', 'false')
        )
        self.memory_consolidation_time = _time_setting('MEMORY_CONSOLIDATION_TIME', '23:50')
        self.memory_embedding_enabled = TypeAdapter(bool).validate_python(
            os.getenv('MEMORY_EMBEDDING_ENABLED', 'false')
        )
        self.memory_embedding_time = _time_setting('MEMORY_EMBEDDING_TIME', '23:55')
        self.memory_retrieval_enabled = TypeAdapter(bool).validate_python(
            os.getenv('MEMORY_RETRIEVAL_ENABLED', 'false')
        )
        self.memory_retrieval_mode = os.getenv('MEMORY_RETRIEVAL_MODE', 'hybrid').strip()
        if self.memory_retrieval_mode not in ('fts', 'vector', 'hybrid'):
            raise ValueError('MEMORY_RETRIEVAL_MODE must be fts, vector or hybrid')

        default_media_root = ROOT_DIR / 'napcat_manual' / 'napcat' / 'cache'
        configured_roots = tuple(
            Path(item).expanduser()
            for item in os.getenv('MEDIA_ALLOWED_ROOTS', '').split(os.pathsep)
            if item.strip()
        )
        self.media_allowed_roots = configured_roots or (default_media_root,)
        self.embedding_model_path = Path(os.getenv(
            "EMBEDDING_MODEL_PATH",
            str(ROOT_DIR / "data" / "models" / "bge-small-zh-v1.5"),
        ))
        self.media_daily_limit = int(os.getenv('MEDIA_DAILY_LIMIT', '20'))
        if self.media_daily_limit < 0:
            raise ValueError('MEDIA_DAILY_LIMIT must not be negative')

        # 唯一 owner：非 owner 私聊不触发 LLM
        self.owner_qq = os.getenv('OWNER_QQ', '').strip()

        prompt = os.getenv('SYSTEM_PROMPT', '').strip()
        explicit_file = os.getenv('SYSTEM_PROMPT_FILE', '').strip()
        if not prompt:
            prompt_file = Path(explicit_file) if explicit_file else ROOT_DIR / 'src' / 'prompts' / 'chat.md'
            if explicit_file:
                if not prompt_file.is_file():
                    raise ValueError('SYSTEM_PROMPT_FILE must be an existing nonempty file')
                prompt = prompt_file.read_text(encoding='utf-8').strip()
                if not prompt:
                    raise ValueError('SYSTEM_PROMPT_FILE must be an existing nonempty file')
            elif prompt_file.is_file():
                prompt = prompt_file.read_text(encoding='utf-8').strip()
        self.system_prompt = prompt or "你是一个友好、幽默的 AI 助手，喜欢用轻松的语气和用户聊天。"

        # 日志级别
        self.log_level = os.getenv('LOG_LEVEL', 'INFO').upper()

    def validate(self) -> bool:
        """验证必填配置；只报告变量名，不打印值。"""
        missing = []
        if not self.openai.api_key:
            missing.append('OPENAI_API_KEY')
        if not self.owner_qq:
            missing.append('OWNER_QQ')
        if missing:
            raise ValueError(
                "缺少必填配置: " + ", ".join(missing) + "（请在 .env 中填写）"
            )
        return True

    def is_owner(self, qq: str | int) -> bool:
        """判断是否为唯一 owner。"""
        return bool(self.owner_qq) and str(qq).strip() == self.owner_qq


def load_napcat_config() -> dict:
    """读取 config.yaml 中 napcat 适配器的 config 段。

    config.yaml 只属于 NcatBot；应用代码通过本函数访问，避免到处解析 YAML。
    """
    if not CONFIG_YAML.exists():
        return {}
    with CONFIG_YAML.open(encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    for adapter in cfg.get("adapters", []):
        if adapter.get("type") == "napcat":
            return adapter.get("config", {}) or {}
    return {}


# 全局配置实例（导入时 fail fast）
config = Config()
config.validate()

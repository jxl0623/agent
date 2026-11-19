"""
配置加载模块
"""
import os
from pathlib import Path
from typing import Optional
import yaml
from dotenv import load_dotenv
from pydantic import BaseModel

# 加载 .env 文件
load_dotenv()

# 项目根目录
ROOT_DIR = Path(__file__).parent.parent


class BotConfig(BaseModel):
    """机器人配置"""
    qq_id: int
    name: str


class OneBotConfig(BaseModel):
    """OneBot 配置"""
    ws_url: str
    http_url: str = "http://127.0.0.1:3000"
    reconnect_interval: int = 5


class OpenAIConfig(BaseModel):
    """OpenAI 配置"""
    api_key: str
    base_url: Optional[str] = None
    model: str = "gpt-4"
    temperature: float = 0.8
    max_tokens: int = 1000


class ConversationConfig(BaseModel):
    """对话配置"""
    max_history_turns: int = 10
    reply_delay: float = 1.5


class Config:
    """全局配置"""
    
    def __init__(self):
        # NcatBot 版本：不依赖旧的 config.yaml，直接从环境变量读取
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
        
        # 加载 System Prompt（简化版默认人设）
        self.system_prompt = os.getenv('SYSTEM_PROMPT', 
            "你是一个友好、幽默的 AI 助手，喜欢用轻松的语气和用户聊天。")
        
        # 日志级别
        self.log_level = os.getenv('LOG_LEVEL', 'INFO')
    
    def validate(self) -> bool:
        """验证配置是否完整"""
        if not self.openai.api_key:
            raise ValueError("OpenAI API Key 未配置，请在 .env 文件中设置 OPENAI_API_KEY")
        return True


# 全局配置实例
config = Config()
config.validate()

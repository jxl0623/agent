"""pytest 全局准备：在导入 src 之前提供最小环境变量，避免测试依赖真实 .env。"""
import os

os.environ.setdefault("OPENAI_API_KEY", "test-key")
os.environ.setdefault("OWNER_QQ", "10001")
os.environ.setdefault("MAX_HISTORY_TURNS", "4")

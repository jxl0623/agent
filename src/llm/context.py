"""
对话上下文管理模块
"""
from typing import List, Dict
from collections import defaultdict
from src.config import config
from src.utils.logger import logger


class ConversationManager:
    """对话上下文管理器"""
    
    def __init__(self):
        # 存储每个用户的对话历史 {user_id: [messages]}
        self.conversations: Dict[str, List[Dict[str, str]]] = defaultdict(list)
        self.max_turns = config.conversation.max_history_turns
        logger.info(f"对话管理器初始化完成，最大保留轮数: {self.max_turns}")
    
    def add_message(self, user_id: str, role: str, content: str):
        """
        添加一条消息到历史
        
        Args:
            user_id: 用户 ID
            role: 角色 (user/assistant)
            content: 消息内容
        """
        self.conversations[user_id].append({
            "role": role,
            "content": content
        })
        
        # 保持历史长度限制（只保留最近 N 轮对话）
        if len(self.conversations[user_id]) > self.max_turns * 2:
            # 每轮对话包含 user + assistant 两条消息
            self.conversations[user_id] = self.conversations[user_id][-(self.max_turns * 2):]
        
        logger.debug(f"用户 {user_id} 添加消息，当前历史长度: {len(self.conversations[user_id])}")
    
    def get_history(self, user_id: str) -> List[Dict[str, str]]:
        """
        获取用户的对话历史
        
        Args:
            user_id: 用户 ID
        
        Returns:
            对话历史列表
        """
        return self.conversations[user_id]
    
    def clear_history(self, user_id: str):
        """清空用户的对话历史"""
        if user_id in self.conversations:
            del self.conversations[user_id]
            logger.info(f"已清空用户 {user_id} 的对话历史")
    
    def get_all_users(self) -> List[str]:
        """获取所有有对话记录的用户"""
        return list(self.conversations.keys())


# 全局实例
conversation_manager = ConversationManager()

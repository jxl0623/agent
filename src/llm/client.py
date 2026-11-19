"""
大模型 API 调用模块
"""
from typing import List, Dict
from openai import AsyncOpenAI
from src.config import config
from src.utils.logger import logger


class LLMClient:
    """大模型客户端"""
    
    def __init__(self):
        # 根据是否有自定义 base_url 来初始化客户端
        if config.openai.base_url:
            self.client = AsyncOpenAI(
                api_key=config.openai.api_key,
                base_url=config.openai.base_url
            )
        else:
            self.client = AsyncOpenAI(api_key=config.openai.api_key)
        
        self.model = config.openai.model
        self.temperature = config.openai.temperature
        self.max_tokens = config.openai.max_tokens
        logger.info(f"✓ LLM 客户端初始化完成，使用模型: {self.model}")
    
    async def chat(self, messages: List[Dict[str, str]]) -> str:
        """
        发送聊天请求
        
        Args:
            messages: 消息列表，格式 [{"role": "user", "content": "..."}]
        
        Returns:
            AI 回复内容
        """
        try:
            logger.debug(f"发送请求到 LLM，消息数: {len(messages)}")
            
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=self.temperature,
                max_tokens=self.max_tokens
            )
            
            reply = response.choices[0].message.content
            logger.debug(f"LLM 回复: {reply[:100]}...")
            
            return reply
            
        except Exception as e:
            logger.error(f"LLM API 调用失败: {e}")
            return "抱歉，我现在有点累，稍后再聊吧~"
    
    async def chat_with_context(
        self, 
        user_message: str, 
        history: List[Dict[str, str]] = None
    ) -> str:
        """
        带上下文的对话
        
        Args:
            user_message: 用户消息
            history: 对话历史
        
        Returns:
            AI 回复
        """
        messages = [{"role": "system", "content": config.system_prompt}]
        
        # 添加历史对话
        if history:
            messages.extend(history)
        
        # 添加当前消息
        messages.append({"role": "user", "content": user_message})
        
        return await self.chat(messages)


# 全局实例
llm_client = LLMClient()

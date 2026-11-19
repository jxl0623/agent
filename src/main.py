"""
主程序入口
"""
import asyncio
import signal
from src.qq.listener import QQListener
from src.qq.sender import qq_sender
from src.llm.client import llm_client
from src.llm.context import conversation_manager
from src.utils.logger import logger


class CyberAgent:
    """赛博助手主类"""
    
    def __init__(self):
        self.listener = QQListener(on_message=self.handle_message)
        self.running = False
        logger.info("=" * 50)
        logger.info("赛博助手启动中...")
        logger.info("=" * 50)
    
    async def handle_message(self, event: dict):
        """
        处理收到的 QQ 消息
        
        Args:
            event: OneBot 消息事件
        """
        try:
            # 提取消息信息
            user_id = str(event['user_id'])
            message = event['raw_message'].strip()
            message_type = event['message_type']
            
            # 忽略空消息
            if not message:
                return
            
            # 忽略自己发的消息
            if event.get('self_id') == event.get('user_id'):
                return
            
            logger.info(f"[{message_type}] 用户 {user_id}: {message}")
            
            # 特殊命令处理
            if message == '/clear':
                conversation_manager.clear_history(user_id)
                await qq_sender.reply(event, "好的，我已经忘记之前的对话了~")
                return
            
            if message in ['/help', '/帮助']:
                help_text = (
                    "🤖 可用命令:\n"
                    "/clear - 清空对话历史\n"
                    "/help - 显示帮助信息"
                )
                await qq_sender.reply(event, help_text)
                return
            
            # 获取对话历史
            history = conversation_manager.get_history(user_id)
            
            # 调用 LLM 生成回复
            reply = await llm_client.chat_with_context(message, history)
            
            # 保存对话历史
            conversation_manager.add_message(user_id, "user", message)
            conversation_manager.add_message(user_id, "assistant", reply)
            
            # 发送回复
            await qq_sender.reply(event, reply)
        
        except Exception as e:
            logger.error(f"处理消息时出错: {e}", exc_info=True)
            try:
                await qq_sender.reply(event, "抱歉，我好像出了点小问题...稍后再试试吧")
            except:
                pass
    
    async def start(self):
        """启动 Agent"""
        self.running = True
        logger.info("✓ Agent 启动成功，开始监听 QQ 消息...")
        logger.info("按 Ctrl+C 可以停止程序")
        
        try:
            await self.listener.listen()
        except Exception as e:
            logger.error(f"运行出错: {e}", exc_info=True)
    
    async def stop(self):
        """停止 Agent"""
        logger.info("正在停止 Agent...")
        self.running = False
        await self.listener.stop()
        logger.info("✓ Agent 已停止")


# 主函数
async def main():
    agent = CyberAgent()
    
    # 注册信号处理（Ctrl+C 优雅退出）
    loop = asyncio.get_event_loop()
    
    def signal_handler():
        logger.info("收到停止信号...")
        asyncio.create_task(agent.stop())
        loop.stop()
    
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, signal_handler)
    
    # 启动 Agent
    await agent.start()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("程序已停止")

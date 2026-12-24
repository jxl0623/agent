from datetime import datetime, timezone

from src.core.metrics import SHANGHAI, utc_text
from src.core.scheduler import DailyWindow
from src.jobs.morning import MORNING_WINDOW


NEWS_COMMANDS = frozenset({'/news', '/simulate morning', '/simulate morning --dry-run'})


class NewsCommands:
    def __init__(self, scheduler, morning_job, *, window: DailyWindow = MORNING_WINDOW, clock=None):
        self.scheduler = scheduler
        self.morning_job = morning_job
        self.window = window
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)

    async def execute(self, command: str) -> str | None:
        if command not in NEWS_COMMANDS:
            raise ValueError('unsupported news command')
        current = self.clock()
        utc_text(current)
        day = current.astimezone(SHANGHAI).date()
        dry_run = command.endswith(' --dry-run')
        if dry_run:
            await self.morning_job(dry_run=True)
            return None
        if not self.window.contains(current, day):
            return f'早报发送窗口为 {self.window.start:%H:%M}–{self.window.end:%H:%M}（Asia/Shanghai），当前不发送。'
        executed = await self.scheduler.run_job('morning_news', self.morning_job, day, window=self.window)
        if executed:
            return None
        return '今日早报已处理或正在执行，不重复生成；待发送内容由 outbox 按窗口重试。'

import asyncio
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from openai import AsyncOpenAI

from src.config import config
from src.core.outbox import OutboxService
from src.jobs.morning import MorningNewsJob
from src.providers.llm import JsonLLMProvider
from src.storage.db import connect, migrate


async def evaluate() -> dict:
    async def reject_send(user_id, text):
        raise RuntimeError('dry-run must never send')

    with TemporaryDirectory(prefix='morning_eval_') as directory:
        path = Path(directory) / 'evaluation.db'
        with closing(connect(path)) as con:
            migrate(con)
            before = list(con.iterdump())
        async with AsyncOpenAI(api_key=config.openai.api_key, base_url=config.openai.base_url,
                               max_retries=0, timeout=30) as client:
            job = MorningNewsJob(path, config.owner_qq, JsonLLMProvider(client, config.openai.model),
                                 OutboxService(path, reject_send))
            preview = await job(dry_run=True)
        with closing(connect(path)) as con:
            unchanged = list(con.iterdump()) == before
        links = [line for line in preview.splitlines() if line.startswith(('https://', 'http://'))]
        return {'observed_at': datetime.now(timezone.utc).isoformat(), 'dry_run': True,
                'database_unchanged': unchanged, 'items': len(links), 'links': links,
                'preview': preview, 'passed': unchanged and len(links) == 3,
                'qq_delivery_verified': False, 'consecutive_live_days_verified': False}


def main() -> int:
    report = asyncio.run(evaluate())
    directory = Path(__file__).resolve().parents[1] / 'data' / 'eval' / 'results'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_morning_preview.json')
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key not in {'preview', 'links'}}))
    print(path)
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

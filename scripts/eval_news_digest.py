import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path

from openai import AsyncOpenAI, DefaultAsyncHttpxClient, OpenAIError

from src.config import config
from src.core.news import rank_and_summarize
from src.providers.llm import JsonLLMProvider, StructuredOutputError
from src.providers.news import fetch_all


async def evaluate() -> dict:
    config.validate()
    fetched = await fetch_all()
    if len(fetched.items) < 3:
        raise RuntimeError('at least three live candidates are required')
    requests = []

    async def record_request(request):
        requests.append(None)

    runs = []
    async with AsyncOpenAI(
        api_key=config.openai.api_key, base_url=config.openai.base_url,
        max_retries=0, timeout=30,
        http_client=DefaultAsyncHttpxClient(event_hooks={'request': [record_request]}),
    ) as client:
        provider = JsonLLMProvider(client, config.openai.model)
        for index in range(10):
            before = len(requests)
            try:
                result = await rank_and_summarize(fetched.items, provider)
            except (OpenAIError, StructuredOutputError) as exc:
                run = {'run': index + 1, 'ok': False, 'error_type': type(exc).__name__}
                if isinstance(exc, OpenAIError) and hasattr(exc, 'status_code'):
                    run['status_code'] = exc.status_code
            else:
                run = {'run': index + 1, 'ok': True, 'items': result.model_dump()['items']}
            run['attempts'] = len(requests) - before
            run['first_ok'] = run['ok'] and run['attempts'] == 1
            runs.append(run)
            print(json.dumps({key: value for key, value in run.items() if key != 'items'}), flush=True)
    first_ok = sum(run['first_ok'] for run in runs)
    final_ok = sum(run['ok'] for run in runs)
    return {
        'evaluated_at': datetime.now(timezone.utc).isoformat(),
        'model': config.openai.model,
        'source_stats': fetched.stats,
        'source_errors': {key: value.partition(':')[0] for key, value in fetched.errors.items()},
        'candidates': len(fetched.items), 'candidate_items': fetched.items,
        'first_ok': first_ok, 'final_ok': final_ok,
        'passed': first_ok >= 9,
        'runs': runs,
    }


def main() -> int:
    report = asyncio.run(evaluate())
    directory = Path(__file__).resolve().parents[1] / 'data' / 'eval' / 'results'
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_news_digest.json')
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({
        'first_ok': report['first_ok'], 'final_ok': report['final_ok'],
        'passed': report['passed'], 'report': str(output),
    }))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

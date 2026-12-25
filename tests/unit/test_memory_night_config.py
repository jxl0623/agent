import ast
import asyncio
from datetime import datetime, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from test_bot_handlers import bot_module

from src.config import Config
from src.core.metrics import SHANGHAI
from src.core.scheduler import SchedulerService


NAMES = ('MEMORY_CONSOLIDATION_ENABLED', 'MEMORY_CONSOLIDATION_TIME',
         'MEMORY_EMBEDDING_ENABLED', 'MEMORY_EMBEDDING_TIME')
NOW = datetime(2026, 12, 24, 23, 20, tzinfo=SHANGHAI)


@pytest.fixture(autouse=True)
def clear_memory_env(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)


def test_night_config_defaults_and_custom_values(monkeypatch):
    config = Config()
    assert not config.memory_consolidation_enabled and config.memory_consolidation_time == time(23, 50)
    assert not config.memory_embedding_enabled and config.memory_embedding_time == time(23, 55)
    for name, value in zip(NAMES, ('true', '23:10', 'true', '23:15')):
        monkeypatch.setenv(name, value)
    config = Config()
    assert config.memory_consolidation_enabled and config.memory_consolidation_time == time(23, 10)
    assert config.memory_embedding_enabled and config.memory_embedding_time == time(23, 15)


@pytest.mark.parametrize('name', NAMES[::2])
@pytest.mark.parametrize('value', ['invalid', '', '2'])
def test_invalid_night_boolean_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        Config()


@pytest.mark.parametrize('name', NAMES[1::2])
@pytest.mark.parametrize('value', ['9:05', '23:5', '24:00', '23:60', '23:50:00', ' 23:50', '23:50\n'])
def test_invalid_night_time_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        Config()


@pytest.mark.parametrize('consolidation,embedding', [(False, False), (True, False), (False, True), (True, True)])
def test_startup_night_crons_status_and_compensation_boundary(bot_module, monkeypatch, consolidation, embedding):
    async def run():
        scheduler = SchedulerService(bot_module.scheduler_service.db_path, clock=lambda: NOW)
        monkeypatch.setattr(bot_module, 'scheduler_service', scheduler)
        monkeypatch.setattr(scheduler, 'start', Mock())
        for name in ('morning_job', 'bedtime_job', 'reading_job', 'reading_share_job', 'backup_job',
                     'self_sync_job', 'self_profile_service'):
            monkeypatch.setattr(bot_module, name, None)
        writing, dream, consolidate, embed = [AsyncMock() for _ in range(4)]
        for name, task in (('daily_writing_job', writing), ('dream_job', dream),
                           ('memory_consolidation_job', consolidate), ('memory_embedding_job', embed)):
            monkeypatch.setattr(bot_module, name, task)
        compensator = Mock(return_value=SimpleNamespace(run=AsyncMock()))
        monkeypatch.setattr(bot_module, 'StartupCompensator', compensator)
        monkeypatch.setattr(bot_module.config, 'memory_consolidation_enabled', consolidation)
        monkeypatch.setattr(bot_module.config, 'memory_embedding_enabled', embedding)
        monkeypatch.setattr(bot_module.config, 'memory_consolidation_time', time(23, 10))
        monkeypatch.setattr(bot_module.config, 'memory_embedding_time', time(23, 15))
        await bot_module.on_startup()
        compensator.assert_called_once_with(scheduler, [('daily_writing', writing), ('daily_dream', dream)])
        compensator.return_value.run.assert_awaited_once()
        consolidate.assert_not_awaited()
        embed.assert_not_awaited()
        jobs = {job.id: job for job in scheduler.scheduler.get_jobs()}
        expected = {'daily_writing', 'daily_dream'}
        for enabled, name in ((consolidation, 'memory_consolidation'), (embedding, 'memory_embedding')):
            if enabled:
                expected.add(name)
        assert set(jobs) == expected
        scheduler.scheduler.start(paused=True)
        try:
            for enabled, name, minute, label in (
                (consolidation, 'memory_consolidation', 10, '下次记忆整理：'),
                (embedding, 'memory_embedding', 15, '下次记忆向量回填：'),
            ):
                if enabled:
                    cron = jobs[name].trigger
                    fields = {field.name: str(field) for field in cron.fields}
                    assert (fields['hour'], fields['minute']) == ('23', str(minute))
                    assert str(cron.timezone) == 'Asia/Shanghai'
                    jobs[name].modify(next_run_time=NOW.replace(minute=minute))
                    assert label + f'2026-12-24 23:{minute:02d}:00（Asia/Shanghai）' in bot_module.scheduled_status()
                    await jobs[name].func()
                else:
                    assert label not in bot_module.scheduled_status()
            assert consolidate.await_count == int(consolidation) and embed.await_count == int(embedding)
            assert scheduler.scheduler.get_job('outbox_flush') is None
            scheduler.scheduler.remove_job('daily_writing')
            scheduler.scheduler.remove_job('daily_dream')
            status = bot_module.scheduled_status()
            assert status.startswith('业务调度：' + ('已启用' if consolidation or embedding else '未启用'))
        finally:
            scheduler.scheduler.shutdown(wait=False)
    asyncio.run(run())


@pytest.mark.parametrize('enabled', [False, True])
def test_main_embedding_construction_is_conditional_and_provider_stays_lazy(tmp_path, monkeypatch, enabled):
    import src.core.embedding_service as service_module
    import src.providers.embeddings as provider_module
    tree = ast.parse((Path(__file__).resolve().parents[2] / 'bot_main.py').read_text(encoding='utf-8'))
    main = next(node for node in tree.body if isinstance(node, ast.If)
                and ast.unparse(node.test) == "__name__ == '__main__'")
    assignment = next(node for node in main.body if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == 'memory_consolidation_job' for target in node.targets))
    guard = next(node for node in main.body if isinstance(node, ast.If)
                 and ast.unparse(node.test) == 'config.memory_embedding_enabled')
    provider_factory = Mock(wraps=provider_module.LocalBGEEmbeddingProvider)
    monkeypatch.setattr(provider_module.LocalBGEEmbeddingProvider, '_load_model', Mock(side_effect=AssertionError('model load')))
    monkeypatch.setattr(provider_module, 'LocalBGEEmbeddingProvider', provider_factory)
    service_factory = Mock(return_value=object())
    monkeypatch.setattr(service_module, 'EmbeddingService', service_factory)
    consolidate_factory, job_factory = Mock(), Mock()
    db_path, model_path, llm = tmp_path / 'unused.db', tmp_path / 'missing-model', object()
    namespace = dict(DEFAULT_DB=db_path, json_llm=llm,
                     config=SimpleNamespace(owner_qq='owner', memory_consolidation_time=time(23, 10),
                                            memory_embedding_enabled=enabled, embedding_model_path=model_path),
                     MemoryConsolidationJob=consolidate_factory, MemoryEmbeddingJob=job_factory,
                     memory_embedding_job=None)
    exec(compile(ast.Module(body=[assignment, guard], type_ignores=[]), '<night-main>', 'exec'), namespace)
    consolidate_factory.assert_called_once_with(db_path, 'owner', llm, consolidation_time=time(23, 10))
    if enabled:
        provider_factory.assert_called_once_with(model_path)
        provider = service_factory.call_args.args[1]
        assert provider._model is None and provider._tokenizer is None
        provider._load_model.assert_not_called()
        service_factory.assert_called_once_with(db_path, provider)
        job_factory.assert_called_once_with(db_path, 'owner', service_factory.return_value)
    else:
        provider_factory.assert_not_called()
        service_factory.assert_not_called()
        job_factory.assert_not_called()
        assert namespace['memory_embedding_job'] is None
    assert list(tmp_path.iterdir()) == []

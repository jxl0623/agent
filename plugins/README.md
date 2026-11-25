# NcatBot 插件目录（当前未使用）

本项目暂时不使用 NcatBot 插件系统：业务模块按计划放在 `src/`（`channels/`、`core/`、`providers/`、`jobs/`）。
因此 `config.yaml` 中 `load_plugin` / `hot_reload` 已关闭。NcatBot 启动时仍会扫描本目录，空目录不影响运行。

如果以后要加 NcatBot 插件：在这里创建 `<plugin_name>/manifest.toml` 和 `plugin.py`，并重新开启 `load_plugin`。

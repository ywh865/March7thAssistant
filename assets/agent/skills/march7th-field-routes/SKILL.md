---
name: march7th-field-routes
description: 使用三月七小助手 Fork 的内置主线观影与跑图寻宝功能。用于《崩坏：星穹铁道》主线跟踪、原速播剧情、接续检查点、跑图找宝箱和验收开箱，也用于扩展小助手本体的识别与走位能力。
---

# 三月七主线观影与跑图寻宝

这两个任务可从小助手工具箱启动。命令行入口为 `story-route` 和 `chest-route`。源代码版使用 `python main.py`，有打包入口时使用 `m7a.exe`。

1. 使用 `--list --json` 核对目标入口，再用 `--status` 或运行回执确认同一窗口只有一个输入任务。当前功能使用 Windows 本地客户端的简体中文、16:9 界面。读取 `data_dir`，同一轮的查询和运行使用同一数据目录。
2. 用 `<任务ID> --after-finish None --detach --json` 运行。主线以当前加载路线的目标为准，剧情由游戏原速自动播放。寻宝从当前可探索区域出发，确认一只受支持的战利品。使用系统正常的启动授权。
3. 用 `--follow <运行编号> --json` 核对状态和 `field_route`。主线查看游戏显示的新目标，宝箱查看同地图计数或关内专属奖励。交互已经发出时先核实回执和当前画面。
4. 遇到超时，结合日志和游戏画面判断卡在识别、走位、加载还是交互。优先修改 Fork 内的 `tasks/field_route_game.py`、`tasks/field_route_vision.py`、`tasks/field_routes.py`、`tasks/field_chests.py` 或 `assets/field_routes/story.json`，运行测试后从已确认的现场接续。使用 `--control <运行编号> pause` 或 `stop` 控制任务。

Fork 仓库的 `docs/field-routes.md` 说明路线文件、内置任务覆盖范围和测试方法。自定义路线放在 `--status` 所示数据目录下的 `field_routes`。主线首次校准以「为何一切尚未消失？」为起点，其他章节以实际加载的路线为准。

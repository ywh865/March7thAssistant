# 主线观影和跑图寻宝

打开使用简体中文的 Windows 本地游戏客户端，进入路线的起点，再从小助手工具箱启动「主线观影」或「跑图寻宝」。也可以从源码目录启动对应任务。

```powershell
uv run python main.py story-route --after-finish None
uv run python main.py chest-route --after-finish None
```

主线默认加载 `assets/field_routes/story.json`，目前从电视塔天台归寂身旁开始，以看到「逃离电视塔天台」作为本段结束。对话箭头或常规对话选项稳定出现后，程序等待数秒再点击。过场由游戏自行播放，战斗中识别到自动战斗关闭的标记时会尝试开启。首次验证长语音、分支选项和剧情战斗仍需在游戏里进行。

宝箱和自定义主线路线分别保存在小助手数据目录的 `field_routes/chest.json` 和 `field_routes/story.json`。用 `python main.py --status` 可查看 `data_dir`。路线依赖当前版本、地图楼层、起点和朝向。箱子打开要有专属的奖励画面、对应地图计数变化或明确的已开地标作为验收。

每个步骤的 `when` 是必须同时出现的地标，下一步的 `when` 或最后的 `verify` 是前一步的完成证据。两帧均命中后才确认起点或结果。地标支持文字和 `templates` 子目录里的 PNG。`crop` 使用归一化的 `[左, 上, 宽, 高]`，文字默认要求相等，可指定 `include: true`。应使用互斥的检查点组合，例如门牌加门框特征，避免多个检查点同时命中。

动作包括 `move`（W/A/S/D，0.15–2 秒）、`navigate`（M/V）、`interact`（沿用游戏交互键）、`click`（`landmark` 为当前 `when` 中图片地标从 1 开始的编号）和 `watch`（主线专用，开启剧情处理并等下一个地标）。只有可安全重复的走位和导航可以开启 `retries`，最多重试两次。失败时可从任一能唯一识别的检查点再次启动。

两个任务仅在前台游戏窗口发送输入。游戏失去焦点后会等待画面恢复，超过该步的 `timeout` 后结束当前任务。主线观影期间将工具箱里独立的「自动对话」关闭，避免两个工具同时控制剧情。录制路线、校对起点和实机验收是添加新地图的必要步骤。

离线验证路线状态切换、重试、开箱验收和安全停止的命令如下。

```powershell
python -m unittest discover -s tests/test_tasks -p test_field_routes.py
```

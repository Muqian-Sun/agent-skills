# 将单曲画风带入成片

| 环节 | 交给下一步的输入 | 进下一步前实际看什么 |
| --- | --- | --- |
| 选段与美术 | 确认的录音及区间、单曲视觉主意、构图草图和规格 | 哪个声音引发了视觉联想，所选构图怎样让观众看清主体或关键动作 |
| 场景与定稿帧 | 可编辑场景、该曲素材和时间配置、最终镜头全景及同帧原尺寸局部 | 全景查主角、周围内容和留白；局部查结构交接和表面工艺。保留对应的相机、灯光与色彩变换 |
| 带声试片 | 同版场景与音源生成的低成本全长视频 | 按正常速度看，记录问题时间及对应的资产或动作。转面后的材质、明暗和遮挡是否仍合意 |
| 正式渲染与交付 | 对应定稿的打包工程、分段范围与回执、最终媒体 | 同一时刻与定稿帧比对；实际解码，复查音轨与帧范围，确认工程能打开且素材齐全 |

场景内容和美术参数按歌曲保存。通用渲染与验收只消费工程、音轨、时间线和输出规格。换歌曲时可以更换整套造型、材质和动作逻辑。修正画风要回到对应的场景、贴图、灯光或合成配置，生成新定稿帧；受影响的试片和正式片段随版本更新。

## 已有 Paper Vinyl 工程的执行入口

下面使用已带有 `scripts/render.py` 和 `assets/stylus_stage.py` 的 Paper Vinyl 实现。从项目内找到实际的 skill 根目录作为 `PAPER_VINYL_DIR`，或使用项目固定版本的上游实现。该适配器的 `--world` 接受单曲 Python 模块，`build(stage)` 创建场景，可返回逐帧更新函数。单曲可选的 `build_case(stage)`、`build_arm(stage)` 可改造机座和唱臂。独立 Blender 工程可以直接从其打包场景导出代表帧和试片，再接下方验收。[Paper Vinyl](https://github.com/Rain-dust/paper-vinyl)

在指定的计算环境中设置本曲的路径。`WORLD_FILE` 是场景模块，`SCENE_CONFIG` 是该曲配置，`ALIGNED_AUDIO` 是已按本片区间裁好的音轨，`BLENDER_BIN` 是实际可执行文件，`REVIEW_ROOT` 是本版本的输出目录。每次渲染使用新的或空的目标子目录。

```sh
python3 "$PAPER_VINYL_DIR/scripts/render.py" --world "$WORLD_FILE" \
  --config "$SCENE_CONFIG" --blender "$BLENDER_BIN" --mode proof --out "$REVIEW_ROOT/stills"
python3 "$PAPER_VINYL_DIR/scripts/render.py" --world "$WORLD_FILE" \
  --config "$SCENE_CONFIG" --blender "$BLENDER_BIN" --mode preview \
  --soundtrack "$ALIGNED_AUDIO" --out "$REVIEW_ROOT/preview"
```

第一条产出工程和证明帧，取代表帧做美术判断。第二条产出 `preview/paper-vinyl.mp4`。从同版场景、素材、时间配置和随机种子重建时，同时间点的陈设与姿态应一致。若工程含已烘焙的模拟或重建会改变场景，固定并复用该份工程。正式全量渲染沿用本次计算环境与备份方式；使用临时 Colab 实例时按[分段和恢复流程](colab-rendering.md)执行。

## 用现有工具复验

`SKILL_DIR` 指向本技能。将 `FILM`、`WIDTH`、`HEIGHT`、`FPS`、`SECONDS_EXPECTED` 设为本次要验收的文件及预期规格。低分辨率全长试片用自己的画幅和帧率，时长用约定的完整节选。

```sh
python3 "$SKILL_DIR/scripts/validate_delivery.py" "$FILM" \
  --width "$WIDTH" --height "$HEIGHT" --fps "$FPS" --seconds "$SECONDS_EXPECTED"
python3 "$SKILL_DIR/scripts/check_audio_sync.py" --source "$ALIGNED_AUDIO" --film "$FILM" \
  --fps "$FPS" --anchors "$EARLY_CUE" "$LATE_CUE" --limit-ms "$SYNC_LIMIT_MS"
```

例中用已裁好的音轨，所以锚点是该音轨内的秒数；根据实测乐句选择分散的锚点，可继续追加。用原始整首录音时改用其时间坐标，并传入 `--media-in`。同步容差由本次帧率和编码延迟确定。两项检查验证媒体和声音，画风是否保留下来仍要看同帧画面。

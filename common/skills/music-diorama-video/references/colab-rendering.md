# Colab CLI 制作与恢复

先查当前 `colab --help` 及相关子命令帮助。已安装时可读 `colab skill`，但其文字也可能落后于实际 CLI；本机 0.8.0 的默认 auth 是 oauth2，旧技能文字曾写 adc。保留用户现有认证，不打印令牌、cookie 或会话配置内容。

## 远程操作

- 为本任务使用独立 session 名与 `--config <临时状态路径>`；只管理自己的实例。
- 用户指定 L4 时按授权尝试 L4。分配失败先看服务器真实 assignments，不靠旧本地状态断言实例还在。没有用户授权时不切到更贵机型；重复 503/连接失败后停止无效重试并保存进度。
- `colab exec -s NAME -f script.py` 是通常入口。若出现执行前就 Connection was lost，可用非交互 `colab ssh -s NAME -- python3 /content/job.py </dev/null`，先 upload 自包含脚本。
- 同一实例一次只开一个 SSH 连接；并发连接曾实际触发 429。交互 shell、持续占用的 SSH 轮询和第二个渲染连接不要并开。
- 长任务在 VM 上用 `Popen(..., stdin=DEVNULL, stdout=log, stderr=STDOUT, start_new_session=True)` 启动，保存 PID 和状态。CLI 连接退出不应终止渲染；检查实际日志、进程与输出文件，而不是只看 launch 返回 0。
- 大文件经 SSH stdout 回传时使用非 TTY 并重定向到文件，确保通道是字节精确。完成后校验长度与 SHA256；普通 `download` 可用于小文件。

## 真实 GPU 后端

`nvidia-smi` 成功只能证明机器有卡，不能证明 EEVEE 正在用卡。先用实际 Blender 后台进程读取 `gpu.platform.vendor_get()` 和 `renderer_get()`，渲染真实场景小样并计时；出现 llvmpipe/software 时不启动全片。

Colab 曾只有 CUDA 可用而缺少 NVIDIA EGL 用户态组件。一个已验证的修复方式：核对真实 driver_version，从 NVIDIA 官方下载**匹配版本**的安装包、校验官方 SHA，再 extract-only 提取图形用户态库，置于任务目录。不要安装/替换宿主内核驱动。该环境使用过：

```
LD_LIBRARY_PATH=/content/nvidia-graphics:...
__EGL_VENDOR_LIBRARY_FILENAMES=/content/nvidia-graphics/10_nvidia.json
__GLX_VENDOR_LIBRARY_NAME=nvidia
EGL_PLATFORM=surfaceless
blender --background ... --gpu-backend opengl
```

这些路径和后端是一次环境的实测方案，需在当前环境检查，不是所有版本的固定参数。修复后再次读取 renderer，并比较真实场景耗时。仅改 env 而不验证实际 renderer 不算完成。

## 分段和持续备份

启动全片前先回传 packed blend、构建脚本、配置、音频来源与哈希。临时 VM 可以在渲染过程中失联；不要把唯一工程留在 VM 上。

用真实高分辨率小段实测帧速、峰值内存和文件体积。按可承受的丢失工作量选择分段；曾用的 3 秒/180 帧来自 60 fps 的一次任务，其他场景需重测。明确帧区间为闭区间，所有片段连续且没有缺帧/重帧。

每段完成：

1. 检查渲染真实范围、输出尺寸/帧率，解码计帧。
2. 写 receipt：源场景/脚本 hash、配置、帧区间、实际帧数、文件 SHA256。
3. 立即备份该段与 receipt 到 VM 之外，校验成功后再清理 PNG。

可独立编码视频段并最终 `-c:v copy` 拼接，整条音频只在最后编码一次，避免每段 AAC delay/间隙。拼接后再次完整解码、计帧并检查声音锚点，不能把分段验收当作最终验收。

恢复时只采信已备份且校验匹配的片段。先用坏 hash/缺段验证恢复工具确实拒绝，再续跑未完成范围。新分配实例需重新核对 Blender、素材和 GPU 后端；成功过的旧实例不替新实例担保。

最终媒体与工程下载、校验通过后 `colab stop -s NAME`，再查服务器 sessions 确认释放。失败时也要收尾本任务不再需要的实例；继续中的渲染则保留日志与明确状态。

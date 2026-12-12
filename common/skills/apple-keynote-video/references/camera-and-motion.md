# 苹果风镜头、动效与液态玻璃实测参数

本参考整合自实测开源项目（`IskakovDamir/apple-motion` 对 6 支 Apple 真片 33,187 帧的逐帧测量、`noamdorr/saas-product-demo-video` 的 `Stage` 动量镜头体系、`samasante/liquid-glass` 与 `PallavAg/liquid-glass-web-react` 的球冠透镜位移场）以及实际成片迭代的校准值。

## 1. 弹簧与缓动曲线（60fps Remotion 实测可用）

### 校准弹簧（使用时不传 `durationInFrames`，避免 Remotion 拉伸弹簧破坏自然收敛）

```ts
export const APPLE_SPRING = {
  // IskakovDamir/apple-motion 校准后的苹果显示字体入场弹簧（微欠阻尼 ~2%，视觉干脆无晃动）
  textIn: { damping: 15.35, stiffness: 115, mass: 1 },
  // 焦点胶囊滑动、瞬时强调
  snap: { damping: 18, stiffness: 180, mass: 1 },
  // 景深滚轮、3D 滑轨、卡片镜头落位
  camera: { damping: 24, stiffness: 82, mass: 1 },
} as const;
```

### 电影感缓动曲线

```ts
export const APPLE_EASE = {
  slowInLand: Easing.bezier(0.2, 0.9, 0.1, 1),   // 决断启动、丝滑长收敛（推拉落位、拉远定格）
  maskReveal: Easing.bezier(0.33, 1, 0.68, 1),   // 遮罩弹起、字幕淡入
  even: Easing.bezier(0.37, 0, 0.63, 1),         // 正弦匀速感（长距离光波扫过、长推镜）
  exitAccel: Easing.bezier(0.5, 0, 0.9, 0.55),   // 切出加速（把速度带进切镜点）
  enterDecel: Easing.bezier(0.12, 0.6, 0.3, 1),  // 切入承接速度后平稳刹停
} as const;
```

## 2. 动量切镜与对数推拉公式

### 动量跨切镜（消除“停住→硬切→再起步”的顿挫感）

- **甩镜（`whip-left` / `whip-right`）**：
  - 切出：最后 16 帧（60fps）用 `exitAccel` 移出 `28%` 画幅宽，末帧模糊峰值 `7.5px`。
  - 切入：前 18 帧用 `enterDecel` 从 `16%` 偏置入画（幅度小于切出，确保切镜第 0 帧即清晰可读），首帧模糊 `4.5px` 衰减到 `0`。
- **推穿（`push`）**：
  - 切出：用 `exitAccel` 对数放大至 `1.36–1.44×`（模糊峰值 `5.5px`）。
  - 切入：从 `0.91–0.92×` 顺势向前推至 `1.0×`（绝不从 `>1.0` 往回缩，避免镜头方向打架）。
- **匹配拉远（`pull-back`）**：
  - 前一幕加速推入某局部主体，下一幕首帧从 `1.44–1.52×`（带 `3px` 残余动态模糊）用 `slowInLand` 在 38 帧内拉回 `1.0×`。

### 对数空间缩放（超过 `1.3×` 必用）

```ts
export const logScale = (from: number, to: number, t: number): number =>
  Math.exp(Math.log(from) + (Math.log(to) - Math.log(from)) * clamp01(t));
```

### 3D 倾角与 Retina 原生向下缩放防糊（必守）

- Chromium 在元素挂有 `perspective(...)` 或 GPU `scale > 1.0` 时，会按未缩放的 CSS 盒尺寸先栅格化再双线性放大，导致高分 Retina 截图与 2×2 Bento 放大卡片发糊。
- **正确写法**：
  1. 截图容器按**原生 Retina 像素尺寸**布局（如 `2940×1846` 或 `2940×1714`），`transformOrigin: '0px 0px'`，以 `natScale = visualScale * (1080 / nativeH)` **向下缩放（始终 `≤ 1.0`）**；
  2. 2×2 Bento 世界按 **`2×` 原生画布（`3840×2160`）** 布局，镜头缩放区间改为 `0.90`（单卡特写）→ `0.435`（全景总览），始终 `< 1.0`；
  3. 前景建筑倾角 `perspective(2400px) rotateX(...) rotateY(...)` 仅在入场未回正阶段（`tiltFade > 0.005`）挂载，回正后立即移除 `perspective()` 切回纯 2D 合成；
  4. 渲染命令使用 `--codec=h264 --crf=15 --image-format=png` 保住细字锐度。

```ts
// 原生尺寸 (nativeW x nativeH) + transformOrigin: '0px 0px' 锁定任意原生像素点 (natX, natY) 到屏幕 (targetX, targetY)
const tx = targetX - natScale * natX;
const ty = targetY - natScale * natY;
// 反算交互按钮 (natBtnX, natBtnY) 的当帧屏幕坐标
const screenBtnX = tx + natScale * natBtnX;
const screenBtnY = ty + natScale * natBtnY;
```

## 3. 3D 景深移焦轨道参数

- **竖向文字滚轮（Act 1B 型）**：相邻行距 `~204px`，按连续索引差 `delta = idx - railPos` 计算：
  - `scale = 1 - min(1.2, |delta|) * 0.17`
  - `blur = min(1.2, |delta|) * 8.5px`
  - `opacity = max(0, 1 - min(1.15, |delta|) * 0.84)`
  - `rotateX = clamp(delta, -1, 1) * -20deg`
- **横向 3D 窗口滑轨（排障 / 多卡对照）**：相邻间距 `~1020px`，`rotateY = clamp(delta, -1.2, 1.2) * -18deg`，邻卡 `scale` 缩至 `0.80`、`blur` `7.5px`、`opacity` `0.24`。
- **前景 UI 建筑倾角**：展示整窗时用克制的 `perspective(2400px) rotateX(3.5deg) rotateY(±5deg)`；推近读字前先平滑回正到 `0deg`，确保文字 100% 锐利无锯齿。

## 4. iOS 26 液态玻璃光学折射校准

为保证 Chromium / Remotion 无头渲染 100% 稳定产出真实折射（避免 `backdrop-filter: url(#)` 静默跳过 `feImage`），在玻璃控件内部传入同坐标的 `backdropContent`，直接用 SVG `filter="url(#...)"` 执行 R/G/B 三通道 `feDisplacementMap` 位移与色散。

位移场在基础圆角矩形 SDF 上叠加两项物理分量：
1. **解析球冠曲率（`curvature`）**：球冠半径 `R = (a² + h²) / (2h)`，梯度 `s / sqrt(R² - s²)` 经闭式积分均值归一化，提供自然凸透镜中心微放大；
2. **内缘半月板折射唇（`meniscus`）**：紧贴边缘 `exp(-(d / (bevel * 0.34))^1.65)`，让底图在玻璃轮廓边缘产生液滴包裹弯折。

### 实测防重影推荐参数

| 场景 | 关键参数 | 原因 |
|---|---|---|
| 纯暗 OLED 悬浮 Dock 滑块（约 `344×202`） | `bevel: 20`, `edge: 0.54`, `mag: 0.032`, `curvature: 0.38`, `meniscus: 0.34`, `chroma: 0.052`, `rim: 0.96`, `hairline: 'light'` | 垂直留白大于 `bevel`，真实官方产品 Logo 与名称位于清澈中央平坦区；严禁加横贯 Dock 中间的横线，整条 Dock 保持水平正中不偏左裁切 |
| 扫字光学透镜（约 `142×168`） | `bevel: 24`, `edge: 0.78`, `mag: 0.04`, `curvature: 0.62`, `meniscus: 0.72`, `chroma: 0.06`, `rim: 0.88`，淡入/淡出包络 `[start-4, end+8]` | 扫过超大号笔画强化水滴掠过感；两行之间留出不重叠窗口（如第 1 行 `end+8 <` 第 2 行 `start-4`），保证任意帧最多只有一个透镜 |

- **严禁做法**：不要给液态玻璃加彩色 `box-shadow` 霓虹光晕或在底座背后铺大面积高斯模糊彩斑；玻璃高级感来自清澈折射、锐利迎光白边和克制的接触阴影。

## 5. 反“AI 模板味 / 廉价 PPT 味”自查表

每次预检抽帧时对照以下清单逐条否决：
- [ ] 是否在不同幕之间白底黑底来回跳？
- [ ] 是否连续两幕以上复用同一套“左矩形截图 + 右编号文案”版式？
- [ ] 是否给每幕都加了英文小角标、截图贴片 pill 或解释性灰字段落？
- [ ] 独立展示型主标题是否带了多余中文标点（`。`、`，`、`？`），或结尾单幕堆了 4 行以上大字？
- [ ] 是否把蓝紫粉渐变滥用到序号、进度条和普通标题上？
- [ ] 放大后的软件截图或 Bento 卡片是否因 `scale > 1` / 残留 `perspective()` 而发糊，边缘是否露出 1px 灰线？
- [ ] 局部裁切卡片里是否露出了无关的杂乱缩略图、开发源码仓名或手绘假弹窗？
- [ ] 2×2 Bento 拉远总览是否被盖成了空洞的纯黑盒子，或多步骤卡右侧是否提前常驻了发灰的后续二维码？
- [ ] 液态玻璃边缘是否把底下的图标或小字扯成了重影，或两行扫字交界处同时出现了两个玻璃？
- [ ] 多平台 Dock 是否偏左裁切、用了手绘假图标或中间横穿细线？
- [ ] 深灰界面（如 `#181818`）底部字幕出现/消失时是否跟着闪现黑色横幅，字幕是否出现词内断句或行尾挂「第一/第二」？
- [ ] 有没有静止的“淡入后干站着”大字，或反之每幕换一种花哨特效像特效合集？
- [ ] 任何主体、状态胶囊或二维码是否与底部字幕安全区（底边 `120px`）冲突？

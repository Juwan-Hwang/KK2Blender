# KK2Blender 渲染参数与注意事项

插件 0.1.21 · Studio 插件 0.1.12 · 2026-12-22

## 一、整体流程

1. CharaStudio 里用 KK2Blender 的「Export All」导出，得到 `E:\Koikatu\UserData\kk2blender\kk2b_<时间>` 文件夹（里面有 `scene.json`）。
2. Blender 里：文件 → 导入 → KK2Blender scene (scene.json)，或右侧边栏 KK2Blender 标签 → Import All，选中 `scene.json`。
3. 按下面的参数选好后导入，等它全部建完。
4. 渲染前按「五、渲染前检查」过一遍，再 渲染 → 渲染动画。

**升级插件后，旧的 .blend 要重新导入**（或在板子上用刷新），新修的东西（例如 0.1.20 的半透明排序、0.1.21 的泛光和点光源）才会生效。

## 二、导入时的参数（Import All 对话框）

| 参数 | 默认 | 说明 |
|---|---|---|
| Lighting（灯光） | Studio lights | 用 Studio 里设好的灯，转成 Blender 真灯。**推荐保持默认**。其他预设：Soft anime（柔光动漫）、Cinematic（电影感）、Daylight（白天户外） |
| Render（渲染预设） | Final (EEVEE, 1080p) | 见下方「渲染预设」表 |
| Characters | 开 | 用 KKBP 导入角色。关掉就只有场景和道具 |
| Map from library | 开 | 资源库里有对应地图时直接链接过来 |
| Studio light strength | 1.0 | Studio 灯光整体强度倍数。1.0 = 和游戏一致 |
| Scene vignette（暗角） | 关 | 场景的暗角效果。Blender 里的版本比游戏强很多，所以默认不开 |
| Scene exposure（曝光） | 0 | 调色前的亮度，单位是档。0 = 和游戏亮度一致；+1 变亮一倍。暗处发黑时可以试 +0.5，但会偏离游戏效果 |
| Subtitles with a Blender font | 关 | **有字幕的场景建议打开**，见「四、字幕」 |

**Blender 增强（默认全关，开了画面会和游戏不一样）**

| 参数 | 说明 |
|---|---|
| Subdivision smoothing / Render levels | 角色身体、头发、衣服细分平滑（只影响渲染）。1 级就够，2 级很慢 |
| Motion blur / Shutter | 运动模糊，快门默认 0.5 帧 |
| Volumetric fog | 场景开了雾时，加一个体积雾 |

**实验功能（默认关，默认播放游戏里录下的结果）**

| 参数 | 说明 |
|---|---|
| Simulate cloth in Blender | 布料改用 Blender 模拟，导入后要点 Bake cloth |
| Simulate bone physics in Blender | 头发/裙子骨骼改用 Blender 模拟 |
| Particle effects | 用 Blender 粒子近似 Studio 粒子特效 |

这些导入后都能在侧边栏切回「Unity cache / Recorded」（游戏录制结果）。

## 三、导入之后能改的（侧边栏 KK2Blender 标签）

- **Lighting**：一键换灯光预设。
- **Render**：一键换渲染预设。
- **Blender enhancements**：细分（1 / 2 / ×去掉）、运动模糊开关、体积雾。
- **Experimental physics**：布料、骨骼物理在「游戏录制」和「Blender 模拟」之间切换，可按物体单独切。

**渲染预设**

| 预设 | 引擎 | 采样 | 分辨率宽 |
|---|---|---|---|
| Preview | EEVEE | 16 | 1280（720p），关光追，看效果用 |
| Final | EEVEE | 64 | 1920（1080p），**默认，推荐** |
| Final 4K | EEVEE | 96 | 3840 |
| Cycles | Cycles | 256 | 1920，很慢，未充分测试 |

## 四、字幕

- 用的 Studio 插件 0.1.11–0.1.12 导出的字幕图片**可能缺字**。
- 不用重新导出：导入时勾选 **Subtitles with a Blender font**，插件会用 Blender 字体重写字幕，还在原来的帧显示、原来的颜色，并缩放到游戏里字幕框的范围内。
- 字体从 Windows 字体目录找（MS Gothic、Segoe UI、Arial 等）；中文/日文会自动找带日文的字体。找不到就用 Blender 默认字体。
- Blender 字体和游戏字体不完全一样，字形、粗细会有差别。
- 板子上的 30 秒试渲染脚本默认就用 Blender 字体（加 `--export-text` 才用导出的图片）。
- 状态：0.1.17 起就有，**还没在实际渲染里亲眼验证过**。

## 五、渲染前检查（注意事项）

1. **关调色（可选，不改插件）**：输出属性（Output Properties）→ 后期处理（Post Processing）→ 取消勾选 **合成（Compositing）**。Blender 5 里「KK2Blender Effects」就是整个合成器，没有单独的节点可以静音。效果：去掉游戏调色，头发细节回来、颜色更自然，暗的配件不会被压成纯黑。代价：泛光、暗角也一起没了。
   - 重新勾上就恢复。
   - 这个开关换灯光预设后不会被改回，但重新导入会恢复默认（开）。
2. **游戏调色会把很暗的颜色压成黑色**：这是游戏本身的调色（LUT）造成的，游戏里也是偏黑（深蓝紫）。0.1.21 补上泛光后已经接近游戏，但个别很暗的配件（比如脸旁的丝带）仍可能偏黑。不想要就按第 1 条关调色，或曝光 +0.5。
3. **眼睛被刘海挡住**：0.1.20 修半透明排序后，眼睛/眉毛不再"穿透"头发显示（游戏里的"眼睛在头发前"效果没导出）。
4. **黑屏片段**：有些场景作者用一个黑色方块挡镜头做转场，游戏里也是黑的，不是 bug。
5. **背景全黑**：镜头后面没有场景几何体时，背景就是导出的相机背景色（黑色），属于场景本身。
6. **只用真灯光**：所有光照都来自 Blender 里的真实灯光，不在材质里"假装"打光。想调亮暗，调灯或曝光，不要改材质。
7. **旧工程**：插件升级后旧 .blend 不会自动更新，重新导入最稳。
8. **长视频**：一次渲整段很慢、很吃内存，建议分段（帧范围）渲，再合并。
9. **音频**：导出的声音在 Blender 的视频序列里，输出格式选带音频的（如 FFmpeg + AAC）才会有声音；分段渲染时声音可能对不齐，最后合并时统一处理。

## 六、板子 30 秒试渲染（kk2b-try30）

在板子上运行：`kk2b-try30 [导出文件夹 | 导出名 | newest] [选项]`

| 选项 | 说明 |
|---|---|
| `--dry-run` | 只检查并打印计划，不渲染 |
| `--res N` | 输出高度，默认 1080（16:9） |
| `--export-text` | 字幕用导出的图片（默认用 Blender 字体） |
| `--reimport` | 已有 scene.blend 也重新导入 |

- 只渲 1–900 帧（30 秒），固定，不能改。
- 输出 `/opt/m/kk2b/renders/<导出名>_try30s.mp4`，需要从 WSL 用 scp 拉回电脑。
- 运行期间会暂停大模型服务，结束后（包括失败、Ctrl-C）自动恢复。
- 需要 /opt/m 至少 4 GB 空闲。

## 七、用 Blender 模拟衣服、头发（物理）

默认播放的是**游戏里录下来的结果**（和游戏一模一样）。想让 Blender 自己算，可以按物体切换，随时切回，**不用重新导入**。

**前提**

- Studio 插件 ≥ 0.1.10（会顺带导出每件布料、每条骨骼链的游戏物理参数）。
- 导出窗口里的「Record Unity cloth vertices」默认开：游戏布料结果和 Blender 模拟两种都能用、能来回切。关掉导出文件小很多，但只剩 Blender 模拟可用。
- 第一次切换时要读导出文件夹里的参数，**导出文件夹不能删或移走**。
- 导入时也可以直接勾「Simulate cloth in Blender」「Simulate bone physics in Blender」，效果等于导入后点切换。

### 衣服（Unity Cloth 布料）

1. 侧边栏 KK2Blender → Experimental physics，选中一个角色（选骨架或角色任一部件）。
2. 只想模拟某几件：先选中那几件衣服物体；不选就是这个角色的全部布料。
3. 点 **Blender**：插件自动加 Cloth 修改器（名字「KK2Blender cloth sim」），并自动：
   - 按游戏的「最大移动距离」生成钉住顶点组「KK2B cloth pin」（不动的部分被钉在身体上）；
   - 把游戏的质量、拉伸/压缩/剪切/弯曲刚度、阻尼、空气阻力、重力换算成 Blender 参数；
   - 给身体加碰撞（修改器「KK2Blender collision」），把游戏的胶囊/球体碰撞体做成碰撞物体；
   - 缓存范围 = 场景起止帧。
4. 点 **Bake cloth** 开始模拟（会比较慢）。改了参数要重新点 Bake cloth。
5. 想换回游戏结果：点 **Unity cache**。

**自己调参数**：选中衣服 → 物理属性（Physics）→ Cloth。常用：

| 参数 | 作用 |
|---|---|
| Quality（质量步数） | 越高越稳、越不穿模，越慢。穿模先调这个 |
| Mass（质量） | 越大越"重"、摆动越慢 |
| Stiffness 拉伸/弯曲 | 越大越硬、越不像布 |
| Damping / Air damping | 越大越不晃、停得越快 |
| Shape → Pin Stiffness | 钉住部分的牢固程度 |
| Collisions → Quality / Distance | 碰撞精度和衣服离身体的距离，穿模时调大 |
| Field Weights → Gravity | 重力倍数 |

注意：自碰撞默认关（开了更慢）。插件给的只是从游戏参数换算的起点，Blender 和 Unity 布料算法不同，效果不会完全一样。

### 头发、裙子等骨骼物理（Dynamic Bone）

1. 选中角色 → Bone physics 一行点 **Simulate**：插件按导出的每条骨骼链参数（弹性、阻尼、重力等）算一遍弹簧骨骼，结果烘到一个隐藏的代理骨架上，并切到 Blender 模拟。
2. 下面列出每条链（最多显示 24 条），每条可单独点 **Rec.**（游戏录制）或 **Sim**（Blender 模拟）。
3. 整体切换：**Recorded** / **Blender** 按钮。
4. 动画或参数改过之后，要重新点 Simulate。

### 粒子特效

- 侧边栏 Particle effects：**Build** 生成，**Show / Hide** 显示或隐藏。
- 只是近似：数量、寿命、速度、大小、重力、颜色有；Unity 的噪声、子发射器、拖尾、大部分随寿命变化曲线没有。

### 物理相关注意事项

- 这几项都是**实验功能**，没有在完整视频里验证过。
- 布料模拟和骨骼模拟都很吃时间，长片段建议先在短帧范围试。
- 分段渲染时，布料缓存要先整段 Bake 好再渲，否则每段开头会"重新落下"。
- 板子上的 30 秒脚本不会自动切换或烘焙物理，用的是游戏录制结果。

## 八、已知差异（不影响使用，暂不修）

- 头发比游戏略亮略白，脸略平，麦克风头是纯黑。
- 衣服比游戏略亮略偏青。
- 头发粉色阴影、腮红、手套颜色等小色差。
- xukmi 的色差（chromatic aberration）效果没复现。

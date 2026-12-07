# 桌面客户端（成员丙）

PySide6 客户端把「拍示教 → 选段打标签 → 绑定动作与规则 → 训练 → 实控 / 回放 → 事件回标」
串成一条流程，统一入口是仓库根目录的 `main.py`。界面只与三层打交道：`camera`（丁的采集）、
`frontend/bridge.py`（乙的 `backend/`）和 `frontend/service.py`（本包的集成层）。

## 运行

```powershell
# 首次安装：后端 + 采集 + 界面依赖，并做一次自检
powershell -ExecutionPolicy Bypass -File scripts\install-client.ps1

# 摄像头 0
python main.py
# 没有摄像头：用测试录像代替，先标注、再回放
python main.py --source video --video fixtures/test-videos/thumb-up-label.avi
# 只看依赖、模型与后端状态，不开窗口
python main.py --check
# 打开窗口但不自动连帧源；项目目录与模型目录也可临时指定
python main.py --no-connect --projects D:\ucaec-projects --model-dir models\mobilenetv3-small
```

开发态项目写在仓库根的 `projects/`（受 Git 忽略），发布后写到主程序旁的 `data/`；环境变量
`UCAEC_DATA_ROOT` 可覆盖。模型目录默认 `models/mobilenetv3-small/`。

## 界面结构

| 区域 | 内容 |
| --- | --- |
| 顶部 | 项目下拉与新建、帧源（摄像头 / 录像文件）与连接、取景框说明与重置。预览上拖框改取景框，双击恢复整幅画面。 |
| 预览 | 原图等比显示，绿色框为送入推理的区域；左上角徽标区分「仅预览 / 已开启触发」，左下角显示稳定类别或待确认状态。 |
| 示教 | 录制示教（开始 / 停止并保存 + 计时）、示教原片列表、选段并绑定标签、导入已有录像、后端已导入样本（片段 / 集合 / 帧数 / 类别分布）。 |
| 规则与动作 | 类别（含后端生成的空闲类）、响应动作（动作名 + 本机程序 + 就绪状态）、触发规则（单姿态 / 状态变化 / 有序步骤，可启用或停用）。 |
| 训练 | 类别数、样本组数与帧数、当前启用版本；后台训练的阶段与轮次进度、候选版本列表与启用 / 回退。 |
| 控制 | 开始 / 停止控制、稳定类别与当前帧置信度、有序步骤提示、推理频率与本会话 P50/P95。 |
| 底部 | 动作事件表（时间、事件号、稳定类别、规则、动作、程序、结果）与「纠正这次触发」。 |
| 文件菜单 | 新建项目、导出验收记录、打开数据目录。 |

开始控制前要求「模型已启用」且「帧源已连接」，按钮下方直接给出缺哪一项。训练期间可以继续
预览画面，但动作判定停止；切换帧源、项目或模型版本都会重建会话（README §5.1）。

## 模块

| 文件 | 职责 |
| --- | --- |
| `frontend/window.py` | 主窗口：工具栏、预览、四个面板、事件表、状态栏与信号连线。 |
| `frontend/panels.py` | 示教、规则与动作、训练、控制四个面板。 |
| `frontend/dialogs.py` | 新建项目、动作、规则（三种类型）、选段标注、事件回标对话框。 |
| `frontend/preview.py` | 预览控件：缩放留白、取景框绘制、拖拽框选、识别结果与模式徽标。 |
| `frontend/geometry.py` | 窗口坐标 ↔ 原帧归一化取景框的换算（纯函数，可单测）。 |
| `frontend/throttle.py` | 每 100 毫秒提交一帧的时间门槛、忙时跳过、推理频率统计。 |
| `frontend/frame_source.py` | 摄像头与录像两种帧源，接口与 `camera.CameraStream` 一致。 |
| `frontend/clip.py` | 示教原片登记（`clips/clips.json`）、按媒体时间回看、片段 ID 合法化。 |
| `frontend/dataset.py` | 选段导出与字段改写（整数帧号、项目 `classId`、train/val）。 |
| `frontend/bridge.py` | 乙的 `backend/` 的唯一入口：项目、样本、训练、版本、会话、事件、验收导出。 |
| `frontend/service.py` | 集成层：工作线程、Qt 信号、会话与推理节流、训练事件桥接。 |
| `frontend/project.py` | 项目字典的只读助手：名称映射、规则摘要、提交前自检、预测文本与事件行。 |
| `frontend/sequence_hint.py` | 有序步骤「下一步」提示（只显示，不参与触发）。 |
| `frontend/images.py` | 路径安全的中文目录图片读写（绕过 `cv2.imread` 的 ANSI 路径限制）。 |
| `frontend/paths.py` | 资源、数据、模型与结果目录，兼容 PyInstaller 目录模式。 |

## 与乙的接口（`backend/`）

`frontend/bridge.py` 按 README §5.4 逐个封装乙的模块，界面不直接 import `backend`：

| 界面动作 | 桥接调用 |
| --- | --- |
| 打开 / 新建项目、保存取景框 | `store.load_project / create_project / save_project` |
| 新增类别、动作、规则；停用规则 | `config.add_class / save_action / save_rule`（停用＝同 ID 再存一次 `enabled=False`） |
| 导入选段 | `samples.import_clip(pid, image_paths, records)` |
| 提交训练 | `TrainingService(listener).start_training(pid)` → 任务 ID，事件在工作线程回调 |
| 显示版本、启用 / 回退 | `versions.list_versions / activate_version` |
| 建立会话、提交帧 | `SessionService.start_session / submit_frame / stop_session` |
| 事件回标 | `EventStore.get_event`、`corrections.correct_frames` |
| 导出验收记录 | `report.export_acceptance` |

几条实现约定：

- 训练事件（`started / stage / epoch / finished / failed`）在乙的后台线程产生，集成层统一
  经 `trainingEvent` 信号排队回主线程再动控件，符合 §5.4 的队列连接要求。
- 建立会话要加载骨干与分类头，启用版本要走加载自检，两者都在工作线程执行，界面显示
  「正在加载模型…」，完成后才切到「已开启触发 / 仅预览」。
- `submit_frame` 抛「会话已失效」时，集成层发出 `sessionFailed`，主窗口停止控制并提示；
  迟到的帧结果不会再触发动作。
- 乙只提供增量保存、没有删除接口，所以界面用「启用 / 停用」而不是删除规则；类别与动作
  也不做改名（乙的 `classId` / `actionId` 稳定，改名会打乱模型输出对应关系）。

## 与丁的接口（`camera/`）

- **帧源**：摄像头复用 `camera.open_camera()`；录像由 `VideoSource` 按媒体时间原速回放，
  `t_ms` 取 `CAP_PROP_POS_MSEC`，播完抛 `SourceFinished`。两者都提供
  `wait_for_frame(after_id, timeout)`，预览、录制与推理共用同一对象。
- **录制**：直接调用 `camera.record_clip(stream, path, seconds=None, stop_event=...)`。
- **选段导出**：`camera.export_clip` 目前只接受固定标签，因此先以 `label=None, split="test"`
  导出，再把清单的 `frameId` 从 `"clip:12"` 转成整数 12、`label` 改成项目 `classId`、
  `split` 改成 `train/val`，然后交给乙导入；导入后临时目录即删除，JPEG 只保留在
  `projects/<pid>/samples/`。丁接入项目类别 ID 后，`frontend/dataset.py` 的改写可以删掉。

取景框始终按「左、上、右、下」的归一化坐标保存，与 `camera.crop_frame` 语义一致；预览的
缩放、留白和镜像都在 `frontend/geometry.py` 里换算，不写进送往后端的图像。

## 本地数据

```text
projects/<projectId>/
  project.json        项目名称、取景框、类别、动作、规则、有效版本（后端维护）
  samples/<clipId>/   已导入的 JPEG 与 manifest.json（后端维护）
  features/           特征缓存（后端维护）
  versions/<ver>/     head.keras 与 version.json（后端维护）
  events/             events.csv 与 keyframes/<eventId>/*.jpg（后端维护）
  clips/              示教原片 AVI 与 clips.json（客户端维护，后端不涉及）
```

## 发布

`scripts/build-client.ps1` 用 PyInstaller 目录模式打包，产物在
`dist/TeachableReality/TeachableReality.exe`；`models/`、`demo-programs/` 会被复制到主程序
旁边，`frontend/paths.py` 用 `sys._MEIPASS` 定位随包资源、用主程序目录存 `data/`。断网验收
按 README §6 执行。TensorFlow 体积较大，首次构建耗时以分钟计。

## 测试

```powershell
python -m unittest discover -s tests -v      # 乙方与丙方全部单测
python -m unittest tests.test_frontend -v    # 只跑客户端（36 项）
python scripts\ui_e2e_check.py               # 真实模型：训练 → 启用 → 回放 → 回标 → 导出
```

`tests/test_frontend.py` 覆盖：几何换算（缩放、留白、镜像、拖框、夹紧）、100 毫秒节流与
推理频率、步骤提示与乙的规则引擎逐帧对照、选段导出的字段改写、桥接层的项目/规则/样本
往返与错误处理、原片登记与回看、录像回放时间戳与片尾、离屏窗口的面板刷新 / 取景框持久化 /
开始控制门槛。

`scripts/ui_e2e_check.py` 用合成图片与录像跑通「建项目 → 导入 → 后台训练 → 启用 → 预览会话 →
命中 PREVIEW → 关键帧回标 → 验收导出」，不依赖摄像头，适合演示机断网自检。

## 已知限制

- 事件关键帧由乙按保留期（默认 7 天）清理；过期后回标对话框只提示「重新演示」。
- 事件表只保留本次运行中产生的事件，历史记录以 `events/events.csv` 为准（验收导出会归档）。
- 有序步骤提示是客户端按 `backend.rules` 的推进规则做的显示镜像；触发仍完全由乙判定，
  两边的推进条件在 `tests/test_frontend.py` 里用同一组帧逐帧对照。
- 训练、推理与启用版本依赖 TensorFlow/Keras；缺少依赖时界面会给出导入错误提示，其余
  编辑与录像功能仍可用。

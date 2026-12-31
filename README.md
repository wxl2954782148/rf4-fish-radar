# RF4 鱼显雷达（rf4next）

**简体中文** | [English](README_EN.md) | [Русский](README_RU.md)

《俄罗斯钓鱼4》（Russian Fishing 4）桌面悬浮鱼显雷达与辅助工具。基于 **Python 3.12 + PySide6** 开发，支持源码运行，也可一键打包成免 Python 环境的单文件 exe。

> ⚠️ **免责声明**：本项目为玩家自制的第三方工具，与《Russian Fishing 4》官方开发商/发行商无任何关联。仅供技术学习与游戏交流使用。使用内存读取、模拟输入类工具可能违反游戏用户协议并带来封号等处罚，**一切使用风险由使用者自行承担**。请勿用于商业售卖或牟利。

## 功能特性

- **悬浮鱼显卡片**：实时显示搏斗中鱼种、品级（不达标 / 达标 / 稀有★ / 超级稀有◆）、重量、剩余耐力等；支持横竖排列切换、置顶不抢游戏焦点、左键拖动、滚轮缩放，自动记忆窗口相对屏幕的位置。
- **全局快捷键（游戏内直接生效）**：
  - `F5`：开关点锁（自动调档）。手上没有带轮鱼竿（空手、抄网、手竿无轮）时拒绝开启并给出提示；**鱼入库后自动把摩擦复位回开启前档位并自动关闭点锁**，下次需要再手动按 F5。
  - `F9`：开关「手持钓竿拉力诊断」窗口，只读显示各部件承载、最弱环节、满档摩擦当量（`ff`）与按承载计算的允许锁档。
- **点锁（双档回差自动调档）**：平时挂在高档耗鱼，拉力达到设定的解锁上限百分比时降档泄力，回落安全线后升回高档；超压时继续松档保护钓组；松档快、紧档稳，兼容玩家手动拨轮。
- **入户补键**：鱼入户弹窗出现时按所选留鱼策略自动补空格 / 退格（可在右键菜单配置，默认总开关关闭）。
- **系统托盘**：程序启动后在右下角系统托盘显示图标；左键单击显示/隐藏主窗口，右键弹出与主窗口完全一致的完整功能菜单。

## 快速使用

### 方式一：直接运行 exe（推荐普通玩家）
1. 从 GitHub **[Releases 页面](https://github.com/wxl2954782148/rf4-fish-radar/releases/latest)** 下载 `RF4FishRadar-v1.0.0.exe`（可直接右键另存为或重命名为 `RF4鱼显雷达.exe`）。
2. 打开游戏进入钓鱼场景后，双击运行 `RF4鱼显雷达.exe`（无需安装 Python）。
3. 右键鱼显卡片（或右键右下角托盘图标）可配置功能；游戏中按 `F9` 查看拉力诊断，中鱼后按 `F5` 开启点锁。
4. 个人配置、日志和自定义鱼种修改保存在系统目录 `%APPDATA%\RF4FishRadar\`，exe 所在目录保持干净，可直接单文件拷贝分享。

### 方式二：从源码运行（推荐开发者）
环境要求：Windows 10/11，Python 3.12。

```bash
pip install PySide6
# 实机模式（连接正在运行的游戏）
python run_fish_radar.py
# 等价命令：python -m rf4next.app --live

# 演示模式（不需要游戏，用假数据预览界面）
python -m rf4next.app --demo
```

## 打包成单文件 exe

```bash
pip install pyinstaller
pyinstaller --clean --noconfirm rf4next.spec
```

打包产物在 `dist/RF4鱼显雷达.exe`。打包配置只包含运行必需的内置 JSON、`app.ico` 图标和注入库 DLL，不包含测试与预览文件。若桌面图标缓存未刷新，重启资源管理器或运行 `ie4uinit.exe -show` 即可。

## 配置与版本适配说明

- **版本适配**：内存布局偏移定义在 `rf4next/data/game_layout.json` 及 `rf4next/lockio.py`、`rf4next/gear.py` 等模块顶部常量中。当前内置布局对应游戏版本 **4.0.25755**；游戏大版本更新导致类名哈希或字段偏移变化时，需要更新对应偏移。
- **数据文件**：
  - `rf4next/data/fish_weights.json`：内置鱼种重量参考表；
  - `rf4next/data/gear_catalog.json`：内置装备目录参数（用于拉力承载诊断）；
  - `data/species_user.json`：初始自定义鱼种表（首次运行会自动复制到可写配置目录，之后修改只保存在用户自己的配置目录中）。
- **配置持久化规则**：源码模式读写项目目录下的 `rf4next/data/settings.json`；打包成 exe 后读写 `%APPDATA%\RF4FishRadar\settings.json`。

## 目录结构

```text
rf4next/
  app.py          # PySide6 窗口、右键菜单、托盘、热键与主循环接线
  paths.py        # 源码 / PyInstaller 单文件 exe 路径统一解析
  config.py       # settings.json 读写（白名单键合并，不丢默认值）
  hotkeys.py      # Win32 RegisterHotKey 全局热键线程（F5 / F9）
  probe.py        # 内存探针：鱼咬钩、鱼种、状态、卡片数据
  fight.py        # 搏斗数值（耐力等）读取与解码
  gear.py         # 手持钓组部件承载读取、满档摩擦当量 ff 与允许档位计算
  lockio.py       # 点锁采样：当前显示档位、摩擦目标力、有效分母、实时受力
  diansuo.py      # 点锁双档回差状态机与快速批量复位引擎
  inject.py       # op_c_api_x64.dll 后台输入注入封装
  keepauto.py     # 入户补键与留鱼策略
  species.py      # 鱼种表合并、品级与保留策略判定
  mem.py / layout.py / target.py  # 进程内存读取与 IL2CPP 字段偏移校验
run_fish_radar.py # 打包/脚本入口（默认 --live）
rf4next.spec      # PyInstaller 打包配置
tests/            # 纯函数与状态机单元测试（无需启动游戏即可运行）
```

## 运行单元测试

测试不需要游戏在线：

```bash
python tests/test_pure.py
python tests/test_keepauto.py
python tests/test_diansuo.py
```

## 第三方组件与许可

- 本仓库自研代码采用 **MIT License**（见 `LICENSE`）。
- `native/op_c_api_x64.dll` 来自 DeepFire 的 `op_c_api` 输入注入库，遵循其原 **MIT License**，许可证原文见 `native/OP-MIT-LICENSE.txt`。
- 图标素材为 DeepSeek 鲸鱼娘同人二创风格头像，仅作软件标识使用。

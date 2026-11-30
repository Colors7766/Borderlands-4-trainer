# BorderlandsESP

## 项目简介

BorderlandsESP 是 Borderlands 4 的进程内 D3D11 叠加层与 SDK 桥接项目。注入器按进程名查找正在运行的 `Borderlands4.exe`；DLL 在游戏进程中创建独立绘制窗口。桥接代码从游戏线程读取角色与游戏状态，原生绘制路径负责骨骼姿势读取、投影和叠加层绘制。

当前菜单包含：

- 透视：骨骼、方框、名称、等级、生命值、护甲、距离和距离范围。
- 自瞄：启用开关、热键、范围、FOV、FOV 圆圈和目标部位。
- 玩家：无敌、无限生命/护甲、无限跳跃/滑翔、移动与时间倍率、跳跃高度、技能/手雷/工具冷却选项、标记点和瞄准位置传送。
- 武器：无限弹药、无需换弹、无扩散、无后座、暴击、一击必杀和射速倍率。
- 库存：添加现金/镒矿、最高掉落率和最高掉落品质。

## 源码文件

### C++ 源码

| 文件 | 职责 |
| --- | --- |
| `src/injector.cpp` | 按进程名查找游戏，加载游戏目录中的 SDK 运行时，再加载同目录下的绘制 DLL。 |
| `src/d3d11_injected.cpp` | DLL 入口、D3D11/DirectComposition 窗口、菜单输入、Python SDK 调用、桥接源码嵌入、帧循环和卸载。 |
| `src/menu.h` | 菜单控件、设置读写、ESP/自瞄/玩家/武器/库存各页绘制。 |
| `src/protocol.h` | 注入器、DLL 与 SDK 桥接之间的共享内存协议、快照和配置格式。 |
| `src/native_pose.h` | 原生骨骼姿势与相机数据读取、屏幕投影及目标选择。 |
| `src/snapshot_smoothing.h` | 旧式快照绘制路径的状态平滑。 |
| `src/drop_rate_hook.h` | 最高掉落率选项的游戏代码补丁及恢复。 |
| `src/drop_quality_hook.h` | 最高掉落品质选项的游戏代码补丁及恢复。 |

### SDK 桥接源码

| 文件 | 职责 |
| --- | --- |
| `bridge/__init__.py` | 游戏线程主桥接：注册钩子、发现角色、组装名称/等级/生命值数据并发布共享快照。 |
| `bridge/native_registry.py` | 游戏对象与网格登记、结构验证，以及向原生绘制端发布模型描述。 |
| `bridge/aim_control.py` | 校验自瞄请求、热键和相机状态，并应用瞄准控制。 |
| `bridge/character_names.py` | 从游戏对象读取角色名称缓存。 |
| `bridge/player_protection.py` | 玩家保护、移动/跳跃、武器选项、技能资源和库存增量 RPC。 |
| `bridge/reload.py` | 在游戏线程回调中替换旧桥接模块；构建时嵌入 DLL。 |
| `sdk_mods/bl4_borderlands_esp/__init__.py` | SDK 模组启动入口；内容与 `bridge/__init__.py` 同步，供 SDK 首次加载使用。 |
| `sdk_mods/bl4_borderlands_esp/pyproject.toml` | SDK 模组名称和版本元数据。 |

### 构建、安装和运行脚本

| 文件 | 职责 |
| --- | --- |
| `build_injected.ps1` | 生成嵌入桥接源码头文件，并用 MSVC x64 编译注入器和 DLL。 |
| `install.bat` | 根据游戏注册表定位安装目录，部署同目录的运行依赖压缩包，记录清单并支持卸载；无需安装 Python。 |
| `SDK安装包/oak2-sdk-v0.3.zip` | 安装脚本使用的 Oak2 SDK v0.3 原始发行包，不包含绘制 DLL 和注入器 EXE。 |
| `vendor/oak2-sdk-v0.3.zip` | 项目保留的 Oak2 SDK v0.3 原始发行包，与安装包中的压缩包一致。 |

## 第三方依赖

| 依赖 | 用途 | 许可/说明 |
| --- | --- | --- |
| ImGui 1.93.1 | 菜单和绘制；使用 Win32 与 D3D11 后端。 | MIT，许可文本见 `vendor/imgui/LICENSE.txt`。 |
| Oak2 SDK v0.3 | 游戏内 Python/Unreal SDK 运行时和模组框架。 | 原始发行包保存在 `vendor/oak2-sdk-v0.3.zip`；包内 keybinds 与 stubs 目录带有 LGPL-3 许可文件。安装器验证压缩包 SHA-256。 |
| Visual Studio 2022 Build Tools | 编译 C++ 注入器和 DLL。 | 需要 MSVC x64 工具链及 Windows SDK；不随本项目打包。 |

ImGui 的 DX12 后端、MinHook 和旧版独立渲染程序不参与当前构建，未放入项目源码树。

## 编译

需要 Windows、PowerShell 和 Visual Studio 2022 Build Tools（MSVC x64 与 Windows SDK）。在项目根目录运行：

```powershell
.\build_injected.ps1
```

脚本在项目根目录生成 `BorderlandsESP_Injector.exe` 与 `BorderlandsESP_D3D11.dll`。

## SDK 部署与使用

交付文件位于 `SDK安装包` 目录，其中仅有 `install.bat` 和 `oak2-sdk-v0.3.zip`。保持这两个文件在同一个目录，无需手动解压。双击 `install.bat` 后选择 `1` 安装或 `2` 卸载，也可在该目录运行：

```powershell
.\install.bat
```

安装器读取当前用户及系统的游戏卸载注册表（包含 32 位注册表），识别 Steam App 1285190 或 Borderlands 4 / 无主之地 4，使用 `InstallLocation` 并验证 `OakGame/Binaries/Win64/Borderlands4.exe`。找不到有效目录或发现多个不同安装目录时会停止并提示。项目无需放在游戏目录中。

安装器使用 Windows 自带的 PowerShell，校验同目录的 `oak2-sdk-v0.3.zip` 的 SHA-256，并将原始发行包中的文件逐一按相对路径部署到游戏目录：SDK 运行时进入 `OakGame/Binaries/Win64`，模组框架及发行包自带文件进入 `sdk_mods`。脚本旁写入 `install_manifest.json` 和被覆盖文件的 `backup` 备份，请保留这些文件用于卸载。发行包不包含 `BorderlandsESP_D3D11.dll`、`BorderlandsESP_Injector.exe`、本项目桥接源码或独立启动模组；绘制 DLL 注入时执行内嵌桥接源码。

部署成功后，进入游戏存档，再运行另行提供的注入器。注入器与绘制 DLL 放在同一个目录。注入器查找唯一的 `Borderlands4.exe` 进程；如果同时存在多个同名进程，会停止并提示。`Insert` 打开菜单，`End` 卸载叠加层。

退出游戏后可运行 `.\install.bat --uninstall` 撤销 SDK 部署。卸载器使用清单中记录的实际安装目录恢复备份，并保留安装后被外部修改过的文件；兼容旧版 `install.py` 的清单。

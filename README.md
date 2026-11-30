# Nosport 客户端

Windows 桌面客户端（PySide6 / Qt）。本仓库**只包含客户端源码**，服务端、官网、隧道配置、打包产物均不在此仓库。

- 最新发布：v1.0.11（b31） https://b.nosport.run/download/Nosport-1.0.11-win64-b31.zip
- 使用说明：[C_v1.0/使用说明.txt](C_v1.0/使用说明.txt)、[C_v1.0/先看这个喵~.txt](C_v1.0/先看这个喵~.txt)
- 许可：[MIT](LICENSE)

## 目录结构

```
C_v1.0/
├── ui/             界面层（Qt 窗口、主题、入口）
│   ├── qt_entry.py          真入口：单实例、预检、异常兜底、启动界面
│   ├── qtw_app.py           薄加载器：读取并执行 ui/_qtw_app_v02.pyc
│   ├── _qtw_app_v02.pyc     界面主体（编译产物，见下方说明）
│   ├── qtw_theme.py         主题与控件样式
│   ├── qt_worker.py         Qt 后台线程封装
│   └── ui_port.py / _shot.py
├── core/           业务层
│   ├── client_v2.py         B 端通信 + op 执行器（relay / wait / upload / get_code …）
│   ├── client.py            CDP 会话管理（连接本地 9421、注入设备信息、读账号）
│   ├── wmpf_hook.py         小程序容器注入（按版本选择偏移）
│   ├── wmpf_versions.py     已适配版本偏移表（自动生成）
│   ├── autosetup.py         一键识别：读账号 / 取学校 / 探测线路
│   ├── c2_boot.py           版本检查与静默更新
│   ├── c2_backend.py        UI 与业务层的适配层
│   ├── route_gen.py         轨迹生成
│   ├── scene_gate.py        小程序场景门控
│   └── …                    配置、日志、进程工具等
├── runtime/        打包与运维脚本（_pack.py / _ref.py / nosport.iss）
├── assets/         图标
├── texts.json      界面文案
└── *.bat           本地启动与打包脚本
```

## 运行要求

- Windows 10/11 x64，已安装并登录微信（需要用到其中的小程序容器）
- 运行源码需要 **Python 3.13**（界面主体 `ui/_qtw_app_v02.pyc` 的 magic 是 `f30d0d0a`，仅 CPython 3.13 能加载）
- 依赖：`PySide6`、`PySide6-Fluent-Widgets`、`requests`、`frida`、`pywin32`（见 `打包.bat`）

启动：`python C_v1.0/ui/qt_entry.py`

## 关于 `ui/_qtw_app_v02.pyc`

界面主体以编译后的 `pyc` 形式提供，由 `ui/qtw_app.py` 用 `marshal.loads` + `exec` 加载。这是历史原因（该文件的源码曾在一次清理中丢失），`runtime/_ref.py` 是同内容的可读反编译参考。

## 说明

- 客户端不保存任何账号密码，不读取浏览器数据，不上传本机文件；对外只与自建服务端通信。
- 客户端只对微信小程序容器进程做本地注入，不修改微信主程序。
- 客户端源码中不含任何服务端密钥；服务端下发的参数统一由服务端持有。

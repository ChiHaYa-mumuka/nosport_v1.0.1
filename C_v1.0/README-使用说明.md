# Nosport C 端 · 使用说明（v1.0）

> 这份文档讲的是**桌面客户端（C）**：它在同学电脑上做什么、启动时按什么顺序跑、出问题看哪里、怎么改文案、怎么打包。
> 服务端（B）的说明在 `../B_v1.0/README-使用说明.md`。

---

## 0. 一句话

C 端是同学电脑上的一个窗口程序：它**借用本机微信里的小程序**（WMPF 进程）读出学号学校，然后跟 B 端配合把一单跑步从头跑完。

```
┌─────────────── 同学的电脑 ───────────────┐
│                                          │
│  微信（小程序 WMPF 进程）                  │
│      ▲ ②frida 注入 hook，读学号/学校       │
│      │                                    │
│  C 端 Nosport.exe ──①启动、登录──────────▶ B 服务端（你的电脑）
│      │                                    │  ▲
│      └──③点"开始跑步"，按 B 的指令逐步推进──┘  │
│                                            └─④B 带签名调学校上游
└──────────────────────────────────────────┘
```

C 端**不碰上游接口、不含任何签名逻辑**（这是硬红线：客户端被打包发出去，里面的东西等于公开）。所有需要签名的请求都由 B 发出。

---

## 1. 目录结构

### 1.1 入口与界面

| 文件 | 作用 |
| --- | --- |
| `启动Qt版.bat` | 双击启动（开发用，需要装 Python） |
| `ui/qt_entry.py` | **真正的入口**：单实例检查 → WMPF 版本预检 → FAQ 预热 → 起 Qt |
| `ui/qtw_app.py` | 全部页面与交互逻辑（**注意：见 §8，这文件目前是加载器**） |
| `ui/qtw_theme.py` | 主题、控件、Logo、机型规则表（`MODEL_RULES`） |
| `ui/qt_worker.py` | 后台线程 + 弹窗桥（跨线程弹框） |
| `ui/ui_port.py` | 端口相关小工具 |
| `ui/_qtw_app_v02.pyc` | **界面代码的编译缓存**（`qtw_app.py` 加载它） |

### 1.2 业务模块（`core/`）

| 文件 | 作用 |
| --- | --- |
| `config.py` | 配置读写（`config.json`）+ 默认值（含 `base = https://b.nosport.run`） |
| `client_v2.py` | HTTP 客户端（`requests.Session`、token 自动续期、错误码转异常） |
| `c2_backend.py` | 业务接口封装（登录、次数、卡密、赠码、机型校验） |
| `c2_boot.py` | 启动三件事：探活、版本策略、拉公告 |
| `autosetup.py` | **读小程序**：注入 → 等回连 → 取出学号/学校 → 写 `config.json` |
| `wmpf_hook.py` | WMPF 注入的**偏移表**（按 flue.dll 版本）+ hook 构建 + 环境检查 |
| `scene_gate.py` | 改写小程序场景、等它回连（带探针，能读到账号就提前结束） |
| `client.py` | CDP 客户端：连上小程序、执行 JS、读账号 |
| `cdp_getcode.py` / `code_tools.py` | 取验证码 / 验证码处理 |
| `route_gen.py` / `splice_route.py` | 生成跑步轨迹 / 拼接路线 |
| `traj_to_txt.py` / `upload_traj.py` | 轨迹转文本 / 上传轨迹 |
| `reset_miniapp.py` | 重置小程序（注入失败时用） |
| `prompts.py` | 弹窗文案与调用桥（`HOOK` / `CLOSE_HOOK`） |
| `texts.py` | 全部可改文案（含远端 FAQ 读取） |
| `accounts.py` / `account_backup.py` | 多账号记忆 / 备份 |
| `pathutil.py` / `procutil.py` | 路径与进程工具 |
| `dev_harness.py` / `fake_run.py` | 开发调试用（假跑步） |

### 1.3 数据与运行时

| 路径 | 内容 |
| --- | --- |
| `config.json` | 本机配置：`base`（B 地址）、`openid`/`studentNo`/学校、上次选择的品牌型号、`wait`（等回连上限） |
| `texts.json` | 可改文案（`ui.*` 与 `faq` 数组） |
| `faq_remote.json` | 从 B 同步下来的 FAQ（有就以它为准） |
| `logs/stdout.log` | 运行日志（**排障第一个看**） |
| `logs/crash.log` | 崩溃堆栈 |
| `assets/` | 图标与 Logo（`nosport_mark.png`、`app_icon.png`、`app_icon.ico`） |
| `rev/` | 注入用的 hook 脚本资源 |
| `dist/Nosport/` | 打包产物（发的就是这个目录打成 zip） |

---

## 2. 启动流程（从上到下就是发生的事）

双击 `Nosport.exe`（或开发时 `启动Qt版.bat`）后：

```
① 单实例检查       已有进程在跑 → 把那个窗口拉到前台，自己退出
② 本地时间闸门     不在 08:00–21:00 → 弹「本程序只在 08:00–21:00 提供服务」，
                   只有【重试】按钮；点重试再读一次本地时间。过点自动进
③ WMPF 版本预检    读本机 flue.dll 版本 → 问 B 的 /api/version 拿 offsets 表
                   ├ 表里有这个版本 → 继续
                   ├ 表里没有 → 弹「微信版本暂未适配」，提示仍然尝试或先等等
                   └ 问不到（没网/B 挂了）→ 放行（不因为网络问题卡住人）
④ FAQ 预热         后台线程拉 B 的 /api/faq 写 faq_remote.json（不拖启动）
⑤ 版本检查         /api/version：低于 min_supported 强制升级；有新版提示
⑥ 公告             /api/notice：普通公告右下角浮条；require_ack 的弹窗，点"我已知悉"回报 B
⑦ 登录态判定       config.json 里有 openid + 学号 → 直接进主界面（不再读小程序）
                   没有 → 进"请先登录"页
⑧ 登录（首次/换号）→ 见 §3
⑨ 主界面           显示剩余次数、已跑次数、今日状态；点大圆「开始跑步」
```

### 2.1 为什么"读过一次就不用再读"

第一次登录成功后，`config.json` 里会存下 `openid`/`userid`/`studentNo`/学校/机型。
以后再启动**直接读缓存登录**（秒进），不再去注入小程序 —— 这是之前"每次都要等 180 秒"的修复。

要强制重读（换号了）：主界面 → 账号 → 退出登录，或删掉 `config.json` 里的 `openid` 等字段。

---

## 3. 登录与注册（最复杂的一段）

点「登录 / 注册」后：

```
1. 提示框（不用点）：在电脑微信里打开「思博特运动」小程序
2. 同时开始做三件事：
   - 注入 hook（把小程序改写成可读状态）
   - 等小程序回连（最多 75 秒，C2_CONNECT_WAIT 可调）
   - 每 2 秒试着读一次账号，读到就立刻结束等待
3. 读到 学号 + 学校 → 关掉提示框 → 进机型确认
4. 机型确认（BrandDialog）：
   - 品牌 + 入网型号（如 vivo / V2353A）
   - 本地正则先过一遍（苹果 A3718、vivo V2353A、小米 M2012K11AC …）
   - 再过 B 的 /api/model/verify（真发一次上游 getHome）
       · 返回 000000 → 通过
       · 返回 000017 → 弹「机型没通过校验」，不让提交
   - 问邀请码（可不填）
5. 提交 /api/auth/wx → 拿到 token → 进主界面
```

**没转正（pending）能做什么**：能登录、能看次数、能跑一次试跑；**兑卡密会被拒**（403 `BINDING_PENDING`），要先在小程序里真跑一单。

**邀请码填错了**：会弹「邀请码不行」，可以选「重填邀请码」重新输入，或「不填了，直接登录」。

---

## 4. 跑步流程（C 端视角）

点大圆「开始跑步」后，C 端只做两件事：**报告状态** 和 **等指令**。

```
C: POST /api/run/report  {step: "..."}     ← 报告"我做到哪了"
B: 返回下一步要做什么（可能要 C 去驱动小程序打卡/取码）
C: GET  /api/run/next    (长轮询 25 秒)     ← 等 B 的下一句话
```

- 真实的上游操作（起跑、打卡、上传、结束）都是 **B 去做的**，C 端只负责"驱动小程序"和"人机交互"。
- 界面上的进度条与阶段文字来自 `report` 的返回。
- **扣次只在上游判定有效之后**发生在 B 端，C 端不用管。
- 想中途放弃：点「中止」→ `/api/run/abort`，次数会退回。
- 一次只能跑一单（B 端有唯一索引），第二单会返回 409 `RUN_ACTIVE`。

---

## 5. 文案怎么改

### 5.1 常见问题（推荐，能热更）

**改 B 端的数据就行，客户端不用动、不用重打包**：

```bash
cd ../B_v1.0
# 编辑 faq.sample.md（## 问题 + 正文，或 Q:/A: 两种写法）
python admin.py faq set --file faq.sample.md
python admin.py faq show          # 复查
```

同学下次启动客户端时会自动同步（日志出现 `[FAQ] 已同步 7 条常见问题`）。
本机想立刻生效：删掉 `faq_remote.json` 重启程序。

### 5.2 界面文案（要重打包）

都在 `texts.json`：

```json
{
  "ui": {
    "app_name": "nosport",
    "start_title": "...", "start_body": "...", "start_ok": "...",
    "quota_zero_title": "...", "login_hint": "...", "run_tip": "..."
  },
  "faq": [ { "q": "...", "a": "..." } ]
}
```

改完 → `python runtime/_pack.py b4` 重新打包。

### 5.3 弹窗与页面里的硬编码文案

在 `core/prompts.py`（弹窗正文）与 `ui/qtw_app.py`（各页面标题/提示）里。
⚠ `qtw_app.py` 现在是加载器，见 §8 —— 要改界面文字得先恢复源码。

---

## 6. WMPF 注入与版本适配（最容易坏的地方）

### 6.1 原理

微信的小程序运行时是 `flue.dll`（WMPF 插件）。C 端用 frida 注入它、改几个开关，才能读出学号和取到验证码。
**每个 flue.dll 版本的内存布局不同**，所以有一张按版本号的偏移表：`core/wmpf_hook.py` 的 `CONFIGS`。

当前：
- `KNOWN_GOOD = 26513`（唯一受支持版本，微信 26134 已被删除）
- 偏移表内容也会通过 `/api/version` 的 `offsets` 字段下发给客户端做预检

### 6.2 微信升级了怎么办（标准流程）

1. 客户端启动会弹「微信版本暂未适配」，日志里也会打印提示。
2. 在**仓库根目录**（`D:\Agent\Work1-Virtual positioning`）跑三条命令算新偏移：
   ```bash
   python tools\locate_fn.py --ref 26513 --tgt <新版本号> --rva 0x2f4d760 --name OnLoadStart
   python tools\locate_fn.py --ref 26513 --tgt <新版本号> --rva 0x3b6a9c0 --name CDPFilter
   python tools\locate_fn.py --ref 26513 --tgt <新版本号> --rva 0xcb331e0 --name CastToJson
   ```
   （`locate_fn.py` 的原理：拿参考版本某函数前 0x600 字节切窗口，在新 dll 里搜唯一命中，投票定函数起点）
3. 把结果写进 `core/wmpf_hook.py` 的 `CONFIGS[<新版本>]`，**先只开 LoadStart** 验证能读到学号，再开 `cdp_filter` 取码。
4. 用真机跑一单验证 → 重新打包 → 登记版本（`admin.py version set`）→ 通知同学更新。
5. 兜底：让同学在微信设置里关掉自动更新，或回退到受支持的插件版本。

### 6.3 WMPFDebugger 是干什么的（不是给 C 端用的）

`github.com/evi0s/WMPFDebugger` 是**开发者在自己电脑上排障**用的工具（Node ≥ 22 + Chrome DevTools 连 CDP 62000 端口）。
- ❌ **不要放进 C 端**：它依赖 Node 运行时、是 GPLv2（并入闭源分发就必须开源整个客户端）、而且只是调试工具。
- ✅ 它的价值是那份 per-version 偏移表（PR #311 补了 26513 等一堆版本），可以用来**交叉验证**我们算出来的偏移对不对。

---

## 7. 打包与发布

### 7.1 打包

在 `C_v1.0` 目录：

```bash
python runtime/_pack.py b4      # b4 是构建号，自己往上加
```

它会：
1. PyInstaller 打成 `dist/Nosport/`（onedir，约 215 MB）
2. 删掉用不到的 Qt 组件（省约 25 MB）
3. 清掉本机调试残留（`logs/`、`config.json`）
4. 附上 `使用说明.txt`
5. 打 zip 到两处：
   - `C_v1.0/AAA_official verion/Nosport-0.2.0-win64-b4.zip`（留档）
   - `../B_v1.0/downloads/…zip`（对外的下载文件）
6. 打印 sha256 和字节数

**构建号一定要往上加**（b3、b4…）：Cloudflare 会缓存 `.zip`，同名文件同学可能下到旧版。

### 7.2 登记版本（让客户端知道有新版本）

```bash
cd ../B_v1.0
python admin.py version set --ver 0.2.0 \
  --url https://b.nosport.run/download/Nosport-0.2.0-win64-b4.zip \
  --sha256 <打包打印的> --size <打包打印的> \
  --policy soft --min-supported 0.1.5 \
  --notes "修了登录等待、加了 FAQ 热更"
```

`policy`：`none` 不提示 / `soft` 提示可跳过 / `force` 强制升级（低于 `min_supported` 自动 force）。

### 7.3 发版检查清单

- [ ] `python runtime/_pack.py bX` 无报错，sha256 记下来
- [ ] `dist/Nosport/Nosport.exe` 双开不重复、能正常登录
- [ ] zip 已到 `B_v1.0/downloads/`
- [ ] 公网直链 200：`curl -I https://b.nosport.run/download/<zip名>`
- [ ] `admin.py version set` 已执行，`admin.py version show` 能看到新地址
- [ ] 网站 `site/index.html` 里的下载链接已换成新文件名
- [ ] 自己下一遍、解压、跑通一单

---

## 8. ⚠ 重要：`ui/qtw_app.py` 目前是"加载器"

**2026-11-24 发生过一次事故**：一个改文件的脚本参数写错，把 `ui/qtw_app.py` 的源码清空了（0 字节），机器上没有备份。

**现在的状态**：
- 界面代码以**编译缓存** `ui/_qtw_app_v02.pyc` 的形式完整保留（行为 100% 一致，程序能正常跑）。
- `ui/qtw_app.py` 是个约 60 行的加载器，负责把那个 pyc 载进来再执行。
- 所以：**改界面文字/布局暂时改不了**，要改就得先把源码重建出来。

**重建方法**（有空再做，约 4–8 小时）：
1. 素材：`runtime/_recovered_pycrefine.py`（反编译得到，2309 行，结构在但少了些表达式语句）
2. 逐函数用 `dis` 把字节码指令序列对齐，补回缺失的语句
3. 每补几个函数就跑一次冒烟：`QTW_SMOKE=1 QT_QPA_PLATFORM=offscreen python ui/qtw_app.py`
4. 全量通过后替换 `qtw_app.py`，删掉加载器逻辑

**能改的**：`texts.json`（界面文案）、`core/*`（业务逻辑）、`ui/qt_entry.py`（入口/单实例/预检）、`ui/qtw_theme.py`（主题与控件样式）、FAQ（远端热更）。
**不能改的**：`ui/qtw_app.py` 里的页面布局与交互细节。

> 教训：改文件前先 `cp 文件 文件.bak-日期`；不要用 `io.open(path, "w", ...)` 在同一句里传可能抛错的参数（它会**先截断再校验**）。这个仓库值得 `git init`。

---

## 9. 排障

| 症状 | 看哪里 | 常见原因 |
| --- | --- | --- |
| 双击没反应 | `logs/stdout.log`、`logs/crash.log` | 缺 VC++ 运行库 / 被杀软拦 |
| 弹「服务端连不上」 | 日志里 `[启动] 版本检查` | B 没开、电脑睡眠、隧道断（让 B 端跑体检） |
| 一直「等待回连」 | 日志 `[scene] … 等回连` | 小程序没开、开的是别的号、WMPF 版本不匹配 |
| 弹「机型没通过校验」 | 日志 `[B] 型号校验 … 000017` | 入网型号填错（去看手机设置→关于手机→型号） |
| 「剩余次数为 0」 | 主界面次数卡 | 真用完了；找管理员加次数或兑卡密 |
| 点开始就跑不动 | 日志 `[GUI] …` / B 端 `logs/access.jsonl` | 上游维护（7:00–22:00 之外不能跑） |
| 任务管理器一堆 `frida-helper` | — | C 端注入残留，B 端电脑上跑 `python -m ops.cleanup --force` 清 |
| 图标还是旧的 R | — | Windows 按 exe 路径缓存图标，换个解压目录就好 |

日志位置：`<Nosport.exe 同目录>/logs/stdout.log`。

---

## 10. 硬红线（别破）

1. **C 端不得含盐、不得含签名逻辑** —— 客户端会被分发，等于公开。
2. **验证码（code）不落盘、不进日志** —— 只在内存里从注入读到、立刻发给 B。
3. **openid 明文只在 B，且加密存储** —— C 端只持有 openid 字符串本身，不落日志。

---

## 11. 还能改进的地方（诚实清单）

| 项 | 现状 | 影响 |
| --- | --- | --- |
| 界面源码 | 只剩 pyc（见 §8） | 不能改布局，只能改文案 |
| WMPF 版本适配 | 靠人工算偏移 + 手写表 | 微信一升级就得重来一遍（1–2 小时） |
| 时间闸门 | 只读本地时间 | 同学改系统时间就能绕过（但跑单还是要 B 同意，B 会校验上游时段） |
| 客户端日志 | 只按天追加，不轮转 | 长期用得手动删 |
| 自动更新 | 只有"提示新版本 + 给下载链接" | 要同学自己下载替换（没做静默更新） |

---

## 附录 · 微信 WMPF 升级后的三条路（2026-11-24 补）

微信的 WMPF 插件（`flue.dll`）每次升级，我们注入用的三个函数地址都会变。应对顺序：

| 优先级 | 做法 | 用户要做什么 | 什么时候用 |
|---|---|---|---|
| ① 服务端热更偏移表 | 算出新版本三个偏移，写进 B 的 `offsets` 表 | **什么都不用做**，下次启动自动适配 | 默认情况（只是地址挪了） |
| ② 客户端提示"暂未适配" | C 启动查 `/api/version` 的 `offsets`，不含当前版本就弹窗给出路 | 等更新 / 回退插件 / 关掉微信自动更新 | 服务端还没算出新偏移时 |
| ③ 发新版客户端 + 强制更新 | 改代码，`admin.py version set --policy force` | 必须重装 | 微信改了函数内部结构，`locate_fn` 也算不出来时 |

### ① 具体操作（不走 ②③ 的关键）

```bat
:: 1. 看现在库里有哪些版本的偏移
python admin.py offsets ls

:: 2. 照 README 的三条 locate_fn 命令，把新版本的三个偏移算出来
python tools\locate_fn.py --ref 26513 --tgt 26600 --rva 0x2f4d760 --name OnLoadStart
python tools\locate_fn.py --ref 26513 --tgt 26600 --rva 0x3b6a9c0 --name CDPFilter
python tools\locate_fn.py --ref 26513 --tgt 26600 --rva 0xcb331e0 --name CastToJson

:: 3. 写进库（客户端下次启动就生效，不用重发安装包）
python admin.py offsets set --wmpf 26600 --json "{\"LoadStartHookOffset\":49600352,\"CDPFilterHookOffset\":62302656,\"CastToJsonHookOffset\":213000000}"
```

> `--rva` 填的是**旧版本**这三个函数的地址（26513 的就是上面那三个），脚本靠它在新 dll 里找对应函数。

### 隧道协议

`runtime/cloudflared-named.yml` 里固定 `protocol: http2`。原因：QUIC（UDP 7844）在校园网/家用 NAT 下会出现
`failed to accept QUIC stream: timeout: no recent network activity`，Cloudflare 边缘随即对客户端返回 502，
表现为「服务端断了」。cloudflared 自己的 precheck 也给出 `suggested_protocol=http2`。

---

## 附录 C：微信 WMPF 版本适配（2026-11-25 扩容到 55 个版本）

### C.1 现在支持哪些版本

`core/wmpf_versions.py` 由 `runtime/_gen_versions.py` 生成，内置 **55 个版本**
（11581 … 25558 共 51 个历史版本、25710/25715 两个 keyed 版本、26134、26513）：

| 来源 | 版本数 | 结构体偏移 | CastToJson | ws url / debug mode |
| --- | --- | --- | --- | --- |
| 上游 WMPFDebugger `addresses.<ver>.json` | 53 | 有（legacy 六项数组换算成三级链） | **没有** | **没有** |
| 本机实测补的 26134 / 26513 | 2 | 有 | 有 | 有 |

换算规则（对 53 个版本逐一验证，全部满足）：

```
LaunchConfigOffsets      = [s0, s1, s2]        # s0 ∈ {56, 64}，s2 恒为 8
RemoteDebugConfigOffsets = [s3, s4]            # s4 恒为 16
SceneOffset              = s5                  # s5 ∈ {456, 488}
s1 - s3                  ∈ {48, 56, 64}        # 随版本单调变大
```

### C.2 历史版本没有 CastToJson / ws url 字段怎么办

- **CastToJson 缺失** → `hook.js` 的 `patchCDPFilter` 自动退回旧式
  `Interceptor.attach` + 返回值嗅探（上游 PR #262 之前的做法），取 code 一般仍可用。
- **ws url / debug mode 缺失** → `hook.js` 里新增 `probeWsUrlField()`：
  在 launch config 前 `0x400` 字节里扫 std::string 两种表示，
  找到能读成 `ws://`/`http://` 的槽位就写 `ws://localhost:9421`；
  debug mode 在 remoteDebugConfig 里找 0/1 小整数槽位写 1。
  **扫不到就只改 scene 并打印原因**，不会崩（旧行为）。
- 这些版本只在某台机器上真的发生过「读不到账号 / 连不上 9421」时才需要现场调；
  平时不用管。

### C.3 服务端热更

`admin.py offsets set` 已把 54 条（不含 26134，微信已删除该插件）写进 `offsets` 表，
`/api/version` 会下发；客户端 `ui/qt_entry.py:_wmpf_precheck()` 启动时
调 `wmpf_hook.merge_remote(offs)` 合并进 `CONFIGS`。
所以微信升级到新版本时，先跑一次客户端看日志里的 `[预检] 已从服务端热更 N 个版本`。

### C.4 真的遇到表里没有的新版本

```bash
# 1) 算出新版本的三个函数地址（仓库根目录）
python tools\locate_fn.py --ref 26513 --tgt <新版本> --rva 0x2F4D760 --name OnLoadStart
python tools\locate_fn.py --ref 26513 --tgt <新版本> --rva 0x3B6A9C0 --name CDPFilter

# 2) 结构体偏移：先拿最近版本的公式估，再在本机验证
#    （改之前先备份：copy core\wmpf_versions.py core\wmpf_versions.py.bak）

# 3) 推给所有客户端（不用重打包）
python admin.py offsets set --wmpf <新版本> --file offsets.json

# 4) 验证：客户端日志出现「已从服务端热更 1 个版本」+ 能读到学号
```

### C.5 生成脚本

```bash
python runtime\_gen_versions.py                     # 用默认路径（%LOCALAPPDATA%\Temp\wmpfd）
python runtime\_gen_versions.py D:\\path\\to\\WMPFDebugger\\frida\\config\\win32
```

脚本会把 53 个版本写成 `core/wmpf_versions.py`，`wmpf_hook.py` 启动时导入并并入
`CONFIGS`（手写的 26134/26513 优先，不会被覆盖）。

### C.6 2026-11-25 事故记录：hook.js 变量重名导致注入全挂

b13 打完发布后，用户装上一登录就报：

```
[wmpf] attach pid 17604 failed: InvalidArgumentError script(line 265):
       SyntaxError: invalid redefinition of lexical identifier
[scene] 等待回连中... 剩余 65s | 待确认 scene: -
```

**根因**：给历史版本补 ws url 回连时，在 `handleOnLoadStart` 函数体里新写的
`const websocketUrl / websocketUrlStringPtr / stringMarker` 与**同一函数下面**
为 new flue builds 写的那三个同名 `const` 撞了。JS 的 `const` 是词法作用域，
同一块内重复声明在**解析阶段**就 SyntaxError，整个脚本一行都执行不到 ——
所以连 scene 都读不到，表现就是"永远等回连"。

**排查办法**（这次就是这么找的）：

```bash
pip install esprima
python -c "
import esprima, io
src = io.open('runtime/_check.js', encoding='utf-8').read()
esprima.parseScript(src)
print('语法 OK')"
```

注意 esprima 1.x 不认识 `??` 运算符（`config.Version ?? config.version`），
校验前临时把它替换成三元表达式即可。

**修法**：legacy 那段全部改成 `_legacyWsUrl / _legacyUrlPtr / _legacyMarker /
_legacyModePtr` 前缀，并把 `probeWsUrlField` 内部的局部变量从 `const` 降级为 `var`。
**结论：以后往 hook.js 里加代码，变量名一律带自己段落的前缀。**

### C.7 2026-11-25 事故记录：legacy 补丁没加版本判断，把 26513 的启动配置写坏

b14 发布后，用户反馈「打开小程序会自己死掉」。日志里没有 SyntaxError、也没有 attach 失败，
因为问题不在语法，而在**写错了内存偏移**。

**根因**：为了给历史版本（11581..25558）补上"回连 9421"，我在 `hook.js` 里写了
`probeWsUrlField()` —— 扫描 launch config 前 0x400 字节，现场探测 ws url 槽位。
但这段代码**没有包在 `if (config.SceneOffsets)` 里**，于是新格式（26513）也走了进来：

1. 探测到的槽位不是已知的 `WebSocketURLStringOffset=648`，写进去等于**覆盖了别的字段**；
2. 写完紧接着一句 `return;`，把原本正确的 `648/748` 写入整段跳过了。

结果：小程序启动配置被写坏 → 一打开就崩；即使不崩，CDP 也连不上。

**修法**：把整段用 `if (config.SceneOffsets) { ... }` 包住，新格式回到原有分支。

**教训**：
- 往已有分支逻辑里插代码，**先确认自己插在哪个版本分支里**，别改完就以为"只在历史版本跑"。
- 探测式写入（"扫内存找槽位再写"）必须限定在**已知不会影响主线**的分支里。
- 这类错误语法检查查不出来，只能靠真机跑一单验证 —— 打包前能跑通就跑通。

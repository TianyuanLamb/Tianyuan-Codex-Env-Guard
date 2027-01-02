# 恬鸢Codex启动网络环境检测

> 曾用名：恬鸢环境守卫
> 版本：v1.11.0
> GitHub：<https://github.com/TianyuanLamb/Tianyuan-Codex-Env-Guard>
> 形态：Tkinter 桌面窗口（不依赖浏览器）＋ 可选本地网页版
> 依赖：Python 3.9+（带 Tkinter）；Pillow 可选；检测时需要能访问 ipwho.is（备用 ipapi.co / ip-api.com）
> 端口：桌面版不占端口；网页版默认 8790（被占用自动顺延，写进 `server/data/run_port.txt`）

## 这是什么

一个打开 Codex 前的小门卫：运行后弹出「恬鸢Codex启动网络环境检测」桌面窗口，先检测当前网络的出口 IP 环境；**环境没问题就自动打开 Codex，环境有问题就拦下、不打开**，并把检测条目和状态列在窗口里。

启动方式：需要打开 Codex 时单独运行，不常驻后台。界面只有「结论卡 + 检测条目」一页。

## 快速开始

在仓库根目录用 Python 运行（IDE 中把 `desktop.py` 设为入口即可）：

```bash
python desktop.py                      桌面窗口版（无控制台可用 pythonw desktop.py）
python desktop.py --dry-run            演练：只检测，不真正打开 Codex
python start.py                        可选网页版（默认 8790，自动开浏览器）
python start.py --port 9000            网页版指定端口
python start.py --dry-run              网页版演练
python start.py --no-browser           网页版不自动开浏览器
```

- 通过 → 自动打开 Codex 桌面版（`OpenAI.Codex` 商店包）。
- 不通过 → 窗口标红，不会打开 Codex；按提示处理后再点「重新检测」。
- Pillow 可选：装了界面表情缩放更平滑，没有也能运行；可用 `python -m pip install -r requirements.txt` 安装。

## 构建

仓库只包含源码，不附带打包脚本或安装程序。用 IDE 打开仓库根目录并运行 `desktop.py` 即可。

如需自行打包成 exe，先安装 PyInstaller，再在仓库根目录执行：

```bash
python -m pip install pyinstaller
pyinstaller --noconsole --name TianYuanEnvGuard --paths server --add-data "web/images;web/images" --hidden-import PIL.ImageTk --icon web/images/favicon.ico desktop.py
```

（Windows 上 `--add-data` 用 `;` 分隔源与目标路径；非 Windows 平台改用 `:`。）

## 检测条目与放行规则

| 条目 | 检查什么 | 状态 | 会不会拦 |
|---|---|---|---|
| 代理环境变量隔离 | 检查用户/系统环境变量里有没有指向本机代理的残留，可点「清理全局代理变量」清理 | 全局干净 / 发现全局残留 / 检查失败 / 未检测到端口 | 不拦，只提醒 |
| 出口 IP 查询 | 依次问 ipwho.is / ipapi.co / ip-api.com 拿出口 IP 与归属地 | 正常 / 失败 | 会 |
| 出口地区支持 | 出口国家/地区是否在已知不支持名单（CN/HK/MO/RU/BY/IR/KP/SY/CU/AF 等，最终以 OpenAI 官方支持列表为准） | 支持 / 不支持 / 未知 | 会 |
| OpenAI 认证端点 | `https://auth.openai.com/.well-known/openid-configuration` 返回 200 | 可达 / 被拒绝 / 不可达 | 会 |
| OpenAI API 端点 | `https://api.openai.com/v1/models` 返回 200 或 401（没带密钥返回 401 属正常，说明端点可达） | 可达 / 被拒绝 / 不可达 | 会 |
| Codex 登录状态 | 读 `%USERPROFILE%\.codex\auth.json`（只读）：令牌在不在、过没过期 | 已登录 / 未登录 / 已过期 / API Key / 读取失败 | 不拦，只影响图标 |
| 系统时区与出口一致 | 系统 UTC 偏移 vs 出口 IP 的时区 | 一致 / 不一致 / 未知 | 不拦，只提醒 |
| 出口稳定性 | 与上一次成功查到的出口对比：IP、国家/地区、运营商、城市 | 与上次一致 / 同地区内变动 / 地区变化 / 首次记录 | 不拦，只提醒 |

**放行 = 出口 IP 查询、出口地区支持、OpenAI 认证端点、OpenAI API 端点四项全过。** 出口稳定性只在本机 `server/data/exit_history.json` 留最近 30 条不同出口，用于提醒：同地区内换 IP 通常正常，同地区内换运营商/城市可能触发验证码，跨地区切换风险更高。

登录状态与图标联动：

| 情况 | 恬鸢图标 |
|---|---|
| 检测中 | 37_检查 |
| 已登录 + 环境通过 | 02_开心 |
| 未登录 + 环境通过 | 04_疑惑 |
| 已登录 + 环境不通过 | 12_抱歉 |
| 未登录 + 环境不通过 | 06_大哭 |

## 界面/能力清单

| 能力 | 说明 |
|---|---|
| 自动体检 | 窗口打开即检测八项；通过且本次启动还没开过 Codex 就自动打开 |
| 代理隔离 | 每次检测与每次打开 Codex（含首次登录/重新登录）前按当前本机代理端口把 8 个代理环境变量只注入 Codex 进程；检测到用户/系统环境变量里的本地代理残留时可点「清理全局代理变量」清理 |
| 拦下 | 出口 IP 查询、出口地区支持、OpenAI 认证端点、OpenAI API 端点任一失败 → 不调用打开；窗口标红列条目与处理建议 |
| 手动重检 | 「重新检测」重跑全部八项；修好网络后通过会自动放行 |
| 出口变化提示 | 对比上次出口：换 IP 但同地区同运营商标「同地区内变动·正常」；换运营商/城市标「同地区内变动」提醒；跨地区标「地区变化」 |
| 手动打开 | 仅环境通过时可点「打开 Codex」；先重检再打开 |
| 表情联动 | 37/02/04/06/12 五张表情图，已缩成 256px 放进 `web/images/` |
| 记录 | 最近一次结果写入 `server/data/latest_check.json`（打包版写到 `%LOCALAPPDATA%\TianYuanEnvGuard\data\`） |
| 界面过渡 | 窗口启动淡入；检测前淡出到「检测中」再淡入，出结果时淡出换内容、趁透明改窗口高度再淡入（smoothstep 缓动，约 12ms 一帧，动画期间临时把系统定时器精度提到 1ms） |
| 启动节奏 | 首帧布局落定后再淡入，淡入结束后才开始网络检测，避免启动时重建界面或线程抢帧 |
| 网页版（可选） | `python start.py` 走浏览器（`/api/check`、`/api/launch`、`/api/cleanup`） |

## 目录结构

```
.
├─ desktop.py              桌面版入口（Tkinter 原生窗口，不依赖浏览器）
├─ start.py                网页版启动器（端口顺延、拉起服务、自动开浏览器）
├─ server/
│  ├─ detect.py            八项检测 + 打开 Codex（只读 auth.json）
│  ├─ proxy_env.py         探测本机代理端口、生成 Codex 进程代理环境、检测/清理全局残留
│  └─ server.py            网页版的 127.0.0.1 本地 HTTP 服务
├─ web/
│  ├─ index.html           网页版单页（无仪表盘）
│  ├─ style.css            网页版样式
│  ├─ app.js               网页版交互
│  └─ images/              emote-*.png（256px）+ icon-256.png + favicon.ico
├─ requirements.txt        可选依赖（Pillow）
├─ .gitignore
└─ README.md
```

运行时会在 `server/data/` 生成检测记录与出口历史，在 `logs/` 写运行日志（均不提交）。

## 数据放在哪 / 安全边界

| 数据 | 位置 | 说明 |
|---|---|---|
| 最近检测结果 | `server/data/latest_check.json` | 只在本机；含出口 IP 与归属地 |
| 出口历史 | `server/data/exit_history.json` | 只在本机；最多 30 条不同出口（时间、IP、地区、运营商） |
| 运行端口 | `server/data/run_port.txt` | 仅网页版；最终端口，管理时照它找 |
| 日志 | `logs/` | `run_*.txt`、`startup_*.txt`、`desktop_error_*.txt` |
| 打包版数据 | `%LOCALAPPDATA%\TianYuanEnvGuard\data\` | 打包 exe 的 `latest_check.json`、`exit_history.json`；兼容读取旧版 `数据\出口历史.json` |
| 打包版日志 | `%LOCALAPPDATA%\TianYuanEnvGuard\logs\` | 打包 exe 的启动异常日志 |
| 读取的 Codex 文件 | `%USERPROFILE%\.codex\auth.json` | **只读**；只取是否登录、到期时间，不打印也不复制令牌 |

- 桌面版不监听任何端口、不发本地 HTTP 请求；网页版服务只监听 `127.0.0.1`，校验 `Host` 与 `Origin`，静态资源 `Cache-Control: no-store`。
- 检测只请求固定几个地址：`ipwho.is`、`ipapi.co`、`ip-api.com`（查出口 IP）与 `auth.openai.com`、`api.openai.com`（探端点），不向别处发数据。
- 打开 Codex 时把 8 个代理环境变量注入 Codex 进程，不写入用户/系统环境变量；直接启动失败时退回系统 `explorer.exe shell:AppsFolder\OpenAI.Codex_2p2nqsd0c76g0!App` 激活。
- 清理全局代理变量只删除用户环境变量里指向本机代理的 8 个代理变量。

## 排错

| 现象 | 原因 | 处理 |
|---|---|---|
| 一直「检测中…」 | 出口 IP 服务或 OpenAI 端点超时（每项最多 6 秒，最多约 6 秒） | 等它跑完；若一直转，检查网络后「重新检测」 |
| 出口地区显示「不支持」 | 出口在 CN/HK/MO 等已知不支持地区 | 把网络切到支持地区（登录和每次使用都保持），再点「重新检测」 |
| 端点显示「被拒绝 403」 | 出口地区被端点拦下 | 换到支持地区的出口再检测 |
| 端点显示「不可达」 | 网络/DNS/代理没走通 | 检查代理与 DNS，确认能访问 `auth.openai.com`、`api.openai.com` |
| 时区显示「不一致」 | 系统时区与出口 IP 所在地区对不上 | 把系统时区改成出口地区时区（只是提醒，不拦） |
| 出口稳定性显示「同地区内变动」或「地区变化」 | 这次的出口 IP 与上次不同 | 同地区内换 IP 通常正常；若频繁换运营商/城市，尽量固定常用出口（只是提醒，不拦） |
| 打不开 Codex | AppID 变了或商店包被移除 | 在开始菜单找「ChatGPT」确认还在；脚本会兜底用 `Get-StartApps` 查 AppID |
| 窗口没弹出来 | Python 没带 Tkinter / 没装 Python 3.9+ | 重装 Python 时勾选 tcl/tk and IDLE；看 `logs/desktop_error_*.txt` |
| 端口 8790 被占（网页版） | 别的程序占用 | 自动顺延到下一个空闲端口；或 `python start.py --port 9000` |
| 历史一直是「首次记录」且没留下文件 | 程序没有写数据目录的权限或被安全软件拦截 | 确认 `server/data`（打包版 `%LOCALAPPDATA%\TianYuanEnvGuard\data`）可写，必要时把程序加入安全软件信任 |
| 代理环境变量隔离显示「发现全局残留」 | 用户/系统环境变量里有指向本机代理的变量 | 点「清理全局代理变量」，清理后重开受影响程序 |
| 代理环境变量隔离显示「未检测到端口」 | 当前没有本机代理端口 | 打开代理软件并设置系统代理/PAC 后重新检测；TUN/全局模式可忽略 |
| 代理环境变量隔离显示「检查失败」 | 读不到用户环境变量或权限被拦 | 用当前用户重新运行并允许读取，再点「清理全局代理变量」 |
| Codex 换了代理端口后连不上，或提示通过系统激活器打开 | 运行中的 Codex 不会更新进程环境，或直接启动失败退回激活器 | 完全退出 Codex 后由守卫重新打开；仍不行改用 TUN/系统代理 |

## 更新记录

- **v1.11.0（2027-01-02）** 新增「代理环境变量隔离」检测条目与「清理全局代理变量」按钮；代理环境变量只在启动 Codex 时注入 Codex 进程，不写入用户/系统环境变量；网页版新增 `/api/cleanup`。
- **v1.9.1（2026-12-27）** 软件改名为「恬鸢Codex启动网络环境检测」（原「恬鸢环境守卫」）：窗口标题、品牌栏、网页版标题与说明同步；沿用原 AppId，旧版可直接覆盖升级并自动清理旧程序文件与旧快捷方式。

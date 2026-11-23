# 百炼 API Key 测试说明

> 适用对象：DASE7506 期末项目组员
> 目的：确认你收到的 API Key 能正常调用项目用的模型 `qwen3.5-flash-2026-02-23`
> 预计用时：10–15 分钟（不含安装 WSL）｜费用：单次测试不到 0.0001 元

---

## 0. 先看这里：Key 的使用规矩

- 你的个人开发 Key **B 已经私聊发给你了**，没收到的话请私聊 B。每人一把，**不要转发**，不要发到群里。
- **不要把 Key 写进代码文件**，也不要提交到 Git 仓库。本说明把 Key 存在 `.env` 文件里，代码从这个文件读取。
- **不要把 Key 粘贴进 ChatGPT、Claude、Copilot 等任何 AI 工具**。截图时记得给 Key 打码。
- 怀疑 Key 泄露时，马上告诉 B，B 会删除旧 Key 并重新发给你。
- 每把 Key 的费用都能在控制台单独查到，请只把它用于本项目。

---

## 1. 准备环境

所有命令都在 **Linux 终端**里运行：

| 你的系统 | 在哪里运行 |
|---|---|
| Windows | WSL2 里的 Ubuntu（22.04 或 24.04） |
| Linux | 系统自带的终端 |
| macOS | "终端"App（命令完全一样，只是配置文件是 `~/.zshrc` 而不是 `~/.bashrc`） |

### 1.1 Windows 用户：先装好 WSL2 和 Ubuntu

如果已经装好，跳到 1.2。

以**管理员身份**打开 PowerShell，运行：

```powershell
wsl --install --web-download -d Ubuntu-24.04
```

- 加 `--web-download` 是为了改从 GitHub 下载。不加的话，国内网络经常报"无法与服务器建立连接"。
- 第一次运行可能只装好 WSL 本体，然后报 `WININET_E_CANNOT_CONNECT`。遇到这种情况，**重启电脑**后再运行一次同样的命令即可。
- 装完会提示设置 Linux 用户名和密码。用户名只能用**小写字母开头**，例如 `wyatt`，不能用数字开头。输入密码时屏幕上不显示字符，这是正常的。

在 PowerShell 里确认安装成功：

```powershell
wsl -l -v
```

能看到 `Ubuntu-24.04`，VERSION 一列是 `2`，就是装好了。

> **注意**：`wsl` 是 Windows 的命令，只能在 PowerShell 里运行。进入 Ubuntu 后（命令行开头变成 `用户名@电脑名:~$`），再输入 `wsl` 会提示找不到。这不是错误，**不要**照提示去运行 `sudo apt install wsl`。

以后打开 Ubuntu 的方法：在开始菜单搜索 **"Ubuntu 24.04"**。

### 1.2 回到 Linux 家目录

```bash
cd ~
```

项目文件都放在 Linux 家目录（`~/`）下，**不要放在 `/mnt/c/...`**（那是 Windows 的 C 盘，读写慢，还容易出权限问题）。

### 1.3 安装基础工具和 uv

```bash
sudo apt update && sudo apt install -y build-essential curl git
```

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

```bash
source ~/.bashrc
```

> macOS 用户跳过第一条 `apt` 命令。如果提示缺少开发工具，运行 `xcode-select --install`。

### 1.4 建测试文件夹和 Python 3.11 虚拟环境

```bash
mkdir -p ~/api-test && cd ~/api-test && uv venv --python 3.11 && source .venv/bin/activate && uv pip install openai python-dotenv
```

成功后，命令行开头会出现 `(api-test)`，表示已经进入虚拟环境。

---

## 2. 保存测试代码

下面整段**一次性复制**，粘贴到终端里（Windows Terminal 里点右键就是粘贴），按回车。它会自动生成 `test_api.py`：

```bash
cat > test_api.py << 'EOF'
import os
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()  # 从当前文件夹的 .env 读取 Key

client = OpenAI(
    api_key=os.environ["DASHSCOPE_API_KEY"],
    base_url="https://ws-39icbt326xynjhbs.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
)
r = client.chat.completions.create(
    model="qwen3.5-flash-2026-02-23",
    messages=[{"role": "user", "content": '用JSON回答：{"ok": true}'}],
    response_format={"type": "json_object"},
    seed=1,
    extra_body={"enable_thinking": False},
)
print("模型名:", r.model)
print("思考内容:", getattr(r.choices[0].message, "reasoning_content", None))
print("回答:", r.choices[0].message.content)
print("用量:", r.usage)
EOF
```

检查文件是否写好：

```bash
cat test_api.py
```

> 代码说明：
> - `base_url` 是项目在百炼**北京地域**业务空间的专属地址。不要换成网上教程里常见的 `dashscope.aliyuncs.com`，那个旧域名已经进入维护状态。
> - `enable_thinking: False` 用来**关闭思考模式**。Qwen3.5 默认会开启思考，产生大量额外的输出 token，费用会暴涨。项目里所有调用都必须关掉。

---

## 3. 把 Key 存进 `.env`

确认当前在 `~/api-test` 文件夹里，然后运行下面这一行：

```bash
read -s -p "粘贴 Key 后按回车: " K && printf 'DASHSCOPE_API_KEY=%s\n' "$K" > .env && chmod 600 .env && unset K && echo && echo "已保存"
```

运行后终端会提示"粘贴 Key 后按回车"。**右键粘贴 B 私聊发给你的完整 Key**，按回车。屏幕上不会显示 Key，这是正常的。

- 这样 Key 只存在 `.env` 文件里，不会出现在屏幕上，也不会留在命令历史里。
- `chmod 600` 让只有你自己能读这个文件。
- 粘贴时要**粘贴完整的 Key**（以 `sk-ws-` 开头），不要自己先打 `sk-ws-` 再粘贴，否则会变成 `sk-ws-sk-ws-...`。

检查是否保存正确（只显示前 6 位和长度）：

```bash
awk -F= '/^DASHSCOPE_API_KEY/{print substr($2,1,6), "长度", length($2)}' .env
```

应该显示 `sk-ws- 长度 xx`，长度和 B 发给你的 Key 一样。如果明显偏长，多半是重复粘贴了，重新运行一遍上面那行命令即可（会覆盖旧内容）。

> 正式开发时，项目仓库里也用同样的 `.env` 文件，它已经写进 `.gitignore`，不会被提交。到时把这个文件复制过去就行。

---

## 4. 运行测试

确认命令行开头有 `(api-test)`，然后运行：

```bash
python test_api.py
```

### 正确的输出

```
模型名: qwen3.5-flash-2026-02-23
思考内容: None
回答: {"ok": true}
用量: CompletionUsage(completion_tokens=5, prompt_tokens=23, total_tokens=28, ...)
```

逐项检查：

| 检查项 | 应该是 | 说明 |
|---|---|---|
| 模型名 | `qwen3.5-flash-2026-02-23` | 锁定的快照版本 |
| 思考内容 | `None` | 思考模式已关闭 |
| 回答 | `{"ok": true}` 之类的 JSON | JSON 模式正常 |
| 用量 | 有 `prompt_tokens`、`completion_tokens` 等数字 | 能记录 token 用量 |

**四项都对，就说明你的 Key 可用。**输出 token 只有个位数，也说明思考模式确实关掉了。

---

## 5. 常见报错

| 报错 | 原因 | 怎么办 |
|---|---|---|
| `KeyError: 'DASHSCOPE_API_KEY'` | 当前文件夹里没有 `.env`，或者 `.env` 里没有这一行 | 运行 `cd ~/api-test`，再做一遍第 3 步 |
| `ModuleNotFoundError: No module named 'openai'` 或 `'dotenv'` | 没进虚拟环境，或少装了包 | 运行 `cd ~/api-test && source .venv/bin/activate && uv pip install openai python-dotenv` |
| `401` / `Invalid API-key` | Key 粘错了，或者重复粘贴、多了空格 | 用第 3 步的检查命令看长度，再重新保存一遍；还不行就联系 B |
| `404` / `model not found` | 模型名被改错 | 检查代码里的 `model=` 那一行 |
| `429` / `Throttling` | 短时间内请求太多 | 等一分钟再试 |
| "思考内容"打印出一大段文字 | 思考模式没关掉 | 检查 `extra_body` 那一行，**立即告诉 B** |
| 连接超时 / `Connection error` | 网络问题 | 运行 `curl -I https://www.aliyun.com` 看能不能上网；开着代理的话，试试关掉代理再运行 |
| `uv: command not found` | uv 装好后没刷新配置 | 运行 `source ~/.bashrc`，或者重开终端 |

遇到表里没有的报错，把完整输出**截图**（Key 打码）发给 B。

---

## 6. 下次再测试

Key 已经存在 `.env` 里，不用再输入。重新打开终端后运行：

```bash
cd ~/api-test && source .venv/bin/activate && python test_api.py
```

---

## 7. 测试通过后

在群里回复一句"**API 测试通过**"就行，**不用发截图**（避免不小心把 Key 露出来）。

`~/api-test` 文件夹只用来做这次测试，可以保留，以后随时用来检查 Key 还能不能用。正式代码会放在组里的 Git 仓库中。

> **关于模型名**：现在到 11/28 冻结前，开发、调参和冒烟都用快照 `qwen3.5-flash-2026-02-23`。冻结后（正式运行期间），个人开发调试请改用自动更新版 `qwen3.5-flash`，不要占用快照的限流额度。

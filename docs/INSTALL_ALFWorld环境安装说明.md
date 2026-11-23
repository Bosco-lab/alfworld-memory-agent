# ALFWorld 文本环境统一安装说明（Ubuntu 22.04 / 24.04 + `uv` + Python 3.11）

> **适用对象**：全组成员（A 赵景春、B 孟伟韬、C 何家绍、D 吴浩楠、E 张中天）
> **版本锁定（方案 5.1 节）**：`Python 3.11` ｜ `alfworld==0.4.2` ｜ `textworld==1.7.0` ｜ `fast-downward-textworld==20.6.4`
> **核心铁律**：由于 TextWorld 底层依赖 Linux C/C++ 编译环境且高频读取小文件，**必须在 WSL2 或 Ubuntu 虚拟机（22.04 / 24.04）中运行**，且代码仓库与数据包**必须放在 Linux 本地文件系统（`~/`）下**，严禁放在 Windows 挂载盘（`/mnt/c`）或虚拟机共享文件夹（`/mnt/hgfs`、`/media/sf_*`）下。

---

## 一、前置准备（WSL2 或 Ubuntu 虚拟机二选一）

- **情况 A（已有 Ubuntu 22.04 / 24.04 虚拟机或原生系统）**：直接打开 Ubuntu 终端进入**第二节**。

- **情况 B（Windows 11 尚未安装 Linux 环境）**：以管理员身份打开 Windows PowerShell，执行以下命令安装 WSL2（Ubuntu 24.04）：

  ```powershell
  wsl --install -d Ubuntu-24.04
  ```

  安装完成后重启电脑，从开始菜单打开 `Ubuntu 24.04` 设置用户名和密码，即可进入终端。

---

## 二、五步完成环境与数据包安装（直接复制粘贴）

打开 Ubuntu 终端，按顺序执行以下 5 段命令：

### 第 1 步：安装 Linux 底层 C/C++ 编译依赖

`textworld` 和 `fast-downward` 在安装时需要编译本地 C/C++ 扩展，必须先安装系统编译工具链：

```bash
sudo apt update && sudo apt install -y \
    build-essential \
    python3-dev \
    libffi-dev \
    libssl-dev \
    cmake \
    git \
    curl \
    wget \
    unzip \
    tmux \
    rsync
```

### 第 2 步：安装轻量级环境管理工具 `uv`

无需安装庞大的 Anaconda，也不会污染 Ubuntu 系统自带的 Python：

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc

# 验证 uv 已生效
uv --version
```

### 第 3 步：创建项目目录与 Python 3.11 虚拟环境

```bash
# 在 Linux 主目录下创建工作目录（若后续 clone 团队仓库，直接在 ~ 下 git clone 即可）
mkdir -p ~/alfworld-memory-agent
cd ~/alfworld-memory-agent

# 使用 uv 自动拉取独立的 Python 3.11 并创建 .venv 虚拟环境
uv venv .venv --python 3.11
source .venv/bin/activate

# 确认当前 Python 版本为 3.11.x
python --version
```

### 第 4 步：安装锁定版本的 ALFWorld 及项目依赖

> **注意**：Ubuntu 24.04 默认自带 GCC 13，编译旧版 C 扩展时检查较严，因此下面加上了 `CFLAGS` 兼容参数，确保在 Ubuntu 22.04 和 24.04 上都能一次编译通过。

```bash
# 1. 先安装基础构建依赖
uv pip install setuptools wheel cython numpy

# 2. 安装方案锁定的三个核心包
CFLAGS="-Wno-error=incompatible-pointer-types -Wno-error=implicit-function-declaration" \
uv pip install textworld==1.7.0 fast-downward-textworld==20.6.4 alfworld==0.4.2

# 3. 安装 API 调用、配置解析、统计检验与分词计数依赖
uv pip install openai pyyaml tqdm matplotlib scipy pandas transformers psutil
```

*(注：团队仓库已提交 `requirements.lock`，也可直接执行 `uv pip install -r requirements.lock`)*

### 第 5 步：配置环境变量并下载 ALFWorld 游戏数据包

```bash
# 1. 创建数据存放目录（必须放在 ~/ 下，预留约 5GB 空间）
mkdir -p ~/alfworld_data
export ALFWORLD_DATA=$HOME/alfworld_data

# 2. 将环境变量永久写入 ~/.bashrc（下次打开终端自动生效）
grep -qxF 'export ALFWORLD_DATA=$HOME/alfworld_data' ~/.bashrc || echo 'export ALFWORLD_DATA=$HOME/alfworld_data' >> ~/.bashrc

# 3. 下载 json_2.1.1 与 json_2.1.2_tw-pddl 数据集
alfworld-download
```

---

## 三、一键验收测试（全员必跑）

安装和数据下载完成后，在激活 `.venv` 的状态下运行以下验证脚本。如果最后输出 `ALL CHECKS PASSED!`，说明你的环境已 100% 达标：

```bash
cd ~/alfworld-memory-agent
source .venv/bin/activate

python -c "
import os, sys, textworld
from importlib.metadata import version
from glob import glob
from alfworld.agents.environment.alfred_tw_env import AlfredDemangler, AlfredInfos

alf_ver = version('alfworld')
tw_ver = version('textworld')
fd_ver = version('fast-downward-textworld')

print('1. Python version:', sys.version.split()[0])
assert sys.version_info[:2] == (3, 11), 'Python 版本必须为 3.11!'
print('2. ALFWorld version:', alf_ver)
assert alf_ver == '0.4.2', 'alfworld 版本必须为 0.4.2!'
print('3. TextWorld version:', tw_ver)
assert tw_ver == '1.7.0', 'textworld 版本必须为 1.7.0!'
print('4. fast-downward-textworld version:', fd_ver)
assert fd_ver == '20.6.4', 'fast-downward-textworld 版本必须为 20.6.4!'

data_dir = os.environ.get('ALFWORLD_DATA', '')
assert os.path.isdir(data_dir), 'ALFWORLD_DATA 目录不存在!'

train_games = sorted(glob(os.path.join(data_dir, 'json_2.1.1', 'train', '*', '*', 'game.tw-pddl')))
seen_games = sorted(glob(os.path.join(data_dir, 'json_2.1.1', 'valid_seen', '*', '*', 'game.tw-pddl')))
unseen_games = sorted(glob(os.path.join(data_dir, 'json_2.1.1', 'valid_unseen', '*', '*', 'game.tw-pddl')))
print(f'5. Game files found -> train: {len(train_games)}, valid_seen: {len(seen_games)}, valid_unseen: {len(unseen_games)}')
assert len(train_games) == 3553 and len(seen_games) == 140 and len(unseen_games) == 134, '数据包局数不完整!'

request_infos = textworld.EnvInfos(won=True, admissible_commands=True, extras=['gamefile'])
env = textworld.start(train_games[0], request_infos, wrappers=[AlfredDemangler(shuffle=False), AlfredInfos])
state = env.reset()
adm = [c for c in state.admissible_commands if c != 'help']
print('6. First game loaded successfully! Initial admissible commands count:', len(adm))
print('   Sample observation:', state.feedback.splitlines()[0] if state.feedback else '')
env.close()
print('\n=== ALL CHECKS PASSED! 环境与数据包验证通过 ===')
"
```

---

## 四、数据包逐文件 `sha256` 一致性核对

为保证全组每台机器上的游戏文件完全一致，A（赵景春）会生成 `configs/tasks/data_sha256.txt` 提交到仓库。其他成员拉取仓库后，运行以下命令核对：

```bash
(cd "$ALFWORLD_DATA" && sha256sum -c ~/alfworld-memory-agent/configs/tasks/data_sha256.txt --quiet) && echo "SHA256 全部一致！"
```

---

## 五、常见问题排查（FAQ）

1. **每次新开终端怎么进入环境？**

   ```bash
   cd ~/alfworld-memory-agent
   source .venv/bin/activate
   ```

2. **`alfworld-download` 下载中途因网络问题断开怎么办？**

   - 直接重新运行 `alfworld-download` 即可，或者由已下载完成的成员（A 赵景春）将 `~/alfworld_data` 打包发到群文件，解压到 `~/alfworld_data` 后跑第 四 节的 `sha256sum -c` 校验即可。

3. **Ubuntu 虚拟机桌面自动黑屏休眠导致实验中断怎么关？**

   - 在 Ubuntu 桌面终端执行：

     ```bash
     gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing'
     gsettings set org.gnome.desktop.session idle-delay 0
     ```

4. **如何在 Windows 11 的 VS Code 中连接 Ubuntu 虚拟机写代码？**

   - 在 Ubuntu 虚拟机中安装并启动 SSH 服务：`sudo apt install -y openssh-server && sudo systemctl enable --now ssh`
   - 查看虚拟机 IP：`ip -4 addr show | grep inet`
   - 在 Windows VS Code 安装 **Remote - SSH** 插件，连接 `<你的Ubuntu用户名>@<虚拟机IP>`，然后打开 `~/alfworld-memory-agent` 文件夹即可。

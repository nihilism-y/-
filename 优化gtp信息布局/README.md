# 对话圆点 · chat-dots

想在长对话里找回上次发的截图或文档？找到左侧的红点，把鼠标移上去确认内容，再点一下就能跳回那条消息。

[对话圆点](./chat-dots/SKILL.md) 是一个用于 Windows 版 ChatGPT 桌面应用的 Codex Skill。它在原来的消息导航短线上显示一列更大的圆点，保留原生的悬停预览和点击跳转。关闭后即可恢复原来的短线。

## 圆点怎么看

| 颜色 | 含义 | 鼠标移上去会看到什么 |
| --- | --- | --- |
| 灰色 | 普通消息 | 当时发出的提问 |
| 🔴 红色 | 带附件的消息 | 提问、附件名称和可用的内容预览 |
| 🟢 绿色 | 当前正在阅读的位置 | 当前消息的预览，有附件时也能查看附件 |

**绿色优先。** 如果正在看一条带附件的消息，圆点会显示为绿色。滚动到另一条消息后，原来的点就会变回红色。

悬停时圆点会放大。附件卡片可以显示图片缩略图、PDF 首页、Word（`.docx`）文字摘录、Excel（`.xlsx`）前几行、PowerPoint（`.pptx`）首页文字，以及 TXT、Markdown、CSV 等文本片段。附件较多时，把鼠标移到卡片上，滚动滚轮查看更多内容。

## 安装

请使用 **Windows 版 ChatGPT 桌面应用**，并确认当前对话支持 Codex Skill、有本地会话记录，且左侧能看到消息导航短线。网页版和手机端不适用。附件卡片需要系统装有微软雅黑字体。

### 1. 准备 Python

安装 Windows 版 [Python](https://www.python.org/downloads/windows/) 3.10 或更高版本，保留 Tcl/Tk 和 `pythonw.exe`。打开 PowerShell，逐行运行以下命令。确认第一行显示的版本至少为 3.10，最后一行输出 `OK`。

```powershell
python --version
python -m pip install numpy pillow pymupdf
python -c "import tkinter, numpy, PIL, pymupdf; print('OK')"
```

### 2. 安装 Skill

**推荐在 Codex 对话中安装。** 复制下面这句话发送给 Codex。

```text
请用 $skill-installer 从 GitHub 仓库 nihilism-y/- 的 main 分支安装「优化gtp信息布局/chat-dots」目录下的 Skill。
```

如果想手动安装，按以下步骤操作。

1. [下载仓库 ZIP](https://github.com/nihilism-y/-/archive/refs/heads/main.zip) 并解压，打开其中的 `优化gtp信息布局` 文件夹。
2. 在文件资源管理器地址栏输入 `%USERPROFILE%\.codex\skills` 并回车。如果设置过 `CODEX_HOME`，就打开该目录下的 `skills` 文件夹。没有 `skills` 文件夹时可以新建一个。
3. 把整个 `chat-dots` 文件夹复制进去。确认能直接看到 `skills\chat-dots\SKILL.md`，同级还有 `agents` 和 `scripts` 两个文件夹。

## 开启与关闭

安装完成后，在左侧已有多条导航短线的本地对话里发送开启指令。

| 操作 | 发送给 Codex 的话 |
| --- | --- |
| 开启 | `用 $chat-dots 把这条对话左边的短线显示成圆点。` |
| 关闭 | `用 $chat-dots 关闭对话圆点，恢复原来的短线。` |

让 ChatGPT 窗口保持在前台，等短线变成圆点。把鼠标移到一个红点上查看附件，再点击圆点，确认能跳回对应的提问。切换本地对话时，圆点会跟随更新。关闭这个 ChatGPT 窗口后，下次需要重新开启圆点。

## 常见问题

### 安装后找不到 `chat-dots` 怎么办？

确认文件路径以 `skills\chat-dots\SKILL.md` 结尾，避免多套一层解压目录。重新打开桌面应用，再发送开启指令。

### 为什么启动时提示“请从有本地记录的对话中启动圆点”？

启动脚本需要 Codex 提供当前对话标识 `CODEX_THREAD_ID`。请在有本地记录的对话里发送开启指令，普通 PowerShell 窗口通常没有这个标识。

### 为什么还是短线？

确认 ChatGPT 窗口在前台，左侧导航没有被遮挡。对话太短或界面布局变化时，程序可能无法识别短线。可以切换到一条较长的对话再试。

### 有附件却没看到红点？

先滚动到别的消息，看看原来的绿点是否变红。长对话只显示部分导航时，程序可能暂时无法把圆点和消息一一对应。把鼠标移到圆点列上，滚到顶部或底部，帮助程序重新定位。

### 为什么只显示文件名？

本机找不到原文件、文件格式不支持或预览读取失败时，仍会显示附件名称。PDF 首页预览还需要在运行 Skill 的 Python 环境里安装 `pymupdf`。

## 本地数据与隐私

圆点程序会读取当前对话的本地记录，按需读取附件，并在内存中识别窗口区域的像素。它不修改 ChatGPT 客户端文件，不保存屏幕截图，也不会自行上传聊天内容或附件。运行状态保存在 `%LOCALAPPDATA%\ChatDots\active.json`，其中含有对话标识，请勿公开分享。

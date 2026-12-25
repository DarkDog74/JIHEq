# JIHEq Windows x64 发行版

适用于 Windows 10/11 x64，需系统自带的 .NET Framework 4.8。无需另装 Python、Node.js 或 Docker。建议工作目录所在磁盘预留 1 GB 供首次展开，另为材料和报告预留空间。程序未做代码签名，请核对来源与 SHA-256。

## 启动与退出

1. 双击 JIHEq-2026.12.16-r2-win-x64.exe。当 config.ini 没有指定工作目录时，会弹出文件夹选择窗口。选择本机可写的专用文件夹，如 E:\稽核系统。程序将选择保存到 EXE 旁的 config.ini。
2. 在启动窗口为本机管理员 admin 设置密码，长度为 12 至 256 个字符，输入时不回显。重复输入确认。
3. 浏览器会自动打开 http://127.0.0.1:8770/chuilei/jihe/ 。使用 admin 和上一步设置的密码登录。仅监听本机。端口被占用时可在启动前设置环境变量 JIHE_PORT。
4. 需要模型的检查和结果分析，请在“系统工具 → 模型配置”中设置服务地址、模型与密钥并测试。使用模型会将相关内容发送到配置的服务。旧版 Office 文件的转换可能需要 LibreOffice，使用外部解析服务的功能需另行配置对应服务。
5. 服务运行时请保留启动窗口。待任务完成后，在窗口中按 Ctrl+C 退出。下次双击同一文件即可启动。

账号、上传材料、稽核历史和模型配置保存在工作目录的 data 文件夹中，不会自动导入原开发环境的数据。备份前请退出工作台。数据可能包含密钥和业务材料，请妥善保管。

## 更改工作目录

升级旧版请先关闭原工作台并备份数据。若要沿用原 EXE 账号、配置和历史报告，选择 %LOCALAPPDATA%\JIHEq 本身，不要选里面的 data。新目录对应独立数据，不自动迁移旧记录，尤其不要在启动时把旧版原目录移动到其他磁盘。替换 EXE 时保留已保存的 config.ini。

工作目录中 app-版本标识 存放程序及运行时，data 存放业务数据，logs 存放启动记录，temp 存放程序临时文件。选择较短的路径以减少 Windows 长路径问题。请勿使用多人可写的共享目录。

使用 UTF-8 编辑 EXE 同目录下的 config.ini。例如

~~~ini
[system]
work_dir=E:\稽核系统
port=8770
auto_open_browser=true
~~~

相对路径以 EXE 所在目录为起点。work_dir 留空则首次启动选择并保存，取消选择会退出。EXE 所在目录无法写入时，仍可使用所选目录，但不能自动记住。端口设置以 JIHE_PORT 环境变量优先。

在 EXE 所在文件夹打开 PowerShell，可按需运行下列命令之一。

~~~powershell
# 仅本次指定目录，不改写已保存的选择
.\JIHEq-2026.12.16-r2-win-x64.exe --work-dir "E:\稽核系统"
# 重新选择并保存目录
.\JIHEq-2026.12.16-r2-win-x64.exe --choose-dir
# 仅本次不自动打开浏览器
.\JIHEq-2026.12.16-r2-win-x64.exe --no-browser
~~~

## 从源码构建

在 Windows x64 项目根目录使用 Python 3.12 的 .venv，安装项目运行依赖，确保 RapidOCR 模型已准备好。构建脚本读取 Git 已跟踪的应用文件和 frontend/dist，新增前端产物需先加入 Git。使用干净的专用虚拟环境，避免把其他环境中的包带入发行版。

```powershell
uv pip install --python .venv/Scripts/python.exe --target output/win-deps --no-deps onnxruntime==1.23.2 flatbuffers protobuf packaging coloredlogs humanfriendly sympy mpmath
.venv/Scripts/python.exe windows/build.py outputs/JIHEq-2026.12.16-r2-win-x64.exe
```

生成的 EXE 包含启动器、前端、后端、解析器和独立运行时。配套 .sha256 文件用于校验。

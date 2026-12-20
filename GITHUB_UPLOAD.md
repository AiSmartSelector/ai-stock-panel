# GitHub 发布与维护指南

这份指南给项目维护者使用。项目开发目录包含本地数据库、缓存和加密指标运行包，首次发布和后续更新都应从发布白名单生成干净副本。

## 发布前检查

1. 在 GitHub 创建一个空仓库。仓库名可以使用 `ai-stock-panel`，初始化时不要勾选 README、许可证或 .gitignore。
2. 选择仓库可见性。第一次发布建议先使用 Private，检查文件和页面后再改为 Public。
3. 确认 GitHub 账号已经在本机登录。可以使用 Git Credential Manager 的浏览器授权，不要把密码或个人访问令牌写入脚本。
4. 在项目根目录运行打包检查。

```powershell
python jobs/build_release.py
python -m unittest discover -s tests
node --check static/app.js
node --check static/stock-terminal.js
```

打包脚本只会收集白名单文件到 `dist/market-panel.zip`。开发目录中的 `data/`、`.env`、`private/`、旧的 Git 历史和临时构建物不会进入发布包。

## 第一次上传

把发布包解压到一个新的目录。这个目录应当只用于 GitHub 公共仓库，不要直接在原开发目录执行 `git add .`。

```powershell
New-Item -ItemType Directory -Force ..\ai-stock-panel-public
Expand-Archive -Path dist\market-panel.zip -DestinationPath ..\ai-stock-panel-public -Force
Set-Location ..\ai-stock-panel-public

git init -b main
git config user.name "你的 GitHub 昵称"
git config user.email "你的 GitHub 邮箱"
git add -- .env.example .gitignore README.md GITHUB_UPLOAD.md LICENSE app.py requirements.txt jobs providers licensed static templates strategies tests .github
git status
git commit -m "docs: prepare initial public release"
git remote add origin https://github.com/你的用户名/ai-stock-panel.git
git push -u origin main
```

第一次执行 `git push` 时，按系统提示完成 GitHub 登录。仓库地址中的中文占位符必须替换成真实用户名。

推送前请在 `git status` 中确认没有出现以下内容：

- `.env`、API Key、数据库和会话文件
- `data/`、`.venv/`、`dist/` 或 `private/`
- 个人截图、浏览器存储和本机日志
- 旧仓库历史或与项目无关的文件

## 后续维护

在开发目录完成修改后，先重新运行测试，再生成新的发布副本。第一次上传后请保留公共仓库目录中的 `.git` 历史，更新时不要删除它。建议每个功能使用一个小提交，提交信息写清楚改动目的。

```powershell
python jobs/build_release.py
Expand-Archive -Path dist\market-panel.zip -DestinationPath ..\ai-stock-panel-public\_release -Force
Set-Location ..\ai-stock-panel-public
git pull --ff-only
robocopy _release . /E /XD .git _release
Remove-Item -Recurse -Force _release
git add -- .env.example .gitignore README.md GITHUB_UPLOAD.md LICENSE app.py requirements.txt jobs providers licensed static templates strategies tests .github
git diff --cached --check
git commit -m "feat: describe the change"
git push origin main
```

首次发布也可以在原开发目录直接运行 `python jobs/publish_github.py`。这个维护脚本不属于公开发布包，公开仓库使用前面的常规 Git 命令。脚本默认只生成并检查 `dist/github-public`，加上 `--push https://github.com/你的用户名/ai-stock-panel.git` 才会推送。它会拒绝有未提交改动的发布目录，也不会强制覆盖远端历史。

如果你直接在 GitHub 网页编辑过 README 或其他文件，应先执行 `git pull --ff-only`，确认变更后再合并。不要使用 `git push --force` 覆盖远程历史。

## 日常发布节奏

- 修复 bug 后增加回归测试
- 每次发布前更新 README 的功能和限制说明
- 在 GitHub 的 Releases 页面用版本号发布，例如 `v0.1.0`
- Release 说明写出新增功能、修复内容和已知限制
- 定期检查公开数据接口变化与依赖版本
- 发现 API Key、数据库或隐私数据误提交时，立即撤销凭据并清理 Git 历史

## 许可证和第三方内容

公开前请确认指标运行包、图片、策略文本和第三方依赖分别具备可发布授权。仓库中的自有工作台和基础策略源码使用 MIT License，`licensed/` 下的加密指标运行包不随该许可证授权。没有明确授权的文件不要上传。

## 公开仓库的功能边界

普通行情、基础策略、账户和自选股可以独立运行。每日早盘、每日复盘和增强指标属于可选能力，需要用户自行配置模型凭据或本地运行包。README 没有把某个外部平台写成项目运行前提，但应用中的可选模型适配器仍应按实际服务条款使用。

加密指标在用户设备上执行，能提高源码保护和使用门槛，但无法阻止有经验的用户修改本地客户端。它不适合作为唯一的收费或授权控制。

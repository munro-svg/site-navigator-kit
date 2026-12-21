# Site Navigator Kit · 网站导航助手

把“我想办什么”连接到“去哪个页面”。适合图书馆、大学办事大厅、公共服务站与产品文档。独立项目，与示例网站无隶属关系。

| 想做什么 | 从哪里开始 |
| --- | --- |
| 体验免费导航 | 用下面的命令生成离线网页和 Chrome 工具栏弹窗 |
| 用 Codex 为新网站开发导航 | 安装 [build-site-navigator](skills/build-site-navigator/SKILL.md) |
| 学习如何接入生成式问答 | 参考 [图书馆 Python 后端和悬浮插件](examples/pku-library/README.md) |

## 先试一次

下载仓库并解压，在仓库根目录运行。只需要 Python 3.10 或更新版本。

```sh
python skills/build-site-navigator/scripts/build.py skills/build-site-navigator/references/python-docs.json dist/demo
```

打开生成的 `dist/demo/index.html`，输入“怎么创建虚拟环境？”或“读写 JSON”。也可访问 `chrome://extensions/`，开启开发者模式，加载已解压的 `dist/demo` 文件夹，然后点击扩展图标。搜索在本地运行，点击链接才访问来源。生成器保留已有目录，重新生成时换一个新目录名。

## 用 Codex 适配自己的网站

把 `skills/build-site-navigator` 整个目录复制到 `~/.codex/skills/`，或放入项目的 `.agents/skills/`，重新启动 Codex。Windows 的默认个人目录是 `%USERPROFILE%\.codex\skills\`。也可以直接指向仓库里的 SKILL.md。

> 使用 $build-site-navigator，为 https://docs.python.org/zh-cn/3/ 做一款中文导航。先支持环境安装、虚拟环境和 JSON 文件读写。逐页核实链接，生成离线网页与 Chrome 弹窗，包含自然问法和无结果测试。不要调用付费 API。

迁移时替换目标网址、语言与任务列表。技能指导 Codex 整理真实页面、区分稳定事实和动态信息、创建清单、构建和验证。它不会自动镜像整站。也可以按[示例数据](skills/build-site-navigator/references/python-docs.json)手工编写清单后运行生成器，无需安装 Codex。加上 `--check` 可用 Node.js 18+ 运行首位结果测试。

## 两种运行方式

**离线版**使用标题、典型任务和字符二元组匹配，输出可追溯的页面和已核实说明。无需后台、账号或模型密钥。清单会被打包，勿放入私人信息或需授权才能阅读的材料。

**AI 参考实现**提供多轮提问、语义检索、重排、正文引用、开放时间读取、流式停止和重试、壁纸、反馈撤销与批次分析。示例后端由使用者自行运行并配置 API，调用可能收费。本项目不提供共享服务器。迁移时可参考[增强版说明](skills/build-site-navigator/references/ai.md)。

## 许可

[MIT](LICENSE) 适用于本仓库原创代码与文档。引用的第三方站点、商标和页面内容归原权利人。请遵守目标网站的使用规则，公开分发前核对资料的使用权限和时效。

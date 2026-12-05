# 本机启动与升级

**Mac** 在解压后的 `drc_data_governance_hub` 文件夹打开终端，运行以下命令。启动器会显示实际监听的网址。8080 已被占用时会选用后续可用端口。

```bash
bash start_mac_linux.sh
```

Windows 可双击 `start_windows.bat`。首次启动需要 Python 3.10 或更新版本，并能安装 `requirements.txt` 中的依赖。安装包带有已核验的示例数据库。本包已包含你原有的公司模型配置。解压后直接运行启动脚本，模型设置中可测试连接。

## 保留现有研究工作

如在旧版保存过自己的研究数据、图表、看板、指标或审核意见，先停止旧服务，复制一份完整旧目录作为备份。将备份中的 `.env`、`data/drc_research.db` 和 `data/p4_raw_docs/` 复制到单独解压的新版目录，如已有 `data/model_preferences.json` 也一并复制。保留原目录以便回退。在新目录启动一次，平台会补充来源关系并更新旧审核模板。实际人员提交的审核记录与自建图表保存在原数据库中。

随包的 400 题参考结果以交付数据库为基准。采用自己的数据库时，应在这个库上重新生成并冻结参考结果，再评测。数据库版本不一致时页面中的历史分数仅适用于对应快照。在项目根目录、用启动器创建的虚拟环境执行以下命令。

```bash
.venv/bin/python scripts/generate_golden_qa.py
.venv/bin/python scripts/run_eval_benchmark.py --governed-only --workers 4 --max-seconds 1800 --reset
```

Windows 将 `.venv/bin/python` 替换为 `.venv\Scripts\python.exe`。中断后继续评测时去掉 `--reset`，会读取同一模型、题库和评分版本的已完成记录。只有收到在线模型回执的题目进入已完成记录。逐题结果写入 `data/live_llm_eval_details.json`。原评测的文件记录保存在 `data/evaluation_history/`。审核时请使用自己的实际身份。个人工作站点击产生的审计会标为“本机操作员”，内网开启身份校验后会记录实际登录名。

## 运行环境

本机使用回环地址。内部试用须在已配置并测试的 HTTPS 入口后设置 `DRC_ACCESS_MODE=internal`、`DRC_ALLOWED_HOSTS`、`DRC_EDITOR_USER`、`DRC_EDITOR_PASSWORD`，需要只读用户时设置 `DRC_VIEWER_USER` 和 `DRC_VIEWER_PASSWORD`。HTTPS 反向代理应传递正确的请求协议，应用进程只信任指定的代理。随包验收覆盖本机服务和角色权限。正式内网域名、机构账户和备份恢复需要在目标环境另行验收。

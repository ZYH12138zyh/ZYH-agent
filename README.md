# 校园智能AI助手平台

基于 **Streamlit + LangChain + Chroma + 阿里云通义千问（DashScope）** 打造的校园场景智能问答助手。

以私有知识库为底座，通过 RAG（检索增强生成）让大模型依据学校自有文档回答招生政策、专业介绍、录取分数线、校园服务等问题，缓解大模型幻觉；并支持多轮对话记忆、学院级权限隔离、图片/视频入库、到校参观预约等功能。

## 功能特性

- **多轮对话问答**：基于 LangChain 的 `RunnableWithMessageHistory`，对话记录本地 JSON 持久化，同一用户连续提问可理解上下文。
- **RAG 检索增强**：文档切片 → 通义千问向量化 → Chroma 持久化向量库 → 相似度检索 → 结合历史对话生成回答。
- **学院级权限隔离**：文档打 `college` 标签，游客/学生/老师三种角色访问范围不同（公开 / 本学院 / 全校+教师专属）。
- **知识库管理**：支持 TXT 文本、图片（OCR / 视觉描述）、视频（存文件 + 描述向量化）三种方式入库。
- **到校参观预约**：SQLite 持久化的预约系统，游客/学生发起、老师查看全校记录，支持按手机号/账号查询与取消。

## 目录结构

| 文件 | 说明 |
| --- | --- |
| `app_qa.py` | 项目主程序，对话 Web 界面（登录 + RAG 问答 + 预约） |
| `app_file_uploader.py` | 知识库更新界面（上传 TXT / 图片 / 视频入库） |
| `rag.py` | RAG 核心服务（在线版，多轮对话 + 检索增强） |
| `knowledge_base.py` | 知识库更新服务（离线版，切片/向量化/入库） |
| `vector_stores.py` | Chroma 向量存储服务封装 |
| `image_processor.py` | 图片处理（落盘 + OCR + 视觉描述兜底） |
| `video_processor.py` | 视频处理（落盘，命中后按路径播放） |
| `file_history_store.py` | 会话记忆本地 JSON 持久化 |
| `permission.py` | 学院级权限隔离（角色 / 学院 / 文档标签） |
| `reservation_store.py` | 到校预约 SQLite 存储服务 |
| `rebuild_kb.py` | 知识库重建脚本（按 `data/` 文档批量打标签导入） |
| `config_data.py` | 全局配置（模型名、向量库参数、路径等） |
| `requirements.txt` | 依赖清单（Python 3.12） |

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置 API Key

代码默认从环境变量读取阿里云 DashScope API Key：

```bash
# Linux / macOS
export DASHSCOPE_API_KEY="你的DashScope API Key"
# Windows PowerShell
$env:DASHSCOPE_API_KEY="你的DashScope API Key"
```

> 说明：`config_data.py` / `rag.py` / `knowledge_base.py` / `vector_stores.py` 中的 Key 位置均已改为占位符 `YOUR_DASHSCOPE_API_KEY`，请填入你自己的 Key，勿将真实 Key 提交到仓库。

### 3. 准备知识库数据

在项目根目录下创建 `data/` 目录，放入知识库 TXT 文档（如 `01_招生政策.txt`），并可在 `permission.py` 的 `DOC_COLLEGE_MAP` 中配置每个文档的学院标签，然后执行：

```bash
python rebuild_kb.py
```

### 4. 启动对话界面

```bash
streamlit run app_qa.py
```

浏览器打开 Streamlit 提示的地址即可使用。

## 演示账号

`permission.py` 内置了两个演示账号（密码均为 `123456`，仅供本地演示）：

- 老师：`李仁杰`（可读全部知识库 + 查看全部预约）
- 学生：`赵云浩`（公开 + 本学院）

未登录默认为**游客**身份，只能查看公开知识库。

## 技术栈

- **Web 框架**：Streamlit
- **LLM / 嵌入**：阿里云 DashScope（通义千问 `qwen3-max`、`text-embedding-v4`、`qwen-vl-*` 视觉模型）
- **RAG 编排**：LangChain（`langchain-core` / `langchain-community` / `langchain-chroma` / `langchain-text-splitters`）
- **向量数据库**：Chroma（本地持久化）
- **数据存储**：JSON（会话历史）+ SQLite（预约记录）

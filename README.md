# CS-Agent — 多智能体客服系统

基于 MCP 协议的多智能体客服系统，支持 DeepSeek / Claude 等兼容 Anthropic 协议的模型。

## 架构

```
┌─────────────────────────────────────────────────┐
│                 FastAPI Server                    │
│            (api_server.py :8000)                  │
│                                                   │
│  REST API ──── SSE 流式聊天 ──── 静态前端         │
└──────────┬────────────────────────┬───────────────┘
           │                        │
     直接导入 DB 函数         启动 Agent 协程
           │                        │
           ▼                        ▼
┌──────────────────┐   ┌────────────────────────────┐
│ mcp_tools_server │   │  customer_service_agent     │
│    (MCP Server)  │   │                              │
│                  │   │  Lead Agent (协调者)          │
│  CRM / 工单 /    │◄──│  ├─ Specialist: 售前         │
│  订单 / 退款 /   │   │  ├─ Specialist: 售后         │
│  知识库          │   │  └─ Specialist: 技术支持     │
│                  │   │                              │
│  SQLite 存储     │   │  MessageBus (内部通信)       │
└──────────────────┘   │  Context 压缩               │
                       └────────────────────────────┘
```

## 快速开始

```bash
# 安装依赖
pip install -r requirements.txt

# 配置环境变量
cp .env.example .env
# 编辑 .env，填入 API Key 和模型配置

# 启动服务
python agents/api_server.py

# 打开浏览器访问客服工作台
# http://localhost:8000
```

## 项目结构

```
├── agents/
│   ├── api_server.py              # FastAPI 服务，REST + SSE + 静态文件
│   ├── customer_service_agent.py  # 多智能体协调：Lead Agent + Specialist Team
│   └── mcp_tools_server.py        # MCP 工具服务：CRM、工单、订单、知识库
├── skills/
│   ├── escalation-guide/          # 升级处理指南
│   ├── presale/                   # 售前咨询知识
│   ├── product-knowledge/         # 产品知识库
│   └── refund-policy/             # 退款政策
├── workstation/
│   └── index.html                 # 客服工作台前端
├── .env.example                   # 环境变量模板
└── requirements.txt               # Python 依赖
```

## 配置

编辑 `.env` 文件：

```bash
# DeepSeek (默认)
ANTHROPIC_API_KEY=your-api-key
MODEL_ID=deepseek-chat
ANTHROPIC_BASE_URL=https://api.deepseek.com/anthropic

# 或使用 Claude
# ANTHROPIC_API_KEY=sk-ant-xxx
# MODEL_ID=claude-sonnet-4-6
# ANTHROPIC_BASE_URL=https://api.anthropic.com
```

支持所有兼容 Anthropic 协议的提供商，详见 `.env.example`。

## API

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/chat` | POST | SSE 流式对话 |
| `/api/tickets` | GET | 查询工单列表 |
| `/api/tickets/{id}` | GET | 工单详情 |
| `/api/customers` | GET | 客户列表 |
| `/api/customers/{id}` | GET | 客户详情 |
| `/api/orders/{id}` | GET | 订单详情 |
| `/api/team/status` | GET | 团队状态 |

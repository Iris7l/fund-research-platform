"""Answer platform-use questions with the configured model and the shipped UI guide."""
import json
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.llm_gateway import gateway, model_budget


router = APIRouter()

PAGE_NAMES = {
    "boards": "研究看板", "collect": "智能数据采集", "studio": "自建图表",
    "query": "智能问数", "resources": "数据资源中心", "governance": "数据治理中心",
    "settings": "模型设置",
}
SECTIONS = {
    "boards": {"ltc": "境内外中长期资金", "global-funds": "全球基金市场",
               "cn-funds": "中国基金市场", "am": "全球资管机构经营", "holdings-13f": "美股机构重仓",
               "library": "图表库", "custom": "自建看板"},
    "resources": {"catalog": "数据资源", "dict": "指标字典", "db": "数据库与接口"},
    "governance": {"map": "字段与口径", "dq": "待处理事项", "trace": "入库与溯源记录"},
    "query": {"nl": "自然语言问数", "sql": "只读 SQL"},
}

# Ground the model's reply in the controls and their actual order.
ACTIONS = {
    "collect": (
        "在左侧打开“智能数据采集”，在顶部写明基金名称或代码、指标和期间，也可以粘贴公开产品页、数据接口或报告网址。",
        "点“开始采集”，在结果卡中展开“执行详情”和“数据预览”。",
    ),
    "review": (
        "在“智能数据采集”里找到显示“待审核”的结果卡，点“查看原始资料”。",
        "核对基金或机构、日期、原始数值、单位和统计口径。核对无误后，点同一张卡上的“核对后发布”。核对有误可点“拒绝”。",
    ),
    "diagnose_collection": (
        "展开采集结果卡的“执行详情”，检查实际访问的网址和各来源的状态。",
        "如果来源偏题，换用对应交易所的官方数据入口或基金管理人的产品页，写明基金、指标和日期，再点“开始采集”。",
    ),
    "chart_from_collection": (
        "在“智能数据采集”的已发布结果卡点“创建图表”，平台会在“自建图表”中选中这批数据。若你已经在“自建图表”，可直接核对选中的数据集。",
        "选好横轴和指标，按需添加筛选，点“刷新预览”。",
    ),
    "describe_chart": (
        "进入“自建图表”，在顶部写一句话，说明要比较的对象、指标和期间。",
        "点“生成图表”，查看填好的配置、图形和数据明细。",
    ),
    "pin_chart": (
        "在“自建图表”的配置区底部，先用“加入研究看板”按钮左边的下拉框选好目标看板。",
        "再点“加入研究看板”，系统会保存图表并加入所选看板。若选的是“+ 新建研究看板并加入...”，此时按提示填写新看板名称。",
    ),
    "browse_boards": (
        "从左侧打开“研究看板”，在顶部选择专题或已有看板，按需要调整筛选条件。图表右上角的“放大查看”可以展开图表。",
    ),
    "create_board": (
        "在“研究看板”顶部点“+ 新建看板”，输入看板名称并确定。系统创建看板、切换到新看板，并自动打开挑选图表的窗口。可以选择图表，也可以先关闭窗口保留空看板。",
    ),
    "ask_data": (
        "在“智能问数”选择“自然语言智能问数”，输入包含对象、指标和期间的问题，点“查询”。",
        "结果区可以“复制结论与表格”或“导出结果 CSV”。",
    ),
    "sql": (
        "在“智能问数”的“查询方式”选择“只读 SQL 直接查询”，填写查询语句，点“执行只读 SQL”。",
    ),
    "find_dataset": (
        "在“数据资源中心”打开“数据资源”，搜索目标数据集，在对应行点“样本预览”。同一行也可以“创建图表”或进入“智能问数”。",
    ),
    "dictionary": (
        "打开“数据资源中心”的“指标字典”，在“搜索指标”中输入指标名称、编码或定义关键词。",
        "在下方结果表直接读取该指标同一行的“标准单位”“定义与统计范围”和“可比性说明”。",
    ),
    "mapping": (
        "在“数据治理中心”打开“字段与口径”，填写来源、原始字段名和样本值，点“识别字段”。",
    ),
    "trace": (
        "在“数据治理中心”打开“入库与溯源记录”。在“数据来源”选择资料和页码，对照“原始资料”与抽取结果。",
    ),
    "model_settings": (
        "点页面右上角“模型设置”，核对当前模型名称，使用“测试连通性”检查连接。需要保存修改时点“保存配置”。",
    ),
}

PLATFORM_GUIDE = """你是发展研究中心 AI 数据研究平台的中文使用助手。结合当前位置和对话，回答用户刚问的问题。
返回 JSON 对象 {"answer":"给用户的完整中文答复"}。直接用自己的话回答本轮问题。
下方手册记录实际入口、按钮和操作顺序。按用户的目的选择必要的事实，在答复中直接给出具体步骤；
用户问区别、原因或追问某一步时，针对那一点解释即可。已在目标页面时，从该页面开始。
区分直接新建看板、浏览已有看板、把一张图加入看板。缺少界面信息时明确说明或问一个具体问题。不要编造控件、数据或用户完成的操作。
用户提到“刚才”“这里”时承接具体上下文。若问真实研究数据，可以给一句在问数或采集中输入的示例。你只能讲解和指路，不代为操作。

研究看板用于展示。“+ 新建看板”创建个人看板，“图表库”查找图表。专题包括境内外中长期资金、全球基金市场、中国基金市场、全球资管机构经营、美股机构重仓。
智能数据采集里的“常用数据源”可选择已配置来源。“未获取有效数据”表示没有获得足以核对的记录，不能据此确定模型或网站故障。
未核验的候选不能作为已发布数据。若问深交所而日志到了收益计算器，说明所选资料偏题。基金份额、资产金额、日终单位净值和盘中参考净值（IOPV）需分别标注。
“暂无更新”可能是相同记录已去重。“采集任务记录”可回看任务。已发布的采集结果还可点“智能问数”或“查看数据”。
自建图表也可从“新建空白图表”手动配置，“保存图表”保存在图表库，“导出 CSV”导出预览数据。加入已有看板时没有二次选择或确认对话框。
智能问数查询已发布的数据。缺数时可以先采集、核对发布，再查询。数据资源中心的“数据库与接口”列出表、字段和接口；“待授权”或“仅盘点”指接入状态。
指标字典的结果都是表格静态行，单位、口径直接展示。数据治理中心的“待处理事项”列出待审核数据和数据异常。
平台助手使用右上角“模型设置”里配置的在线模型。不索要密钥。

可用操作表：
""" + json.dumps(ACTIONS, ensure_ascii=False)


class HelpTurn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class HelpQuestion(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    question: str = Field(min_length=1, max_length=1600)
    history: list[HelpTurn] = Field(default_factory=list, max_length=8)
    view: str = Field(default="boards", max_length=32)
    section: str = Field(default="", max_length=48)


class HelpReply(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    answer: str = Field(min_length=1)


def model_error(code):
    if code in {"TIMEOUT", "HTTP_408", "HTTP_504"}:
        return HTTPException(504, "在线模型响应超时。可重试，或到右上角“模型设置”测试连通性。")
    if code in {"HTTP_429", "BUSY"}:
        return HTTPException(429, "模型服务繁忙，请稍后重试。")
    if code in {"NOT_CONFIGURED", "INVALID_KEY", "MODEL_UNAVAILABLE", "HTTP_401", "HTTP_403"}:
        return HTTPException(503, "在线模型未配置或当前模型无权限。请到右上角“模型设置”核对模型并测试连通性。")
    return HTTPException(503, "暂时没有收到在线模型的有效回答。请重试，或在“模型设置”测试连通性。")


@router.post("/api/platform-assistant/chat")
def answer_help(request: HelpQuestion) -> dict:
    if gateway.resolve_active_backend() == "local_semantic":
        raise model_error("NOT_CONFIGURED")
    page = PAGE_NAMES.get(request.view, "平台")
    section = SECTIONS.get(request.view, {}).get(request.section)
    message = json.dumps({
        "当前位置": " / ".join(filter(None, [page, section])),
        "近期对话": [turn.model_dump() for turn in request.history],
        "当前问题": request.question,
    }, ensure_ascii=False)
    with model_budget(55, 40):
        result = gateway.generate(PLATFORM_GUIDE, message, temperature=0.1, json_mode=True)
    if not result.get("ok"):
        raise model_error(result.get("error_code"))
    try:
        reply = HelpReply.model_validate_json(result.get("text") or "")
    except ValidationError:
        raise model_error("INVALID_RESPONSE") from None
    return {"answer": reply.answer}

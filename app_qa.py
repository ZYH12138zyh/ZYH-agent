#项目主程序，启动对话WEB界面
import os
import sys
# 关闭Chroma向量数据库遥测上报（关闭匿名数据收集）
os.environ["ANONYMIZED_TELEMETRY"] = "False"
# 伪造posthog空模块，规避langchain内部自动导入posthog引发的报错
sys.modules["posthog"] = type("FakePosthog", (), {})()

import re
import base64
import io
from datetime import date, timedelta
# 导入自定义RAG检索增强服务类
from rag import RagService
# 导入图片处理服务（聊天输入图片时，先把图片转成文字）
from image_processor import ImageProcessor
# 导入权限模块（用户身份、可访问的 college 标签、预约权限）
import permission
# 导入到校预约数据存储服务
from reservation_store import ReservationStore, STATUS_BOOKED, TIME_SLOTS
# 导入Streamlit网页框架
import streamlit as st

# 设置网页标题
st.title("校园智能ai助手平台")
# 绘制分割线
st.divider()

# ===== 侧边栏：登录（账号密码验证身份） =====
st.sidebar.title("登录")

# ===== 双栏布局：左侧只贴一张图片面板，右侧放登录信息 =====
# 左侧装饰图路径都集中在这里，方便调整
_DECOR_IMG = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "data", "ChatGPT Image 2026年9月11日 18_20_06.png",
)


def _render_left_image_panel():
    """左侧固定面板只贴图片（纯装饰），右侧（Streamlit 侧边栏）放登录信息。

    面板高度等于视口高度，宽度按图片宽高比自动计算，保证图片「完整显示」且「铺满」面板、不裁剪。
    """
    if not os.path.exists(_DECOR_IMG):
        return
    try:
        from PIL import Image as _Image
        im = _Image.open(_DECOR_IMG).convert("RGBA")
        w, h = im.size
        # 面板高度≈视口高度(100vh)，按图片宽高比算出面板宽度（vh 单位）
        panel_width_vh = w / h * 100
        # 先等比缩小再 base64，减小体积（不影响宽高比）
        load_w = 400
        if w > load_w:
            im = im.resize((load_w, int(h * load_w / w)))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode()
    except Exception:
        # 读取失败时兜底：用原图，宽高比按 845/1862 估算
        b64 = base64.b64encode(open(_DECOR_IMG, "rb").read()).decode()
        panel_width_vh = 45.4

    html = f"""
    <style>
        /* 左侧固定图片面板（只显示图片，不响应鼠标） */
        .left-image-panel {{
            position: fixed;
            left: 0;
            top: 0;
            bottom: 0;
            width: {panel_width_vh:.2f}vh;
            z-index: 100;
            background-image: url("data:image/png;base64,{b64}");
            background-size: cover;
            background-position: center;
            background-repeat: no-repeat;
            pointer-events: none;
        }}
        /* 主内容 + 登录侧边栏整体往右让出左侧面板，侧边栏放右边 */
        [data-testid="stAppViewContainer"] {{
            flex-direction: row-reverse;
            padding-left: {panel_width_vh:.2f}vh;
        }}
    </style>
    <div class="left-image-panel"></div>
    """
    st.markdown(html, unsafe_allow_html=True)


_render_left_image_panel()

# 未登录时默认为游客
if "current_user" not in st.session_state:
    st.session_state["current_user"] = permission.get_guest()

# 登录表单（游客点「游客浏览」无需账号）
username = st.sidebar.text_input("用户名")
password = st.sidebar.text_input("密码", type="password")
col1, col2 = st.sidebar.columns(2)
if col1.button("登录"):
    user = permission.verify(username, password)
    if user:
        st.session_state["current_user"] = user
        st.sidebar.success(f"登录成功：{user['name']}")
    else:
        st.sidebar.error("用户名或密码错误")
if col2.button("游客浏览"):
    st.session_state["current_user"] = permission.get_guest()

# 显示当前登录身份与可访问范围
current_user = st.session_state["current_user"]
allowed_colleges = permission.get_allowed_colleges(current_user)
st.sidebar.divider()
st.sidebar.write(f"当前身份：{current_user['name']}")
st.sidebar.write(f"角色：{permission.ROLE_NAMES[current_user['role']]}")
st.sidebar.write(f"学院：{current_user['college'] or '无（仅公开）'}")
st.sidebar.write("可访问标签：", allowed_colleges)
# 已登录（非游客）时提供退出登录
if current_user["role"] != permission.ROLE_GUEST:
    if st.sidebar.button("退出登录"):
        st.session_state["current_user"] = permission.get_guest()
        st.session_state["resv"] = None   # 退出时同时清空进行中的预约流程
        st.rerun()

# ===== 预约数据服务（初始化一次，跨页面复用） =====
if "reservation_store" not in st.session_state:
    st.session_state["reservation_store"] = ReservationStore()
store = st.session_state["reservation_store"]

# 进行中的预约对话流程状态（None=空闲）
if "resv" not in st.session_state:
    st.session_state["resv"] = None

# 缓存 RAG 实例；身份变化时重建，并清空聊天记录与预约流程
if "rag_user" not in st.session_state or st.session_state["rag_user"] != current_user:
    st.session_state["rag_user"] = current_user
    st.session_state["rag"] = RagService(user=current_user)
    st.session_state["message"] = [{"role": "assistant", "content": "你好，有什么可以帮助你？"}]
    st.session_state["resv"] = None


# ===== 预约对话流程相关工具函数 =====
def say(role, content):
    """渲染一条消息气泡，并写入会话历史（刷新页面不丢失）"""
    st.chat_message(role).write(content)
    st.session_state["message"].append({"role": role, "content": content})


def parse_date(text):
    """把用户输入的日期解析成 date 对象；支持今天/明天/后天/YYYY-MM-DD"""
    t = text.strip().replace("/", "-").replace("年", "-").replace("月", "-").replace("日", "")
    today = date.today()
    if t in ("今天", "今日"):
        return today
    if t in ("明天", "明日"):
        return today + timedelta(days=1)
    if t == "后天":
        return today + timedelta(days=2)
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", t)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def parse_time_slot(text):
    """把用户输入的时段解析成标准时段；支持序号(1-4)或完整时段"""
    t = text.strip()
    if t.isdigit():
        i = int(t) - 1
        if 0 <= i < len(TIME_SLOTS):
            return TIME_SLOTS[i]
        return None
    if t in TIME_SLOTS:
        return t
    return None


def detect_intent(text):
    """识别预约相关意图；返回 book/query/cancel/view_all/None（None=普通问答）"""
    if any(k in text for k in ("全部预约", "所有预约", "全校预约")):
        return "view_all"
    if "取消" in text:
        return "cancel"
    if "我的预约" in text or "预约记录" in text or ("查" in text and "预约" in text):
        return "query"
    if any(k in text for k in ("预约", "预订", "参观", "到校", "报名")):
        return "book"
    return None


def format_records(records, title):
    """把预约记录列表格式化成可读文本"""
    if not records:
        return "暂无预约记录。"
    lines = [f"【{title}】共 {len(records)} 条："]
    for r in records:
        phone = r.get("phone") or "未留手机号"
        note = f"，备注：{r['note']}" if r.get("note") else ""
        lines.append(
            f"· {r['id']}｜{r['name']}｜{phone}｜{r['date']} {r['time_slot']}｜{r['visitors']}人｜{r['status']}{note}"
        )
    return "\n".join(lines)


def start_book_flow():
    """开始「发起到校预约」流程（游客/学生）"""
    u = st.session_state["current_user"]
    if u["role"] == permission.ROLE_TEACHER:
        say("assistant", "老师无需发起到校预约，可输入「全部预约」查看所有记录。")
        return
    if u["role"] == permission.ROLE_STUDENT:
        # 学生姓名自动取账号，无需手机号，直接问日期
        st.session_state["resv"] = {
            "action": "book", "step": "date",
            "data": {"name": u["username"], "phone": ""},
        }
        say("assistant", "好的，我来帮你预约到校参观（招生期间）。\n请告诉我【到校日期】，格式如 2026-09-08（也可以说「明天」）。")
    else:
        # 游客：先问姓名
        st.session_state["resv"] = {"action": "book", "step": "name", "data": {}}
        say("assistant", "好的，我来帮你预约到校参观（招生期间）。\n请先告诉我你的【姓名】。")


def start_query_flow():
    """开始「查询自己的预约」流程"""
    u = st.session_state["current_user"]
    store = st.session_state["reservation_store"]
    if u["role"] == permission.ROLE_STUDENT:
        say("assistant", format_records(store.get_by_username(u["username"]), "我的预约"))
    elif u["role"] == permission.ROLE_GUEST:
        st.session_state["resv"] = {"action": "query", "step": "phone", "data": {}}
        say("assistant", "请告诉我你的【手机号】，我来查你的预约记录。")
    else:
        # 老师：直接看全部
        say("assistant", format_records(store.get_all(), "全校预约"))


def start_cancel_flow():
    """开始「取消预约」流程（游客/学生）"""
    u = st.session_state["current_user"]
    store = st.session_state["reservation_store"]
    if u["role"] == permission.ROLE_STUDENT:
        active = [r for r in store.get_by_username(u["username"]) if r["status"] == STATUS_BOOKED]
        if not active:
            say("assistant", "你没有可取消的预约。")
            return
        st.session_state["resv"] = {"action": "cancel", "step": "id", "data": {"records": active}}
        say("assistant", format_records(active, "你的可取消预约") + "\n\n请输入要【取消的预约编号】。")
    elif u["role"] == permission.ROLE_GUEST:
        st.session_state["resv"] = {"action": "cancel", "step": "phone", "data": {}}
        say("assistant", "请告诉我你的【手机号】，我来查你的预约。")
    else:
        say("assistant", "老师不能取消预约，只能查看全部预约。")


def start_view_all():
    """查看全部预约（仅老师）"""
    u = st.session_state["current_user"]
    store = st.session_state["reservation_store"]
    if u["role"] == permission.ROLE_TEACHER:
        say("assistant", format_records(store.get_all(), "全校预约"))
    else:
        say("assistant", "只有老师可以查看全部预约记录。")


def process_reservation_flow(text):
    """处理进行中的预约对话流程（状态机：按 action + step 推进）"""
    u = st.session_state["current_user"]
    store = st.session_state["reservation_store"]
    resv = st.session_state["resv"]

    # 任何步骤都允许退出
    if text.strip() in ("取消", "退出", "算了", "不预约了", "不约了"):
        st.session_state["resv"] = None
        say("assistant", "已退出预约流程。有什么我可以帮你的？")
        return

    action = resv["action"]
    step = resv["step"]
    data = resv["data"]
    t = text.strip()

    if action == "book":
        if step == "name":
            if not t:
                say("assistant", "姓名不能为空，请重新输入【姓名】。")
                return
            data["name"] = t
            resv["step"] = "phone"
            say("assistant", "好的。请告诉我你的【手机号】（用于到校时核对身份）。")
        elif step == "phone":
            if not re.fullmatch(r"\d{6,15}", t):
                say("assistant", "手机号格式不太对，请输入正确的【手机号】（纯数字）。")
                return
            data["phone"] = t
            resv["step"] = "date"
            say("assistant", "请告诉我【到校日期】，格式如 2026-09-08（也可以说「明天」）。")
        elif step == "date":
            d = parse_date(t)
            if d is None:
                say("assistant", "日期没看懂，请用「2026-09-08」或「明天/后天」的格式。")
                return
            data["date"] = d.strftime("%Y-%m-%d")
            resv["step"] = "time"
            opts = "\n".join(f"{i + 1}. {s}" for i, s in enumerate(TIME_SLOTS))
            say("assistant", f"请选择【到校时段】（回复序号或完整时段）：\n{opts}")
        elif step == "time":
            slot = parse_time_slot(t)
            if slot is None:
                opts = "\n".join(f"{i + 1}. {s}" for i, s in enumerate(TIME_SLOTS))
                say("assistant", f"没有这个时段，请从下面选（回复序号或完整时段）：\n{opts}")
                return
            data["time_slot"] = slot
            resv["step"] = "visitors"
            say("assistant", "请问【到校人数】是几位？")
        elif step == "visitors":
            if not t.isdigit() or int(t) <= 0:
                say("assistant", "人数请输入正整数，比如 3。")
                return
            data["visitors"] = int(t)
            resv["step"] = "note"
            say("assistant", "请补充【备注】（比如想咨询什么；没有就回复「无」）。")
        elif step == "note":
            data["note"] = "" if t in ("无", "没有", "无备注") else t
            resv["step"] = "confirm"
            summary = (f"请确认预约信息：\n姓名：{data['name']}\n手机号：{data.get('phone') or '未留'}\n"
                       f"到校日期：{data['date']}\n时段：{data['time_slot']}\n人数：{data['visitors']}人")
            if data["note"]:
                summary += f"\n备注：{data['note']}"
            say("assistant", summary + "\n\n确认预约吗？回复「是」或「否」。")
        elif step == "confirm":
            if t in ("是", "确认", "好", "可以", "确定", "OK", "ok", "好的"):
                record = store.create(
                    user=u,
                    name=data["name"],
                    phone=data.get("phone", ""),
                    date=data["date"],
                    time_slot=data["time_slot"],
                    visitors=data["visitors"],
                    note=data.get("note", ""),
                )
                st.session_state["resv"] = None
                say("assistant", f"✅ 预约成功！你的预约编号是【{record['id']}】，到校时请向工作人员出示该编号。")
            elif t in ("否", "不", "算了"):
                st.session_state["resv"] = None
                say("assistant", "已取消，本次未提交预约。")
            else:
                say("assistant", "请回复「是」确认预约，或「否」取消。")

    elif action == "query":
        if step == "phone":
            if not re.fullmatch(r"\d{6,15}", t):
                say("assistant", "手机号格式不太对，请重新输入【手机号】。")
                return
            records = store.get_by_phone(t)
            st.session_state["resv"] = None
            say("assistant", format_records(records, "你的预约"))

    elif action == "cancel":
        if step == "phone":
            if not re.fullmatch(r"\d{6,15}", t):
                say("assistant", "手机号格式不太对，请重新输入【手机号】。")
                return
            active = [r for r in store.get_by_phone(t) if r["status"] == STATUS_BOOKED]
            if not active:
                st.session_state["resv"] = None
                say("assistant", "没有找到可取消的预约。")
                return
            resv["step"] = "id"
            resv["data"]["records"] = active
            say("assistant", format_records(active, "你的可取消预约") + "\n\n请输入要【取消的预约编号】。")
        elif step == "id":
            records = resv["data"].get("records", [])
            target = next((r for r in records if r["id"] == t), None)
            if target is None:
                say("assistant", "没有这个编号，请从上面列表里复制正确的【预约编号】。")
                return
            store.cancel(target["id"])
            st.session_state["resv"] = None
            say("assistant", f"✅ 已取消预约【{target['id']}】（{target['date']} {target['time_slot']}）。")


def do_rag_qa(text, files):
    """普通问答：原 RAG 检索增强链路（支持附带图片）"""
    image_content = ""
    image_file = None
    if files:
        image_file = files[0]
        with st.spinner("识别图片中..."):
            try:
                image_content, _ = ImageProcessor().process_image(image_file.getvalue(), image_file.name)
            except Exception:
                image_content = ""

    if image_content and text:
        query = f"图片内容：{image_content}\n用户问题：{text}"
    elif image_content:
        query = image_content
    else:
        query = text

    if not query.strip():
        st.chat_message("assistant").write("抱歉，图片没识别出内容，请补充文字描述或换张清晰的照片。")
        return

    # 渲染用户消息气泡（文字 + 图片）
    user_bubble = st.chat_message("user")
    if text:
        user_bubble.write(text)
    if image_file is not None:
        user_bubble.image(image_file, width=250)
    st.session_state["message"].append({"role": "user", "content": text or "[图片]"})

    # 检索命中的媒体文件：命中则展示
    image_paths = []
    video_paths = []
    try:
        docs = st.session_state["rag"].retrieve(query, k=4)
        for doc in docs:
            img_path = doc.metadata.get("image_path")
            if img_path and os.path.exists(img_path) and img_path not in image_paths:
                image_paths.append(img_path)
            vid_path = doc.metadata.get("video_path")
            if vid_path and os.path.exists(vid_path) and vid_path not in video_paths:
                video_paths.append(vid_path)
    except Exception:
        pass

    for img_path in image_paths:
        st.image(img_path, caption=f"命中图片：{os.path.basename(img_path)}")
    for vid_path in video_paths:
        st.video(vid_path)

    # 列表缓存AI流式返回的分片文本
    ai_res_list = []
    with st.spinner("AI思考中..."):
        session_config = {"configurable": {"session_id": "chat_session_01"}}
        res_stream = st.session_state["rag"].chain.stream({"input": query}, config=session_config)

        def capture(generator, cache_list):
            for chunk in generator:
                cache_list.append(chunk)
                yield chunk

        st.chat_message("assistant").write_stream(capture(res_stream, ai_res_list))
        st.session_state["message"].append({"role": "assistant", "content": "".join(ai_res_list)})


# ===== 循环渲染历史聊天记录 =====
for message in st.session_state["message"]:
    st.chat_message(message["role"]).write(message["content"])

# ===== 创建聊天输入框 =====
prompt = st.chat_input(
    "请输入问题，也可附上图片",
    accept_file=True,
    file_type=["jpg", "jpeg", "png"],
)

# ===== 用户提交内容后分派处理 =====
if prompt:
    text = prompt.text or ""
    files = prompt.files or []

    if files:
        # 带图片附件 → 走普通问答（预约流程仅处理纯文字）
        do_rag_qa(text, files)
    else:
        # 纯文字：先看是否在进行预约流程，或是否命中预约意图
        resv = st.session_state.get("resv")
        if resv and resv.get("action"):
            say("user", text)
            process_reservation_flow(text)
        else:
            intent = detect_intent(text)
            if intent is None:
                do_rag_qa(text, [])
            else:
                say("user", text)
                if intent == "book":
                    start_book_flow()
                elif intent == "query":
                    start_query_flow()
                elif intent == "cancel":
                    start_cancel_flow()
                else:  # view_all
                    start_view_all()
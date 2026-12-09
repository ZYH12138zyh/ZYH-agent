# ====================================================================
# 权限隔离模块（学院级知识库权限控制）
# --------------------------------------------------------------------
# 核心三要素：
#   1. 文档 college 字段：入库时给每篇文档打标签
#                        （public / 学院名 / 学院名_教师）
#   2. 用户身份        ：角色 role（老师/学生/游客）+ 所属学院 college（登录验证）
#   3. 访问范围        ：检索时只返回「允许的 college」范围内的文档片段
#
# 权限规则：
#   - 游客 visitor：只能看 public（招生政策、专业目录、分数线等）
#   - 学生 student：public + 自己学院（学院间互相隔离）
#   - 老师 teacher：可读所有知识库（公开 + 全校各学院 + 各学院涉密/教师专属层）
# ====================================================================

# ---------- 角色定义 ----------
ROLE_GUEST = "guest"        # 游客（未登录，只看公开信息）
ROLE_STUDENT = "student"    # 学生（本学院）
ROLE_TEACHER = "teacher"    # 老师（本学院 + 教师专属资料）

# 角色中文名，供界面展示
ROLE_NAMES = {
    ROLE_GUEST: "游客",
    ROLE_STUDENT: "学生",
    ROLE_TEACHER: "老师",
}

# ---------- 学院列表 ----------
# 学校实际学院（用于功能展示）
COLLEGES = [
    "软件与无人系统学院",
    "人工智能学院",
    "大数据与云计算学院",
]

# 公开标签：全校可见（游客也能看到）
PUBLIC_COLLEGE = "public"

# 涉密/教师专属标签后缀：{学院}_教师（即「学院涉密知识库」），仅老师可见
TEACHER_SUFFIX = "_教师"


# ---------- 游客身份（未登录，固定对象） ----------
GUEST_USER = {
    "username": None,
    "role": ROLE_GUEST,
    "college": None,
    "name": "游客（未登录）",
}


# ---------- 用户表 ----------
# username -> 账号信息（password 密码 / role 角色 / college 学院 / name 显示名）
# 说明：密码 123456 为演示用明文，实际项目应加密存储
USERS = {
    "李仁杰": {
        "username": "李仁杰",
        "password": "123456",
        "role": ROLE_TEACHER,
        "college": "软件与无人系统学院",
        "name": "软件与无人系统学院 · 李仁杰老师",
    },
    "赵云浩": {
        "username": "赵云浩",
        "password": "123456",
        "role": ROLE_STUDENT,
        "college": "软件与无人系统学院",
        "name": "软件与无人系统学院 · 赵云浩同学",
    },
}


# ---------- 文档标签映射 ----------
# data/ 目录下现有文档对应的 college 标签（未列出的文件默认 public）
# 用于知识库重建时批量打标签；后续网页上传的文档在页面上手动选标签
DOC_COLLEGE_MAP = {
    # 全校公开文档（游客可见）
    "01_招生政策.txt": PUBLIC_COLLEGE,
    "02_院校专业介绍.txt": PUBLIC_COLLEGE,
    "03_历年录取分数线.txt": PUBLIC_COLLEGE,
    "05_校园规章制度.txt": PUBLIC_COLLEGE,
    "06_校园服务指南.txt": PUBLIC_COLLEGE,
    "尺码推荐.txt": PUBLIC_COLLEGE,
    # 竞赛获奖属于学校公开荣誉，全校可见
    "竞赛获奖.txt": PUBLIC_COLLEGE,
}


# ---------- 权限判定函数 ----------
def verify(username: str, password: str):
    """校验账号密码，成功返回用户身份字典，失败返回 None"""
    user = USERS.get(username)
    if user and user["password"] == password:
        return user
    return None


def get_guest() -> dict:
    """返回游客身份（未登录默认）"""
    return GUEST_USER


def get_allowed_colleges(user: dict) -> list:
    """返回该用户可访问的 college 标签列表，供 Chroma 检索过滤使用
    :param user: 用户身份字典（含 role、college）
    :return: 允许访问的 college 标签列表
    """
    role = user.get("role", ROLE_GUEST)
    college = user.get("college")

    # 游客：只能看公开内容
    if role == ROLE_GUEST:
        return [PUBLIC_COLLEGE]

    # 学生：公开 + 自己学院
    if role == ROLE_STUDENT:
        return [PUBLIC_COLLEGE, college]

    # 老师：可读所有知识库（公开 + 全校各学院 + 各学院涉密/教师专属资料）
    if role == ROLE_TEACHER:
        return get_college_options()

    # 兜底：未知角色按游客处理，保证安全（默认最小权限）
    return [PUBLIC_COLLEGE]


def get_college_options() -> list:
    """返回所有可选 college 标签列表，供上传界面给文档打标签"""
    options = [PUBLIC_COLLEGE]
    for college in COLLEGES:
        options.append(college)                       # 学院公开资料
        options.append(college + TEACHER_SUFFIX)      # 学院教师专属资料
    return options


# ---------- 预约权限 ----------
def can_create_reservation(user: dict) -> bool:
    """游客、学生都可以发起到校预约；老师不发起"""
    return user.get("role") in (ROLE_GUEST, ROLE_STUDENT)


def can_view_all_reservations(user: dict) -> bool:
    """老师可以查看本校全部预约记录"""
    return user.get("role") == ROLE_TEACHER


if __name__ == '__main__':
    # 自测：打印游客与各账号的角色、学院、可访问标签
    print("游客可访问:", get_allowed_colleges(GUEST_USER))
    for uname in USERS:
        u = USERS[uname]
        print(f"{uname} → {u['name']}  可访问: {get_allowed_colleges(u)}")
    print("登录校验[李仁杰/123456]:", verify("李仁杰", "123456")["name"])
    print("登录校验[李仁杰/错误密码]:", verify("李仁杰", "000000"))
